"""The Anthropic Messages API transport (``/messages``).

Chat ``messages`` become ``(system, turns)`` with ``tool_use`` /
``tool_result`` content blocks, and ``content[]`` blocks parse back into the
unified :class:`~lithe.transports.base.TransportResult`. Thinking blocks
replay within the tool loop like Responses reasoning items (signature
included — it must round-trip exactly for the model to reattach its chain).

Protocol-specific mechanics kept here and nowhere else: the ``x-api-key``
auth header, the required ``max_tokens`` (with a conservative default), the
effort→thinking mapping (manual token-budget bands, or adaptive mode with
an effort level), prompt-cache ``cache_control`` breakpoints (1-hour TTL on
the stable prefix, 5-minute on the rolling ones), and the 400-degradation
cascade (drop thinking replay, switch manual→adaptive, then the 1-hour TTL,
then the breakpoints, then the sampling parameters — ordered by the 400's
own words) — availability over continuity/economy, mirroring the Responses
transport.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any
from collections.abc import AsyncGenerator, AsyncIterator

import httpx

from lithe.transports.base import (
    TransportResult, _flatten_text, _merge_extra, _to_int, norm_finish_reason,
    norm_usage,
)
from lithe.wire import (
    _annotate_extra_body, _jitter, _retry_after, _retryable_status,
    http_error, raise_for_status,
    iter_sse_lines,
)

log = logging.getLogger("lithe.transports")

# The messages protocol requires max_tokens on every request; when the config
# leaves it unset this conservative default never 400s on any Claude model
# (older ones cap at 4096 output), and truncation surfaces as
# finish_reason="length" instead of a silent cap raise. The anthropic
# provider preset fills a per-model value before a host that uses it ever
# reaches this floor (lithe.bundles.providers._ANTHROPIC_MAX_TOKENS).
_MESSAGES_DEFAULT_MAX_TOKENS = 4096

# The messages protocol has no effort vocabulary of its own in manual mode
# — reasoning intensity is a token budget. These bands let
# LLMConfig.reasoning_effort (and a host's in-session switch on top of it)
# work uniformly across protocols; a host wanting exact budgets sets
# extra_body["thinking"] instead of the effort knob (the merge rules make
# the two exclusive — internal keys win per key). "max" / "xhigh" are the
# adaptive mode's vocabulary (see :data:`_ADAPTIVE_EFFORTS`); on a model
# that only knows manual mode they land on the top band rather than
# silently enabling nothing.
_EFFORT_THINKING_BUDGETS = {"low": 2048, "medium": 8192, "high": 16384,
                            "max": 16384, "xhigh": 16384}

# The protocol's second thinking mode: ``thinking: {"type": "adaptive"}``
# lets the model decide when and how much to think, guided by
# ``output_config.effort``. The newest models take ONLY this one (a manual
# ``{"type": "enabled", "budget_tokens": N}`` is a 400 there); the oldest
# take only the manual one. Which a model takes is vendor knowledge and
# reaches the transport as ``extra_body["thinking"]["type"]`` from the
# provider preset; a model that proved to reject manual mode is remembered
# here, so a host without the preset pays that 400 once per process.
_ADAPTIVE_EFFORTS = ("low", "medium", "high", "max", "xhigh")

_ANTHROPIC_VERSION = "2023-06-01"

# Kept for the package's compatibility surface (the name was importable from
# ``lithe.transports`` before the per-protocol split); the mapping itself
# lives in :func:`lithe.transports.base.norm_finish_reason`.
_STOP_REASON_MAP = {"max_tokens": "length", "tool_use": "tool_calls",
                    "refusal": "content_filter"}

# Prompt-cache marker (5-minute TTL, refreshed on every hit) — the right
# horizon for a tool loop whose next call is seconds away. Written prefixes
# bill at 1.25×, cache reads at 0.1×, so re-sending the whole conversation
# every step becomes an incremental cost instead of a full re-price.
_EPHEMERAL = {"type": "ephemeral"}
# The stable prefix (tools + system) outlives any one tool loop: a user who
# thinks for ten minutes between turns would otherwise come back to an
# expired cache and re-pay all of it. Its breakpoint takes the 1-hour TTL
# for that reason; the rolling message breakpoints keep the 5-minute one
# (a step's next call is seconds away, and the 1h write bills 2× vs 1.25×).
# A longer TTL must precede shorter ones in the prefix — it does, the
# prefix breakpoint is first by construction.
_EPHEMERAL_1H = {"type": "ephemeral", "ttl": "1h"}

# Gateways (by base_url) that proved to reject a cache_control shape.
# Remembered for the process, not the transport instance: AgentHost builds
# a fresh runtime — and with it a fresh transport — per run, so instance
# memory re-paid the same diagnostic 400s on every turn. Keyed per gateway
# so one relay's rejection never disables caching for another endpoint.
_cache_ttl_rejects: set[str] = set()      # takes cache_control, not ttl
_cache_control_rejects: set[str] = set()  # takes no cache_control at all

# The same memory for what is a property of the MODEL behind a gateway
# (a relay may serve several): (base_url, model) pairs that proved to —
_adaptive_models: set[tuple[str, str]] = set()   # reject manual thinking
_no_thinking_models: set[tuple[str, str]] = set()  # take no thinking at all
_sampling_rejects: set[tuple[str, str]] = set()  # reject non-default
#   temperature / top_p / top_k on every request (the newest Claude models)

# What each 400-degradation step takes off the request (log wording).
_DOWNGRADE_LABEL = {
    "thinking": "thinking input blocks",
    "adaptive": "the manual thinking budget (adaptive mode instead)",
    "ttl": "the 1-hour prompt-cache TTL",
    "cache": "prompt-cache breakpoints",
    "sampling": "sampling parameters (temperature/top_p/top_k)",
}
_SAMPLING_KEYS = ("temperature", "top_p", "top_k")

# One pass per possible downgrade, plus the first.
_MAX_DEGRADATION_PASSES = 1 + len(_DOWNGRADE_LABEL)


def _error_body(exc: Exception) -> str:
    """A 400's own words, lowercased — what orders the degradation."""
    return str(getattr(getattr(exc, "response", None), "text", "") or "").lower()


def _names_cache_control(exc: Exception) -> bool:
    """Whether a 400's own words point at ``cache_control`` — the signal to
    take a cache breakpoint off before anything else (the default order
    drops thinking first, which would pay that call's reasoning for a
    rejection thinking never caused)."""
    body = _error_body(exc)
    return "cache_control" in body or "cache control" in body


def _last_cacheable(blocks: list) -> int:
    """Index of the last block a cache breakpoint may sit on in a turn's
    ``blocks`` (``-1`` when none). Thinking blocks cannot carry
    ``cache_control`` themselves — the protocol caches them only as part
    of a prefix that ends later — so a turn ending in one is marked at its
    last ordinary block instead of at its tail."""
    for i in range(len(blocks) - 1, -1, -1):
        block = blocks[i]
        if isinstance(block, dict) and block.get("type") not in (
            "thinking", "redacted_thinking",
        ):
            return i
    return -1


def anthropic_headers(api_key: str, extra: dict | None = None) -> dict:
    """Messages-protocol headers: ``x-api-key`` + version, ``extra`` on top.

    The protocol's own auth is the API-key header (no ``Authorization:
    Bearer``); ``extra`` (``LLMConfig.default_headers``) merges over the
    defaults so a host can add gateway headers.
    """
    headers = {
        "x-api-key": api_key,
        "anthropic-version": _ANTHROPIC_VERSION,
        "Content-Type": "application/json",
    }
    if extra:
        headers.update(extra)
    return headers


def _image_source(url: str) -> dict:
    """Map a chat ``image_url`` URL onto a Messages image ``source``.

    Inline ``data:<mediatype>;base64,<data>`` URLs (the OpenAI vision shape)
    become base64 sources; remote ``http(s)://`` URLs become url sources.
    Anything else raises — same discipline as the Responses mapping: a
    silently dropped block would have the model answer about an image it
    never saw.
    """
    if url.startswith("data:"):
        head, _, data = url.partition(",")
        media_type = head[len("data:") :].split(";", 1)[0] or "image/png"
        return {"type": "base64", "media_type": media_type, "data": data}
    if url.startswith("http://") or url.startswith("https://"):
        return {"type": "url", "url": url}
    raise ValueError(
        f"cannot map image_url {url[:60]!r} onto the messages input "
        f"format (supported: data:/http(s):// URLs)"
    )


def _user_blocks(content: Any) -> list[dict]:
    """Chat user content → Messages content blocks (text / image).

    Empty text parts are dropped (the protocol rejects empty text blocks);
    a wholly empty message yields no blocks, skipping the turn.
    """
    if not isinstance(content, list) or not content:
        text = _flatten_text(content)
        return [{"type": "text", "text": text}] if text else []
    out: list[dict] = []
    for part in content:
        if isinstance(part, str):
            if part:
                out.append({"type": "text", "text": part})
            continue
        if not isinstance(part, dict):
            raise ValueError(
                f"cannot map content block {part!r} onto the messages "
                f"input format (supported: text, image_url)"
            )
        ptype = part.get("type")
        if ptype in ("text", "input_text", "output_text"):
            text = part.get("text") or ""
            if text:
                out.append({"type": "text", "text": text})
        elif ptype == "image_url":
            iu = part.get("image_url")
            url = iu.get("url") if isinstance(iu, dict) else None
            if not isinstance(url, str) or not url:
                raise ValueError("image_url block without a usable url")
            out.append({"type": "image", "source": _image_source(url)})
        else:
            raise ValueError(
                f"cannot map content block type {ptype!r} onto the messages "
                f"input format (supported: text, image_url)"
            )
    return out


def _tool_input(args: Any) -> dict:
    """Chat tool-call ``arguments`` (a JSON string) → the protocol's dict.

    A malformed string degrades to ``{}`` — the runtime re-validates
    arguments at dispatch anyway, and a hard failure here would turn a
    replayable history into an API-rejected payload.
    """
    if isinstance(args, dict):
        return args
    if isinstance(args, str) and args.strip():
        try:
            parsed = json.loads(args)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _messages_to_anthropic(
    messages: list[dict],
    *,
    include_reasoning: bool = True,
    reasoning_scope: str = "loop",
) -> tuple[str | None, list[dict]]:
    """Translate chat ``messages`` to Messages ``(system, turns)``.

    - ``system`` messages → one top-level ``system`` string (aggregated)
    - ``user`` / ``assistant`` → role turns with content blocks
    - ``assistant`` ``tool_calls`` → ``tool_use`` blocks (canonical order:
      thinking replay first, then text, then tool_use)
    - ``{role:"tool"}`` results → ``tool_result`` blocks batched into the
      user turn that immediately follows the assistant tool_use turn
    - ``assistant`` ``reasoning`` → thinking / redacted_thinking blocks,
      re-emitted verbatim (signature included — it must round-trip exactly
      for the model to reattach its chain), scoped like Responses reasoning
      items (``reasoning_scope``: ``"loop"`` = active tool loop only,
      ``"conversation"`` = every turn)

    Consecutive same-role chat turns merge into one turn (the protocol
    requires alternating user/assistant roles); empty text is dropped.
    """
    if reasoning_scope not in ("loop", "conversation"):
        raise ValueError(
            f"unknown reasoning_scope: {reasoning_scope!r} "
            "(use 'loop' or 'conversation')"
        )
    system_parts: list[str] = []
    turns: list[dict] = []
    last_user_idx = -1
    for i, msg in enumerate(messages):
        if isinstance(msg, dict) and msg.get("role") == "user":
            last_user_idx = i

    def _append(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": list(blocks)})

    pending_results: list[dict] = []

    def _flush_results() -> None:
        if pending_results:
            _append("user", pending_results)
            pending_results.clear()

    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")

        if role == "system":
            text = _flatten_text(content)
            if text:
                system_parts.append(text)
            continue

        if role == "tool":
            result_block: dict = {
                "type": "tool_result",
                "tool_use_id": msg.get("tool_call_id"),
                "content": content
                if isinstance(content, str)
                else _flatten_text(content),
            }
            if msg.get("is_error"):
                # The runtime marks failed tool results; without the flag
                # Messages shows a refusal ("非法路径") as a plain result and
                # the model reads it as success.
                result_block["is_error"] = True
            pending_results.append(result_block)
            continue

        # A non-tool message after tool results: flush them into their own
        # user turn first so they sit right after the assistant tool_use
        # turn, whatever comes next.
        _flush_results()

        if role == "assistant":
            blocks: list[dict] = []
            if include_reasoning and (
                reasoning_scope == "conversation" or idx > last_user_idx
            ):
                for r in msg.get("reasoning") or []:
                    if isinstance(r, dict) and r.get("type") in (
                        "thinking",
                        "redacted_thinking",
                    ):
                        blocks.append(dict(r))
            text = _flatten_text(content)
            if text:
                blocks.append({"type": "text", "text": text})
            for tc in msg.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function")
                if not isinstance(fn, dict):
                    fn = {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc.get("id") or tc.get("call_id"),
                        "name": fn.get("name") or "",
                        "input": _tool_input(fn.get("arguments", "")),
                    }
                )
            _append("assistant", blocks)
        else:  # user (any other role maps onto user, like _messages_to_input)
            _append("user", _user_blocks(content))
    _flush_results()

    system = "\n\n".join(p for p in system_parts if p).strip() or None
    return system, turns


def _tools_to_anthropic(tools: list[dict]) -> list[dict]:
    """Flatten chat tools ``{type:function, function:{...}}`` → Messages tools."""
    out: list[dict] = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        if t.get("type") == "function" and isinstance(t.get("function"), dict):
            fn = t["function"]
            out.append(
                {
                    "name": fn.get("name"),
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters") or {"type": "object"},
                }
            )
        else:
            out.append(t)  # pass server/built-in tools through
    return out


def _tool_choice_to_anthropic(choice: Any) -> dict | None:
    """Map chat ``tool_choice`` onto the protocol's object form.

    ``"none"`` maps to ``None`` — the protocol cannot express "tools present
    but do not use them", so the caller drops the tools list entirely.
    """
    if choice is None or choice == "auto":
        return {"type": "auto"}
    if choice == "required":
        return {"type": "any"}
    if choice == "none":
        return None
    if isinstance(choice, dict):
        if choice.get("type") == "function" and isinstance(
            choice.get("function"), dict
        ):
            return {"type": "tool", "name": choice["function"].get("name")}
        return choice
    return {"type": "auto"}


def _blocks_to_result(
    blocks: list, usage: dict | None, stop_reason: str | None
) -> TransportResult:
    """Parse Messages ``content[]`` blocks into the unified shape.

    ``tool_use.input`` (a dict) is serialized back to the chat shape's
    JSON-string ``arguments``; streaming callers pre-join fragments into
    ``input_json`` instead. Thinking blocks are captured as ``reasoning``
    items regardless of any replay setting — the runtime decides.
    """
    content_parts: list[str] = []
    tool_calls: list[dict] = []
    reasoning: list[dict] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            if block.get("text"):
                content_parts.append(block["text"])
        elif btype == "tool_use":
            raw = block.get("input_json")
            if raw is None:
                inp = block.get("input")
                raw = json.dumps(inp) if isinstance(inp, dict) else (inp or "{}")
            tool_calls.append(
                {
                    "id": block.get("id"),
                    "type": "function",
                    "function": {
                        "name": block.get("name") or "",
                        "arguments": raw or "{}",
                    },
                }
            )
        elif btype in ("thinking", "redacted_thinking"):
            reasoning.append(block)
    return {
        "content": "".join(content_parts),
        "tool_calls": tool_calls,
        "reasoning": reasoning,
        "usage": norm_usage(usage),
        "finish_reason": norm_finish_reason(stop_reason),
    }


def _parse_anthropic(data: dict) -> TransportResult:
    """Parse a Messages response body via :func:`_blocks_to_result`."""
    content = data.get("content")
    if not isinstance(content, list):
        content = []
    return _blocks_to_result(content, data.get("usage"), data.get("stop_reason"))


async def _post_messages(
    client,
    base_url: str,
    api_key: str,
    payload: dict,
    *,
    attempts: int,
    sleep_429: float,
    sleep_err: float,
    extra_headers: dict | None = None,
    extra_body: dict | None = None,
) -> dict:
    """POST to ``{base_url}/messages`` with the shared retry policy."""
    headers = anthropic_headers(api_key, extra_headers)
    url = f"{base_url.rstrip('/')}/messages"
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code == 429 and attempt + 1 < attempts:
                # Same policy as the chat / responses paths: honor the
                # server's Retry-After (seconds or HTTP-date) over the
                # sleep_429 base, immediately when neither is available.
                delay = _retry_after(resp)
                if delay is None and sleep_429:
                    delay = _jitter(sleep_429 * (attempt + 1))
                if delay:
                    await asyncio.sleep(delay)
                continue
            raise_for_status(resp)
            data: dict = resp.json()
            if not isinstance(data.get("content"), list):
                raise ValueError("messages body has no 'content' list")
            return data
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            fatal = isinstance(exc, httpx.HTTPStatusError) and not _retryable_status(
                exc.response.status_code
            )
            log.warning(
                "[messages] attempt %d/%d failed%s: %s",
                attempt + 1,
                attempts,
                " (fatal, not retrying)" if fatal else "",
                exc,
            )
            if fatal or attempt + 1 >= attempts:
                break
            if sleep_err:
                await asyncio.sleep(_jitter(sleep_err * (attempt + 1)))
    assert last_exc is not None
    raise _annotate_extra_body(last_exc, extra_body)


class _Degradation:
    """What one model call has taken off its request so far, seeded with
    what the process already knows about its gateway and model.

    Steps are only ever added, each cumulative with the ones before it. A
    replay that then clears the 400 proves them, and the transport writes
    them into the process-wide sets — so a later call, from any transport
    instance, skips the shape this gateway/model rejects from the start.
    """

    def __init__(self, base_url: str, model: str, *, extra_body: dict | None,
                 reasoning_effort: str | None, include_reasoning: bool,
                 cache_ok: bool) -> None:
        key = (base_url, model)
        host_thinking = (extra_body or {}).get("thinking")
        # The mode is vendor knowledge: the provider preset names adaptive
        # for the models that take it (or need it); memory covers a host
        # that runs such a model without the preset.
        self.adaptive: bool = (
            isinstance(host_thinking, dict) and host_thinking.get("type") == "adaptive"
        ) or key in _adaptive_models
        self.no_thinking = key in _no_thinking_models
        self.no_sampling = key in _sampling_rejects
        self.cache_ok = cache_ok and base_url not in _cache_control_rejects
        self.use_ttl = base_url not in _cache_ttl_rejects
        effort_on = bool(_EFFORT_THINKING_BUDGETS.get(reasoning_effort or ""))
        self.want_reasoning = (include_reasoning or effort_on) and not self.no_thinking
        self.dropped: set[str] = set()
        # Filled per pass by MessagesTransport._assemble.
        self.cache_marked = False
        self.ttl_used = False


class MessagesTransport:
    """Anthropic Messages API transport.

    ``base_url`` is the API root (e.g. ``…/v1``); ``/messages`` is appended,
    matching the chat transport's root-URL convention. Auth is the
    protocol's own ``x-api-key`` header (see :func:`anthropic_headers`) —
    no bearer token is sent.

    ``max_tokens`` is required by the protocol and defaulted
    (:data:`_MESSAGES_DEFAULT_MAX_TOKENS`) when the config leaves it unset;
    a host's ``LLMConfig.max_tokens`` wins. ``reasoning_effort`` turns
    thinking on in one of two modes. Manual (the default): the level maps
    onto a token budget via conservative bands (:data:`_EFFORT_THINKING_BUDGETS`).
    Adaptive: taken when ``extra_body["thinking"]["type"]`` is
    ``"adaptive"`` — the provider preset sets it for the models that take
    only that mode — and sent as ``thinking: {"type": "adaptive"}`` plus
    ``output_config: {"effort": <level>}``. ``"minimal"`` and unknown
    levels enable nothing either way, and a host wanting an exact budget
    sets ``extra_body["thinking"]`` instead of the effort knob (the merge
    makes the two exclusive — internal keys win per key). Protocol shims
    after the merge (:meth:`_finalize`): with manual thinking, ``temperature``
    is dropped (the protocol pins it) and ``max_tokens`` is raised to
    budget + 4096 headroom when it would not exceed the budget.

    Degradation on a 400 (:meth:`_next_downgrade` decides the order): drop
    the thinking input blocks (e.g. minted by another model after a
    host-side switch, or the endpoint rejects thinking replay), switch a
    rejected manual budget to adaptive thinking, then the 1-hour TTL, then
    the breakpoints themselves, then the sampling parameters — each for
    that one call; a 400 whose body names ``cache_control`` skips straight
    to the cache steps, one that names ``temperature`` / ``top_p`` /
    ``top_k`` to the sampling step. Availability over continuity,
    mirroring the Responses transport.

    Prompt caching: every call carries ``cache_control`` breakpoints
    (:meth:`_apply_prompt_cache`) — the end of ``system`` (or the last
    tool when there is no system), plus the tails of the last two turns —
    so the next step of a tool loop reads the previous step's prefix at
    0.1× instead of re-paying full input price (writes cost 1.25×, and
    this kernel's step loop re-sends the whole conversation each call —
    exactly the repeated-prefix shape caching exists for). The prefix
    breakpoint takes the 1-hour TTL (a user's think-time between turns
    outlasts 5 minutes; a tool loop's steps do not), the rolling message
    breakpoints the 5-minute one. A downgrade that cleared a 400 is
    remembered for the process — per gateway for the cache shapes, per
    gateway and model for the thinking and sampling ones — so later calls,
    from ANY transport instance, skip what was rejected.
    """

    def __init__(self) -> None:
        # Instance-level mirror of the process-wide per-gateway memory
        # (_cache_control_rejects): flipped when THIS transport proved a
        # gateway rejects the breakpoints, so later calls from it omit them
        # without the base_url lookup saying so. Mirrors
        # ResponsesTransport._include_reasoning in shape.
        self._cache_control = True

    def _apply_prompt_cache(self, payload: dict, *, ttl_1h: bool = True) -> bool:
        """Mark prompt-cache breakpoints on the outgoing payload.

        The protocol caches a request's *prefix* at up to four
        ``cache_control`` breakpoints, and the prefix grows in the order
        tools → system → messages. Breakpoints placed (3 of the 4 allowed):

        - end of ``system`` — covers tools + system (tools precede system
          in the prefix); when there is no system, the last tool instead;
        - last content block of the second-to-last turn;
        - last content block of the last turn.

        The two message breakpoints roll forward one turn per call: the
        entry a step wrote at its tail is the next step's read hit, so each
        step pays full price only for the assistant turn + tool results it
        added. The prefix breakpoint takes the 1-hour TTL unless
        ``ttl_1h`` is False (the gateway rejected it, see
        :data:`_cache_ttl_rejects`); the message breakpoints always take
        the 5-minute one. Marked blocks are rebuilt as new dicts, never
        mutated in place — pass-through tool dicts and replayed thinking
        blocks can be shared with host-owned spec lists / stored turns,
        which must stay byte-stable for future prefix matches anyway.
        Returns whether anything was marked.
        """
        prefix_marker = dict(_EPHEMERAL_1H if ttl_1h else _EPHEMERAL)
        placed = False
        system = payload.get("system")
        if isinstance(system, str) and system:
            payload["system"] = [
                {"type": "text", "text": system, "cache_control": prefix_marker}
            ]
            placed = True
        elif isinstance(system, list) and system:
            last = system[-1]
            if isinstance(last, dict):
                # a fresh list: this may be the host's own extra_body["system"]
                # (the merge copies the payload shallowly), and a marker left
                # in it would keep being sent even after a later downgrade.
                payload["system"] = marked = list(system)
                marked[-1] = {**last, "cache_control": prefix_marker}
                placed = True
        elif not system and payload.get("tools"):
            tools = list(payload["tools"])
            last = tools[-1]
            if isinstance(last, dict):
                tools[-1] = {**last, "cache_control": prefix_marker}
                payload["tools"] = tools
                placed = True
        turns = payload.get("messages") or []
        for turn in turns[-2:]:
            blocks = turn.get("content") if isinstance(turn, dict) else None
            if isinstance(blocks, list) and blocks:
                idx = _last_cacheable(blocks)
                if idx >= 0:
                    turn["content"] = [
                        *blocks[:idx],
                        {**blocks[idx], "cache_control": dict(_EPHEMERAL)},
                        *blocks[idx + 1:],
                    ]
                    placed = True
        return placed

    def _payload(
        self,
        messages,
        tools,
        tool_choice,
        max_tokens,
        temperature,
        *,
        stream: bool,
        include_reasoning: bool,
        reasoning_scope: str,
        reasoning_effort: str | None = None,
        adaptive: bool = False,
    ) -> dict:
        system, turns = _messages_to_anthropic(
            messages,
            include_reasoning=include_reasoning,
            reasoning_scope=reasoning_scope,
        )
        payload: dict[str, Any] = {
            "model": "",
            "max_tokens": (
                max_tokens if max_tokens is not None else _MESSAGES_DEFAULT_MAX_TOKENS
            ),
            "messages": turns,
        }
        if stream:
            payload["stream"] = True
        if system:
            payload["system"] = system
        if temperature is not None:
            payload["temperature"] = temperature
        if tools:
            ts = _tools_to_anthropic(tools)
            if ts and tool_choice != "none":
                payload["tools"] = ts
                payload["tool_choice"] = _tool_choice_to_anthropic(tool_choice)
        if reasoning_effort is not None:
            budget = _EFFORT_THINKING_BUDGETS.get(reasoning_effort)
            if budget:
                if adaptive:
                    # The model decides when and how much to think; the
                    # effort level is soft guidance, not a token budget.
                    payload["thinking"] = {"type": "adaptive"}
                    payload["output_config"] = {"effort": reasoning_effort}
                else:
                    payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
        return payload

    @staticmethod
    def _finalize(payload: dict) -> dict:
        """Post-merge protocol shims (thinking × temperature × max_tokens)."""
        thinking = payload.get("thinking")
        if isinstance(thinking, dict) and thinking.get("type") == "enabled":
            payload.pop("temperature", None)
            budget = _to_int(thinking.get("budget_tokens"))
            if budget and payload.get("max_tokens", 0) <= budget:
                payload["max_tokens"] = budget + _MESSAGES_DEFAULT_MAX_TOKENS
        return payload

    @staticmethod
    def _has_thinking(payload: dict) -> bool:
        for turn in payload.get("messages") or []:
            if not (isinstance(turn, dict) and turn.get("role") == "assistant"):
                continue
            for block in turn.get("content") or []:
                if isinstance(block, dict) and block.get("type") in (
                    "thinking",
                    "redacted_thinking",
                ):
                    return True
        return False

    @classmethod
    def _next_downgrade(cls, exc: Exception, payload: dict,
                        state: _Degradation) -> str | None:
        """The one downgrade a 400 calls for next, or ``None`` when nothing
        is left to take off.

        Default order: the thinking input blocks, a switch from manual to
        adaptive thinking, the 1-hour TTL on the prefix breakpoint, the
        breakpoints themselves, the sampling parameters — each cumulative
        with the ones before it. The 400's own words reorder it: a body
        that names ``cache_control`` goes straight to the cache steps, one
        that names ``temperature`` / ``top_p`` / ``top_k`` to the sampling
        step — dropping something else first would pay for a rejection it
        never caused.

        A body that names ``thinking`` means one of three things. With
        thinking input blocks in the request it is read as the replay
        complaint (the blocks go, and thinking goes off with them — the
        API wants a thinking block first whenever it is on in a tool
        loop). Without any, a manual budget is read as rejected by a model
        that takes only adaptive mode — switched, not switched off — and
        only when that too fails is thinking turned off outright (a model
        that takes none).
        """
        body = _error_body(exc)
        has_input = cls._has_thinking(payload)
        available: list[str] = []
        if state.want_reasoning and has_input:
            available.append("thinking")
        elif state.want_reasoning and "thinking" in body:
            if not state.adaptive:
                available.append("adaptive")
            available.append("thinking")
        if state.cache_marked and state.ttl_used and "ttl" not in state.dropped:
            available.append("ttl")
        if state.cache_marked:
            available.append("cache")
        if any(key in payload for key in _SAMPLING_KEYS):
            available.append("sampling")
        priority: list[str] = []
        if _names_cache_control(exc):
            priority += ["ttl", "cache"]
        if any(key in body for key in _SAMPLING_KEYS):
            priority.append("sampling")
        for step in [*priority, *available]:
            if step in available:
                return step
        return None

    @staticmethod
    def _apply_downgrade(step: str, state: _Degradation) -> None:
        state.dropped.add(step)
        if step == "thinking":
            state.want_reasoning = False
        elif step == "adaptive":
            state.adaptive = True

    def _assemble(self, state: _Degradation, *, messages, tools, tool_choice,
                  max_tokens, temperature, stream, reasoning_scope,
                  reasoning_effort, extra_body, model) -> dict:
        """The request for one degradation pass: the translated payload,
        the host's ``extra_body`` merged under it, the protocol shims, then
        what this call has taken off so far."""
        payload = self._payload(
            messages,
            tools,
            tool_choice,
            max_tokens,
            temperature,
            stream=stream,
            include_reasoning=state.want_reasoning,
            reasoning_scope=reasoning_scope,
            reasoning_effort=reasoning_effort,
            adaptive=state.adaptive,
        )
        payload = _merge_extra(extra_body, payload)
        payload["model"] = model
        self._finalize(payload)
        if state.no_thinking or "thinking" in state.dropped:
            # Dropping the blocks is not enough on its own: the API requires
            # a thinking block at the start of the assistant turn whenever
            # thinking is on in a tool loop, so thinking goes off with them.
            payload["thinking"] = {"type": "disabled"}
            payload.pop("output_config", None)
        if state.no_sampling or "sampling" in state.dropped:
            for key in _SAMPLING_KEYS:
                payload.pop(key, None)
        use_ttl = state.use_ttl and "ttl" not in state.dropped
        state.cache_marked = (
            self._apply_prompt_cache(payload, ttl_1h=use_ttl)
            if state.cache_ok and "cache" not in state.dropped else False
        )
        state.ttl_used = state.cache_marked and use_ttl
        return payload

    def _remember_downgrade(self, state: _Degradation, base_url, model) -> None:
        """A replay that cleared the 400 proves what this gateway (and the
        model behind it) rejects: remember it for the process. A 400 that
        never cleared proves nothing and is not remembered."""
        key = (base_url, model)
        dropped = state.dropped
        if "cache" in dropped:
            # the pass without the breakpoints cleared: the diagnosis
            # is proven only now (the earlier passes still failed)
            self._cache_control = False
            _cache_control_rejects.add(base_url)
        elif "ttl" in dropped:
            _cache_ttl_rejects.add(base_url)
        if "adaptive" in dropped:
            _adaptive_models.add(key)
        if "thinking" in dropped and (state.adaptive or "adaptive" in dropped):
            # Only a model that took neither mode is remembered as taking
            # none. Dropping the blocks while still in manual mode (a
            # replay complaint, or a mode rejection with foreign blocks in
            # the request) proves nothing about the model's modes.
            _no_thinking_models.add(key)
        if "sampling" in dropped:
            _sampling_rejects.add(key)

    async def _complete_with_fallback(
        self,
        client,
        *,
        base_url,
        api_key,
        model,
        messages,
        tools,
        tool_choice,
        max_tokens,
        temperature,
        attempts,
        sleep_429,
        sleep_err,
        include_reasoning,
        reasoning_scope,
        reasoning_effort=None,
        extra_body=None,
        extra_headers=None,
    ) -> TransportResult:
        """Non-stream call with the 400-degradation passes (see class doc).

        A downgrade is remembered only when a replay WITH it actually
        clears the 400: a 400 with another cause (an ``extra_body`` field,
        a bad message) must not switch anything off for good.
        """
        # Thinking on means the API requires a thinking block first in
        # every assistant turn of the tool loop: replaying the blocks is not
        # optional then, whatever include_reasoning says (the pair
        # "reasoning_replay=False + thinking" was an unrecoverable 400 the
        # degradation passes could not diagnose). The thinking-drop pass
        # below may still turn both off together.
        state = _Degradation(base_url, model, extra_body=extra_body,
                             reasoning_effort=reasoning_effort,
                             include_reasoning=include_reasoning,
                             cache_ok=self._cache_control)
        for _pass in range(_MAX_DEGRADATION_PASSES):
            payload = self._assemble(
                state, messages=messages, tools=tools, tool_choice=tool_choice,
                max_tokens=max_tokens, temperature=temperature, stream=False,
                reasoning_scope=reasoning_scope, reasoning_effort=reasoning_effort,
                extra_body=extra_body, model=model)
            try:
                data = await _post_messages(
                    client,
                    base_url,
                    api_key,
                    payload,
                    attempts=attempts,
                    sleep_429=sleep_429,
                    sleep_err=sleep_err,
                    extra_headers=extra_headers,
                    extra_body=extra_body,
                )
                self._remember_downgrade(state, base_url, model)
                return _parse_anthropic(data)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 400:
                    raise
                step = self._next_downgrade(exc, payload, state)
                if step is None:
                    raise
                self._apply_downgrade(step, state)
                log.warning("[messages] retrying without %s after HTTP 400",
                            _DOWNGRADE_LABEL[step])
        raise RuntimeError("unreachable: 400-degradation pass exhausted")

    async def complete(
        self,
        client,
        *,
        base_url,
        api_key,
        model,
        messages,
        tools=None,
        tool_choice=None,
        max_tokens=None,
        temperature=None,
        attempts=1,
        sleep_429=0.0,
        sleep_err=0.0,
        include_reasoning=True,
        reasoning_scope="loop",
        reasoning_effort=None,
        extra_body=None,
        extra_headers=None,
    ) -> TransportResult:
        return await self._complete_with_fallback(
            client,
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            max_tokens=max_tokens,
            temperature=temperature,
            attempts=attempts,
            sleep_429=sleep_429,
            sleep_err=sleep_err,
            include_reasoning=include_reasoning,
            reasoning_scope=reasoning_scope,
            reasoning_effort=reasoning_effort,
            extra_body=extra_body,
            extra_headers=extra_headers,
        )

    async def _stream_attempts(
        self,
        client,
        base_url: str,
        api_key: str,
        payload: dict,
        *,
        attempts: int,
        sleep_429: float,
        sleep_err: float,
        extra_headers: dict | None = None,
        extra_body: dict | None = None,
    ) -> AsyncGenerator[dict, None]:
        """One streamed attempt cycle over an established payload (see
        :meth:`complete_stream`)."""
        headers = anthropic_headers(api_key, extra_headers)
        url = f"{base_url.rstrip('/')}/messages"
        last_exc: Exception | None = None
        for attempt in range(attempts):
            delivered = False
            try:
                async with client.stream(
                    "POST", url, json=payload, headers=headers
                ) as resp:
                    if resp.status_code == 429 and attempt + 1 < attempts:
                        await resp.aread()
                        # Same Retry-After-aware policy as the chat /
                        # responses stream paths.
                        delay = _retry_after(resp)
                        if delay is None and sleep_429:
                            delay = _jitter(sleep_429 * (attempt + 1))
                        if delay:
                            await asyncio.sleep(delay)
                        continue
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise http_error(resp)
                    # A 200 whose body is not SSE is a gateway failure in
                    # disguise (a JSON error document): fail loudly instead
                    # of parsing it as zero frames — the chat path's rule.
                    ctype = str(resp.headers.get("content-type", "")).lower()
                    if ctype and "text/event-stream" not in ctype:
                        body = (await resp.aread()).decode("utf-8", "replace")
                        raise RuntimeError(
                            f"messages 流式响应不是 SSE（content-type={ctype}）："
                            f"{body[:200]}")
                    blocks: dict[int, dict] = {}
                    usage: dict = {}
                    stop_reason = None
                    saw_stop = False
                    async for event, data_txt in iter_sse_lines(resp):
                        try:
                            data = json.loads(data_txt)
                        except ValueError:
                            continue
                        if not isinstance(data, dict):
                            continue
                        etype = event or data.get("type")
                        if etype == "content_block_start":
                            cb = data.get("content_block")
                            if isinstance(cb, dict):
                                blocks[data.get("index") or 0] = dict(cb)
                        elif etype == "content_block_delta":
                            delta = data.get("delta") or {}
                            idx = data.get("index") or 0
                            slot = blocks.setdefault(idx, {"type": "text", "text": ""})
                            dtype = delta.get("type")
                            if dtype == "text_delta":
                                text = delta.get("text") or ""
                                if text:
                                    slot["text"] = (slot.get("text") or "") + text
                                    delivered = True
                                    yield {"delta": text}
                            elif dtype == "input_json_delta":
                                slot["input_json"] = (slot.get("input_json") or "") + (
                                    delta.get("partial_json") or ""
                                )
                            elif dtype == "thinking_delta":
                                slot["thinking"] = (slot.get("thinking") or "") + (
                                    delta.get("thinking") or ""
                                )
                            elif dtype == "signature_delta":
                                slot["signature"] = (slot.get("signature") or "") + (
                                    delta.get("signature") or ""
                                )
                        elif etype == "message_start":
                            # input tokens arrive on message_start only
                            mu = (data.get("message") or {}).get("usage")
                            if isinstance(mu, dict):
                                usage.update(mu)
                        elif etype == "message_delta":
                            d = data.get("delta") or {}
                            stop_reason = d.get("stop_reason") or stop_reason
                            if isinstance(data.get("usage"), dict):
                                usage.update(data["usage"])
                        elif etype == "message_stop":
                            saw_stop = True
                            break
                        elif etype == "error":
                            err = data.get("error") or {}
                            why = err.get("message") or data_txt[:200]
                            raise RuntimeError(f"messages 流错误：{why}")
                if not saw_stop:
                    # No terminal event: a relay that closed early (upstream
                    # failure, proxy timeout). Nothing delivered is a
                    # retryable failure; a partial answer is marked cut, not
                    # reported as complete.
                    if not delivered and not blocks:
                        raise RuntimeError(
                            "messages 流在终止事件（message_stop）前结束，且未收到任何内容")
                    log.warning(
                        "[messages-stream] stream ended without message_stop; "
                        "marking the %d delivered blocks as cut", len(blocks))
                    stop_reason = stop_reason or "stream_cut"
                yield {
                    "result": _blocks_to_result(
                        [blocks[i] for i in sorted(blocks)], usage, stop_reason
                    )
                }
                return
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                fatal = isinstance(
                    exc, httpx.HTTPStatusError
                ) and not _retryable_status(exc.response.status_code)
                log.warning(
                    "[messages-stream] attempt %d/%d failed%s: %s",
                    attempt + 1,
                    attempts,
                    " (fatal, not retrying)" if fatal else "",
                    exc,
                )
                if delivered or fatal:
                    raise _annotate_extra_body(exc, extra_body) from exc
                if attempt + 1 >= attempts:
                    break
                if sleep_err:
                    await asyncio.sleep(_jitter(sleep_err * (attempt + 1)))
        assert last_exc is not None
        raise _annotate_extra_body(last_exc, extra_body)

    async def complete_stream(
        self,
        client,
        *,
        base_url,
        api_key,
        model,
        messages,
        tools=None,
        tool_choice=None,
        max_tokens=None,
        temperature=None,
        attempts=1,
        sleep_429=0.0,
        sleep_err=0.0,
        include_reasoning=True,
        reasoning_scope="loop",
        reasoning_effort=None,
        extra_body=None,
        extra_headers=None,
    ) -> AsyncIterator[dict]:
        """Streamed variant of :meth:`complete` over the Messages API.

        Yields ``{"delta": text}`` for ``content_block_delta`` text deltas,
        then one ``{"result": TransportResult}`` assembled from the
        accumulated blocks (tool inputs joined from ``input_json_delta``
        fragments, thinking blocks captured as ``reasoning``) and the
        terminal usage (``message_start`` input + ``message_delta`` output).
        The 400-degradation passes (:meth:`_next_downgrade`) only run while
        nothing has been delivered — a failure after the first delta raises
        instead (deltas cannot be unsent).
        """
        state = _Degradation(base_url, model, extra_body=extra_body,
                             reasoning_effort=reasoning_effort,
                             include_reasoning=include_reasoning,
                             cache_ok=self._cache_control)
        for _pass in range(_MAX_DEGRADATION_PASSES):
            payload = self._assemble(
                state, messages=messages, tools=tools, tool_choice=tool_choice,
                max_tokens=max_tokens, temperature=temperature, stream=True,
                reasoning_scope=reasoning_scope, reasoning_effort=reasoning_effort,
                extra_body=extra_body, model=model)
            delivered = False
            try:
                async with contextlib.aclosing(self._stream_attempts(
                    client,
                    base_url,
                    api_key,
                    payload,
                    attempts=attempts,
                    sleep_429=sleep_429,
                    sleep_err=sleep_err,
                    extra_headers=extra_headers,
                    extra_body=extra_body,
                )) as stream:
                    async for part in stream:
                        if "delta" in part:
                            delivered = True
                        yield part
                self._remember_downgrade(state, base_url, model)
                return
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 400 or delivered:
                    raise
                step = self._next_downgrade(exc, payload, state)
                if step is None:
                    raise
                self._apply_downgrade(step, state)
                log.warning("[messages-stream] retrying without %s after HTTP 400",
                            _DOWNGRADE_LABEL[step])
        raise RuntimeError("unreachable: 400-degradation pass exhausted")
