"""Moonshot's Kimi open platform on its mainland-China root: the chain of
thought goes back, and is read — by every model, required by none.

What Kimi adds to the chat-completions protocol is all this file is:

- **Address and auth.** ``https://api.moonshot.cn/v1`` with the protocol's
  ``/chat/completions`` under it (without the ``/v1`` the path is a 404),
  ``Authorization: Bearer`` as the protocol sends it. The endpoint takes
  ``x-api-key`` too. No key is 401 ``Incorrect API key provided`` and a wrong
  one 401 ``Invalid Authentication``. A key belongs to its platform: the one
  this frontend was checked with is 401 ``invalid_authentication_error`` on
  the international platform's root, ``https://api.moonshot.ai/v1``. That is
  why this frontend, its preset and its ``transport`` name all say ``cn``.
- **The chain goes back, and is read.** A thinking model answers with its chain
  in ``reasoning_content``, beside ``content``. Sent back on an assistant turn,
  the chain is counted as input — in one run 285 → 324 prompt tokens on
  ``kimi-k3`` and 272 → 304 on ``kimi-k3.1-pro``; asked of the K2 models the
  catalog still lists, the same (111 → 158 on ``kimi-k2.6``, 112 → 153 on
  ``kimi-k2.7-code``, 112 → 144 on ``kimi-k2.7-code-highspeed``). No model
  requires it: the turn after a tool call is 200 without the chain. None
  refuses it: an empty string, ``null``, a chain the endpoint never wrote and a
  chain on a turn it never generated are each 200, and an empty string counts
  nothing. So this frontend puts each turn's chain back on the assistant turns
  the kernel's replay policy names (``LLMConfig.reasoning_replay`` /
  ``reasoning_scope``, resolved by :func:`lithe.transports.base.replaying_turns`)
  — the chain the endpoint gave when it sent the turn (the reasoning item
  tagged ``source: "reasoning_content"``) — and makes up nothing for a turn
  that has none. The rule is the endpoint's, not a model's: the five models
  the catalog lists were asked and answered alike, so no table is kept. The
  documentation asks for the whole conversation's chains back (what the
  kernel's ``reasoning_scope="conversation"`` sends); the kernel's default
  scope, the live tool loop, is left to the kernel. With thinking off a chain
  sent is left out of the context (the same prompt count sent or dropped), so
  nothing is withheld for it.
- **Thinking is on by default, and nothing here switches it.** Every model
  the catalog lists answers with a chain unasked. Two top-level fields a host
  already reaches turn it off on the K3 series: ``reasoning_effort: "none"``
  (``LLMConfig.reasoning_effort``) and ``thinking: {"type": "disabled"}``
  (``LLMConfig.extra_body``); ``kimi-k2.6`` takes both the same way, and the
  ``kimi-k2.7-code`` pair takes neither (400 ``invalid thinking: only
  type=enabled is allowed for this model``). The efforts the catalog names
  for the K3 series are ``low``, ``high`` and ``max``, ``max`` the default;
  any other value — ``minimal``, ``medium``, an invented one — is a 200 with
  thinking still on, so a misspelt effort surfaces nowhere.
  ``reasoning_effort`` goes out as given.
- **The sampling parameters are fixed, and are forwarded, not fixed up.**
  ``temperature`` is fixed at ``1.0`` on every model checked (``0.6`` on
  ``kimi-k2.6`` with thinking off), ``top_p`` at ``0.95``, ``n`` at ``1`` and
  both penalties at ``0``: another value is 400 ``invalid temperature: only 1
  is allowed for this model``. The kernel sends ``temperature`` only when the
  host set one; this frontend forwards it as the protocol does, and the
  endpoint's own words answer — a host that sets none meets none of this.
- **``tool_choice``** is the kernel's ``auto`` / ``none``, and both are taken.
  ``required`` is taken on the K3 series and is 400 on the K2 models; a named
  function is 400 under thinking everywhere checked (``tool_choice
  'specified' is incompatible with thinking enabled``).
- **Nothing is probed.** The endpoint's own spellings are known:
  ``stream_options.include_usage`` for a stream (beside ``stream: false`` the
  field is ignored), and the token limit under the spelling the endpoint
  documents, ``max_completion_tokens`` — the protocol's ``max_tokens`` is
  deprecated there, though still honored (next item). No 400 is replayed: what
  comes back is the endpoint's own explanation.
- **The token limit covers the chain.** ``max_completion_tokens`` counts the
  reasoning tokens too: a limit of one token ends the reply with
  ``finish_reason: "length"`` and an empty ``content``, and at the default
  effort a limit of 8 cut the reply before its tool call. (``max_tokens: 0``
  is taken as no limit, and no value was refused as too large.) A host that
  caps the output on a thinking model should leave room for the chain or none
  at all; the endpoint's default is 131072.
- **No session.** Nothing is sent for ``session_id``. The prompt cache is
  implicit and keyed by the prefix: a 935-token prompt sent again read 768
  tokens from the cache, in 256-token blocks — when it was read: its hits come
  and go at short intervals (a repeat twenty seconds after a write, and one
  forty seconds after it, each missed once, and later reads hit) — and the
  same prefix was read under another ``prompt_cache_key`` and under none, so
  that field parts nothing a request can see. It and ``prompt_cache_options``
  (``ttl``: ``5m`` or ``1h``, anything else a 400) are the host's, through
  ``extra_body``.

Checked against the live endpoint on 2026-12-09, each fact asked of both
models the K3 series has on that account (``kimi-k3``, ``kimi-k3.1-pro``)
unless it is the endpoint's alone (address, auth, catalog, request fields,
the token-limit spellings, the cache), with
``examples/verify_vendors.py moonshot_cn``, whose checks are the record of
each item. Two things the documentation says and the endpoint did not do,
both relied on rather than the documentation after being measured: the K3
series is documented not to take the ``thinking`` object and takes it as the
switch; and ``kimi-k2.6`` is documented to keep a chain only under
``thinking.keep: "all"`` where the prompt count rose with the chain sent
either way — whether that model reads it is not known here.

The account this was checked on is allowed three requests a minute per model
(429 ``rate_limit_reached_error``, with ``Retry-After``); an overloaded engine
answers 429 too (``engine_overloaded_error``). Both are the kernel's retry
policy's to answer, and nothing here does.

What was not checked: the international platform; the Responses and the
Anthropic-compatible endpoints this platform also serves (this frontend
speaks chat-completions only — a host wanting those names ``transport=
"responses"`` or ``"messages"`` with the ``base_url``); image, video and file
inputs; JSON mode and structured output; a context-window overflow; any
model the catalog did not list that day.

Every request body is built here and every reply is read by the codec the
protocol frontends share (:func:`parse_completion`, and the stream assembler
behind :func:`~lithe.transports.openai_chat.iter_chat_completion`); the HTTP,
the retry loop and the SSE framing are the protocol module's client
functions. Plain calls, nothing inherited: the generic chat frontend never
sends a chain back, so this frontend is composed below it, not of it.
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

import lithe.transports.openai_chat as openai_chat
from lithe.transports.base import TransportResult, _merge_extra, replaying_turns
from lithe.transports.codecs.chat_completions import parse_completion
from lithe.transports.openai_chat import _chat_outbound

# The mainland-China root: the address this frontend was checked against and
# the ``moonshot_cn`` preset's default.
BASE_URL = "https://api.moonshot.cn/v1"


def chain_of(message: dict) -> str | None:
    """The chain an assistant turn can give back on this endpoint, or none.

    Only what the endpoint itself sent: the text of the reasoning items the
    chat codec lifted out of ``reasoning_content``. A chain leaked in
    ``<think>`` tags, the marker that stands for encrypted reasoning, an item
    that predates the source tag — none of those is this endpoint's chain, and
    none gives anything back.
    """
    parts = [
        item["thinking"].strip()
        for item in message.get("reasoning") or []
        if isinstance(item, dict)
        and item.get("source") == "reasoning_content"
        and isinstance(item.get("thinking"), str)
        and item["thinking"].strip()
    ]
    return "\n".join(parts) or None


def outbound(
    messages: list[dict],
    *,
    include_reasoning: bool,
    reasoning_scope: str,
) -> list[dict]:
    """The conversation as this endpoint takes it.

    The protocol's conservative rule first — no reasoning field and no
    ``is_error`` flag on the wire — for every message. Then the chain goes back
    on the assistant turns the kernel's replay policy names
    (:func:`lithe.transports.base.replaying_turns` resolves ``include_reasoning``
    / ``reasoning_scope`` into indexes), and only where the turn has one to
    give: this endpoint requires none, so an empty one is not put in the place
    of a chain the model never gave. The caller's messages are never touched.
    """
    out = _chat_outbound(messages)
    for index in replaying_turns(
        messages, include_reasoning=include_reasoning, reasoning_scope=reasoning_scope,
    ):
        chain = chain_of(messages[index])
        if chain:
            out[index] = {**out[index], "reasoning_content": chain}
    return out


def _body_extra(tools, tool_choice, max_tokens, temperature, reasoning_effort) -> dict:
    """The protocol's own request fields, in this endpoint's spelling."""
    extra: dict[str, Any] = {}
    if tools:
        extra["tools"] = tools
        # sent only beside a tools list, as the protocol's own frontend
        # sends it
        if tool_choice is not None:
            extra["tool_choice"] = tool_choice
    if max_tokens is not None:
        # the spelling the endpoint documents; it deprecates ``max_tokens``
        extra["max_completion_tokens"] = max_tokens
    if temperature is not None:
        extra["temperature"] = temperature
    if reasoning_effort is not None:
        extra["reasoning_effort"] = reasoning_effort
    return extra


class MoonshotCnTransport:
    """Moonshot's mainland-China endpoint as one
    :class:`~lithe.transports.base.LLMTransport`.

    ``base_url`` is the root (the protocol's ``/chat/completions`` is
    appended), ``api_key`` the key in a Bearer. The conversation goes out by
    :func:`outbound`; everything else — tools, ``tool_choice``, the output
    limit as ``max_completion_tokens``, ``temperature``, ``reasoning_effort``,
    the host's ``extra_body`` merged under those — is the protocol's own
    request. ``session_id`` and ``protocol`` are accepted and unused: this
    endpoint wants no session and serves the one protocol.

    Also streams (:meth:`complete_stream`): the endpoint's SSE chunks are
    folded by the protocol's assembler, the text yielded as it arrives and
    the assembled reply read by the codec at the end.
    """

    @staticmethod
    def _parts(
        messages: list[dict], tools, tool_choice, max_tokens, temperature,
        reasoning_effort, extra_body, include_reasoning, reasoning_scope,
    ) -> tuple[dict, list[dict]]:
        """``(payload_extra, outbound messages)`` of one request.

        The scope is validated here, once, as by every frontend that replays.
        """
        payload_extra = _merge_extra(
            extra_body,
            _body_extra(tools, tool_choice, max_tokens, temperature, reasoning_effort),
        )
        return payload_extra, outbound(
            messages, include_reasoning=include_reasoning,
            reasoning_scope=reasoning_scope,
        )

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
    ) -> TransportResult:
        payload_extra, outbound_messages = self._parts(
            messages, tools, tool_choice, max_tokens, temperature, reasoning_effort,
            extra_body, include_reasoning, reasoning_scope)
        # The client function is looked up on its module at call time, so a
        # test's stand-in for it is the one called.
        data = await openai_chat.chat_completion(
            client,
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=outbound_messages,
            payload_extra=payload_extra or None,
            extra_headers=extra_headers,
            extra_body=extra_body,
            attempts=attempts,
            sleep_429=sleep_429,
            sleep_err=sleep_err,
            log_name="assistant",
        )
        result: TransportResult = parse_completion(data)
        return result

    async def complete_stream(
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
    ) -> AsyncIterator[dict]:
        """Streamed variant of :meth:`complete`.

        Yields ``{"delta": text}`` parts as content chunks arrive, then one
        ``{"result": TransportResult}``. ``stream_options.include_usage`` is
        asked for on every stream — the endpoint documents it and sends the
        usage on a chunk of its own — and a 400 is raised as it came: the
        spellings are known here, so nothing is replayed to find them.
        """
        payload_extra, outbound_messages = self._parts(
            messages, tools, tool_choice, max_tokens, temperature, reasoning_effort,
            extra_body, include_reasoning, reasoning_scope)
        payload_extra["stream_options"] = {"include_usage": True}
        # aclosing: the client's generator owns the HTTP stream; an early
        # close of this one (a cancellation) must close it now.
        async with contextlib.aclosing(openai_chat.iter_chat_completion(
            client,
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=outbound_messages,
            payload_extra=payload_extra or None,
            extra_headers=extra_headers,
            extra_body=extra_body,
            attempts=attempts,
            sleep_429=sleep_429,
            sleep_err=sleep_err,
            log_name="assistant-stream",
        )) as stream:
            async for part in stream:
                if "result" in part:
                    yield {"result": parse_completion(part["result"])}
                else:
                    yield part


__all__ = ["BASE_URL", "MoonshotCnTransport", "chain_of", "outbound"]
