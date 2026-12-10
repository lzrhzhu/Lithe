"""DashScope's Beijing region: one chat-completions endpoint behind a Bearer,
where whether a model reads a replayed reasoning chain is the model's to say.

What Alibaba Cloud Model Studio (百炼) adds to the chat-completions protocol
is all this file is:

- **Address.** The Beijing region's shared root,
  ``https://dashscope.aliyuncs.com/compatible-mode/v1``, with
  ``/chat/completions`` under it.
- **Auth.** ``Authorization: Bearer``, and nothing else. ``x-api-key`` is not
  read — HTTP 401, the same "You didn't provide an API key" as no header at
  all — and a wrong key is 401 ``invalid_api_key``. A key belongs to its
  region: the Beijing key this frontend was checked with is 401
  ``invalid_api_key`` on the Singapore root.
- **Reasoning replay, by model.** A thinking model answers with its chain
  in ``reasoning_content``; whether the next request is to carry that chain
  back on the assistant turn is not the endpoint's rule but each model's,
  and the models checked do not agree:

  - *Kimi K3 as Model Studio hosts it* (``kimi-k3``, ``kimi-k3.1-pro``)
    reads a chain sent back. The documentation asks for it in every
    multi-turn request and says the model keeps it by default; live, a
    chain on the assistant turn was counted as input each time it was sent
    (in one run, 271 → 312 prompt tokens on ``kimi-k3`` and 271 → 304 on
    ``kimi-k3.1-pro``), and ``kimi-k3`` refused it in none of the shapes
    it was asked in: after one tool call, on a follow-up turn without
    tools, after two calls in one turn, ahead of a newer user turn, and
    with thinking switched off. So for these the chain goes back on the
    assistant turns the kernel's replay policy names
    (``LLMConfig.reasoning_replay`` / ``reasoning_scope``).
  - *Qwen* is sent none. The documentation for the Qwen models' multi-round
    conversation says to keep ``content`` and drop ``reasoning_content``;
    live, no Qwen model checked needed the chain (the turn after a tool
    call was 200 without it, on ``qwen3.8-flash``, ``qwen4-max``,
    ``qwen3.5-27b`` and ``qwen-plus``), ``qwen-plus`` discarded it (the
    same 207 prompt tokens sent or not) and the newer ones spent input
    tokens on it.
  - *Every other model* is sent none either, and no rule is made up for it:
    for a model this file does not name, the protocol's conservative rule
    stands. ``deepseek-v4.1-flash`` and ``deepseek-v4-pro`` were asked the
    same questions and never needed the chain — like the newer Qwen
    models, they count it when it is sent — and they are left to that
    rule. ``kimi/kimi-k3``, which is Moonshot's deployment through the
    same console, answered "The product is not activated" for the account
    checked: nothing is known of it, and a ``kimi/`` id does not match the
    table.

  Only what this endpoint itself sent comes back: a reasoning item the
  chat codec lifted out of ``reasoning_content`` (``source``:
  ``reasoning_content``). A chain leaked in ``<think>`` tags, an opaque
  encrypted-reasoning marker, an item that predates the source tag — none of
  those is this endpoint's chain, and none is put on the wire.

- **Nothing else, and no probing.** The request body is the protocol's own
  (the generic fallback's, minus its two 400-triggered replays, which a
  frontend that states does not need):

  - ``reasoning_effort`` goes as given, top-level, and which values a model
    takes is that model's to say: an unknown value is a 400 naming exactly
    the values it takes — ``none, minimal, low, medium, high, xhigh, max``
    on ``qwen3.8-flash``, ``qwen3.8-max``, ``kimi-k3`` and ``kimi-k3.1-pro``;
    one more on ``qwen4-max`` (``off``) and on ``deepseek-v4.1-flash``
    (``ultra``); one fewer, no ``max``, on ``qwen3.5-27b``, ``qwen3.7-plus``
    and ``qwen3.6-plus``; ``low`` upwards only on ``deepseek-v4-pro``; and
    ``low, high, max`` on ``glm-5.3`` — and ``none`` switches thinking off
    where it is one of them. ``qwen-plus`` and ``qwen-flash`` read none of
    the field: every value, an invented one included, is 200 with thinking
    off. So an invented value surfaces where the model minds and not where
    it does not; nothing is translated here.
  - ``enable_thinking`` is the switch, and it is the host's to set, through
    ``extra_body``, as are the two lengths. Asked of ``qwen3.8-flash``,
    ``qwen3.5-27b``, ``kimi-k3`` and ``deepseek-v4.1-flash``, a chain came
    unasked and none came under ``enable_thinking: false``; ``qwen-plus`` is
    the other way round, a chain only under ``true``. A ``thinking_budget``
    of 50 left exactly 50 reasoning tokens on ``qwen-plus`` and
    ``qwen3.5-27b`` (unasked, they spend hundreds) and is 400 "Parameter
    thinking_budget is not supported." on ``kimi-k3``. ``preserve_thinking``
    changed no prompt count on any model checked. A ``thinking`` object
    turned nothing on: ``qwen-plus`` stayed without a chain under
    ``{"type": "enabled"}``.
  - ``max_tokens`` is the spelling sent. ``max_completion_tokens`` is a 200
    too, and on ``qwen3.5-27b`` it changed the answer: each time it was
    asked, the chain came inside ``content`` and ``reasoning_content`` was
    empty, where ``max_tokens`` and no limit at all separated them.
  - ``stream_options`` is asked for on streams only: beside ``stream: false``
    it is 400 ("'stream' and 'stream_options' must be set together").
  - ``tool_choice`` is the kernel's ``auto`` / ``none``. Under thinking on,
    ``required`` and a named function are 400 on ``qwen-plus`` and
    ``required`` on ``qwen3.5-27b`` ("does not support being set to required
    or object in thinking mode"), and accepted on ``qwen3.8-flash``,
    ``qwen4-max``, ``kimi-k3`` and ``deepseek-v4.1-flash``.
  - Asked of ``qwen3.8-flash``: unknown fields are ignored — at the top
    level, inside a message, and ``is_error`` on a tool result. They are
    still not sent: the protocol's outbound rule stands.
  - ``session_id`` goes on no wire. This endpoint asks for no conversation
    identifier; its prompt cache is implicit and was seen hit
    (``prompt_tokens_details.cached_tokens``) by requests that shared
    nothing but a prefix — and missed by others; nothing in a request was
    found to key it. Nor does the frontend send the audit header the
    documentation offers for telling calls apart in that log
    (``X-DashScope-Custom-Data``, which the endpoint takes): a host that
    wants its runs named there puts one in ``default_headers``.

- **Streaming** is the protocol's own: ``reasoning_content`` deltas first,
  then ``content`` or the tool-call fragments, a finish chunk, a usage
  chunk with no choices, and ``[DONE]`` (``qwen3.8-flash`` sends that
  chunk whether or not usage was asked for).

Checked against the live endpoint on 2026-12-09 with
``examples/verify_vendors.py dashscope_beijing``, whose checks are the
record of each item, on the models named above. The
release gate — a real multi-turn tool loop through the runtime with
``transport="dashscope_beijing"``, plain and streamed — was run on one model
per rule (``qwen3.8-flash``, ``kimi-k3``), not inferred.

On 2026-12-10 every model of an account's catalog that answered chat was
asked the same questions — 88 of the 197 ids it lists; the third-party
ones with a vendor prefix were all "not activated" for that account — and
what each answered is its entry in :mod:`lithe.bundles.providers`: the
output limit it names when it refuses a ``max_tokens`` (the endpoint says
``Range of max_tokens should be [1, N]``), the spelling that switches its
thinking off, and whether it reads an image. Two more answered with
nothing the kernel can read and have no entry.

What was not checked: any other region (Singapore beyond that 401, Virginia,
Tokyo), the workspace-specific domain the documentation recommends for this
region (``{WorkspaceId}.cn-beijing.maas.aliyuncs.com``), the Responses-
compatible and the native DashScope endpoints, image and document inputs,
and any model not named above. That is why this frontend, its preset and its
``transport`` name all say Beijing: none of them claims more than was
checked.
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

from lithe.transports import openai_chat
from lithe.transports.base import TransportResult, _merge_extra, replaying_turns
from lithe.transports.codecs.chat_completions import parse_completion
from lithe.transports.openai_chat import ChatCompletionsTransport

# The Beijing region's shared root: the address this frontend was checked
# against and the ``dashscope_beijing`` preset's default.
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"

# Model id prefixes whose model reads a reasoning chain sent back on an
# assistant turn (see the module doc). A model that matches none is sent no
# chain: the rule is a table of what was checked, not a default of replaying.
REPLAYING_PREFIXES: tuple[str, ...] = ("kimi-k3",)


def replays(model: str) -> bool:
    """Whether a model reads its reasoning chain sent back on a turn."""
    return model.startswith(REPLAYING_PREFIXES)


def chain_of(message: dict) -> str | None:
    """The chain an assistant turn can give back on this endpoint, or none.

    Only what the endpoint itself sent: the text of the reasoning items the
    chat codec lifted out of ``reasoning_content``. An item of another
    source — a chain leaked in ``<think>`` tags, the marker that stands for
    encrypted reasoning, an item that predates the source tag — is not this
    endpoint's chain and gives nothing back.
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
    model: str,
    *,
    include_reasoning: bool,
    reasoning_scope: str,
) -> list[dict]:
    """The conversation as this endpoint takes it, for this model.

    The protocol's conservative rule first — no reasoning field and no
    ``is_error`` flag on the wire — for every message. Then, for a model
    that reads its chain, the chain goes back on the assistant turns the
    kernel's replay policy names (:func:`lithe.transports.base.replaying_turns`
    resolves ``include_reasoning`` / ``reasoning_scope`` into indexes), and
    only where the turn has one to give.
    """
    out = openai_chat._chat_outbound(messages)
    if not replays(model):
        return out
    for index in replaying_turns(
        messages, include_reasoning=include_reasoning,
        reasoning_scope=reasoning_scope,
    ):
        chain = chain_of(messages[index])
        if chain:
            out[index] = {**out[index], "reasoning_content": chain}
    return out


class DashScopeBeijingTransport:
    """The Beijing region's chat-completions endpoint as one
    :class:`~lithe.transports.base.LLMTransport`.

    The request body is the generic chat frontend's — tools, ``tool_choice``,
    ``max_tokens``, ``temperature``, a top-level ``reasoning_effort``, the
    host's ``extra_body`` under the kernel's fields — with the outbound
    rule above instead of the fallback's, and without the fallback's two
    replays after a 400 (``max_completion_tokens``; a stream without
    ``stream_options``): this endpoint's answers to both are known and
    written in the module doc, so a 400 here is the endpoint's own words
    about what it got, and is raised as that. ``session_id`` and
    ``protocol`` are accepted and unused. Streaming asks for in-stream
    usage, which the endpoint sends.
    """

    def __init__(self) -> None:
        # The protocol frontend's request-body knobs, as it builds them for
        # an endpoint nothing is known about. Its own probes never run on
        # this instance: nothing here calls the method that owns them.
        self._body = ChatCompletionsTransport()._payload_extra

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
        payload_extra = _merge_extra(
            extra_body,
            self._body(tools, tool_choice, max_tokens, temperature, reasoning_effort),
        )
        data = await openai_chat.chat_completion(
            client,
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=outbound(
                messages, model, include_reasoning=include_reasoning,
                reasoning_scope=reasoning_scope,
            ),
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
        requested; the endpoint sends the usage chunk and ``[DONE]``.
        """
        internal = self._body(
            tools, tool_choice, max_tokens, temperature, reasoning_effort
        )
        internal["stream_options"] = {"include_usage": True}
        # aclosing: the client generator owns the HTTP stream; an early
        # close of this one (a cancellation) must close it now.
        async with contextlib.aclosing(openai_chat.iter_chat_completion(
            client,
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=outbound(
                messages, model, include_reasoning=include_reasoning,
                reasoning_scope=reasoning_scope,
            ),
            payload_extra=_merge_extra(extra_body, internal) or None,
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


__all__ = [
    "BASE_URL", "DashScopeBeijingTransport", "REPLAYING_PREFIXES", "chain_of",
    "outbound", "replays",
]
