"""The OpenAI Responses API transport (``/responses``).

The 2025 standard that supersedes chat completions. This module translates
the runtime's chat-shaped ``messages`` (system / user /
assistant-with-tool_calls / tool result) into Responses ``input`` items
(``instructions`` + role items + ``function_call`` + ``function_call_output``),
and parses ``output[]`` back into the unified
:class:`~lithe.transports.base.TransportResult`.

ReAct-loop note: unlike a single-shot caller, the runtime accumulates tool
results across steps, so :meth:`ResponsesTransport.complete` maps each chat
``{role:"tool", tool_call_id, content}`` to a Responses
``function_call_output`` item. Omitting that breaks multi-turn responses.

Reasoning models return their chain-of-thought as encrypted ``reasoning``
output items; for multi-step tool loops the items must be passed back on the
next call in the same loop (see the class docstring for the degradation
cascade when a gateway refuses them).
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
    TransportResult, _flatten_text, _merge_extra, norm_finish_reason,
    norm_usage,
)
from lithe.wire import (
    _annotate_extra_body, _jitter, _retry_after, _retryable_status,
    http_error, raise_for_status,
    bearer_headers, iter_sse_lines,
)

log = logging.getLogger("lithe.transports")


def _content_blocks(content: Any, *, role: str) -> list[dict] | None:
    """Map chat content blocks to Responses content blocks, or return None.

    ``None`` means "plain text is enough" (a string, an empty list, or a
    list of only-string parts): the caller then uses its text-only fast
    path, which keeps the 99%-text case byte-identical to before. Otherwise:

    - text blocks (``text`` / ``input_text`` / ``output_text``) map to the
      role-appropriate Responses text type;
    - ``image_url`` blocks map to ``input_image`` (the URL — remote
      ``https://`` or inline ``data:`` base64 — passes through verbatim);
    - anything else **raises**: silently dropping a block would have the
      model answer about content it never saw, which is the worst failure
      mode (plausible but wrong). A loud error lets the host switch to the
      chat transport or drop the block deliberately.
    """
    if not isinstance(content, list) or not content:
        return None
    text_type = "output_text" if role == "assistant" else "input_text"
    out: list[dict] = []
    for part in content:
        if isinstance(part, str):
            if part:
                out.append({"type": text_type, "text": part})
            continue
        if not isinstance(part, dict):
            raise ValueError(
                f"cannot map content block {part!r} onto the Responses "
                f"input format (supported: text, image_url)"
            )
        ptype = part.get("type")
        if ptype in ("text", "input_text", "output_text"):
            out.append({"type": text_type, "text": part.get("text") or ""})
        elif ptype == "image_url":
            url = (
                (part.get("image_url") or {}).get("url")
                if isinstance(part.get("image_url"), dict)
                else None
            )
            if not isinstance(url, str) or not url:
                raise ValueError("image_url block without a usable url")
            out.append({"type": "input_image", "image_url": url})
        else:
            raise ValueError(
                f"cannot map content block type {ptype!r} onto the Responses "
                f"input format (supported: text, image_url)"
            )
    return out or None


def _messages_to_input(
    messages: list[dict],
    *,
    include_reasoning: bool = True,
    reasoning_scope: str = "loop",
) -> tuple[str | None, list[dict]]:
    """Translate chat ``messages`` to Responses ``(instructions, input[])``.

    - ``system`` → top-level ``instructions`` (aggregated)
    - ``user`` / ``assistant`` → role items with ``input_text`` / ``output_text``
    - ``assistant`` ``tool_calls`` → ``function_call`` items
    - ``{role:"tool"}`` results → ``function_call_output`` items
    - ``assistant`` ``reasoning`` → the stored reasoning items, re-emitted
      verbatim ahead of that turn's role/function_call items.

    ``reasoning_scope`` governs which assistant turns replay their reasoning:

    - ``"loop"`` (default): only turns after the last user message — the
      active tool loop. Reasoning from previous turns (and thus from a
      previous model, after a host-side model switch) is dropped once a new
      user message arrives, per the vendor's cost guidance.
    - ``"conversation"``: every assistant turn that carries reasoning items
      replays them — cross-turn reasoning continuity for hosts that prefer
      quality over token cost. The kernel still never compresses reasoning;
      a host decides when (or whether) to compact. A gateway 400 that clears
      after dropping reasoning input degrades gracefully (see
      :class:`ResponsesTransport`).

    The re-emitted items are shallow-copied but otherwise untouched:
    ``encrypted_content`` is opaque to this kernel and must round-trip
    exactly (id included) for the gateway to reattach the model's reasoning.
    """
    if reasoning_scope not in ("loop", "conversation"):
        raise ValueError(
            f"unknown reasoning_scope: {reasoning_scope!r} "
            "(use 'loop' or 'conversation')"
        )
    instruction_parts: list[str] = []
    input_items: list[dict] = []
    last_user_idx = -1
    for i, msg in enumerate(messages):
        if isinstance(msg, dict) and msg.get("role") == "user":
            last_user_idx = i
    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")

        if role == "system":
            text = _flatten_text(content)
            if text:
                instruction_parts.append(text)
            continue

        if role == "tool":
            # tool result → function_call_output (call_id links to the call)
            input_items.append(
                {
                    "type": "function_call_output",
                    "call_id": msg.get("tool_call_id"),
                    "output": content
                    if isinstance(content, str)
                    else _flatten_text(content),
                }
            )
            continue

        # reasoning first: in a raw Responses output the reasoning item
        # precedes the message/function_call it produced — replay keeps that
        # order so the gateway pairs chain and call correctly.
        if (
            include_reasoning
            and role == "assistant"
            and (reasoning_scope == "conversation" or idx > last_user_idx)
        ):
            for r in msg.get("reasoning") or []:
                if isinstance(r, dict) and r.get("type") == "reasoning":
                    input_items.append(dict(r))

        # user / assistant (and any other role)
        blocks = _content_blocks(content, role=role or "user")
        if blocks is not None:
            # Multimodal content (text + image blocks) maps block-by-block;
            # unmappable blocks raise rather than degrade silently.
            input_items.append({"role": role or "user", "content": blocks})
        else:
            text = _flatten_text(content)
            has_calls = bool(msg.get("tool_calls")) or bool(msg.get("reasoning"))
            if role == "assistant" and not text and has_calls:
                # A tool-call-only assistant turn carries no text: an empty
                # ``output_text`` part is not a valid content part (the
                # Messages translator drops it for the same reason), and the
                # function_call items below say everything there is to say.
                pass
            else:
                ctype = "output_text" if role == "assistant" else "input_text"
                input_items.append(
                    {
                        "role": role or "user",
                        "content": [{"type": ctype, "text": text or ""}],
                    }
                )
        # assistant tool_calls → function_call items
        for tc in msg.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            if not isinstance(fn, dict):
                fn = {}
            input_items.append(
                {
                    "type": "function_call",
                    "call_id": tc.get("id") or tc.get("call_id"),
                    "name": fn.get("name"),
                    "arguments": fn.get("arguments", ""),
                }
            )

    instructions = "\n\n".join(p for p in instruction_parts if p).strip() or None
    return instructions, input_items


def _convert_tools(tools: list[dict]) -> list[dict]:
    """Flatten chat tools ``{type:function, function:{...}}`` → responses tools."""
    out: list[dict] = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        if t.get("type") == "function" and isinstance(t.get("function"), dict):
            fn = t["function"]
            out.append(
                {
                    "type": "function",
                    "name": fn.get("name"),
                    "description": fn.get("description", ""),
                    "parameters": fn.get("parameters", {}),
                    "strict": False,
                }
            )
        else:
            out.append(t)  # pass built-in/unknown tools through
    return out


def _convert_tool_choice(choice: Any) -> Any:
    """Map chat ``tool_choice`` to responses form. ``None`` → omit."""
    if choice is None:
        return None
    if isinstance(choice, str):
        return choice  # "auto" / "required" / "none"
    if isinstance(choice, dict):
        if choice.get("type") == "function" and isinstance(
            choice.get("function"), dict
        ):
            return {"type": "function", "name": choice["function"].get("name")}
        return choice
    return choice


def _parse_output(data: dict) -> TransportResult:
    """Parse a Responses body into ``{content, tool_calls, reasoning, usage}``.

    ``reasoning`` collects the raw reasoning output items (id + encrypted
    content + summary). They are captured regardless of any replay setting:
    the runtime decides whether to attach them; keeping capture unconditional
    means a host that only wants the human-readable summary for display still
    gets it.
    """
    content_parts: list[str] = []
    tool_calls: list[dict] = []
    reasoning: list[dict] = []
    output = data.get("output")
    if not isinstance(output, list):
        output = []
    for item in output:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "reasoning":
            reasoning.append(item)
        elif itype == "message":
            # Some OpenAI-compatible gateways return message content as a
            # plain string instead of the spec's block list — flatten either.
            content_parts.append(_flatten_text(item.get("content")))
        elif itype == "function_call":
            tool_calls.append(
                {
                    "id": item.get("call_id") or item.get("id"),
                    "type": "function",
                    "function": {
                        "name": item.get("name"),
                        "arguments": item.get("arguments", ""),
                    },
                }
            )
    # Truncation signal: the Responses API reports an incomplete response via
    # status + incomplete_details rather than a finish_reason field; map the
    # reasons onto the chat-completions vocabulary so the runtime's handling
    # is protocol-agnostic (max_output_tokens → "length", content_filter →
    # "content_filter").
    incomplete = data.get("incomplete_details") or {}
    finish_reason = (
        norm_finish_reason(incomplete.get("reason"))
        if data.get("status") == "incomplete" else None
    )
    if data.get("status") in ("failed", "cancelled"):
        # HTTP 200 with a failed body: parsed as an empty success it went
        # through the empty-response retry and ended as "empty_response" with
        # the provider's message lost.
        err = data.get("error") or {}
        why = (err.get("message") if isinstance(err, dict) else str(err)) or "no detail"
        raise RuntimeError(f"responses 返回 {data.get('status')} 状态：{why}")
    return {
        "content": "".join(content_parts),
        "tool_calls": tool_calls,
        "reasoning": reasoning,
        "usage": norm_usage(data.get("usage")),
        "finish_reason": finish_reason,
    }


async def _post_responses(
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
    """POST to the Responses endpoint (``base_url`` is the full ``/responses`` URL)
    with the same retry policy as the chat client
    (:func:`lithe.transports.openai_chat.chat_completion`)."""
    headers = bearer_headers(api_key, extra_headers)
    url = base_url
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code == 429 and attempt + 1 < attempts:
                # Same policy as the chat path: retry whenever attempts
                # remain, honoring the server's Retry-After (seconds or
                # HTTP-date) over the sleep_429 base, and immediately when
                # neither is available.
                delay = _retry_after(resp)
                if delay is None and sleep_429:
                    delay = _jitter(sleep_429 * (attempt + 1))
                if delay:
                    await asyncio.sleep(delay)
                continue
            raise_for_status(resp)
            data: dict = resp.json()
            if not isinstance(data.get("output"), list):
                raise ValueError("responses body has no 'output' list")
            return data
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            fatal = isinstance(exc, httpx.HTTPStatusError) and not _retryable_status(
                exc.response.status_code
            )
            log.warning(
                "[responses] attempt %d/%d failed%s: %s",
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


class ResponsesTransport:
    """OpenAI Responses API transport.

    ``base_url`` is the **full** responses endpoint (e.g.
    ``…/api/v1/responses``), posted directly — unlike chat-completions, which
    appends ``/chat/completions`` to a root URL.

    Reasoning models return their chain-of-thought as ``reasoning`` output
    items (encrypted; only a human-readable ``summary`` is inspectable). For
    multi-step tool loops the items must be passed back on the next call in
    the same loop, so this transport (a) requests them via
    ``include: ["reasoning.encrypted_content"]`` and (b) re-emits stored
    reasoning items from ``messages`` into ``input`` ahead of that turn's
    function_call items (see :func:`_messages_to_input` and its
    ``reasoning_scope``).

    Degradation cascade on a 400 the gateway rejects the payload for: first
    the ``include`` parameter is dropped (remembered per transport instance —
    one gateway's rejection must not flip behavior for other hosts/endpoints
    in the same process), then — if the input still carried reasoning items —
    reasoning replay is dropped for that one call. Both fall back on
    availability over quality; a genuinely malformed payload fails
    identically on the final attempt.
    """

    def __init__(self) -> None:
        # Remembered per instance (a runtime owns one transport for its
        # lifetime): cleared after a gateway 400 that looks like a rejection
        # of the `include` parameter, so later calls from THIS transport omit
        # it. Instance-level mirrors ChatCompletionsTransport._include_usage;
        # the previous class-level flag leaked one gateway's quirk to every
        # other endpoint in the process.
        self._include_reasoning = True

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
    ) -> dict:
        instructions, input_items = _messages_to_input(
            messages,
            include_reasoning=include_reasoning,
            reasoning_scope=reasoning_scope,
        )
        payload: dict[str, Any] = {"model": "", "input": input_items}
        if stream:
            payload["stream"] = True
        if temperature is not None:
            payload["temperature"] = temperature
        if instructions:
            payload["instructions"] = instructions
        if max_tokens is not None:
            payload["max_output_tokens"] = max_tokens
        if reasoning_effort is not None:
            # Responses-API spelling; _merge_extra deep-merges sibling keys
            # (max_tokens / exclude) from extra_body["reasoning"].
            payload["reasoning"] = {"effort": reasoning_effort}
        if tools:
            payload["tools"] = _convert_tools(tools)
            tc = _convert_tool_choice(tool_choice)
            if tc is not None:
                payload["tool_choice"] = tc
        return payload

    @staticmethod
    def _has_reasoning(payload: dict) -> bool:
        return any(
            isinstance(i, dict) and i.get("type") == "reasoning"
            for i in payload.get("input") or []
        )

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
    ):
        """Non-stream call with the 400-degradation cascade (see class doc).

        ``_include_reasoning`` is remembered only when the replay without the
        ``include`` field — and nothing else dropped — clears the 400: a 400
        with another cause (an ``extra_body`` field, a bad message) used to
        switch reasoning replay off for the rest of the runtime's life.
        """
        want_reasoning = include_reasoning
        dropped: list[str] = []
        for _pass in range(3):
            payload = self._payload(
                messages,
                tools,
                tool_choice,
                max_tokens,
                temperature,
                stream=False,
                include_reasoning=want_reasoning,
                reasoning_scope=reasoning_scope,
                reasoning_effort=reasoning_effort,
            )
            payload = _merge_extra(extra_body, payload)
            payload["model"] = model
            if include_reasoning and self._include_reasoning and "include" not in dropped:
                # Union, not overwrite: this runs after the extra_body merge,
                # and assigning the list used to drop a host's own
                # ``extra_body["include"]`` (image URL sources, file-search
                # call results, web-search action sources).
                host_include = payload.get("include")
                include = list(host_include) if isinstance(host_include, list) else []
                if "reasoning.encrypted_content" not in include:
                    include.append("reasoning.encrypted_content")
                payload["include"] = include
            try:
                data = await _post_responses(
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
                if dropped == ["include"]:
                    self._include_reasoning = False  # the include drop alone cleared it
                return data
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 400:
                    raise
                if ("include" in payload and self._include_reasoning
                        and "include" not in dropped):
                    # plausibly an `include` field rejection: retry without
                    # it; remembered only if this alone turns out to fix it.
                    dropped.append("include")
                    log.warning(
                        "[responses] retrying without reasoning include after HTTP 400"
                    )
                    continue
                if want_reasoning and self._has_reasoning(payload):
                    # gateway rejects reasoning *input* items (e.g. items
                    # minted by another model after a host-side switch):
                    # drop reasoning replay for this call — availability over
                    # continuity.
                    want_reasoning = False
                    log.warning(
                        "[responses] retrying without reasoning input "
                        "items after HTTP 400"
                    )
                    continue
                raise
        raise RuntimeError("unreachable: 400-degradation cascade exhausted")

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
        data = await self._complete_with_fallback(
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
        return _parse_output(data)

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
        headers = bearer_headers(api_key, extra_headers)
        last_exc: Exception | None = None
        for attempt in range(attempts):
            delivered = False
            try:
                async with client.stream(
                    "POST", base_url, json=payload, headers=headers
                ) as resp:
                    if resp.status_code == 429 and attempt + 1 < attempts:
                        await resp.aread()
                        # Same Retry-After-aware policy as the chat stream
                        # path (_post_responses): honor the header over the
                        # sleep_429 base, retry immediately without either.
                        delay = _retry_after(resp)
                        if delay is None and sleep_429:
                            delay = _jitter(sleep_429 * (attempt + 1))
                        if delay:
                            await asyncio.sleep(delay)
                        continue
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise http_error(resp)
                    items: list[dict] = []
                    final_response: dict | None = None
                    async for event, data_txt in iter_sse_lines(resp):
                        try:
                            data = json.loads(data_txt)
                        except ValueError:
                            continue
                        if not isinstance(data, dict):
                            continue
                        etype = event or data.get("type")
                        if etype == "response.output_text.delta":
                            text = data.get("delta")
                            if text:
                                delivered = True
                                yield {"delta": text}
                        elif etype == "response.output_item.done":
                            if isinstance(data.get("item"), dict):
                                items.append(data["item"])
                        elif etype in ("response.completed", "response.incomplete"):
                            # The terminal event carries usage and, for an
                            # incomplete response, incomplete_details.reason —
                            # _parse_output maps max_output_tokens onto the
                            # chat "length" vocabulary. Dropping it made a
                            # truncated tool-call look like a clean finish.
                            final_response = data.get("response") or {}
                            break  # terminal by definition: never wait on a held-open proxy
                        elif etype == "response.cancelled":
                            raise RuntimeError("responses 流被提供方取消（response.cancelled）")
                        elif etype in ("response.failed", "response.error", "error"):
                            # response.failed nests the error under
                            # ``response``; the other spellings carry it top-level.
                            err = (data.get("error")
                                   or (data.get("response") or {}).get("error") or {})
                            why = (err.get("message") if isinstance(err, dict)
                                   else str(err)) or data_txt[:200]
                            raise RuntimeError(f"responses 流错误：{why}")
                if final_response is None:
                    if not delivered and not items:
                        raise RuntimeError("responses 流在终止事件（response.completed）前结束")
                    log.warning(
                        "[responses-stream] stream ended without a terminal "
                        "event; using the %d delivered items (usage unknown)",
                        len(items))
                response = (
                    final_response
                    if final_response is not None
                    # A stream that ended early yields what arrived, marked
                    # cut so the runtime never reports it as complete.
                    else {"output": items, "usage": {}, "status": "incomplete",
                          "incomplete_details": {"reason": "stream_cut"}}
                )
                yield {"result": _parse_output(response)}
                return
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                fatal = isinstance(
                    exc, httpx.HTTPStatusError
                ) and not _retryable_status(exc.response.status_code)
                log.warning(
                    "[responses-stream] attempt %d/%d failed%s: %s",
                    attempt + 1,
                    attempts,
                    " (fatal, not retrying)" if fatal else "",
                    exc,
                )
                if delivered or fatal:
                    # Annotated when a 400 may stem from extra_body fields
                    # (bare `raise` would skip the final annotation).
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
        """Streamed variant of :meth:`complete` over the Responses API.

        Yields ``{"delta": text}`` for ``response.output_text.delta`` events,
        then one ``{"result": TransportResult}`` assembled from the terminal
        ``response.completed`` event (falling back to accumulated
        ``output_item.done`` items if the gateway ends the stream without one).
        Deltas stream straight through; the 400-degradation cascade (drop
        ``include``, then drop reasoning input) only runs while nothing has
        been delivered — a failure after the first delta raises instead
        (deltas cannot be unsent).
        """
        want_reasoning = include_reasoning
        dropped: list[str] = []
        for _pass in range(3):
            payload = self._payload(
                messages,
                tools,
                tool_choice,
                max_tokens,
                temperature,
                stream=True,
                include_reasoning=want_reasoning,
                reasoning_scope=reasoning_scope,
                reasoning_effort=reasoning_effort,
            )
            payload = _merge_extra(extra_body, payload)
            payload["model"] = model
            if include_reasoning and self._include_reasoning and "include" not in dropped:
                # Union, not overwrite: this runs after the extra_body merge,
                # and assigning the list used to drop a host's own
                # ``extra_body["include"]`` (image URL sources, file-search
                # call results, web-search action sources).
                host_include = payload.get("include")
                include = list(host_include) if isinstance(host_include, list) else []
                if "reasoning.encrypted_content" not in include:
                    include.append("reasoning.encrypted_content")
                payload["include"] = include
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
                if dropped == ["include"]:
                    self._include_reasoning = False  # proven by this replay
                return
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 400 or delivered:
                    raise
                if ("include" in payload and self._include_reasoning
                        and "include" not in dropped):
                    dropped.append("include")
                    log.warning(
                        "[responses-stream] retrying without reasoning "
                        "include after HTTP 400"
                    )
                    continue
                if want_reasoning and self._has_reasoning(payload):
                    want_reasoning = False
                    log.warning(
                        "[responses-stream] retrying without reasoning "
                        "input items after HTTP 400"
                    )
                    continue
                raise
        raise RuntimeError("unreachable: 400-degradation cascade exhausted")
