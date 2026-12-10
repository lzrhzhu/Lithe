"""OpenCode Go's gateway: the three wire protocols behind one address, one
key and one session header.

What OpenCode Go adds to the protocols is all this file is:

- **Address.** The Go subscription's root,
  ``https://opencode.ai/inference/go``, with the protocol's path under it:
  ``/openai/v1/chat/completions``, ``/openai/v1/responses`` and
  ``/anthropic/v1/messages``. (The pay-as-you-go root,
  ``https://opencode.ai/inference``, is the same gateway under another
  address and publishes the same paths in its catalog; the one thing checked
  there is the 402 it gives a Go key.)
- **Auth.** ``Authorization: Bearer`` on every path, the Messages path
  included. (The Messages protocol's own ``x-api-key`` is accepted there
  too; when a Bearer is present it is the Bearer that is checked.)
- **Session.** ``x-opencode-session``, a stable id for the conversation. Go
  refuses a request without one outright — HTTP 400 ``MissingSessionID`` on
  all three paths, an empty value counting as missing — and on the chat
  path it is what the prompt cache is keyed by: a 33k-token prefix sent
  again under the same session read 33792 tokens from the cache, and under
  a new session read none. (The Messages path's explicit ``cache_control``
  cache is not parted that way: the same block was read under a new session
  too.) Any non-empty string is taken; the ``ses_`` prefix the
  documentation shows is not required. The value is the kernel's
  ``LLMConfig.session_id`` (a run's id when the host set none); a host that
  wants cache hits across runs puts one in ``AgentContext.extra["session_id"]``.
- **Which path a model takes.** The gateway answers every text model on
  every API, translating between them, but each model has one it is native
  to. This frontend sends ``claude-*`` to Messages and ``gpt-*`` to
  Responses — the two families on which the documented endpoint table and
  the live model catalog agree, on both roots — and everything else to
  chat-completions, which every model accepts. (The catalog is not
  consistent for other families from one root to the other — a Qwen or
  MiniMax model is native to one API on one root and to another on the
  other — so no rule is made up for them here; the ``opencode_go`` preset
  says it per model for the Go root instead, from Go's own catalog.)
  A protocol named for the call — ``LLMConfig.protocol``, the platform
  preset's entry for the model or the host's own word — decides next, and
  a ``base_url`` that already names a protocol's root pins that protocol
  over both.

Two more things are the gateway's and live here: the client's name (OpenCode
asks clients to identify themselves; a ``User-Agent`` is sent unless the
host's ``default_headers`` already carries one), and nothing else. Every
request body is the protocol's own, built by the protocol's own frontend,
which this frontend calls: composition, not inheritance — a change to how
the chat or Messages wire is spoken reaches this gateway the way it reaches
the protocol's own endpoint, and nothing else does.

Checked against the live endpoint on 2026-12-08 and 2026-12-09 (Go root;
models ``deepseek-v4.1-flash``, ``qwen3.8-flash``, ``minimax-m3``,
``claude-haiku-5-5``, ``gpt-6-luna``) with ``examples/verify_vendors.py``,
whose OpenCode Go checks are the record of each item:

- all three paths answer with the protocol's own shapes, plain and streamed;
- replaying reasoning is accepted and not required on any of them — so the
  protocol frontends' own outbound rules stand (chat strips it, Responses
  and Messages replay it within the tool loop);
- a real multi-turn tool loop through the kernel, ``transport="opencode_go"``,
  completes on all three paths, plain and streamed, with the run's id in
  the session header;
- the catalog's ``claude-*`` is native to Messages and its text ``gpt-*`` to
  Responses, on both roots, which is the model table above;
- ``usage`` carries what the request cost (``cost``, ``0`` inside Go's
  allowance) beside the protocol's token fields, and the kernel reads it
  as the gateway-reported cost;
- the pay-as-you-go root asked with a Go key is HTTP 402 with a message
  saying so, and a free-tier model from outside OpenCode is refused — both
  arrive as the gateway's own words through the kernel's error diagnostics.

Checked again on 2026-12-10 (Go root; every text model the catalog lists
and the account could call — 26 of the 31, the other five being contributor
and free tiers the gateway refused: HTTP 403 by region, 400 for a privacy
setting the console asks for first). What was asked of each model is its
entry in :mod:`lithe.bundles.providers`; the facts behind the entries:

- each model answered on the path its entry names — the catalog's own
  native API, which for seven models is not the path the table above would
  pick (Qwen and MiniMax M3 are native to Messages, Grok and Subq Savant to
  Responses) — with the catalog's output limit as the request's limit, and
  a real tool loop through the kernel completed on each of those seven,
  plain and streamed;
- above its output limit what refuses is the upstream: Claude names 128000
  as its maximum, the others asked did not refuse twice their limit, and
  grok-4.7 and qwen3.7-plus take no notice of any limit at all;
- most models think by default; the levels each takes and the spelling that
  switches thinking off are in the entries, each asked of its model. Five
  thought through every spelling tried (glm-5.4's upstream says so in its
  own 400), and two do not think unless asked;
- a solid red square was named on every path; one model (longcat-2.5) named
  four of four wrong, so its entry declares no image input;
- a one-page PDF was read on all three paths, each in the block its
  protocol has for it: the gateway has no files upload (404), refuses an
  uploaded file's id, and not every model takes a document block;
- the catalog's ``gemini-4-argon`` is native to none of the three APIs and
  answered on chat-completions;
- ``usage`` carries the gateway's own count of a reply's reasoning tokens
  on every path (``usage.opencode.tokens.reasoning``), which sees none of
  Qwen's thinking on the Messages path — the thinking blocks in the body
  are what tell there.

What was not checked: any model the account was refused, the pay-as-you-go
root's own behavior beyond that 402, audio and video input, and documents
on the models whose entry names no document dialect. That is why this
frontend, its preset and its ``transport`` name all say Go: none of them
claims more than was checked.
"""
from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

from lithe.transports.anthropic import MessagesTransport
from lithe.transports.base import TransportResult
from lithe.transports.openai_chat import ChatCompletionsTransport
from lithe.transports.openai_responses import ResponsesTransport

# The Go subscription's root: the address this frontend was checked against
# and the ``opencode_go`` preset's default.
BASE_URL = "https://opencode.ai/inference/go"

SESSION_HEADER = "x-opencode-session"

# protocol → what follows the root on that protocol's path. The chat and
# Messages roots are what their frontends take as ``base_url`` (each appends
# its own endpoint); the Responses frontend posts to the full endpoint.
_PATHS: dict[str, str] = {
    "chat": "/openai/v1",
    "responses": "/openai/v1/responses",
    "messages": "/anthropic/v1",
}

# Model id prefix → the API the model is native to (see the module doc).
_NATIVE_API: tuple[tuple[str, str], ...] = (
    ("claude-", "messages"),
    ("gpt-", "responses"),
)
_DEFAULT_API = "chat"


def native_api(model: str) -> str:
    """The protocol path a model is sent to when the address does not say."""
    for prefix, api in _NATIVE_API:
        if model.startswith(prefix):
            return api
    return _DEFAULT_API


def route(base_url: str, model: str,
          protocol: str | None = None) -> tuple[str, str]:
    """``(protocol, base_url for that protocol's frontend)``.

    The root is ``base_url`` as the host gave it (the Go subscription's,
    ``BASE_URL``, unless another is named) and the protocol's path is
    appended. Three things may say which protocol, the first to speak
    winning: an address that already ends in a protocol's path — the roots
    the model catalog publishes; the protocol named for the model
    (``LLMConfig.protocol``); and, for a model neither says anything about,
    the path it is native to. A protocol the gateway does not serve is
    refused by name.
    """
    root = base_url.rstrip("/")
    # longest path first: ``/openai/v1/responses`` ends with ``/openai/v1``
    for api in ("responses", "chat", "messages"):
        if root.endswith(_PATHS[api]):
            return api, root
    api = protocol or native_api(model)
    if api not in _PATHS:
        raise ValueError(
            f"unknown protocol: {protocol!r} (use 'chat', 'responses' or 'messages')")
    return api, root + _PATHS[api]


def _has(headers: dict, name: str) -> bool:
    return any(key.lower() == name.lower() for key in headers)


def _user_agent() -> str:
    from lithe import __version__  # at call time: lithe imports this package

    return f"lithe/{__version__}"


class OpenCodeGoTransport:
    """The OpenCode Go gateway as one :class:`~lithe.transports.base.LLMTransport`.

    ``base_url`` is the Go subscription's root; ``api_key`` the Console key;
    the session id arrives as ``session_id`` and goes out as
    ``x-opencode-session``. With no session id no header is sent: Go then
    answers 400 ``MissingSessionID``, which is the gateway's own explanation
    rather than a guess made here. The protocol a call names arrives as
    ``protocol`` and is spent here, on the choice of path. Every other
    argument is handed to the protocol's frontend unchanged.
    """

    def __init__(self) -> None:
        # One instance each, so their own memories (what this gateway
        # rejected once) carry across this frontend's calls.
        self._frontends: dict[str, Any] = {
            "chat": ChatCompletionsTransport(),
            "responses": ResponsesTransport(),
            "messages": MessagesTransport(),
        }

    def _routed(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        extra_headers: dict | None = None,
        session_id: str | None = None,
        protocol: str | None = None,
        **rest: Any,
    ) -> tuple[Any, dict]:
        """The protocol frontend this call goes to, and the call to make on it."""
        api, url = route(base_url, model, protocol)
        headers = {
            key: value for key, value in (extra_headers or {}).items()
            if key.lower() != SESSION_HEADER
        }
        if api == "messages" and not _has(headers, "Authorization"):
            # The Messages frontend authenticates with the protocol's own
            # x-api-key; OpenCode documents Bearer on every path, so that is
            # sent too (both together are accepted; the Bearer is the one checked).
            headers["Authorization"] = f"Bearer {api_key}"
        if not _has(headers, "User-Agent"):
            headers["User-Agent"] = _user_agent()
        if session_id:
            # the run's value over any static one a host put in its headers
            headers[SESSION_HEADER] = session_id
        call = {
            **rest,
            "base_url": url,
            "api_key": api_key,
            "model": model,
            "extra_headers": headers,
        }
        return self._frontends[api], call

    async def complete(self, client: Any, **kw: Any) -> TransportResult:
        frontend, call = self._routed(**kw)
        result: TransportResult = await frontend.complete(client, **call)
        return result

    async def complete_stream(self, client: Any, **kw: Any) -> AsyncIterator[dict]:
        frontend, call = self._routed(**kw)
        # aclosing: the protocol's generator owns the HTTP stream; an early
        # close of this one (a cancellation) must close it now.
        async with contextlib.aclosing(frontend.complete_stream(client, **call)) as stream:
            async for part in stream:
                yield part
