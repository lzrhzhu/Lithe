"""DeepSeek's official endpoint: the chain of thought goes back with the
tool loop, and has to.

What DeepSeek adds to the chat-completions protocol is all this file is:

- **The chain goes back, and has to.** A request that carries ``tools`` must
  carry ``reasoning_content`` on every assistant turn after the last user
  message — the active tool loop, whether a turn called a tool or not. This
  frontend puts each such turn's chain on the wire: the chain the endpoint
  gave when it sent the turn (the kernel's reasoning item whose ``source``
  is ``reasoning_content``), or an empty string for a turn that has none —
  one made in non-thinking mode, by another endpoint, or stored before the
  tag existed — which the endpoint takes as "no chain". Turns before the
  last user message, and every turn of a request without ``tools``, go out
  as the plain protocol sends them: nothing is required there. The kernel's
  ``reasoning_scope`` default (``"loop"``) is that same span.
  ``reasoning_replay=False`` is the host's word and is kept: with it nothing
  goes back, and the endpoint answers as it does to any missing chain
  (next item).
- **What a missing chain meets.** For a turn it generated itself the
  endpoint fills the dropped chain back in: HTTP 200, and a prompt as long
  as the one with the chain replayed (measured by ``prompt_tokens`` on ten
  requests over both models — among them with another tool result, a system
  message or an older exchange prepended, and the turn's own text changed).
  For a turn it
  cannot fill in it refuses: HTTP 400, ``The `reasoning_content` in the
  thinking mode must be passed back to the API.`` — a turn it never
  generated, a final answer left without the field in the active loop, or a
  history made in non-thinking mode and sent in thinking mode. An empty
  string is never refused. Nothing is left to that memory here: the chain
  is sent every time, so a loop does not depend on what the endpoint
  remembers.
- **Thinking is on by default, and nothing here switches it.** Every reply
  carries ``reasoning_content`` beside ``content`` (a string, empty when
  the model did not think) and a count of reasoning tokens in ``usage``.
  It is turned off by ``thinking: {"type": "disabled"}`` or
  ``reasoning_effort: "none"``, both top-level body fields a host already
  reaches (``LLMConfig.extra_body``, ``LLMConfig.reasoning_effort``); given
  both, the object decides the mode. ``reasoning_effort`` goes out verbatim:
  ``none``, ``minimal``, ``low``, ``medium``, ``high``, ``xhigh``, ``ultra``
  and ``max`` are each taken with thinking on but ``none``, and any other
  value is HTTP 422 naming them. In non-thinking mode the endpoint requires
  no chain and leaves a sent one out of the context (the prompt as long
  without it as with it); so does a request without ``tools``.
- **Nothing is probed.** The endpoint's own spellings are known:
  ``max_tokens`` (``max_completion_tokens`` is ignored, not rejected — a 5
  did not cut a 229-character answer), and ``stream_options.include_usage``
  for a stream (400 only when sent without ``stream: true``; the last chunk
  carries the usage with or without it). Both are sent up front and no 400
  is replayed: what comes back is the endpoint's own explanation. An
  unknown top-level field is ignored, and a ``max_tokens`` outside
  ``[1, 393216]`` is a 400 naming the range.
- **Address and auth.** ``https://api.deepseek.com`` with the protocol's
  ``/chat/completions`` appended (``/v1/chat/completions`` under the same
  root is the same endpoint), ``Authorization: Bearer`` as the protocol
  sends it. The endpoint takes ``x-api-key`` too, and answers a wrong key
  with 401 ``Authentication Fails``.
- **No session.** Nothing is sent for ``session_id``: the endpoint
  documents no session header, and its context cache needed none — a
  1150-token prompt sent twice read 896 tokens from the cache the second
  time, with nothing on the request but the Bearer.

Every request body is built here and every reply is read by the codec the
protocol frontends share (:func:`parse_completion`, and the stream assembler
behind :func:`~lithe.transports.openai_chat.iter_chat_completion`); the
HTTP, the retry loop and the SSE framing are the protocol module's client
functions. Plain calls, nothing inherited — the one thing this endpoint
adds is inside what the generic chat frontend does (it never sends a chain
back), so it is composed below that frontend, not of it.

Checked against the live endpoint on 2026-12-09, each fact asked of both
models the catalog lists (``deepseek-flash``, ``deepseek-v4-pro``) unless
it is the endpoint's alone (address, auth, catalog, streaming, request
fields, cache), with ``examples/verify_vendors.py deepseek``, whose checks
are the record of each item. Two things the documentation says and the
endpoint did not do, both noted rather than relied on: ``tool_choice``
``required`` and a named tool are documented as refused in thinking mode,
and both answered 200 with a tool call, on both models (the kernel's loop
sends ``auto``); ``temperature`` is documented as having no effect in
thinking mode, and is accepted — this frontend forwards it as the protocol
does.

What was not checked: how long the endpoint remembers a turn whose chain
was dropped; the Responses and Anthropic protocols this endpoint also
serves (this frontend speaks chat-completions only — a host wanting those
names ``transport="responses"`` or ``"messages"`` with the ``base_url``);
image and file inputs, the web tools, JSON output and strict mode; a
context-window overflow. ``deepseek-chat``, ``deepseek-reasoner`` and
``deepseek-v4-flash`` are accepted too and answered by ``deepseek-flash``
(the reply's ``model`` says so).
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

import lithe.transports.openai_chat as openai_chat
from lithe.transports.base import TransportResult, _merge_extra, replaying_turns
from lithe.transports.codecs.chat_completions import parse_completion
from lithe.transports.openai_chat import _chat_outbound

# The official root: the address this frontend was checked against and the
# ``deepseek`` preset's default.
BASE_URL = "https://api.deepseek.com"


def chain_of(message: dict) -> str | None:
    """The chain an assistant message carries for this endpoint, or ``None``.

    Only the kernel's reasoning items tagged ``source: "reasoning_content"``
    — the field this endpoint sends its chain in. A chain lifted from
    anywhere else (``<think>`` blocks, a ``reasoning`` field, encrypted
    details, an item stored before the tag existed) is not this endpoint's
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
    has none, because a turn of the active loop has to carry the field and
    an empty one says "no chain" where a missing one is asked about. The
    caller's messages are never touched.
    """
    out = _chat_outbound(messages)
    for i in sorted(replay):
        if 0 <= i < len(out) and out[i].get("role") == "assistant":
            out[i] = {**out[i], "reasoning_content": chain_of(messages[i]) or ""}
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
        extra["max_tokens"] = max_tokens
    if temperature is not None:
        extra["temperature"] = temperature
    if reasoning_effort is not None:
        extra["reasoning_effort"] = reasoning_effort
    return extra


class DeepSeekTransport:
    """DeepSeek's official endpoint as one :class:`~lithe.transports.base.LLMTransport`.

    ``base_url`` is the root (the protocol's ``/chat/completions`` is
    appended), ``api_key`` the key in a Bearer. The conversation goes out by
    :func:`outbound`; everything else — tools, ``tool_choice``, ``max_tokens``,
    ``temperature``, ``reasoning_effort``, the host's ``extra_body`` merged
    under those — is the protocol's own request. ``session_id`` and
    ``protocol`` are accepted and unused: this endpoint wants no session
    and serves the one protocol.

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
        replays. The endpoint's requirement follows the request, not the
        runtime's tool list: no ``tools`` in the body (the kernel's wrap-up
        call sends none) and no chain goes back, since none is read.
        """
        payload_extra = _merge_extra(
            extra_body,
            _body_extra(tools, tool_choice, max_tokens, temperature, reasoning_effort),
        )
        replay = replaying_turns(
            messages, include_reasoning=include_reasoning, reasoning_scope=reasoning_scope)
        if not payload_extra.get("tools"):
            replay = frozenset()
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
        asked for on every stream — the endpoint documents it and sends the
        usage on the last chunk either way — and a 400 is raised as it came:
        the spellings are known here, so nothing is replayed to find them.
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
