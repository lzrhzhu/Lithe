"""Protocol-neutral HTTP wire plumbing for model endpoints.

Everything here is shared by *every* wire protocol the kernel speaks —
retry policy (which statuses are retryable, ``Retry-After`` parsing,
equal-jitter backoff), header assembly (the protocol's auth and
content-type, the host's ``default_headers`` over them, and the kernel's
own name as the ``User-Agent`` where nothing else names the request), SSE
frame parsing, and the 400 diagnosis annotation for host-supplied
``extra_body`` fields. The chat client and every transport
(:mod:`lithe.transports`) build on this module, so the transport layer
never depends on a legacy client — the chat client and the transports are
siblings over ``wire``.

No vendor is named here, by rule: what one endpoint does differently from
the protocols is its frontend's business (:mod:`lithe.transports.vendors`),
and a test holds this module to it.

This module is part of the storage-free agent kernel — it depends only
on the standard library and httpx, never on a host application.
"""
from __future__ import annotations

import math
import random
import time
from email.utils import parsedate_to_datetime
from collections.abc import AsyncIterator
from typing import Any, cast
from urllib.parse import urlsplit

import httpx

# Statuses worth retrying: the same request might succeed later. Every other
# 4xx (401 bad key, 404 wrong model, 400 bad payload, ...) is fatal — retrying
# cannot fix it, so callers fail fast instead of burning the attempt budget.
_RETRYABLE_STATUS = frozenset({408, 425, 429}).union(range(500, 600))

# Upper bound on an honored ``Retry-After``: one header must not park a call
# for an hour (or forever, for an ``inf``) inside the retry loop, where only
# cancellation would break the sleep.
_RETRY_AFTER_CAP = 60.0


def _retryable_status(code: int) -> bool:
    return code in _RETRYABLE_STATUS


def _retry_after(resp: httpx.Response) -> float | None:
    """Parse a ``Retry-After`` header (delay-seconds or HTTP-date) into a
    delay in seconds; ``None`` when absent or unparseable. Clamped to
    ``[0, _RETRY_AFTER_CAP]``; a non-finite value counts as unparseable."""
    val = resp.headers.get("Retry-After")
    if not val:
        return None
    try:
        delay = float(val)
    except ValueError:
        pass
    else:
        if math.isfinite(delay):
            return min(max(0.0, delay), _RETRY_AFTER_CAP)
        return None
    try:
        when = parsedate_to_datetime(val)
        return min(max(0.0, when.timestamp() - time.time()), _RETRY_AFTER_CAP)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# The name httpx gives every client that was given none: what goes on the
# wire as ``User-Agent`` where neither the kernel's nor a host's replaces it.
_HTTPX_OWN_NAME = f"python-httpx/{httpx.__version__}"


def _has(headers: Any, name: str) -> bool:
    return any(str(key).lower() == name.lower() for key in headers)


def user_agent() -> str:
    """The kernel's name on the wire: ``lithe/<version>``."""
    from lithe import __version__  # at call time: lithe imports this module

    return f"lithe/{__version__}"


def _names_itself(client: Any) -> bool:
    """Whether *client*'s own headers carry a ``User-Agent`` that is not
    httpx's stock one."""
    own = getattr(client, "headers", None)
    items = getattr(own, "items", None)
    if items is None:
        return False
    return any(str(key).lower() == "user-agent" and value != _HTTPX_OWN_NAME
               for key, value in items())


def name_request(headers: dict, client: Any = None) -> dict:
    """*headers*, with the kernel's ``User-Agent`` (:func:`user_agent`) where
    nothing else names the request — the same dict, changed in place.

    The host's word wins, whichever way it was said. A ``User-Agent``
    already in *headers* — the host's ``default_headers``, in any spelling
    of the name — is left as it is. So is a client whose own headers carry
    one that is not httpx's stock ``python-httpx/<version>``: a host that
    configured the client it injects to introduce itself has spoken too.
    Only where that stock name would have gone out does the kernel's
    replace it — one header, never two.
    """
    if not _has(headers, "User-Agent") and not _names_itself(client):
        headers["User-Agent"] = user_agent()
    return headers


def bearer_headers(api_key: str, extra: dict | None = None,
                   client: Any = None) -> dict:
    """Standard ``Authorization: Bearer`` + JSON content-type header.

    ``extra`` (e.g. ``LLMConfig.default_headers``) is merged on top, so a
    host can add gateway-specific headers (attribution headers, an
    organization id, a session id, ...) or override the defaults. The
    kernel's ``User-Agent`` is put on where nothing else names the request
    (:func:`name_request`); *client* is the one the request goes through,
    that a client the host configured to introduce itself is recognised.
    """
    headers = {"Authorization": f"Bearer {api_key}",
               "Content-Type": "application/json"}
    if extra:
        headers.update(extra)
    return name_request(headers, client)


# How much of a gateway error body rides an error message: enough for
# "Incorrect API key provided" / "insufficient_quota" / "The model `x` does
# not exist", never a stack trace's worth of JSON.
_ERROR_BODY_CAP = 200


def safe_url(url: Any) -> str:
    """``scheme://host/path`` of *url* — no query string, no userinfo.

    Gateways that take the key as ``?key=`` (some providers' compatibility
    modes, many self-hosted routers) would otherwise see it reproduced in
    every log line, error event and stored ``run_final`` row that quotes
    the URL.
    """
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return ""
    host = parts.hostname or ""
    if parts.port:
        host += f":{parts.port}"
    return f"{parts.scheme}://{host}{parts.path}" if host else ""


def http_error(resp: httpx.Response, *, detail: str = "") -> httpx.HTTPStatusError:
    """An :class:`httpx.HTTPStatusError` that says what the gateway said.

    httpx's own message is ``"Client error '401 Unauthorized' for url: …"``
    — status and URL only, so a bad key, an exhausted quota and a missing
    model were indistinguishable in every error event and store row. The
    body (capped, folded to one line) is the message here; the URL is the
    query-free :func:`safe_url` form.
    """
    status = resp.status_code
    if not detail:
        try:
            detail = " ".join((resp.text or "").split())[:_ERROR_BODY_CAP]
        except Exception:  # noqa: BLE001 — unreadable body: status still says something
            detail = ""
    where = safe_url(getattr(getattr(resp, "request", None), "url", ""))
    label = f"HTTP {status}"
    if 300 <= status < 400:
        target = resp.headers.get("Location", "")
        label = (f"HTTP {status} redirect to {safe_url(target) or 'another URL'}"
                 if target else f"HTTP {status} redirect")
        detail = detail or "base_url 重定向到别的地址；请把 base_url 设为最终地址（为保护 API key 不跟随重定向）"
    message = f"{label}: {detail}" if detail else label
    if where:
        message += f" [{where}]"
    return httpx.HTTPStatusError(
        message, request=cast(httpx.Request, getattr(resp, "request", None)),
        response=resp)


def raise_for_status(resp: httpx.Response) -> None:
    """``resp.raise_for_status()`` with a diagnosable error (see
    :func:`http_error`); a no-op for a 2xx."""
    if 200 <= resp.status_code < 300:
        return
    raise http_error(resp)


def extra_body_hint(extra_body: dict | None) -> str | None:
    """Diagnosis hint for a 400 that may stem from host-supplied body fields.

    Strict gateways reject unknown request arguments with a 400; lenient
    ones silently ignore them. When a request
    carried ``LLMConfig.extra_body`` fields and came back 400, point at them
    — the alternative is a generic "bad request" that hides the one knob the
    host actually controls. ``None`` when there is nothing to point at.
    """
    if not extra_body:
        return None
    keys = ", ".join(sorted(map(str, extra_body)))
    return (f"请求携带了 LLMConfig.extra_body 字段（{keys}）。"
            f"严格的网关会拒绝不认识的参数（部分官方端点即如此）；"
            f"请确认该端点支持这些字段，或移除后再试")


def _annotate_extra_body(exc: Exception, extra_body: dict | None) -> Exception:
    """Attach :func:`extra_body_hint` to a 400 before it propagates.

    Returns the exception unchanged for any other status / empty extra_body.
    The hint rides both the message (logs, ``log.warning``) and a
    ``lithe_hint`` attribute (the runtime appends it to the run's error
    event), and the response body's first 200 chars are folded into the
    message when cheaply available — a strict gateway's 400 names the
    offending argument there.
    """
    hint = extra_body_hint(extra_body)
    if hint is None or not isinstance(exc, httpx.HTTPStatusError) \
            or exc.response.status_code != 400:
        return exc
    try:
        body = (exc.response.text or "").strip()[:200]
    except Exception:  # noqa: BLE001 — body may be unreadable; hint suffices
        body = ""
    message = f"{exc}"
    if body and body not in message:
        message = f"{message}：{body}"
    annotated = httpx.HTTPStatusError(
        f"{message}；{hint}", request=exc.request, response=exc.response)
    # dynamic attribute: the runtime reads it back via getattr (loop.py)
    annotated.lithe_hint = hint  # type: ignore[attr-defined]
    return annotated


def _jitter(base: float) -> float:
    """Equal-jitter backoff: a sleep of ``base`` scaled by a random factor in
    ``[0.5, 1.5)``, so concurrent callers (e.g. many translation chunks hitting
    a 429 together) don't all retry in lockstep and worsen the rate limit."""
    return base * random.uniform(0.5, 1.5)


async def iter_sse_lines(resp) -> AsyncIterator[tuple[str | None, str]]:
    """Incremental SSE parser over a streaming httpx response.

    Yields ``(event, data)`` per SSE frame: ``event`` is the server's
    ``event:`` name when present (``None`` otherwise), ``data`` the joined
    ``data:`` payload. Frames are dispatched on blank lines per the SSE
    framing, so multi-``data:`` events and streamed bodies both work.
    """
    event: str | None = None
    data: list[str] = []
    async for line in resp.aiter_lines():
        if line == "":
            if data:
                yield event, "\n".join(data)
            event, data = None, []
            continue
        if line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data.append(line[len("data:"):].strip())
    if data:
        yield event, "\n".join(data)
