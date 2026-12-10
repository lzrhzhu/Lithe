"""LLM transports: protocol-agnostic model calls.

The runtime drives the model via an :class:`LLMTransport`
(:mod:`lithe.transports.base`), which sends one request and returns a
*unified* shape ``{content, tool_calls, usage}`` — so the runtime never
branches on chat-completions vs responses wire formats.

Inside, the package is three layers, the way a compiler is: frontends that
know one vendor, codecs that know one protocol, and wire plumbing that
knows neither.

- **Codecs** (:mod:`lithe.transports.codecs`) — the pure translation
  between the kernel's chat-shaped messages and each wire format, written
  to the protocol's own specification: dict in, dict out, no I/O, no
  configuration, no vendor knowledge.
- **Frontends** — one :class:`LLMTransport` per endpoint, built on the
  codecs. The three protocol modules are the frontends for their makers'
  endpoints:

  - :class:`ChatCompletionsTransport` (:mod:`lithe.transports.openai_chat`)
    — ``/chat/completions``: the default, and the generic *fallback* for an
    endpoint nothing is known about (it probes a 400's own words for the
     known alternative spellings). The module also carries the one-shot
     :func:`~lithe.transports.openai_chat.chat_completion` client that
     chat-completions is spoken through, by the vendor frontends of that
     protocol and by the perception bundles' calls alike.
  - :class:`ResponsesTransport` (:mod:`lithe.transports.openai_responses`) —
    ``Responses API`` (``/responses``), the 2025 standard that supersedes
    chat completions.
  - :class:`MessagesTransport` (:mod:`lithe.transports.anthropic`) —
    ``Messages API`` (``/messages``), with thinking-block replay and
    prompt-cache breakpoints.

  Every other vendor is a module in :mod:`lithe.transports.vendors`, and
  that module is the vendor's *whole* difference from the plain protocol;
  no vendor module imports another, and no vendor name appears in a codec
  or in the wire (two tests hold both rules).
- **Wire** (:mod:`lithe.wire`) — retry, ``Retry-After``, headers, SSE
  framing, the 400 diagnosis: shared by every frontend, neutral to all.

A host picks a frontend via ``LLMConfig(transport="chat" | "responses" |
"messages" | <vendor name>)`` or passes a custom :class:`LLMTransport`.
``lithe`` stays storage-/host-agnostic — these are wire protocols and
endpoint dialects, not host specifics: a provider preset's ``transport``
field names the frontend, and its model entries say what is true of one
model on that endpoint, ``LLMConfig.protocol`` among it.

This package was a single ``lithe/transports.py`` module until 0.1.9; every
name importable from it back then is still importable from ``lithe.transports``
(the per-protocol modules carry the implementation — or re-export it from
the codec it moved to —, this ``__init__`` the compatibility surface and the
factory).
"""
from __future__ import annotations

import contextlib
import inspect
from collections.abc import AsyncIterator
from typing import Any

from lithe.transports.anthropic import (  # noqa: F401
    _ANTHROPIC_VERSION, _EFFORT_THINKING_BUDGETS, _EPHEMERAL, _EPHEMERAL_1H,
    _MESSAGES_DEFAULT_MAX_TOKENS, _STOP_REASON_MAP, _blocks_to_result,
    _image_source, _messages_to_anthropic, _parse_anthropic, _post_messages,
    _tool_choice_to_anthropic, _tool_input, _tools_to_anthropic, _user_blocks,
    MessagesTransport, anthropic_headers,
)
from lithe.transports.base import (  # noqa: F401
    LLMTransport, TransportResult, _flatten_text, _merge_extra, _to_int,
    norm_finish_reason, norm_usage,
)
from lithe.transports.openai_chat import (  # noqa: F401
    ChatCompletionsTransport, _THINK_BLOCK_RE, _chat_outbound,
    _chat_reasoning_items,
)
from lithe.transports.openai_responses import (  # noqa: F401
    ResponsesTransport, _content_blocks, _convert_tool_choice, _convert_tools,
    _messages_to_input, _parse_output, _post_responses,
)
from lithe.transports.vendors import FRONTENDS, frontend_names

_BUILTIN = {
    "chat": ChatCompletionsTransport,
    "responses": ResponsesTransport,
    "messages": MessagesTransport,
}

# Keyword arguments a host's transport predates: when its ``complete`` /
# ``complete_stream`` take neither the keyword nor ``**kwargs``, the shim
# below drops it on the way in, and the old host needs no change.
_GROWN_KEYWORDS = ("session_id", "protocol")


def _takes_keyword(fn: Any, name: str) -> bool:
    """Whether callable *fn* accepts a keyword argument *name*, named or
    through ``**kwargs``. A signature that cannot be read is taken not to:
    dropping a keyword an old transport never knew is always safe, sending
    one it cannot absorb is a ``TypeError`` in the middle of a run."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    for param in params.values():
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
        if (param.name == name and param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        )):
            return True
    return False


def _drops_grown(fn: Any) -> frozenset[str]:
    """The grown keywords callable *fn* cannot take."""
    return frozenset(name for name in _GROWN_KEYWORDS if not _takes_keyword(fn, name))


async def _call_without(
    inner: Any, client: Any, kw: dict, drop: frozenset[str]
) -> TransportResult:
    for name in drop:
        kw.pop(name, None)
    result: TransportResult = await inner(client, **kw)
    return result


class _LegacyTransport:
    """A host transport written before the protocol grew a keyword argument,
    called the way it was written.

    :func:`make_transport` hands the runtime one of these when a custom
    transport's ``complete`` / ``complete_stream`` take neither a keyword
    the protocol has grown (``session_id``, ``protocol``; the list is
    :data:`_GROWN_KEYWORDS`) nor ``**kwargs``: each keyword it cannot take
    is dropped on its way in and everything else is forwarded untouched, so
    the old host needs no change for a parameter it never heard of. A
    transport that accepts the keyword — or ``**kwargs`` — is never wrapped
    and sees it.

    Anything not defined here resolves on the wrapped transport, so a host
    reading its own attributes off ``runtime.transport`` still can, and a
    transport without ``complete_stream`` still reads as without one.
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._drop = {
            name: _drops_grown(getattr(inner, name))
            for name in ("complete", "complete_stream")
            if callable(getattr(inner, name, None))
        }

    async def complete(self, client: Any, **kw: Any) -> TransportResult:
        return await _call_without(
            self._inner.complete, client, kw, self._drop.get("complete", frozenset()))

    def __getattr__(self, name: str) -> Any:
        # Only reached for what this class does not define: everything else
        # resolves on the wrapped transport, so a host reading its own
        # attributes off ``runtime.transport`` still can, and a transport
        # without ``complete_stream`` still reads as without one. Dunder
        # lookups (copying, pickling, class checks) are this shim's own.
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        inner = self.__dict__.get("_inner")
        if inner is None:
            raise AttributeError(name)
        attr = getattr(inner, name)
        drop = self.__dict__.get("_drop", {}).get("complete_stream", frozenset())
        if name == "complete_stream" and drop:
            async def relayed(client: Any, **kw: Any) -> AsyncIterator[dict]:
                for keyword in drop:
                    kw.pop(keyword, None)
                # aclosing, right here: the legacy generator owns the HTTP
                # stream, and an early close of this one (a cancellation)
                # must close it now, in the same task. Delegating the loop
                # to a helper generator would leave that helper to the
                # event loop's finalizer — one turn too late.
                async with contextlib.aclosing(attr(client, **kw)) as parts:
                    async for part in parts:
                        yield part

            return relayed
        return attr


def make_transport(spec: str | LLMTransport) -> LLMTransport:
    """Resolve a transport spec → a transport instance.

    A name is looked up among the three protocol names (``"chat"`` /
    ``"responses"`` / ``"messages"``), then among the registered vendor
    frontends (:data:`lithe.transports.vendors.FRONTENDS`); an unknown name
    raises :class:`ValueError` naming every accepted one.

    An :class:`LLMTransport` instance — a host's own transport — is
    returned as-is, with one exception made for older hosts: a transport
    whose methods take neither ``session_id`` nor ``protocol`` nor
    ``**kwargs`` comes back wrapped in :class:`_LegacyTransport`, which
    drops each keyword it cannot take on the way in. The protocol grew
    those parameters; a host that never heard of them must not be made to
    fail with a ``TypeError`` mid-run for that.
    """
    if isinstance(spec, str):
        cls = _BUILTIN.get(spec)
        if cls is None:
            factory = FRONTENDS.get(spec)
            if factory is None:
                names = [*(repr(k) for k in _BUILTIN),
                         *(repr(n) for n in frontend_names())]
                raise ValueError(
                    f"unknown transport: {spec!r} (use {' or '.join(names)})"
                )
            return factory()
        return cls()  # type: ignore[return-value]
    if isinstance(spec, type):
        return spec  # not an instance: nothing to adapt, as before
    if any(_drops_grown(getattr(spec, name))
           for name in ("complete", "complete_stream")
           if callable(getattr(spec, name, None))):
        return _LegacyTransport(spec)
    return spec


__all__ = [
    "ChatCompletionsTransport",
    "LLMTransport",
    "MessagesTransport",
    "ResponsesTransport",
    "TransportResult",
    "make_transport",
]
