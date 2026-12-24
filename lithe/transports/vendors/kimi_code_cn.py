"""Kimi Code — the membership subscription's API, on its mainland-China
root: the chain of thought goes back on every assistant turn of the tool
loop, because the endpoint refuses the turn that lacks it.

What Kimi Code adds to the chat-completions protocol is all this file is:

- **Address and auth.** ``https://api.kimi.com/coding/v1`` with the
  protocol's ``/chat/completions`` under it, ``Authorization: Bearer``
  carrying a key made in the Kimi Code console. The overseas root is
  ``https://api.kimi.ai/coding/v1``: the same API under another address, a
  host's ``base_url`` away. A Kimi Code key and a Kimi open platform key
  belong to two systems and do not interchange — the other system's key is
  401 ``Invalid Authentication``. The billing is the membership, a quota
  shared by every device and key of the account (a rolling five-hour window
  and a monthly total), not pay-as-you-go: a quota spent is 429 in the
  body's own words, and a plan without the model or the context asked for
  is 403 in theirs. An overloaded engine is 429 too; the kernel's retry
  policy answers that, and nothing here does.
- **The chain goes back, and is required.** With thinking on, the assistant
  turn that called a tool has to carry ``reasoning_content`` on the request
  that follows it; one without the field is refused — 400 ``thinking is
  enabled but reasoning_content is missing in assistant tool call message
  at index 2``. So this frontend puts the field on each assistant turn of
  the kernel's replay span (``LLMConfig.reasoning_replay`` /
  ``reasoning_scope``, resolved by
  :func:`lithe.transports.base.replaying_turns`): the chain the endpoint
  gave when it sent the turn (the reasoning item tagged ``source:
  "reasoning_content"``), or an empty string where it gave none. It does so
  whatever the request carries, ``tools`` or none — the rule is stated of
  the message, and the kernel's forced wrap-up call sends a tool loop's
  history without a tools list. The generic chat frontend never sends a
  chain back, so through it a tool loop is the documented 400.
- **Thinking is on, and nothing here switches it.** The models think unless
  asked not to, and the K3.1 Pro pair and K3.2 Flash take no asking-not-to
  (400; the error reference's words for the pair are ``K3.1 Pro does not
  support disabled thinking mode``). The switch and the levels are the
  host's, through fields the protocol already carries —
  ``reasoning_effort`` (``LLMConfig.reasoning_effort``) and anything in
  ``extra_body`` — and go out as given; which level is which model's to take
  is that model's entry in :mod:`lithe.bundles.providers`.
- **Nothing is probed.** The spellings are the protocol's own, sent as the
  generic chat frontend sends them first: ``max_tokens`` for the output
  limit, ``stream_options.include_usage`` on a stream. No 400 is replayed:
  what comes back is the endpoint's own explanation.
- **No session.** Nothing is sent for ``session_id``: the documentation
  names no session header. The context cache is implicit — switching model
  or thinking effort within a session invalidates it, the documentation
  says — and nothing here would key it.
- **The client keeps its real name.** Kimi Code asks that a tool keep its
  real identity and counts an altered client identifier (``User-Agent``) a
  violation. This frontend sends the kernel's own, ``lithe/<version>``, as
  every frontend does (:func:`lithe.wire.name_request`); a host that names
  itself puts its real name in ``default_headers``.

**Read of Kimi Code's documentation on 2026-12-13, and again on
2026-12-24 for K3.2 Flash, and asked of no endpoint either day.** The
pages of the first day are the overview, the model configuration, the
error reference and the community guidelines under
``https://www.kimi.com/code/docs/``; of the second, the model
configuration page in both its languages, the what's-new page and the
membership page. No Kimi Code key was at hand when this was written, and
the subscription is for interactive use — its guidelines rule out
scripted, non-interactive calls — so no check of it is scripted in
``examples/verify_vendors.py``, which names it under ``UNASKED``. Three
things here are therefore the protocol's own reading and not the endpoint's
answer: the spellings named above; an empty ``reasoning_content`` for a turn
without a chain (the documentation names a missing field — DeepSeek's
endpoint, which asks for the same field, takes an empty one); and a chain
sent on a request that carries no ``tools``. The first tool loop a key is
used for is the check, and what it answers belongs in this file.

So nothing was asked, and none of it is known from the endpoint: whether
each documented model answers; image and video input; the Responses and the
Anthropic-compatible protocols this API also serves (this frontend speaks
chat-completions only — a host wanting those names ``transport="responses"``
or ``"messages"`` with the ``base_url``); a quota spent; a context refused;
the two-megabyte limit on the messages of one request, past which the
documentation says a request is 400.

Every request body is built here and every reply is read by the codec the
protocol frontends share (:func:`parse_completion`, and the stream assembler
behind :func:`~lithe.transports.openai_chat.iter_chat_completion`); the
HTTP, the retry loop and the SSE framing are the protocol module's client
functions. Plain calls, nothing inherited — the one thing this endpoint
adds is inside what the generic chat frontend does (it never sends a chain
back), so it is composed below that frontend, not of it.
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

import lithe.transports.openai_chat as openai_chat
from lithe.transports.base import TransportResult, _merge_extra, replaying_turns
from lithe.transports.codecs.chat_completions import parse_completion
from lithe.transports.openai_chat import _chat_outbound

# The mainland-China root of the Kimi Code API: the address the
# ``kimi_code_cn`` preset names by default.
BASE_URL = "https://api.kimi.com/coding/v1"


def chain_of(message: dict) -> str | None:
    """The chain an assistant message carries for this endpoint, or ``None``.

    Only the kernel's reasoning items tagged ``source: "reasoning_content"``
    — the field the endpoint sends its chain in. A chain lifted from
    anywhere else (``<think>`` blocks, a ``reasoning`` field, encrypted
    details, an item stored before the tag existed) is not the endpoint's
    chain, and the endpoint is told so by an empty string instead of being
    handed one it never wrote.
    """
    texts = [
        item["thinking"].strip()
        for item in message.get("reasoning") or []
        if isinstance(item, dict) and item.get("source") == "reasoning_content"
        and isinstance(item.get("thinking"), str) and item["thinking"].strip()
    ]
    return "\n".join(texts) or None


def outbound(messages: list[dict], replay: frozenset[int]) -> list[dict]:
    """The conversation as this endpoint takes it.

    Starts from what the plain protocol sends whoever answers (no reasoning
    state, no ``is_error``), then puts the chain on the turns in *replay* —
    the indexes :func:`~lithe.transports.base.replaying_turns` resolved from
    the kernel's policy: each turn's own chain, or an empty string where it
    has none, because the turn that called a tool has to carry the field and
    an empty one says "no chain" where a missing one is refused. The
    caller's messages are never touched.
    """
    out = _chat_outbound(messages)
    for i in sorted(replay):
        if 0 <= i < len(out) and out[i].get("role") == "assistant":
            out[i] = {**out[i], "reasoning_content": chain_of(messages[i]) or ""}
    return out


def _body_extra(tools, tool_choice, max_tokens, temperature, reasoning_effort) -> dict:
    """The protocol's own request fields, as the protocol spells them."""
    extra: dict[str, Any] = {}
    if tools:
        extra["tools"] = tools
        # sent only beside a tools list, as the protocol's own frontend
        # sends it
        if tool_choice is not None:
            extra["tool_choice"] = tool_choice
    if max_tokens is not None:
        extra["max_tokens"] = max_tokens
    if temperature is not None:
        extra["temperature"] = temperature
    if reasoning_effort is not None:
        extra["reasoning_effort"] = reasoning_effort
    return extra


class KimiCodeCnTransport:
    """Kimi Code's API on its mainland-China root as one
    :class:`~lithe.transports.base.LLMTransport`.

    ``base_url`` is the root (the protocol's ``/chat/completions`` is
    appended), ``api_key`` a Kimi Code key in a Bearer. The conversation
    goes out by :func:`outbound`; everything else — tools, ``tool_choice``,
    ``max_tokens``, ``temperature``, ``reasoning_effort``, the host's
    ``extra_body`` merged under those — is the protocol's own request.
    ``session_id`` and ``protocol`` are accepted and unused: the
    documentation names no session, and this frontend speaks the one
    protocol.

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

        The scope is validated here, once, as by every frontend that
        replays. The chain goes back on the replay span whatever the
        request carries: the documentation states the rule of the assistant
        message, not of a ``tools`` list, and the kernel's wrap-up call
        sends a tool loop's history without one.
        """
        payload_extra = _merge_extra(
            extra_body,
            _body_extra(tools, tool_choice, max_tokens, temperature, reasoning_effort),
        )
        replay = replaying_turns(
            messages, include_reasoning=include_reasoning, reasoning_scope=reasoning_scope)
        return payload_extra, outbound(messages, replay)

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
        asked for on every stream, the protocol's own spelling, and a 400 is
        raised as it came: nothing is replayed to find a spelling.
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


__all__ = ["BASE_URL", "KimiCodeCnTransport", "chain_of", "outbound"]
