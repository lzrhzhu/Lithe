"""The chat-completions wire protocol: HTTP client + generic fallback frontend.

Three layers in one module, because they are one protocol:

- :func:`chat_completion` / :func:`iter_chat_completion` — the request
  boilerplate (headers, POST, ``raise_for_status``, JSON parse + shape
  validation, retry loop with jittered backoff; the streamed variant folds
  its SSE payloads through
  :class:`~lithe.transports.codecs.chat_completions.ChatStreamAssembler`).
  A 200 with no ``choices`` / ``message`` is treated as a retryable failure
  rather than silently returned as an empty "success". Retry/backoff,
  ``Retry-After``, headers and SSE framing come from :mod:`lithe.wire`.
- the codec — the pure response-side translation lives in
  :mod:`lithe.transports.codecs.chat_completions`; the names that used to be
  defined here (``strip_think``, ``_chat_reasoning_items``, ``_THINK_RE`` …)
  are re-exported below, where tests and hosts import them from.
- :class:`ChatCompletionsTransport` — the *generic fallback frontend*: for
  an endpoint nothing is known about. What it does is the conservative
  reading of the protocol for "whoever answers": reasoning state is never
  replayed (:func:`_chat_outbound`), and a 400's own words may ask for one
  known alternative spelling (``max_completion_tokens``, no
  ``stream_options``) — one replay each, remembered only once it clears.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any
from collections.abc import AsyncGenerator, AsyncIterator

import httpx

from lithe.transports.base import TransportResult, _merge_extra
from lithe.transports.codecs.chat_completions import (  # noqa: F401 — strip_think re-exported
    THINK_BLOCK_RE, THINK_RE, ChatStreamAssembler, parse_completion,
    reasoning_items, strip_think,
)
from lithe.wire import (
    _annotate_extra_body, _jitter, _retry_after, _retryable_status,
    http_error, raise_for_status,
    bearer_headers, iter_sse_lines,
)

log = logging.getLogger("lithe.transports")
# The chat *client* functions kept their historical "llm" logger so log
# filters / caplog assertions naming it stay stable across the move.
chat_log = logging.getLogger("llm")

# The names these carried while they were defined here. ``lithe.transports``
# re-exports them and tests import them from there; the definitions moved to
# the codec, which every chat-speaking frontend shares.
_THINK_RE = THINK_RE
_THINK_BLOCK_RE = THINK_BLOCK_RE


def _content(message: dict | None) -> str:
    return (message or {}).get("content") or ""


async def chat_completion(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict],
    payload_extra: dict | None = None,
    extra_headers: dict | None = None,
    extra_body: dict | None = None,
    attempts: int = 1,
    sleep_429: float = 0.0,
    sleep_err: float = 0.0,
    fallback: str | None = None,
    log_name: str = "llm",
) -> dict:
    """POST ``{base_url}/chat/completions`` with a configurable retry policy.

    Returns the parsed response dict. On exhaustion:

    - ``fallback is None``  -> re-raise the last error.
    - ``fallback is not None`` -> return a synthetic ``{choices:[{message:
      {content: fallback}}]}`` so callers' content extraction yields the
      fallback uniformly.

    ``sleep_429`` / ``sleep_err`` are base seconds, scaled by the attempt
    number and jittered. ``attempts=1`` means no retry. Retrying is reserved
    for statuses where it can help (408/425/429/5xx, network errors, malformed
    200s); other 4xx are fatal and fail immediately — after any remaining
    ``fallback`` is applied. A 429 honors the server's ``Retry-After`` header
    (seconds or HTTP-date) over the ``sleep_429`` base. ``extra_headers`` is
    merged over the bearer/JSON defaults on every attempt. ``extra_body`` is
    the host-supplied vendor-field dict (already merged into
    ``payload_extra`` by the transport) — it is only used to diagnose a 400
    with :func:`lithe.wire.extra_body_hint`.
    """
    payload: dict = {"model": model, "messages": messages}
    if payload_extra:
        payload.update(payload_extra)
    # Internally computed keys win (the documented merge rule): a host's
    # extra_body["model"] / ["messages"] used to replace the real ones here.
    payload["model"] = model
    payload["messages"] = messages
    headers = bearer_headers(api_key, extra_headers, client=client)
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = await client.post(
                f"{base_url.rstrip('/')}/chat/completions", json=payload, headers=headers
            )
            if resp.status_code == 429 and attempt + 1 < attempts:
                delay = _retry_after(resp)
                if delay is None and sleep_429:
                    delay = _jitter(sleep_429 * (attempt + 1))
                if delay:
                    await asyncio.sleep(delay)
                continue
            raise_for_status(resp)
            data: dict = resp.json()
            # A 200 with no choices / no message is a malformed gateway response,
            # not a usable answer — treat it as a retryable failure instead of
            # silently returning an empty result that callers mistake for success.
            if not data.get("choices") or not data["choices"][0].get("message"):
                raise ValueError("model response has no choices/message")
            return data
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            fatal = (isinstance(exc, httpx.HTTPStatusError)
                     and not _retryable_status(exc.response.status_code))
            chat_log.warning("[%s] chat attempt %d/%d failed%s: %s",
                             log_name, attempt + 1, attempts,
                             " (fatal, not retrying)" if fatal else "", exc)
            if fatal or attempt + 1 >= attempts:
                break
            if sleep_err:
                await asyncio.sleep(_jitter(sleep_err * (attempt + 1)))
    if fallback is not None:
        return {"choices": [{"message": {"content": fallback}}]}
    assert last_exc is not None
    raise _annotate_extra_body(last_exc, extra_body)


def first_content(data: dict) -> str:
    """Extract the assistant text from a :func:`chat_completion` response."""
    choices = data.get("choices") or [{}]
    return _content(choices[0].get("message"))


async def iter_chat_completion(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict],
    payload_extra: dict | None = None,
    extra_headers: dict | None = None,
    extra_body: dict | None = None,
    attempts: int = 1,
    sleep_429: float = 0.0,
    sleep_err: float = 0.0,
    log_name: str = "llm",
) -> AsyncGenerator[dict, None]:
    """POST ``{base_url.rstrip('/')}/chat/completions`` with ``stream: true``.

    Yields ``{"delta": text}`` per content chunk as it arrives, then one final
    ``{"result": data}`` where ``data`` mirrors :func:`chat_completion`'s
    return: an assembled API-shape dict whose ``choices[0].message`` carries
    the full content and tool_calls (fragments joined in order) and whose
    ``usage`` is whatever the gateway sent in-stream (empty when it sends
    none — request ``stream_options.include_usage`` via ``payload_extra``).

    Retry policy matches :func:`chat_completion` (fatal 4xx never retried, 429
    honoring ``Retry-After``), with one streaming-specific rule: once a delta
    has been yielded it cannot be unsent, so a failure after that point raises
    immediately instead of retrying.
    """
    payload: dict = {"model": model, "messages": messages, "stream": True}
    if payload_extra:
        payload.update(payload_extra)
    payload["model"] = model
    payload["messages"] = messages
    payload["stream"] = True
    headers = bearer_headers(api_key, extra_headers, client=client)
    url = f"{base_url.rstrip('/')}/chat/completions"
    last_exc: Exception | None = None
    for attempt in range(attempts):
        # Fresh per attempt: what THIS attempt delivered decides whether a
        # failure may be retried (the assembler tracks it — reasoning that
        # was received but never yielded as text counts as delivered too).
        stream = ChatStreamAssembler()
        try:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                if resp.status_code == 429 and attempt + 1 < attempts:
                    await resp.aread()  # drain before retrying
                    delay = _retry_after(resp)
                    if delay is None and sleep_429:
                        delay = _jitter(sleep_429 * (attempt + 1))
                    if delay:
                        await asyncio.sleep(delay)
                    continue
                if resp.status_code >= 400:
                    await resp.aread()
                    raise http_error(resp)
                # A 200 whose body is not SSE is a gateway failure in disguise
                # (a JSON error document, a non-streamed completion): read it
                # as one and fail loudly instead of parsing it as zero chunks.
                headers_map = getattr(resp, "headers", None)
                ctype = (str(headers_map.get("content-type", "")).lower()
                         if headers_map is not None else "")
                if ctype and "text/event-stream" not in ctype:
                    body = (await resp.aread()).decode("utf-8", "replace")
                    raise RuntimeError(
                        f"chat 流式响应不是 SSE（content-type={ctype}）：{body[:200]}")
                async for _event, data_txt in iter_sse_lines(resp):
                    for text in stream.feed(data_txt):
                        yield {"delta": text}
                    if stream.saw_done:
                        break
                if not stream.saw_done:
                    # No [DONE]: a relay that closed early (upstream failure,
                    # proxy timeout). Nothing delivered is a retryable failure;
                    # a partial answer is marked cut, never reported complete —
                    # the rule the Responses stream already followed.
                    if not stream.delivered and not stream.has_tool_fragments:
                        raise RuntimeError(
                            "chat 流在 [DONE] 前结束，且未收到任何内容")
                    log.warning(
                        "[assistant-stream] stream ended without [DONE]; "
                        "marking the delivered content as cut")
                yield {"result": stream.result()}
                return
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            fatal = (isinstance(exc, httpx.HTTPStatusError)
                     and not _retryable_status(exc.response.status_code))
            chat_log.warning("[%s] stream attempt %d/%d failed%s: %s",
                             log_name, attempt + 1, attempts,
                             " (fatal, not retrying)" if fatal else "", exc)
            if stream.delivered or fatal:
                # Re-raise annotated when a 400 may stem from extra_body
                # fields (bare `raise` would skip the final annotation).
                raise _annotate_extra_body(exc, extra_body) from exc
            if attempt + 1 < attempts and sleep_err:
                await asyncio.sleep(_jitter(sleep_err * (attempt + 1)))
    assert last_exc is not None
    raise _annotate_extra_body(last_exc, extra_body)


# The name this carried while it was defined here (see the note above).
_chat_reasoning_items = reasoning_items


# Fields that carry per-turn reasoning state on an assistant message; the
# generic frontend never sends them back (strict gateways 400 on the unknown
# field).
_REASONING_FIELDS = ("reasoning", "reasoning_content", "reasoning_details")


def _chat_outbound(messages: list[dict]) -> list[dict]:
    """Strip reasoning state from assistant messages before the wire.

    The conservative rule for an endpoint nothing is known about: the plain
    chat protocol says nothing about sending reasoning back, and a
    ``reasoning`` / ``reasoning_details`` field is unknown to strict gateways
    (a 400). The runtime attaches display/record items to assistant messages
    (so Responses/Messages transports can replay theirs); the generic chat
    frontend drops them per message here. Whether an endpoint reads a chain
    back — requires it, even — is its vendor frontend's to state
    (:mod:`lithe.transports.vendors`): that frontend starts from this and
    adds.
    """
    out = []
    for m in messages:
        role = m.get("role")
        if role == "assistant" and any(k in m for k in _REASONING_FIELDS):
            m = {k: v for k, v in m.items() if k not in _REASONING_FIELDS}
        elif role == "tool" and "is_error" in m:
            # the failed-result flag is for the Messages protocol; chat
            # gateways 400 on the unknown field
            m = {k: v for k, v in m.items() if k != "is_error"}
        out.append(m)
    return out


def _names_max_completion_tokens(exc: BaseException) -> bool:
    """Does a 400's body ask for ``max_completion_tokens`` instead of
    ``max_tokens``? OpenAI's reasoning models reject the chat-era spelling
    with exactly that hint; the renamed retry is the honest fix."""
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code != 400:
        return False
    text = str(exc) + getattr(exc.response, "text", "") or ""
    return "max_completion_tokens" in text


def _rename_max_tokens(extra: dict) -> dict:
    return {("max_completion_tokens" if k == "max_tokens" else k): v
            for k, v in extra.items()}


class ChatCompletionsTransport:
    """``/chat/completions`` transport — the generic fallback frontend.

    For an endpoint nothing is known about (``transport="chat"``, a custom
    ``base_url`` with no vendor named). Reasoning the response carries
    (``reasoning_content``, inline ``<think>`` blocks) is lifted into
    display-only reasoning items for the runtime's REASONING events; nothing
    of it goes back on the wire (``_chat_outbound`` strips it from outgoing
    messages) — the reading of the protocol taken for whoever answers. A
    400's own words may name one alternative spelling
    (``max_completion_tokens``; a stream without ``stream_options``) — each
    gets one replay, remembered only once it clears. A vendor with known
    differences is a vendor frontend (:mod:`lithe.transports.vendors`),
    which states them up front instead of probing.

    ``session_id`` is accepted and unused: this frontend knows of no
    endpoint that wants one on the wire, and guessing a header name for an
    unknown gateway would only cost a 400. ``protocol`` is accepted and
    unused as well: this frontend *is* one protocol, and an endpoint
    nothing is known about is asked on the one it was called for.

    Also streams (:meth:`complete_stream`) when the runtime asks for it:
    server-sent-event chunks are parsed incrementally so the runtime can emit
    ``assistant_delta`` events while the model is still generating.
    """

    def __init__(self) -> None:
        # Remembered per transport instance: cleared after a gateway 4xx that
        # looks like a rejection of `stream_options`, so later streamed calls
        # omit it; `_max_tokens_field` switches to the reasoning-model spelling
        # once a gateway has asked for it (see `_names_max_completion_tokens`).
        self._include_usage = True
        self._max_tokens_field = "max_tokens"

    def _payload_extra(
        self, tools, tool_choice, max_tokens, temperature, reasoning_effort=None
    ) -> dict:
        extra: dict[str, Any] = {}
        if tools:
            extra["tools"] = tools
            # tool_choice without tools is rejected by OpenAI-compatible
            # endpoints (400) — only send it alongside a tools list.
            if tool_choice is not None:
                extra["tool_choice"] = tool_choice
        if max_tokens is not None:
            extra[self._max_tokens_field] = max_tokens
        if temperature is not None:
            extra["temperature"] = temperature
        if reasoning_effort is not None:
            # OpenAI chat-completions spelling; OpenRouter-style gateways
            # that only speak `reasoning.effort` take it via extra_body
            # (and a rejection surfaces through the 400 diagnostics).
            extra["reasoning_effort"] = reasoning_effort
        return extra

    @staticmethod
    def _to_result(data: dict) -> TransportResult:
        return parse_completion(data)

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
        session_id=None,
        protocol=None,
    ) -> TransportResult:
        # include_reasoning / reasoning_scope are no-ops here: for an
        # endpoint nothing is known about, chat-completions reasoning
        # (reasoning_content / <think>) is display state that is NOT sent
        # back (see _chat_outbound). The reasoning the response *carries* is
        # captured for display (see _to_result). A vendor whose endpoint
        # reads the chain back replays it in its own frontend.
        payload_extra = _merge_extra(
            extra_body,
            self._payload_extra(
                tools, tool_choice, max_tokens, temperature, reasoning_effort
            ),
        )
        try:
            data = await chat_completion(
                client,
                base_url=base_url,
                api_key=api_key,
                model=model,
                messages=_chat_outbound(messages),
                payload_extra=payload_extra or None,
                extra_headers=extra_headers,
                extra_body=extra_body,
                attempts=attempts,
                sleep_429=sleep_429,
                sleep_err=sleep_err,
                log_name="assistant",
            )
        except httpx.HTTPStatusError as exc:
            if "max_tokens" not in payload_extra or not _names_max_completion_tokens(exc):
                raise
            log.warning(
                "[chat] retrying with max_completion_tokens after HTTP 400 "
                "(the gateway rejected max_tokens)")
            data = await chat_completion(
                client,
                base_url=base_url,
                api_key=api_key,
                model=model,
                messages=_chat_outbound(messages),
                payload_extra=_rename_max_tokens(payload_extra) or None,
                extra_headers=extra_headers,
                extra_body=extra_body,
                attempts=attempts,
                sleep_429=sleep_429,
                sleep_err=sleep_err,
                log_name="assistant",
            )
            self._max_tokens_field = "max_completion_tokens"  # proven by the retry
        return self._to_result(data)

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
        session_id=None,
        protocol=None,
    ) -> AsyncIterator[dict]:
        """Streamed variant of :meth:`complete`.

        Yields ``{"delta": text}`` parts as content chunks arrive, then one
        ``{"result": TransportResult}``. ``stream_options.include_usage`` is
        requested so the final chunk carries token usage; gateways that reject
        that field get one retry without it — remembered for this transport
        instance only once the retry actually succeeds (a 400 with another
        cause must not switch in-stream usage off for good). A host's own
        ``extra_body["stream_options"]`` keys merge under the internal
        request and survive the downgrade.
        """
        internal = self._payload_extra(
            tools, tool_choice, max_tokens, temperature, reasoning_effort
        )
        if self._include_usage:
            internal["stream_options"] = {"include_usage": True}
        extra = _merge_extra(extra_body, internal)

        async def _relay(payload_extra):
            # aclosing: the inner generator owns the HTTP stream; an early
            # close of this one (cancellation) must close it now, not whenever
            # the reference-count finalizer gets around to it.
            async with contextlib.aclosing(iter_chat_completion(
                client,
                base_url=base_url,
                api_key=api_key,
                model=model,
                messages=_chat_outbound(messages),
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
                        yield {"result": self._to_result(part["result"])}
                    else:
                        yield part

        try:
            async for part in _relay(extra):
                yield part
            return
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code != 400:
                raise
            if "max_tokens" in extra and _names_max_completion_tokens(exc):
                # reasoning models reject the chat-era spelling; one replay in
                # the gateway's own spelling, remembered once it clears
                log.warning(
                    "[assistant-stream] retrying with max_completion_tokens "
                    "after HTTP 400 (the gateway rejected max_tokens)")
                internal["max_completion_tokens"] = internal.pop("max_tokens")
                extra = _merge_extra(extra_body, internal)
                try:
                    async for part in _relay(extra):
                        yield part
                    self._max_tokens_field = "max_completion_tokens"
                    return
                except httpx.HTTPStatusError as again:
                    if again.response.status_code != 400:
                        raise
            # Only a 400 can plausibly be a `stream_options` field rejection;
            # 401/403/404/422 have other causes and must not silently flip
            # instance state nor be replayed under a fresh attempt budget.
            if not self._include_usage:
                raise
            log.warning(
                "[assistant-stream] retrying without stream_options after HTTP %d", code
            )
        # one replay, not a fresh retry budget
        attempts = 1
        internal.pop("stream_options", None)
        async for part in _relay(_merge_extra(extra_body, internal)):
            yield part
        # the replay without the internal request cleared: diagnosis proven
        self._include_usage = False
