"""The unified transport contract and the shaping helpers every wire shares.

An :class:`LLMTransport` sends one model request and returns the *unified*
shape ``{content, tool_calls, usage, ...}`` (see :data:`TransportResult`) so
the runtime never branches on chat-completions vs Responses vs Messages wire
formats. The helpers here — usage normalization, content flattening, the
``extra_body`` merge discipline, the reasoning-replay scope — are
protocol-agnostic by construction and are imported by each transport module,
never copied.

Wire-level plumbing (retry, ``Retry-After``, headers, SSE framing) lives one
level lower, in :mod:`lithe.wire`.
"""
from __future__ import annotations

from typing import Any, Protocol

# Unified result every transport returns.
TransportResult = dict[str, Any]


class LLMTransport(Protocol):
    """Send one model call; return ``{content, tool_calls, usage}``.

    ``tool_calls`` mirrors the chat-completions shape
    (``{id, type:"function", function:{name, arguments(str)}}``) regardless of
    the underlying protocol, so the runtime's dispatch is protocol-agnostic.

    ``reasoning`` (optional, Responses/Messages transports) is the raw list of
    reasoning output items — the runtime attaches them to the assistant
    message so the *next* call of the same tool loop can pass them back
    (reasoning continuity for reasoning models). ``include_reasoning`` tells
    the transport whether the runtime wants reasoning replayed at all;
    ``reasoning_scope`` selects which turns replay it (``"loop"``: active
    tool loop only, ``"conversation"``: every turn — resolved by
    :func:`replaying_turns`).

    A transport may also offer ``complete_stream``, taking the same keyword
    arguments as :meth:`complete`; the runtime uses it when
    ``LLMConfig.stream`` is set and falls back to :meth:`complete` when it
    is absent.

    ``session_id`` is the neutral conversation identifier from
    ``LLMConfig.session_id`` (the run's id when the host set none). What it
    is used for — a request header on an endpoint that keys its prompt cache
    by session, nothing elsewhere — is each frontend's decision; a
    transport that has no use for it ignores it.

    ``protocol`` is ``LLMConfig.protocol``: the protocol a gateway that
    serves several takes a model through, named by the platform preset's
    model entry or by the host. Only a frontend whose endpoint serves
    several reads it; every other takes it and sends as it always did.
    """

    async def complete(
        self,
        client: Any,
        *,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: Any = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        attempts: int = 1,
        sleep_429: float = 0.0,
        sleep_err: float = 0.0,
        include_reasoning: bool = True,
        reasoning_scope: str = "loop",
        reasoning_effort: str | None = None,
        extra_body: dict | None = None,
        extra_headers: dict | None = None,
        session_id: str | None = None,
        protocol: str | None = None,
    ) -> TransportResult: ...


def _flatten_text(content: Any) -> str:
    """Coerce a message content (str / list of {type:text/text} blocks) to text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out: list[str] = []
        for p in content:
            if isinstance(p, dict) and p.get("type") in (
                "text",
                "input_text",
                "output_text",
            ):
                out.append(p.get("text", "") or "")
            elif isinstance(p, str):
                out.append(p)
        return "".join(out)
    return str(content)


def _merge_extra(extra_body: dict | None, internal: dict) -> dict:
    """Merge host-supplied body fields under the internally computed ones.

    ``extra_body`` (e.g. ``LLMConfig.extra_body``) carries vendor extensions
    the kernel does not model (``top_p``, ``seed``, ``enable_thinking``,
    ``reasoning`` budget fields, ...). Internal keys (``tools``,
    ``tool_choice``, ``max_tokens`` / ``max_output_tokens``, ...) win on
    collision: the loop mechanics must not be silently broken by a payload
    field, and those knobs have first-class ``LLMConfig`` members already.

    Dict-vs-dict collisions merge **per key** (internal still winning each
    key): the Responses transport emits ``reasoning: {"effort": ...}`` while
    a host's ``extra_body["reasoning"]`` may carry sibling keys
    (``max_tokens``, ``exclude``) — a shallow update would drop them.
    """
    if not extra_body:
        return internal
    merged = dict(extra_body)
    for key, val in internal.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            combined = dict(merged[key])
            combined.update(val)
            merged[key] = combined
        else:
            merged[key] = val
    return merged


def replaying_turns(
    messages: list[dict], *, include_reasoning: bool, reasoning_scope: str
) -> frozenset[int]:
    """Indexes of the assistant messages whose reasoning goes back on the wire.

    The kernel's replay policy — ``LLMConfig.reasoning_replay`` and
    ``reasoning_scope`` — resolved against one message list, so that a codec
    only ever receives the outcome as data, never the policy as a switch:

    - ``include_reasoning=False``: nothing replays.
    - ``reasoning_scope="loop"`` (the default): only the turns after the
      last user message — the active tool loop. Reasoning from previous
      turns (and thus from a previous model, after a host-side model
      switch) is dropped once a new user message arrives, per the vendor's
      cost guidance.
    - ``reasoning_scope="conversation"``: every assistant turn replays —
      cross-turn reasoning continuity for hosts that prefer quality over
      token cost. The kernel still never compresses reasoning; a host
      decides when (or whether) to compact.

    The scope is validated here, once, for every protocol that replays.
    """
    if reasoning_scope not in ("loop", "conversation"):
        raise ValueError(
            f"unknown reasoning_scope: {reasoning_scope!r} "
            "(use 'loop' or 'conversation')"
        )
    if not include_reasoning:
        return frozenset()
    last_user_idx = -1
    for i, msg in enumerate(messages):
        if isinstance(msg, dict) and msg.get("role") == "user":
            last_user_idx = i
    return frozenset(
        i for i, msg in enumerate(messages)
        if isinstance(msg, dict) and msg.get("role") == "assistant"
        and (reasoning_scope == "conversation" or i > last_user_idx)
    )


def _to_int(val) -> int:
    """Best-effort integer coercion for gateway usage fields.

    Real gateways send ``"1,234"``, float-strings or worse in usage blocks;
    an unparseable value degrades to 0 rather than crashing an otherwise
    successful run — the same contract the runtime applies to custom
    transports (``_as_int``).
    """
    try:
        return int(val)
    except (TypeError, ValueError):
        try:
            return int(str(val).replace(",", "").strip())
        except (TypeError, ValueError):
            return 0


# The stop vocabulary the runtime acts on. ``length`` is the token cap;
# ``stream_cut`` marks a stream that ended before its terminal event (set by
# the transports); ``content_filter`` is the provider stopping the
# generation — chat spells it ``content_filter``, Messages ``refusal``,
# Responses ``incomplete_details.reason == "content_filter"``. Everything
# else (``stop`` / ``end_turn`` / ``tool_calls`` / ``tool_use`` / …) passes
# through as the gateway spelled it: the runtime only special-cases the
# three above.
_FINISH_REASON_ALIASES: dict[str, str | None] = {
    "max_tokens": "length",
    "maxlength": "length",
    "max_output_tokens": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
    "content_filter": "content_filter",
    "safety": "content_filter",
    # the Messages spellings of a plain "stop": nothing to report
    "end_turn": None,
    "stop_sequence": None,
}


def norm_finish_reason(reason: Any) -> str | None:
    """Map a gateway finish / stop reason onto the runtime's vocabulary."""
    if not isinstance(reason, str) or not reason:
        return None
    key = reason.strip().lower()
    if key in _FINISH_REASON_ALIASES:
        return _FINISH_REASON_ALIASES[key]
    return reason


def norm_usage(usage: dict | None) -> dict:
    """Normalize vendor usage shapes into one contract.

    Chat-completions reports ``prompt_tokens``/``completion_tokens``/
    ``total_tokens``; the Responses API reports ``input_tokens``/
    ``output_tokens``. The unified shape always carries ``prompt_tokens``,
    ``completion_tokens`` and ``total_tokens`` (computed when the vendor omits
    it). Cached input tokens are lifted to a top-level ``cached_tokens`` from
    either vendor detail shape (``prompt_tokens_details.cached_tokens`` /
    ``input_tokens_details.cached_tokens``) — there they are a subset of
    ``prompt_tokens``, not additive. Reasoning tokens come from
    ``output_tokens_details`` (Responses) or ``completion_tokens_details``
    (chat). Any extra vendor fields (``cost_breakdown``, ...) pass through.
    All integer coercion is fault-tolerant (see :func:`_to_int`): a dirty
    value becomes 0 instead of a ValueError that would kill the run.

    Anthropic Messages is the one shape where cached input is *not* a subset:
    ``input_tokens`` excludes everything read from or written to the prompt
    cache, which the API reports separately as ``cache_read_input_tokens``
    (billed at the cached rate) and ``cache_creation_input_tokens`` (billed
    at a premium). Both are added back into ``prompt_tokens`` — otherwise
    context fullness, the trim calibration and cost under-count the whole
    cached prefix, i.e. most of a tool loop's input once caching is on —
    and surfaced as ``cached_tokens`` / ``cache_write_tokens`` for pricing.
    """
    u = dict(usage or {})
    p_raw = u.get("prompt_tokens", u.get("input_tokens"))
    c_raw = u.get("completion_tokens", u.get("output_tokens"))
    p, c = _to_int(p_raw), _to_int(c_raw)
    if p_raw is not None:
        u["prompt_tokens"] = p
    if c_raw is not None:
        u["completion_tokens"] = c
    t_raw = u.get("total_tokens")
    t = _to_int(t_raw)
    if t_raw is None and p_raw is not None and c_raw is not None:
        t = p + c
    if t_raw is not None or (p_raw is not None and c_raw is not None):
        u["total_tokens"] = t
    for detail_key in ("prompt_tokens_details", "input_tokens_details"):
        details = u.get(detail_key)
        if isinstance(details, dict) and details.get("cached_tokens") is not None:
            u["cached_tokens"] = _to_int(details["cached_tokens"])
            break
    for detail_key in ("output_tokens_details", "completion_tokens_details"):
        out_details = u.get(detail_key)
        if (
            isinstance(out_details, dict)
            and out_details.get("reasoning_tokens") is not None
        ):
            u["reasoning_tokens"] = _to_int(out_details["reasoning_tokens"])
            break
    if "cache_read_input_tokens" in u or "cache_creation_input_tokens" in u:
        cache_read = _to_int(u.get("cache_read_input_tokens"))
        cache_write = _to_int(u.get("cache_creation_input_tokens"))
        if p_raw is not None and (cache_read or cache_write):
            p += cache_read + cache_write
            u["prompt_tokens"] = p
            u["cached_tokens"] = cache_read
            u["cache_write_tokens"] = cache_write
            if t_raw is None:
                u["total_tokens"] = p + c
    return u
