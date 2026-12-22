"""MCP bundle: bridge external MCP (Model Context Protocol) servers into a
lithe ``ToolRegistry``.

A host declares servers, the manager keeps each server session alive across
registry rebuilds (registries are cheap and per-turn in most hosts; an MCP
subprocess / HTTP session is not), and ``attach`` translates the server's
``tools/list`` into ``ToolSpec`` entries whose handlers call ``tools/call``.
This gives any lithe host one-call access to the growing ecosystem of MCP
servers (vision analysis, web search, databases, ...).

Two transports, chosen per server by config:
  - stdio (``command`` given): spawn a local subprocess and speak
    newline-delimited JSON-RPC 2.0 over its stdin/stdout. Self-contained
    client — stdlib only.
  - streamable-http (``url`` given): POST JSON-RPC to a remote MCP endpoint;
    responses come back as ``application/json`` or an SSE stream
    (``text/event-stream``). The server-assigned ``Mcp-Session-Id`` header
    (returned on initialize, when the server uses sessions) is echoed on
    subsequent requests and DELETEd on close. Auth headers (``headers``)
    stay host-side and are never logged.

A tool bridge needs three calls (``initialize`` handshake, ``tools/list``,
``tools/call``); the opt-in resource / prompt bridge below adds the
``resources/*`` and ``prompts/*`` methods.

Mapping rules:
  - tool name      -> ``{prefix}{tool}`` (default prefix ``{server}__``) so
                       servers never collide with host tools or each other;
                       colliding names are skipped with a warning, never raised.
  - inputSchema    -> ``ToolSpec.parameters`` verbatim (both JSON Schema).
  - annotations    -> ``readOnlyHint`` maps to ``ToolCategory.READ``; tools
                       without it fall back to ``default_category`` (WRITE by
                       default — fail-safe for read-only agent modes).
  - result content -> text items joined; ``isError`` maps to ``ok=False``.
  - undo           -> MCP tools carry no reverters (not undoable).

Resources and prompts are opt-in (``resources=True`` / ``prompts=True`` on the
config) and bridged as READ tools — ``list_resources`` / ``read_resource`` /
``list_prompts`` / ``get_prompt`` — and only when the server's ``initialize``
result advertises the capability. Off by default: an existing host's tool
list must not grow by itself because a server started offering resources.

OAuth is opt-in too (``oauth=True`` on a streamable-http config) and follows
the MCP Authorization specification (protocol 2025-06-18): a stored token
rides on every request as a Bearer header, and a 401 triggers — under one
lock per server, so parallel calls never open two browsers — a refresh when
a refresh token is stored, else discovery of the authorization server
(protected-resource metadata, then authorization-server metadata), dynamic
client registration unless a client is pre-registered, an
authorization-code + PKCE flow whose code an ``Authorizer`` obtains from the
user, and one retry of the request that was refused. A failed authorization
is not asked for again for a minute: the calls of that minute fail with its
error instead of waiting out the authorizer's timeout each. Tokens live in a
``TokenStore`` — in memory by default, so the user signs in once per
process; a host that persists the store signs in once. The flow was written
from the specification and tested step by step against fakes, not against a
live authorization server.

Optional bundle — the core engine never imports this.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
import webbrowser
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Protocol, cast
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import httpx

from lithe import __version__
from lithe.tools import ToolCategory, ToolRegistry, ToolResult, ToolSpec

log = logging.getLogger("lithe.mcp")

DEFAULT_PROTOCOL_VERSION = "2025-06-18"
_CLIENT_INFO = {"name": "lithe-mcp", "version": __version__}

# Parent-process vars safe to forward to a spawned MCP server when
# ``inherit_env=None`` (the default): pure runtime config, never secrets —
# the same allow-list policy the sandbox bundle uses. ``inherit_env=True``
# forwards all of os.environ (legacy behavior); ``False`` forwards none.
_SAFE_ENV_NAMES = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "HOME", "TMPDIR")
_WINDOWS_SAFE_ENV_NAMES = (
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP",
    "OS", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
)


@dataclass
class MCPServerConfig:
    """One MCP server declaration: stdio (``command``) or streamable-http
    (``url``); exactly one of the two must be set.

    stdio: ``command`` is argv, e.g. ``["npx", "-y", "@z_ai/mcp-server"]``;
    ``env`` carries server secrets (API keys) and is merged over
    ``os.environ`` for the subprocess only. http: ``url`` is the MCP endpoint
    (e.g. ``https://open.bigmodel.cn/api/mcp/web_search_prime/mcp``) and
    ``headers`` carries auth (``{"Authorization": "Bearer ..."}``) plus any
    extra headers; both are sent verbatim and never logged.

    ``tool_allowlist``/``tool_blocklist`` filter by the server-side
    (unprefixed) tool name; ``None`` allowlist means all tools.

    ``resources``/``prompts`` opt in to the resource / prompt bridge (READ
    tools, see the module docstring). ``oauth`` opts a streamable-http
    server into the MCP Authorization flow; ``oauth_scopes`` is the
    space-delimited scope string to request (``None``: whatever the
    authorization server grants by default). ``oauth_client_id`` /
    ``oauth_client_secret`` / ``oauth_redirect_uri`` describe a
    pre-registered client — a confidential client always needs them; a
    public client can leave them out and be registered dynamically at the
    first 401.
    """

    name: str
    command: list[str] | None = None
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    protocol_version: str = DEFAULT_PROTOCOL_VERSION
    timeout: float = 60.0
    startup_timeout: float = 30.0
    prefix: str | None = None
    tool_allowlist: frozenset[str] | None = None
    tool_blocklist: frozenset[str] = frozenset()
    default_category: ToolCategory = ToolCategory.WRITE
    # None: forward only the safe allow-list (PATH/locale/HOME/…) plus `env`;
    # True: forward all of os.environ plus `env` (legacy behavior); False:
    # forward only `env`. Secrets in os.environ never reach the subprocess
    # unless a host explicitly opts in with True.
    inherit_env: bool | None = None
    resources: bool = False
    prompts: bool = False
    oauth: bool = False
    oauth_scopes: str | None = None
    oauth_client_id: str | None = None
    oauth_client_secret: str | None = None
    oauth_redirect_uri: str | None = None

    def tool_prefix(self) -> str:
        return self.prefix if self.prefix is not None else f"{self.name}__"

    def __post_init__(self) -> None:
        if isinstance(self.command, str):
            self.command = self.command.split()
        if bool(self.command) == bool(self.url):
            raise ValueError(
                f"MCP 服务器 {self.name} 需要且仅需要 command(stdio) 或 url(http) 之一")
        if self.oauth and not self.url:
            # OAuth protects an HTTP endpoint; a stdio server is a local
            # process whose access control is the OS, and the 401 that would
            # trigger the flow can never arrive.
            raise ValueError(f"MCP 服务器 {self.name} 的 oauth 仅适用于 url(http) 传输")

    @classmethod
    def from_dict(cls, data: dict) -> MCPServerConfig:
        """Build from a plain dict (env/config-file friendly).

        Required: ``name`` + (``command`` xor ``url``). A string ``command``
        is split on spaces. ``tool_allowlist``/``tool_blocklist`` accept
        lists; ``default_category`` accepts the enum value string
        ("read"/"write"/"meta").
        """
        command = data.get("command")
        if isinstance(command, str):
            command = command.split()
        allow = data.get("tool_allowlist")
        category = data.get("default_category", ToolCategory.WRITE)
        inherit_env = data.get("inherit_env")
        return cls(
            name=data["name"],
            command=list(command) if command else None,
            env=dict(data.get("env") or {}),
            cwd=data.get("cwd"),
            url=data.get("url"),
            headers=dict(data.get("headers") or {}),
            protocol_version=data.get("protocol_version", DEFAULT_PROTOCOL_VERSION),
            timeout=float(data.get("timeout", 60.0)),
            startup_timeout=float(data.get("startup_timeout", 30.0)),
            prefix=data.get("prefix"),
            tool_allowlist=frozenset(allow) if allow is not None else None,
            tool_blocklist=frozenset(data.get("tool_blocklist") or ()),
            default_category=ToolCategory(category),
            inherit_env=None if inherit_env is None else bool(inherit_env),
            resources=bool(data.get("resources", False)),
            prompts=bool(data.get("prompts", False)),
            oauth=bool(data.get("oauth", False)),
            oauth_scopes=data.get("oauth_scopes"),
            oauth_client_id=data.get("oauth_client_id"),
            oauth_client_secret=data.get("oauth_client_secret"),
            oauth_redirect_uri=data.get("oauth_redirect_uri"),
        )


def parse_servers(spec: str | list | dict) -> list[MCPServerConfig]:
    """Parse server declarations from JSON text (list of specs, or a
    ``{name: spec}`` mapping) into configs. Unknown shapes raise ValueError."""
    if isinstance(spec, str):
        spec = json.loads(spec) if spec.strip() else []
    if isinstance(spec, dict):
        for key, value in spec.items():
            if not isinstance(value, dict):
                # Never embed the raw value: a config mistake then leaks the
                # whole server spec (url with credentials, env with API keys)
                # into an exception that ends up in logs.
                raise ValueError(
                    f"MCP_SERVERS 对象形式的值必须是配置对象：{key} -> "
                    f"{type(value).__name__}")
        spec = [{**v, "name": k} for k, v in spec.items()]
    if not isinstance(spec, list):
        raise ValueError(f"MCP_SERVERS 需为 JSON 数组或对象，得到 {type(spec).__name__}")
    return [MCPServerConfig.from_dict(item) for item in spec]


def _log_host(url: str | None) -> str:
    """Just scheme://host[:port] for logs — the URL may carry credentials
    (basic-auth userinfo, query-string API keys) that must never reach a
    log line."""
    if not url:
        return "?"
    try:
        parts = urlsplit(url)
    except ValueError:
        return "?"
    host = parts.hostname
    if not host:
        return url[:32]
    if parts.port:
        host = f"{host}:{parts.port}"
    return f"{parts.scheme}://{host}" if parts.scheme else host


class TokenStore(Protocol):
    """Where a server's OAuth tokens live between calls — and, for a host
    that persists it, between runs.

    ``server`` is the ``MCPServerConfig.name``. The dict holds what the
    authorization server issued (``access_token`` / ``refresh_token`` /
    ``expires_in`` / ``scope`` / ...) plus the ``client_id`` (and a client
    secret, when one exists) the tokens were obtained with, so a later
    refresh needs nothing but this record. The default
    :class:`MemoryTokenStore` forgets everything on exit and sends the user
    through the browser once per process; a host that survives restarts
    should back this Protocol with a store that is safe at rest — the record
    is bearer credentials.
    """

    def get(self, server: str) -> dict | None: ...

    def set(self, server: str, tokens: dict) -> None: ...

    def pop(self, server: str) -> dict | None: ...


class MemoryTokenStore:
    """The default :class:`TokenStore`: process memory and nothing else.
    Hands out copies so a caller cannot mutate the stored record by
    accident."""

    def __init__(self) -> None:
        self._tokens: dict[str, dict] = {}

    def get(self, server: str) -> dict | None:
        tokens = self._tokens.get(server)
        return dict(tokens) if tokens is not None else None

    def set(self, server: str, tokens: dict) -> None:
        self._tokens[server] = dict(tokens)

    def pop(self, server: str) -> dict | None:
        tokens = self._tokens.pop(server, None)
        return dict(tokens) if tokens is not None else None


class Authorizer(Protocol):
    """Gets the user through the authorization page and hands back the code.

    ``url`` is the ready-to-open authorization URL — it already carries the
    ``redirect_uri``, the ``state`` and the PKCE challenge. The returned
    string is the authorization code, or the whole callback URL containing
    it. An implementation MUST refuse a callback whose ``state`` is not the
    one in ``url``: that check is what keeps an injected redirect from
    picking this client's verifier. Raise to report a user who declined or
    gave up; the message is shown to the caller verbatim, so it must not
    carry tokens.
    """

    async def authorize(self, url: str) -> str: ...


_CALLBACK_PATH = "/callback"
_CALLBACK_THREAD = "lithe-mcp-oauth-callback"
# How long, in seconds, a failed authorization is not asked for again: with
# nobody at the machine, every later call to the server would otherwise wait
# out the authorizer's whole timeout, call after call, and a 401 from a
# server whose authorization server is down would start the same failing
# discovery each time. The calls of that while fail with the error the
# flow ended on; the next one after it asks again.
_AUTH_REFUSED_FOR = 60.0
_PAGE = ("<!doctype html><html><head><meta charset=\"utf-8\"><title>{title}"
         "</title></head><body><h2>{title}</h2><p>{text}</p></body></html>")


async def _off_loop(fn: Callable[[], None]) -> None:
    """Run a short blocking cleanup off the event loop. When the loop or its
    executor is already gone (interpreter teardown, a second cancellation), it
    runs inline instead of being skipped: skipping is how a listener thread
    outlives the thing that started it."""
    try:
        await asyncio.to_thread(fn)
    except asyncio.CancelledError:
        fn()
        raise
    except RuntimeError:
        fn()


class _CallbackServer(ThreadingHTTPServer):
    # A thread per connection: a browser pre-opens a second, idle connection
    # next to the real redirect, and a single-threaded listener would sit on
    # that idle socket while the redirect waited for it. ``allow_reuse_address``
    # is SO_REUSEADDR on Windows, where it lets another process bind the very
    # same loopback port — exactly the hijack a loopback redirect must not
    # leave open, so it stays off.
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port: int, owner: LoopbackAuthorizer) -> None:
        super().__init__(("127.0.0.1", port), _CallbackHandler)
        self.owner = owner


class _CallbackHandler(BaseHTTPRequestHandler):
    # Drop a connection that never sends a request (that idle pre-connect)
    # instead of pinning its thread until the browser closes it.
    timeout = 10

    def log_message(self, *args) -> None:
        # The default handler logs the request line, and the request line
        # carries the authorization code.
        pass

    def do_GET(self) -> None:
        owner = cast(_CallbackServer, self.server).owner
        params = parse_qs(urlsplit(self.path).query)
        # The error code ends up in an exception message and on a page, so
        # only an OAuth error code's worth of characters survives the query.
        error = re.sub(r"[^A-Za-z0-9_.\-]", "",
                       (params.get("error") or [""])[0])[:64]
        code = (params.get("code") or [""])[0]
        if error:
            self._page(400, "授权未完成", "授权服务器返回错误，可以关闭此页面。",
                       detail=error)
            owner.deny(error)
        elif code and owner.state_matches((params.get("state") or [""])[0]):
            self._page(200, "授权完成", "可以关闭此页面，回到原来的程序继续。",
                       detail=None)
            owner.resolve(code)
        elif code:
            # Not our redirect (a replay, another tab, a stray request): say
            # so, but keep waiting for the real one.
            self._page(400, "state 不匹配", "请回到发起授权的程序重新开始。",
                       detail=None)
        else:
            self._page(404, "未找到", "此地址只用于接收 OAuth 授权回调。",
                       detail=None)

    def _page(self, status: int, title: str, text: str,
              *, detail: str | None) -> None:
        if detail:
            text = f"{text}（错误码：{html.escape(detail)}）"
        body = _PAGE.format(title=title, text=text).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            # The browser went away mid-response; the outcome is still
            # delivered — the flow must not wait for a page nobody reads.
            pass


def _loopback_port(url: str, current: int) -> int:
    """The port the authorization URL's ``redirect_uri`` names, so that an
    ``oauth_redirect_uri`` pinned by the config is the one actually listened
    on; a URL without a redirect keeps the port already bound."""
    target = (parse_qs(urlsplit(url).query).get("redirect_uri") or [""])[0]
    if not target:
        return current
    try:
        parts = urlsplit(target)
        port = parts.port
    except ValueError:
        port = None
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or port is None:
        raise RuntimeError(
            "LoopbackAuthorizer 只能接收 http://127.0.0.1:<端口>/… 形式的回调地址（"
            f"{_log_host(target)}）：请把 oauth_redirect_uri 改成 loopback 地址，"
            "或改用自定义 authorizer")
    return port


class LoopbackAuthorizer:
    """Default :class:`Authorizer`: a loopback redirect the user's browser hits.

    :attr:`redirect_uri` (``http://127.0.0.1:<port>/callback``) is what the
    flow registers when the config pins no ``oauth_redirect_uri``. The port
    is bound once and kept for the authorizer's lifetime so the redirect URI
    stays what a dynamic registration declared; the serving thread exists
    only while a call is waiting, and is joined on success, error, timeout
    and cancellation alike — a thread left behind would hold the port for
    the rest of the process and answer the next authorization's redirect
    with the previous one's state.

    ``open_browser=False`` only prints the URL (a host with its own UI, or a
    test driving the listener); ``timeout`` bounds the wait for the
    redirect.
    """

    def __init__(self, open_browser: bool = True, timeout: float = 300.0) -> None:
        self.open_browser = open_browser
        self.timeout = timeout
        self._server: _CallbackServer | None = None
        self._thread: threading.Thread | None = None
        self._pending: asyncio.Future[str] | None = None
        self._state = ""
        self._lock = asyncio.Lock()

    @property
    def redirect_uri(self) -> str:
        server = self._ensure_server(
            self._server.server_port if self._server is not None else 0)
        return f"http://127.0.0.1:{server.server_port}{_CALLBACK_PATH}"

    def _ensure_server(self, port: int) -> _CallbackServer:
        server = self._server
        if server is not None and server.server_port == port:
            return server
        self.close()
        try:
            self._server = _CallbackServer(port, self)
        except OSError as exc:
            raise RuntimeError(
                f"无法监听回环回调地址 127.0.0.1:{port}（{exc}）") from None
        return self._server

    async def authorize(self, url: str) -> str:
        async with self._lock:
            # One authorization at a time per authorizer as well: two servers
            # sharing it would otherwise race for one ``_pending`` slot.
            server = self._ensure_server(_loopback_port(
                url, self._server.server_port if self._server is not None else 0))
            query = parse_qs(urlsplit(url).query)
            self._state = (query.get("state") or [""])[0]
            pending: asyncio.Future[str] = (
                asyncio.get_running_loop().create_future())
            self._pending = pending
            self._serve(server)
            try:
                await asyncio.to_thread(self._launch, url)
                return await asyncio.wait_for(pending, self.timeout)
            except asyncio.TimeoutError:
                raise RuntimeError(
                    f"等待浏览器授权超时（{self.timeout:.0f} 秒内未收到回调）") from None
            finally:
                self._pending = None
                self._state = ""
                # Off the loop: ``shutdown`` parks the caller until the serve
                # loop notices (up to one poll interval), and on the event
                # loop that would stall every other request meanwhile.
                await _off_loop(self._stop_serving)

    def close(self) -> None:
        """Stop the serving thread and release the port; idempotent. A later
        authorization binds a fresh port (the specification lets a loopback
        redirect use any port, so a registered redirect URI stays valid)."""
        self._stop_serving()
        server, self._server = self._server, None
        pending, self._pending = self._pending, None
        if pending is not None and not pending.done():
            self._settle(pending, RuntimeError("OAuth 授权已中止"))
        if server is not None:
            server.server_close()

    def resolve(self, code: str) -> None:
        """Called from the listener thread: the redirect arrived."""
        if self._pending is not None:
            self._settle(self._pending, None, code)

    def deny(self, error: str) -> None:
        """Called from the listener thread: the redirect carried an error."""
        if self._pending is not None:
            self._settle(self._pending,
                         RuntimeError(f"用户未完成授权（授权服务器返回 {error}）"))

    def state_matches(self, state: str) -> bool:
        return bool(self._state) and state == self._state

    def _serve(self, server: _CallbackServer) -> None:
        self._stop_serving()
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.05},
                                  name=_CALLBACK_THREAD, daemon=True)
        self._thread = thread
        thread.start()

    def _stop_serving(self) -> None:
        thread, self._thread = self._thread, None
        if thread is None or self._server is None:
            return
        self._server.shutdown()
        thread.join(timeout=5.0)
        if thread.is_alive():
            log.warning("OAuth callback listener thread did not stop")

    def _settle(self, pending: asyncio.Future[str],
                exc: BaseException | None, code: str = "") -> None:
        def deliver() -> None:
            # The wait may have timed out and cancelled the future already.
            if pending.done():
                return
            if exc is None:
                pending.set_result(code)
            else:
                pending.set_exception(exc)

        try:
            pending.get_loop().call_soon_threadsafe(deliver)
        except RuntimeError:
            pass  # the event loop is gone: nobody is waiting any more

    def _launch(self, url: str) -> None:
        # Both steps are best effort: the printed address is the fallback
        # when no browser can be opened, and a host without a console (a
        # windowed app, a redirected stdout) must not lose the browser step
        # — or the flow — over a failed print.
        try:
            print(f"需要在浏览器中完成 MCP OAuth 授权（{self.timeout:.0f} 秒内）。"
                  f"若浏览器没有自动打开，请手动打开下面的地址：\n{url}", flush=True)
        except (OSError, ValueError):
            pass
        if self.open_browser:
            try:
                opened = webbrowser.open(url)
            except Exception:  # noqa: BLE001 — a browser is a convenience, not a step
                opened = False
            if not opened:
                log.info("no browser could be opened for MCP authorization; "
                         "the address printed above must be opened by hand")


# ``WWW-Authenticate: Bearer resource_metadata="https://…", scope="…"``
# (RFC 9728 §5.1) — quoted or not, the parameter name case-insensitive.
_WWW_AUTH_RESOURCE_METADATA = re.compile(
    r"resource_metadata\s*=\s*(?:\"([^\"]*)\"|([^\s,]+))", re.IGNORECASE)
_CALLBACK_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://")


def _resource_metadata_url(resp: httpx.Response) -> str | None:
    """The ``resource_metadata`` URL a 401's ``WWW-Authenticate`` names, or
    None when the header is missing or names none (discovery then falls
    back to the well-known locations)."""
    match = _WWW_AUTH_RESOURCE_METADATA.search(
        resp.headers.get("WWW-Authenticate", ""))
    if match is None:
        return None
    return str(match.group(1) or match.group(2))


def _canonical_uri(url: str) -> str:
    """The MCP server's canonical URI (RFC 8707 §2 as the MCP Authorization
    spec reads it): scheme and host lower-cased, userinfo and fragment
    dropped, no slash when the path is empty — the form a server compares
    the ``resource`` it issued a token for verbatim against."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return url.split("#", 1)[0]
    if port:
        host = f"{host}:{port}"
    path = "" if parts.path == "/" else parts.path
    return urlunsplit((parts.scheme.lower(), host, path, parts.query, ""))


def _well_known(url: str, name: str) -> str:
    """The path-aware metadata location (RFC 8414 §3, RFC 9728 §3): the
    well-known path is inserted between host and path, so two servers behind
    one host can each publish their own document."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc,
                       f"/.well-known/{name}{parts.path}", "", ""))


def _origin_well_known(url: str, name: str) -> str:
    """The same document at the origin's root — the form servers published
    before the path-aware one existed."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/.well-known/{name}", "", ""))


def _issuer_key(url: str) -> tuple[str, str, int | None, str]:
    """What ``issuer`` is compared by (RFC 8414 §3.3, tolerating the case of
    scheme/host and a trailing slash)."""
    try:
        parts = urlsplit(url)
        return (parts.scheme.lower(), (parts.hostname or "").lower(),
                parts.port, parts.path.rstrip("/"))
    except ValueError:
        return ("", url, None, "")


def _pkce_pair() -> tuple[str, str]:
    """``(verifier, challenge)`` for PKCE (RFC 7636) with S256 — the only
    method the MCP specification lets a client use."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _require_https(url: str, what: str) -> None:
    """The specification requires every authorization-server endpoint to be
    served over HTTPS; an ``http`` one would carry the code, the client
    secret or a fresh token in clear. Loopback stays allowed so a local
    development authorization server is not locked out."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        parts, host = None, None
    if parts is not None and (parts.scheme == "https"
                              or host in ("127.0.0.1", "localhost", "::1")):
        return
    raise RuntimeError(
        f"{what}不是 HTTPS 地址（{_log_host(url)}），已拒绝："
        "MCP 规范要求授权服务器端点使用 HTTPS")


def _callback_params(value: str) -> dict[str, str]:
    """The query of a whole callback URL, when that is what an authorizer
    returned (a host that pastes ``http://127.0.0.1:port/callback?code=…``);
    empty for a bare authorization code."""
    if not _CALLBACK_URL.match(value):
        return {}
    try:
        return {key: values[-1]
                for key, values in parse_qs(urlsplit(value).query).items()}
    except ValueError:
        return {}


class _OAuthRejected(RuntimeError):
    """An OAuth endpoint answered with an error status. ``status`` is kept
    so a refresh can tell "this refresh token is no longer valid" from
    "the authorization server is down"."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


def _oauth_error_body(resp: httpx.Response) -> str:
    """``error`` / ``error_description`` of a JSON error body — the two fields
    an OAuth endpoint reports failures in, and the only part of a body that
    reaches a message: anything else could echo the request, secrets and
    all."""
    try:
        body = resp.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    error = str(body.get("error") or "")[:64]
    description = str(body.get("error_description") or "")[:200]
    return " ".join(part for part in (error, description) if part)


async def _oauth_json(client: httpx.AsyncClient, method: str, url: str, *,
                      what: str, headers: dict[str, str] | None = None,
                      data: dict[str, str] | None = None,
                      json_body: dict | None = None) -> dict:
    """One call to an OAuth endpoint, decoded as a JSON object. A failure
    names the step (``what``) and the endpoint as ``scheme://host`` — never
    the URL itself, whose query carries a state or a code, and never the
    chained httpx exception, whose message embeds the full URL."""
    try:
        resp = await client.request(method, url, headers=headers, data=data,
                                    json=json_body)
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"{what}请求失败（{_log_host(url)}：{type(exc).__name__}）") from None
    if not 200 <= resp.status_code < 300:
        detail = _oauth_error_body(resp)
        raise _OAuthRejected(
            f"{what}被拒绝（{_log_host(url)} HTTP {resp.status_code}"
            + (f"：{detail}" if detail else "") + "）", resp.status_code)
    try:
        body = resp.json()
    except ValueError:
        raise RuntimeError(f"{what}返回的不是 JSON（{_log_host(url)}）") from None
    if not isinstance(body, dict):
        raise RuntimeError(f"{what}返回的不是 JSON 对象（{_log_host(url)}）")
    return body


async def _discover(client: httpx.AsyncClient, candidates: list[str],
                    *, what: str) -> dict:
    """The first metadata document that answers, in the order given (the
    advertised location, then the spec's fallbacks)."""
    seen: set[str] = set()
    tried: list[str] = []
    for url in candidates:
        if not url or url in seen:
            continue
        seen.add(url)
        try:
            return await _oauth_json(client, "GET", url, what=what,
                                     headers={"Accept": "application/json"})
        except _OAuthRejected as exc:
            tried.append(f"{_log_host(url)} HTTP {exc.status}")
    raise RuntimeError(f"找不到{what}（已尝试：{'；'.join(tried) or '无候选地址'}）")


class _ServerAuth:
    """One server's OAuth state and the flow its 401 triggers.

    It lives on the manager rather than the session: a session rebuilt after
    a transport failure must find the token its predecessor obtained, and
    the lock must be the same one — MCP READ tools run in parallel, so
    without it every concurrent call that met the 401 would open its own
    browser and register its own client.

    Nothing here logs or raises a token, a client secret or an
    ``Authorization`` header; URLs appear as ``scheme://host``.
    """

    def __init__(self, cfg: MCPServerConfig, store: TokenStore,
                 authorizer: Authorizer) -> None:
        self.cfg = cfg
        self._store = store
        self._authorizer = authorizer
        self._lock = asyncio.Lock()
        # The client this process registered dynamically, reused while the
        # process lives so a failed attempt does not leave a trail of
        # registrations behind.
        self._registered: dict | None = None
        # When the last authorization failed and how, until it is time to
        # ask again (_AUTH_REFUSED_FOR); None while none is being held.
        self._refused: tuple[float, str] | None = None

    @property
    def resource(self) -> str:
        return _canonical_uri(self.cfg.url or "")

    def access_token(self) -> str | None:
        tokens = self._store.get(self.cfg.name) or {}
        token = tokens.get("access_token")
        return token if isinstance(token, str) and token else None

    async def recover(self, used: str | None, metadata_url: str | None) -> None:
        """Run after a 401 that carried ``used``. Returns once a different
        token is stored — the caller retries on it — or raises. Whoever gets
        the lock first does the work; a request that queued behind it just
        takes the token that one stored, without a second authorization."""
        async with self._lock:
            current = self.access_token()
            if current is not None and current != used:
                return
            refused = self._refused
            if refused is not None and time.monotonic() < refused[0]:
                raise RuntimeError(refused[1])
            log.info("MCP server %s: HTTP 401, obtaining OAuth credentials",
                     self.cfg.name)
            try:
                async with httpx.AsyncClient(timeout=self.cfg.timeout) as client:
                    tokens = self._store.get(self.cfg.name) or {}
                    refresh = tokens.get("refresh_token")
                    if isinstance(refresh, str) and refresh:
                        _, meta = await self._authorization_server(client,
                                                                   metadata_url)
                        refreshed = await self._refresh(client, meta, tokens)
                        if refreshed is not None:
                            self._store.set(self.cfg.name, refreshed)
                            return
                        log.info("MCP server %s: refresh token rejected; "
                                 "authorizing again", self.cfg.name)
                    # Whatever was stored did not get us in: after a failed
                    # authorization the store must hold nothing, not a token the
                    # next call would send again.
                    self._store.pop(self.cfg.name)
                    await self._authorize(client, metadata_url)
            except Exception as exc:
                # Not asked for again at once: the next call inside the
                # while fails with this message instead of starting the
                # flow over. The flow's own errors name the step and the
                # host alone, so the message can be kept and shown as it is.
                self._refused = (time.monotonic() + _AUTH_REFUSED_FOR, str(exc))
                raise
            self._refused = None

    async def _authorization_server(self, client: httpx.AsyncClient,
                                    metadata_url: str | None) -> tuple[str, dict]:
        """Protected-resource metadata → its first authorization server →
        that server's ``(issuer, metadata)``."""
        base = self.cfg.url or ""
        candidates = [metadata_url or "",
                      _well_known(base, "oauth-protected-resource"),
                      _origin_well_known(base, "oauth-protected-resource")]
        protected = await _discover(client, candidates, what="受保护资源元数据")
        servers = protected.get("authorization_servers")
        issuer = next((item for item in servers
                       if isinstance(item, str) and item), None) \
            if isinstance(servers, list) else None
        if issuer is None:
            raise RuntimeError(
                "受保护资源元数据未列出授权服务器（"
                f"{_log_host(metadata_url or base)} 缺少 authorization_servers）")
        return issuer, await self._server_metadata(client, issuer)

    async def _server_metadata(self, client: httpx.AsyncClient,
                               issuer: str) -> dict:
        candidates = [
            _well_known(issuer, "oauth-authorization-server"),
            _origin_well_known(issuer, "oauth-authorization-server"),
            issuer.rstrip("/") + "/.well-known/openid-configuration",
            _origin_well_known(issuer, "openid-configuration"),
        ]
        meta = await _discover(client, candidates, what="授权服务器元数据")
        for key in ("authorization_endpoint", "token_endpoint"):
            if not isinstance(meta.get(key), str) or not meta[key]:
                raise RuntimeError(
                    f"授权服务器元数据缺少 {key}（{_log_host(issuer)}）")
            _require_https(str(meta[key]), f"授权服务器元数据的 {key}")
        types = meta.get("response_types_supported")
        if isinstance(types, list) and "code" not in types:
            raise RuntimeError(
                f"授权服务器不支持授权码流程（response_types_supported 缺少 code："
                f"{_log_host(issuer)}）")
        methods = meta.get("code_challenge_methods_supported")
        if isinstance(methods, list) and "S256" not in methods:
            raise RuntimeError(
                f"授权服务器不支持 PKCE S256（{_log_host(issuer)}），MCP 规范要求 S256")
        declared = meta.get("issuer")
        if isinstance(declared, str) and declared \
                and _issuer_key(declared) != _issuer_key(issuer):
            # RFC 8414 §3.3: metadata from an issuer that names another one
            # is how a mix-up attack hands the client a foreign endpoint.
            raise RuntimeError(
                f"授权服务器元数据的 issuer（{_log_host(declared)}）与其地址（"
                f"{_log_host(issuer)}）不一致，已拒绝使用")
        return meta

    def _redirect_uri(self) -> str:
        if self.cfg.oauth_redirect_uri:
            return self.cfg.oauth_redirect_uri
        redirect = getattr(self._authorizer, "redirect_uri", None)
        if isinstance(redirect, str) and redirect:
            return redirect
        raise RuntimeError(
            "未配置 oauth_redirect_uri，且 authorizer 未提供 redirect_uri（回调地址）："
            "请设置 oauth_redirect_uri，或改用 LoopbackAuthorizer")

    async def _client(self, client: httpx.AsyncClient, meta: dict,
                      redirect_uri: str, issuer: str) -> dict:
        """The OAuth client to act as: the pre-registered one when the config
        names it, else one registered dynamically (RFC 7591) as a public
        client — the only kind that needs no secret the host would have to
        keep."""
        cfg = self.cfg
        if cfg.oauth_client_id:
            info: dict = {"client_id": cfg.oauth_client_id}
            if cfg.oauth_client_secret:
                info["client_secret"] = cfg.oauth_client_secret
            return info
        if self._registered is not None:
            return self._registered
        endpoint = meta.get("registration_endpoint")
        if not isinstance(endpoint, str) or not endpoint:
            raise RuntimeError(
                f"授权服务器（{_log_host(issuer)}）不支持动态客户端注册，且未配置预注册"
                "客户端：请先在授权服务器注册一个客户端，再在 MCPServerConfig 上设置 "
                "oauth_client_id（机密客户端还需 oauth_client_secret）和 oauth_redirect_uri")
        _require_https(endpoint, "动态客户端注册端点")
        body = await _oauth_json(
            client, "POST", endpoint, what="动态客户端注册", json_body={
                "client_name": str(_CLIENT_INFO["name"]),
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            })
        client_id = body.get("client_id")
        if not isinstance(client_id, str) or not client_id:
            raise RuntimeError(
                f"动态客户端注册的响应缺少 client_id（{_log_host(endpoint)}）")
        self._registered = {"client_id": client_id}
        secret = body.get("client_secret")
        if isinstance(secret, str) and secret:
            self._registered["client_secret"] = secret
        return self._registered

    async def _authorize(self, client: httpx.AsyncClient,
                         metadata_url: str | None) -> None:
        """The authorization-code flow with PKCE (S256): build the
        authorization URL, let the authorizer obtain the code, exchange it,
        store the tokens."""
        cfg = self.cfg
        issuer, meta = await self._authorization_server(client, metadata_url)
        redirect_uri = self._redirect_uri()
        client_info = await self._client(client, meta, redirect_uri, issuer)
        verifier, challenge = _pkce_pair()
        state = secrets.token_urlsafe(32)
        query: dict[str, str] = {
            "response_type": "code",
            "client_id": str(client_info["client_id"]),
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": self.resource,
        }
        if cfg.oauth_scopes:
            query["scope"] = cfg.oauth_scopes
        endpoint = urlsplit(str(meta["authorization_endpoint"]))
        query_text = urlencode(query)
        if endpoint.query:
            query_text = f"{endpoint.query}&{query_text}"
        auth_url = urlunsplit((endpoint.scheme, endpoint.netloc, endpoint.path,
                               query_text, ""))
        log.info("MCP server %s: authorization needed (authorization server %s)",
                 cfg.name, _log_host(auth_url))
        try:
            raw = (await self._authorizer.authorize(auth_url)).strip()
        except Exception as exc:  # noqa: BLE001 — the authorizer's own wording is the error
            # Not re-raised as-is: an authorizer raising asyncio.TimeoutError
            # would read as a timed-out call one layer up.
            raise RuntimeError(f"获取授权码失败：{exc}") from None
        params = _callback_params(raw)
        code = params.get("code") or ("" if params else raw)
        if not code:
            raise RuntimeError("授权回调中没有授权码（code）")
        callback_state = params.get("state")
        if callback_state is not None and callback_state != state:
            raise RuntimeError("OAuth 回调的 state 与发起授权时不一致，已拒绝")
        form = {"grant_type": "authorization_code", "code": code,
                "redirect_uri": redirect_uri, "code_verifier": verifier,
                "resource": self.resource}
        tokens = await self._token(client, str(meta["token_endpoint"]), form,
                                   client_info, what="授权码换取令牌")
        self._store.set(cfg.name, tokens)
        log.info("MCP server %s: authorized", cfg.name)

    async def _token(self, client: httpx.AsyncClient, endpoint: str,
                     form: dict[str, str], client_info: dict, *,
                     what: str) -> dict:
        """POST a form-encoded grant to the token endpoint. A secret, when
        one exists, goes as ``client_secret_basic``; a public client
        identifies itself with ``client_id`` in the body only."""
        client_id = str(client_info.get("client_id") or "")
        headers = {"Accept": "application/json"}
        secret = client_info.get("client_secret")
        if isinstance(secret, str) and secret:
            # id and secret as-is, not form-encoded first — the form every
            # MCP SDK sends, and the one servers are known to accept.
            headers["Authorization"] = "Basic " + base64.b64encode(
                f"{client_id}:{secret}".encode()).decode("ascii")
        body = await _oauth_json(client, "POST", endpoint, what=what,
                                 headers=headers,
                                 data={**form, "client_id": client_id})
        token = body.get("access_token")
        if not isinstance(token, str) or not token:
            raise RuntimeError(
                f"{what}的响应缺少 access_token（{_log_host(endpoint)}）")
        record = {**body, "client_id": client_id}
        if isinstance(secret, str) and secret:
            record["client_secret"] = secret
        return record

    async def _refresh(self, client: httpx.AsyncClient, meta: dict,
                       tokens: dict) -> dict | None:
        """Exchange the stored refresh token for a new access token, or None
        when the authorization server no longer honours it — the caller then
        starts a fresh authorization instead of failing for good."""
        refresh = str(tokens.get("refresh_token") or "")
        form = {"grant_type": "refresh_token", "refresh_token": refresh,
                "resource": self.resource}
        if self.cfg.oauth_scopes:
            form["scope"] = self.cfg.oauth_scopes
        client_info = dict(tokens)
        if not client_info.get("client_id"):
            client_info["client_id"] = (self.cfg.oauth_client_id
                                        or (self._registered or {}).get("client_id"))
        try:
            body = await self._token(client, str(meta["token_endpoint"]), form,
                                     client_info, what="刷新访问令牌")
        except _OAuthRejected as exc:
            if exc.status < 500 and exc.status != 429:
                return None
            raise
        if not body.get("refresh_token"):
            body["refresh_token"] = refresh  # no rotation: the old one stays
        return body


async def _list_all_pages(session, method: str, key: str, *,
                          page_timeout: float) -> list[dict]:
    """Collect one paginated list result (``tools/list``, ``resources/list``,
    ``prompts/list``, ...) following ``nextCursor`` pages.

    The MCP list calls may be paginated; a server with more tools than its
    page size silently returned a truncated list when the cursor was
    ignored. A defensive page cap stops a buggy server from looping forever.
    """
    items: list[dict] = []
    cursor: str | None = None
    for _ in range(64):
        params = {"cursor": cursor} if cursor else None
        result = await session.call(method, params, timeout=page_timeout)
        items.extend(item for item in result.get(key) or []
                     if isinstance(item, dict))
        cursor = result.get("nextCursor")
        if not cursor:
            break
    else:
        log.warning("%s exceeded 64 pages; list may be incomplete", method)
    return items


async def _list_all_tools(session, *, page_timeout: float) -> list[dict]:
    """A server's full tool list (``tools/list``, every page)."""
    return await _list_all_pages(session, "tools/list", "tools",
                                 page_timeout=page_timeout)


def _advertises(capabilities: dict, name: str) -> bool:
    """Whether an ``initialize`` result advertises the ``name`` capability.

    The key is what counts, not its truthiness: the usual value is an empty
    options object (``{"resources": {}}``), which a truthiness check would
    read as "not supported" and silently register nothing.
    """
    value = capabilities.get(name) if isinstance(capabilities, dict) else None
    return value is not None and value is not False


def _capabilities_of(result: dict) -> dict:
    value = result.get("capabilities")
    return value if isinstance(value, dict) else {}


def _http_failure(cfg: MCPServerConfig, resp: httpx.Response) -> str:
    """``HTTP <status>：<body head>`` and, for a 401, what to do about it:
    the bare status reads as "server broken", and the fix — opting into
    OAuth — was invisible to whoever only ever saw the error."""
    text = f"HTTP {resp.status_code}：{resp.text[:200]}"
    if resp.status_code != 401:
        return text
    if cfg.oauth:
        return text + "；已完成 OAuth 授权但服务器仍拒绝访问令牌"
    return text + ("；服务器要求 OAuth 授权：在 MCPServerConfig 上设置 oauth=True，"
                   "lithe 会在收到 401 时完成授权并保存令牌")


def _parse_sse_messages(body: str) -> list[dict]:
    """Parse an SSE stream body into JSON messages (data fields only)."""
    messages: list[dict] = []
    data_lines: list[str] = []
    for line in body.splitlines():
        if not line.strip():
            if data_lines:
                text = "\n".join(data_lines)
                try:
                    messages.append(json.loads(text))
                except ValueError:
                    pass
                data_lines = []
            continue
        if line.startswith("data:"):
            data_lines.append(line[len("data:"):].strip())
    if data_lines:
        try:
            messages.append(json.loads("\n".join(data_lines)))
        except ValueError:
            pass
    return messages


class _StdioSession:
    """One live MCP server subprocess with request/response correlation."""

    def __init__(self, cfg: MCPServerConfig):
        self.cfg = cfg
        self.proc: asyncio.subprocess.Process | None = None
        self.alive = False
        self._next_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None
        # Bounded: a chatty server must not grow an unbounded list for the
        # process lifetime; the tail is only used for startup-failure reports.
        self._stderr_tail: deque[str] = deque(maxlen=64)
        # What the ``initialize`` result advertised; the manager registers
        # the resource / prompt bridge only for a capability listed here.
        self.capabilities: dict = {}

    async def start(self) -> None:
        env = self._spawn_env()
        argv = self.cfg.command
        if not argv:
            raise RuntimeError(
                f"MCP 服务器 {self.cfg.name} 缺少 command（stdio 传输必填）")
        if os.name == "nt":
            self.proc = await asyncio.create_subprocess_exec(
                *argv, env=env, cwd=self.cfg.cwd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        else:
            self.proc = await asyncio.create_subprocess_exec(
                *argv, env=env, cwd=self.cfg.cwd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        self._reader = asyncio.create_task(self._read_loop())
        self._stderr_task = asyncio.create_task(self._drain_stderr())
        try:
            result = await self._request(
                "initialize",
                {"protocolVersion": self.cfg.protocol_version,
                 "capabilities": {}, "clientInfo": _CLIENT_INFO},
                timeout=self.cfg.startup_timeout)
            await self._notify("notifications/initialized")
        except Exception as exc:
            await self.close()
            tail = "\n".join(list(self._stderr_tail)[-5:])
            raise RuntimeError(
                f"MCP 服务器 {self.cfg.name} 启动握手失败：{exc}\n{tail}") from exc
        self.capabilities = _capabilities_of(result)
        self.alive = True
        log.info("MCP server %s started (pid %s, protocol %s)",
                 self.cfg.name, self.proc.pid, result.get("protocolVersion"))

    def _spawn_env(self, *, windows: bool | None = None) -> dict[str, str]:
        """Build a secret-conscious child environment with required OS runtime vars."""
        is_windows = os.name == "nt" if windows is None else windows
        if self.cfg.inherit_env is True:
            base = dict(os.environ)
        elif self.cfg.inherit_env is False:
            base = {}
        else:
            safe_names = _SAFE_ENV_NAMES + (
                _WINDOWS_SAFE_ENV_NAMES if is_windows else ()
            )
            base = {k: v for k, v in os.environ.items()
                    if k.upper() in safe_names}
        if is_windows and self.cfg.inherit_env is not True:
            base.update(
                (key, value)
                for key, value in os.environ.items()
                if key.upper() in _WINDOWS_SAFE_ENV_NAMES
            )
        return {**base, **self.cfg.env}

    async def _read_loop(self) -> None:
        assert self.proc and self.proc.stdout
        try:
            while True:
                line = await self.proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    log.debug("[%s] non-JSON stdout line ignored", self.cfg.name)
                    continue
                if not isinstance(msg, dict):
                    # A bare JSON scalar/line (some servers print arrays or
                    # banner strings on stdout) must not kill the reader with
                    # an AttributeError — taking the whole session down.
                    log.debug("[%s] non-object stdout line ignored", self.cfg.name)
                    continue
                if "method" in msg and "result" not in msg and "error" not in msg:
                    # Server-initiated message (a request carrying its own id,
                    # or a notification). JSON-RPC lets client and server id
                    # spaces collide, so this must NEVER be matched against
                    # ``_pending`` — resolving our future with it corrupts
                    # request/response correlation. Requests are answered with
                    # a method-not-found error so the server is not left
                    # hanging; notifications are just logged.
                    if msg.get("id") is not None:
                        log.debug("[%s] server request %s unsupported",
                                  self.cfg.name, msg["method"])
                        await self._respond_error(
                            msg["id"], -32601,
                            f"Method not found: {msg.get('method')}")
                    else:
                        log.debug("[%s] notification %s",
                                  self.cfg.name, msg["method"])
                    continue
                if msg.get("id") is not None:
                    fut = self._pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
        finally:
            self.alive = False
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_result({"error": {"message": "MCP 服务器连接已断开"}})
            self._pending.clear()

    async def _respond_error(self, req_id, code: int, message: str) -> None:
        """Answer a server-initiated request with a JSON-RPC error reply."""
        if not self.proc or not self.proc.stdin or self.proc.stdin.is_closing():
            return
        payload = {"jsonrpc": "2.0", "id": req_id,
                   "error": {"code": code, "message": message}}
        try:
            self.proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
            await self.proc.stdin.drain()
        except Exception:  # noqa: BLE001 — best effort, reply must not kill the loop
            pass

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        while True:
            line = await self.proc.stderr.readline()
            if not line:
                break
            self._stderr_tail.append(line.decode("utf-8", errors="replace").strip())

    async def _notify(self, method: str, params: dict | None = None) -> None:
        assert self.proc and self.proc.stdin
        payload: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self.proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
        await self.proc.stdin.drain()

    async def _request(self, method: str, params: dict | None = None,
                       *, timeout: float) -> dict:
        proc = self.proc
        stdin = proc.stdin if proc is not None else None
        if (stdin is None or stdin.is_closing()
                or not self.alive and method != "initialize"):
            raise RuntimeError(f"MCP 服务器 {self.cfg.name} 未连接")
        self._next_id += 1
        req_id = self._next_id
        payload: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
        await stdin.drain()
        try:
            msg = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self._pending.pop(req_id, None)
            # Tell the server we gave up — but bounded: a server that stopped
            # reading its stdin has a full pipe, and an unbounded drain here
            # would hang the timeout path we are already trying to escape.
            try:
                await asyncio.wait_for(
                    self._notify("notifications/cancelled",
                                 {"requestId": req_id}),
                    timeout=1.0)
            except Exception:  # noqa: BLE001 — best-effort notice only
                log.debug("[%s] sending notifications/cancelled failed",
                          self.cfg.name, exc_info=True)
            raise
        if "error" in msg:
            raise RuntimeError(f"{method} 错误：{msg['error'].get('message')}")
        return msg.get("result") or {}

    async def call(self, method: str, params: dict | None = None,
                   *, timeout: float | None = None) -> dict:
        return await self._request(
            method, params, timeout=timeout if timeout is not None else self.cfg.timeout)

    async def close(self, grace: float = 5.0) -> None:
        """Shut the server down. MCP stdio convention first: closing stdin asks
        the server to exit on its own (node/npx wrappers die cleanly this way);
        after ``grace`` seconds escalate to SIGKILL on the whole process group
        (``start_new_session`` puts the server in its own group, so wrapper
        children like the node process npx forks are not orphaned)."""
        self.alive = False
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.is_closing():
                    proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=grace)
            except asyncio.TimeoutError:
                await self._kill_group(proc)
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        log.warning("MCP server %s did not exit after forced termination",
                                    self.cfg.name)
        for task in (self._reader, self._stderr_task):
            if task:
                task.cancel()
        self._reader = None
        self._stderr_task = None

    async def _kill_group(self, proc: asyncio.subprocess.Process) -> None:
        if os.name == "nt":
            taskkill = shutil.which("taskkill")
            if taskkill:
                try:
                    killer = await asyncio.create_subprocess_exec(
                        taskkill, "/PID", str(proc.pid), "/T", "/F",
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    await asyncio.wait_for(killer.wait(), timeout=3)
                    if killer.returncode == 0:
                        return
                except (OSError, asyncio.TimeoutError):
                    pass
        else:
            # POSIX-only APIs; resolved dynamically so the Windows typeshed
            # still type-checks this module (this branch is POSIX-only).
            killpg = getattr(os, "killpg", None)
            getpgid = getattr(os, "getpgid", None)
            sigkill = getattr(signal, "SIGKILL", None)
            try:
                if killpg is not None and getpgid is not None \
                        and sigkill is not None:
                    killpg(getpgid(proc.pid), sigkill)
                    return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        try:
            proc.kill()
        except ProcessLookupError:
            pass


class _HTTPSession:
    """One streamable-http MCP session (remote endpoint, optional server
    session id). Holds a persistent ``httpx.AsyncClient``; ``alive`` flips off
    on transport errors so the manager restarts on the next attach.

    For an ``oauth=True`` server it carries the stored access token on every
    request and answers a 401 with the authorization flow (:class:`_ServerAuth`),
    at most once per request — the ``initialize`` handshake included.
    """

    def __init__(self, cfg: MCPServerConfig, auth: _ServerAuth | None = None):
        self.cfg = cfg
        self.proc = None
        self.alive = False
        self.capabilities: dict = {}
        # Set only for ``oauth=True`` servers: the token-store entry and the
        # flow to run when the endpoint answers 401.
        self._auth = auth
        self._client: httpx.AsyncClient | None = None
        self._next_id = 0
        self._session_id: str | None = None

    def _headers(self, token: str | None = None) -> dict[str, str]:
        headers = {
            **self.cfg.headers,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if token:
            # A stored OAuth token wins over a static ``headers`` credential:
            # it is the one this process obtained and knows how to refresh.
            headers["Authorization"] = f"Bearer {token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    async def _send(self, payload: dict, token: str | None,
                    *, timeout: float) -> httpx.Response:
        assert self._client
        return await self._client.post(
            self.cfg.url or "", json=payload, headers=self._headers(token),
            timeout=timeout)

    async def _post(self, payload: dict, *, timeout: float) -> httpx.Response:
        auth = self._auth
        token = auth.access_token() if auth is not None else None
        resp = await self._send(payload, token, timeout=timeout)
        if resp.status_code == 401 and auth is not None:
            # Exactly one recovery attempt per request: the flow stores a
            # different token (or raises), and the request is repeated with
            # it. It runs here, below ``_request``, so the ``initialize``
            # handshake takes the same path — an OAuth-protected server
            # rejects that first request just like any other.
            await auth.recover(token, _resource_metadata_url(resp))
            resp = await self._send(payload, auth.access_token(), timeout=timeout)
        return resp

    def _decode_response(self, resp: httpx.Response, method: str,
                         req_id: int) -> dict:
        if resp.status_code >= 400:
            self.alive = False
            raise RuntimeError(f"{method} {_http_failure(self.cfg, resp)}")
        ctype = resp.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            messages = _parse_sse_messages(resp.text)
            msg = next((m for m in messages if m.get("id") == req_id
                        and ("result" in m or "error" in m)), None)
            if msg is None:
                raise RuntimeError(f"{method} 响应流中没有对应请求 {req_id} 的消息")
        else:
            try:
                msg = json.loads(resp.text) if resp.text.strip() else None
            except ValueError:
                raise RuntimeError(
                    f"{method} 响应不是合法 JSON：{resp.text[:200]}") from None
            if msg is None:
                raise RuntimeError(f"{method} 收到空响应")
        if "error" in msg:
            raise RuntimeError(f"{method} 错误：{msg['error'].get('message')}")
        return msg.get("result") or {}

    async def _request(self, method: str, params: dict | None = None,
                       *, timeout: float) -> dict:
        self._next_id += 1
        req_id = self._next_id
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            resp = await self._post(payload, timeout=timeout)
        except httpx.HTTPError as exc:
            self.alive = False
            raise RuntimeError(f"MCP 服务器 {self.cfg.name} 请求失败：{exc}") from exc
        return self._decode_response(resp, method, req_id)

    async def _notify(self, method: str, params: dict | None = None) -> None:
        payload: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        try:
            resp = await self._post(payload, timeout=self.cfg.timeout)
        except httpx.HTTPError as exc:
            raise RuntimeError(f"MCP 服务器 {self.cfg.name} 通知失败：{exc}") from exc
        if resp.status_code >= 400:
            raise RuntimeError(f"{method} 通知 {_http_failure(self.cfg, resp)}")

    async def start(self) -> None:
        self._client = httpx.AsyncClient()
        try:
            self._next_id += 1
            req_id = self._next_id
            payload = {"jsonrpc": "2.0", "id": req_id, "method": "initialize",
                       "params": {"protocolVersion": self.cfg.protocol_version,
                                  "capabilities": {}, "clientInfo": _CLIENT_INFO}}
            try:
                resp = await self._post(payload, timeout=self.cfg.startup_timeout)
            except httpx.HTTPError as exc:
                raise RuntimeError(
                    f"MCP 服务器 {self.cfg.name} 请求失败：{exc}") from exc
            self._session_id = resp.headers.get("Mcp-Session-Id")
            result = self._decode_response(resp, "initialize", req_id)
            await self._notify("notifications/initialized")
        except Exception as exc:
            await self.close()
            raise RuntimeError(
                f"MCP 服务器 {self.cfg.name} 启动握手失败：{exc}") from exc
        self.capabilities = _capabilities_of(result)
        self.alive = True
        log.info("MCP server %s connected (host %s, protocol %s, session %s)",
                 self.cfg.name, _log_host(self.cfg.url),
                 result.get("protocolVersion"),
                 "yes" if self._session_id else "no")

    async def call(self, method: str, params: dict | None = None,
                   *, timeout: float | None = None) -> dict:
        return await self._request(
            method, params, timeout=timeout if timeout is not None else self.cfg.timeout)

    async def close(self) -> None:
        self.alive = False
        if self._session_id and self._client:
            # The token rides on the DELETE too: the server identifies the
            # session by it as much as by the header.
            token = self._auth.access_token() if self._auth is not None else None
            try:
                await self._client.delete(
                    self.cfg.url or "",
                    headers={**self.cfg.headers,
                             **({"Authorization": f"Bearer {token}"} if token else {}),
                             "Mcp-Session-Id": self._session_id},
                    timeout=5.0)
            except httpx.HTTPError:
                pass
        if self._client:
            await self._client.aclose()
            self._client = None


# -- resources and prompts, bridged as tools ---------------------------------------

_Session = _StdioSession | _HTTPSession


@dataclass(frozen=True)
class _BridgeTool:
    """One resource / prompt call exposed as a READ tool. ``description``
    is formatted with ``server`` and ``prefix``; ``run`` makes the calls and
    returns ``(ok, content)`` — a failure raises, and the handler maps it
    exactly as it maps a failed ``tools/call``."""

    name: str
    description: str
    parameters: dict
    run: Callable[[MCPServerConfig, _Session, dict], Awaitable[tuple[bool, str]]]


async def _resource_templates(cfg: MCPServerConfig, live: _Session) -> list[dict]:
    try:
        return await _list_all_pages(live, "resources/templates/list",
                                     "resourceTemplates", page_timeout=cfg.timeout)
    except RuntimeError as exc:
        # Servers that advertise ``resources`` and simply have no templates
        # often answer this with method-not-found; the plain resource list
        # is still worth returning. A failure that took the session down
        # with it (an HTTP error, a dead subprocess) is not that, and a
        # timeout is not a "no templates" either — those still fail the call.
        if not live.alive:
            raise
        log.debug("[%s] resources/templates/list unavailable: %s", cfg.name, exc)
        return []


def _blob_size(blob: str) -> int:
    """Decoded size of a base64 payload without decoding it: the point of
    reporting a blob instead of inlining it is never to hold it whole."""
    compact = "".join(blob.split())
    padding = len(compact) - len(compact.rstrip("="))
    return max(len(compact) // 4 * 3 - padding, 0)


async def _run_list_resources(cfg: MCPServerConfig, live: _Session,
                              args: dict) -> tuple[bool, str]:
    resources = await _list_all_pages(live, "resources/list", "resources",
                                      page_timeout=cfg.timeout)
    templates = await _resource_templates(cfg, live)
    if not resources and not templates:
        return True, f"MCP 服务器 {cfg.name} 没有可列出的资源。"
    reader = f"{cfg.tool_prefix()}read_resource"
    lines = [f"MCP 服务器 {cfg.name} 共 {len(resources)} 个资源、"
             f"{len(templates)} 个资源模板"
             + (f"（[模板] 的 URI 含占位符，替换后可用 {reader} 读取）："
                if templates else f"（用 {reader} 读取）：")]
    for item in resources:
        lines.append(_resource_line(item, "uri", marker=""))
    for item in templates:
        lines.append(_resource_line(item, "uriTemplate", marker="[模板] "))
    return True, "\n".join(lines)


def _resource_line(item: dict, uri_key: str, *, marker: str) -> str:
    line = f"- {marker}{item.get('name') or '(未命名)'} <{item.get(uri_key, '')}>"
    if item.get("mimeType"):
        line += f"（{item['mimeType']}）"
    if item.get("description"):
        line += f"：{item['description']}"
    return line


async def _run_read_resource(cfg: MCPServerConfig, live: _Session,
                             args: dict) -> tuple[bool, str]:
    uri = str(args.get("uri") or "").strip()
    if not uri:
        return False, "缺少 uri 参数：请传入 list_resources 列出的资源 URI。"
    result = await live.call("resources/read", {"uri": uri}, timeout=cfg.timeout)
    ok = not result.get("isError", False)
    texts: list[str] = []
    notes: list[str] = []
    for item in result.get("contents") or []:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("text"), str):
            texts.append(item["text"])
        elif isinstance(item.get("blob"), str):
            # Size and type only: a blob is an image or a document body, and
            # inlining megabytes of base64 into the context helps no model.
            notes.append(f"[二进制内容：{_blob_size(item['blob'])} 字节，"
                         f"类型 {item.get('mimeType') or '未知'}，未内联]")
        else:
            notes.append(f"[不支持的内容类型：{item.get('mimeType') or '未知'}]")
    content = "\n".join(texts + notes)
    return ok, content or ("（空内容）" if ok else "读取失败")


def _prompt_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_prompt_text(part) for part in content)
    if isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            return text
        return f"[非文本内容：{content.get('type') or '未知'}]"
    return ""


async def _run_list_prompts(cfg: MCPServerConfig, live: _Session,
                            args: dict) -> tuple[bool, str]:
    prompts = await _list_all_pages(live, "prompts/list", "prompts",
                                    page_timeout=cfg.timeout)
    if not prompts:
        return True, f"MCP 服务器 {cfg.name} 没有可列出的提示词。"
    lines = [f"MCP 服务器 {cfg.name} 共 {len(prompts)} 个提示词（用 "
             f"{cfg.tool_prefix()}get_prompt 获取）："]
    for prompt in prompts:
        names = [str(arg.get("name") or "") + ("*" if arg.get("required") else "")
                 for arg in prompt.get("arguments") or [] if isinstance(arg, dict)]
        line = f"- {prompt.get('name') or '(未命名)'}"
        if prompt.get("description"):
            line += f"：{prompt['description']}"
        if names:
            line += f"（参数：{', '.join(names)}；* 为必填）"
        lines.append(line)
    return True, "\n".join(lines)


async def _run_get_prompt(cfg: MCPServerConfig, live: _Session,
                          args: dict) -> tuple[bool, str]:
    name = str(args.get("name") or "").strip()
    if not name:
        return False, "缺少 name 参数：请传入 list_prompts 列出的提示词名称。"
    raw = args.get("arguments")
    arguments = {str(key): str(value) for key, value in raw.items()} \
        if isinstance(raw, dict) else {}
    result = await live.call("prompts/get", {"name": name, "arguments": arguments},
                             timeout=cfg.timeout)
    ok = not result.get("isError", False)
    lines = []
    description = result.get("description")
    if isinstance(description, str) and description:
        lines.append(description)
    for message in result.get("messages") or []:
        if isinstance(message, dict):
            lines.append(f"{message.get('role') or '?'}: "
                         f"{_prompt_text(message.get('content'))}")
    return ok, "\n".join(lines) or ("（空提示词）" if ok else "获取失败")


_RESOURCE_TOOLS = (
    _BridgeTool(
        "list_resources",
        "列出 MCP 服务器 {server} 提供的资源与资源模板（名称、URI、类型、描述；"
        "带 [模板] 的以 URI 模板给出）。读取内容用 {prefix}read_resource。",
        {"type": "object", "properties": {}},
        _run_list_resources,
    ),
    _BridgeTool(
        "read_resource",
        "按 URI 读取 MCP 服务器 {server} 的一个资源（URI 取自 {prefix}list_resources"
        " 的输出，模板里的占位符需替换为实际值）。文本内容原样返回；二进制内容只"
        "报告大小与类型，不内联。",
        {"type": "object",
         "properties": {"uri": {"type": "string", "description": "资源的 URI"}},
         "required": ["uri"]},
        _run_read_resource,
    ),
)

_PROMPT_TOOLS = (
    _BridgeTool(
        "list_prompts",
        "列出 MCP 服务器 {server} 提供的提示词模板及其参数（* 为必填）。",
        {"type": "object", "properties": {}},
        _run_list_prompts,
    ),
    _BridgeTool(
        "get_prompt",
        "按名称获取 MCP 服务器 {server} 的提示词并用 arguments 填充参数，返回渲染"
        "后的消息（每行“角色: 内容”）。名称与参数见 {prefix}list_prompts。",
        {"type": "object",
         "properties": {
             "name": {"type": "string", "description": "提示词名称"},
             "arguments": {"type": "object",
                           "description": "参数名到字符串值的对象；无参数时可省略",
                           "additionalProperties": {"type": "string"}},
         },
         "required": ["name"]},
        _run_get_prompt,
    ),
)


class MCPManager:
    """Keeps MCP server sessions alive across registry rebuilds.

    Hosts typically build a fresh ``ToolRegistry`` per turn; spawning an MCP
    subprocess (npx cold start can take seconds) each turn would dominate
    latency. The manager owns the long-lived sessions keyed by server name and
    re-attaches specs to any fresh registry. Failed servers degrade gracefully:
    ``attach`` logs and reports them, never raises.

    ``authorizer`` drives the user's side of an OAuth authorization (the
    loopback default is built on first use, so a host that never meets a 401
    never binds a port); ``token_store`` keeps the tokens between calls and,
    with a persistent store, between runs. Both are ignored by servers
    without ``oauth=True``.
    """

    def __init__(self, configs: list[MCPServerConfig], *,
                 authorizer: Authorizer | None = None,
                 token_store: TokenStore | None = None):
        by_name: dict[str, MCPServerConfig] = {}
        for cfg in configs:
            if cfg.name in by_name:
                raise ValueError(f"duplicate MCP server name: {cfg.name}")
            by_name[cfg.name] = cfg
        self.configs = by_name
        self._sessions: dict[str, _StdioSession | _HTTPSession] = {}
        # Serializes session (re)spawns across _sync_registry and revive:
        # MCP read tools run in parallel, so two dispatches to a dead server
        # would otherwise both start a subprocess and leak the loser (its
        # process and reader tasks would never be closed).
        self._spawn_lock = asyncio.Lock()
        self._token_store: TokenStore = (token_store if token_store is not None
                                         else MemoryTokenStore())
        self._authorizer = authorizer
        # True when this manager built the authorizer itself — and so is the
        # one to close it. A host's own authorizer stays the host's.
        self._own_authorizer = authorizer is None
        self._auth: dict[str, _ServerAuth] = {}

    @property
    def authorizer(self) -> Authorizer:
        if self._authorizer is None:
            self._authorizer = LoopbackAuthorizer()
        return self._authorizer

    def _server_auth(self, cfg: MCPServerConfig) -> _ServerAuth:
        auth = self._auth.get(cfg.name)
        if auth is None:
            auth = _ServerAuth(cfg, self._token_store, self.authorizer)
            self._auth[cfg.name] = auth
        return auth

    def _build_session(self, cfg: MCPServerConfig) -> _StdioSession | _HTTPSession:
        if cfg.url:
            return _HTTPSession(cfg, auth=self._server_auth(cfg) if cfg.oauth else None)
        return _StdioSession(cfg)

    async def attach(self, registry: ToolRegistry) -> dict[str, list[str] | str]:
        """Start (or reuse) every server session and register its tools.

        Returns a report ``{server: [tool names]}``; failed servers map to an
        error string instead of a list. Collisions with already-registered
        names are skipped with a warning.
        """
        return await self._sync_registry(registry, warn_collision=True)

    async def ensure(self, registry: ToolRegistry) -> dict[str, list[str] | str]:
        """Idempotent variant of :meth:`attach` for hosts that cache their
        registry across runs: only (re)starts dead sessions and registers
        tools whose prefixed names are not already in ``registry``. Safe to
        call before every agent run."""
        return await self._sync_registry(registry, warn_collision=False)

    async def _sync_registry(self, registry: ToolRegistry,
                             *, warn_collision: bool) -> dict[str, list[str] | str]:
        report: dict[str, list[str] | str] = {}
        taken = set(registry.names())
        for name, cfg in self.configs.items():
            session = self._sessions.get(name)
            if session is None or not session.alive:
                async with self._spawn_lock:
                    session = self._sessions.get(name)  # re-check: a
                    # concurrent revive/_sync may have spawned it already
                    if session is None or not session.alive:
                        if session is not None:
                            await session.close()
                        session = self._build_session(cfg)
                        try:
                            await session.start()
                        except Exception as exc:
                            log.warning("MCP server %s failed to start: %s",
                                        name, exc)
                            self._sessions.pop(name, None)
                            report[name] = f"启动失败：{exc}"
                            continue
                        self._sessions[name] = session
            try:
                tools = await _list_all_tools(session, page_timeout=cfg.timeout)
            except Exception as exc:
                log.warning("MCP server %s tools/list failed: %s", name, exc)
                report[name] = f"工具列表获取失败：{exc}"
                continue
            registered: list[str] = []
            for tool in tools:
                raw = tool.get("name", "")
                if not raw:
                    continue
                if cfg.tool_allowlist is not None and raw not in cfg.tool_allowlist:
                    continue
                if raw in cfg.tool_blocklist:
                    continue
                full = f"{cfg.tool_prefix()}{raw}"
                if full in taken:
                    if warn_collision:
                        log.warning("MCP tool %s collides with an existing tool; skipped",
                                    full)
                    continue
                taken.add(full)
                registry.register(self._make_spec(cfg, tool, full),
                                  self._make_handler(cfg, raw))
                registered.append(full)
            registered.extend(self._register_bridges(
                cfg, session, registry, taken, warn_collision=warn_collision))
            report[name] = registered
        return report

    def _register_bridges(self, cfg: MCPServerConfig,
                          session: _StdioSession | _HTTPSession,
                          registry: ToolRegistry, taken: set[str], *,
                          warn_collision: bool) -> list[str]:
        """Register the resource / prompt tools the config opted into and the
        server advertises. Both conditions matter: opting in against a server
        that never implemented resources would give the model tools that fail
        on every call."""
        added: list[str] = []
        offers = ((cfg.resources, "resources", _RESOURCE_TOOLS),
                  (cfg.prompts, "prompts", _PROMPT_TOOLS))
        for enabled, capability, bridges in offers:
            if not enabled:
                continue
            if not _advertises(session.capabilities, capability):
                log.info("MCP server %s does not advertise the %s capability; "
                         "its %s tools are not registered",
                         cfg.name, capability, capability)
                continue
            for bridge in bridges:
                full = f"{cfg.tool_prefix()}{bridge.name}"
                if full in taken:
                    if warn_collision:
                        log.warning("MCP tool %s collides with an existing tool; skipped",
                                    full)
                    continue
                taken.add(full)
                registry.register(
                    ToolSpec(full,
                             bridge.description.format(server=cfg.name,
                                                       prefix=cfg.tool_prefix()),
                             bridge.parameters, ToolCategory.READ),
                    self._make_bridge_handler(cfg, bridge))
                added.append(full)
        return added

    def _make_spec(self, cfg: MCPServerConfig, tool: dict, full_name: str) -> ToolSpec:
        annotations = tool.get("annotations") or {}
        if annotations.get("readOnlyHint"):
            category = ToolCategory.READ
        else:
            category = cfg.default_category
        description = (tool.get("description") or
                       f"MCP tool {tool.get('name')} from {cfg.name}")
        source = f"[{cfg.name}] " if not description.startswith("[") else ""
        return ToolSpec(full_name, source + description,
                        tool.get("inputSchema")
                        or {"type": "object", "properties": {}},
                        category)

    async def revive(self, name: str) -> bool:
        """Best-effort lazy restart of one dead server session.

        Handlers resolve their session by name at call time, so cached
        registry entries start working again the moment the session is back —
        no re-attach needed. Returns True when a live session exists
        afterwards; a failed restart is logged, never raised.
        """
        cfg = self.configs.get(name)
        if cfg is None:
            return False
        async with self._spawn_lock:
            session = self._sessions.get(name)
            if session is not None and session.alive:
                return True
            if session is not None:
                await session.close()
            session = self._build_session(cfg)
            try:
                await session.start()
            except Exception as exc:  # noqa: BLE001
                log.warning("MCP server %s lazy restart failed: %s", name, exc)
                self._sessions.pop(name, None)
                return False
            self._sessions[name] = session
            return True

    async def _live_session(self, cfg: MCPServerConfig) -> _StdioSession | _HTTPSession | None:
        """The server's live session, lazily restarted when it died; None
        when even the restart failed."""
        live = self._sessions.get(cfg.name)
        if live is not None and live.alive:
            return live
        # Lazy self-heal: hosts cache registries across turns while the
        # subprocess may have died in between; restart once instead of
        # failing every call until the next external ensure()/attach().
        if not await self.revive(cfg.name):
            return None
        return self._sessions.get(cfg.name)

    def _call_failure(self, cfg: MCPServerConfig, exc: BaseException, *,
                      label: str, what: str) -> ToolResult:
        """A failed MCP call as the failed-tool-result contract: ``label``
        names the call (``server·label``), ``what`` the thing that did not
        return in time."""
        if isinstance(exc, asyncio.TimeoutError):
            return ToolResult(False, "MCP 调用超时",
                              f"{what} 超过 {cfg.timeout:.0f}s 未返回。")
        return ToolResult(False, "MCP 调用失败",
                          f"{cfg.name}·{label} 调用异常：{exc}")

    def _make_bridge_handler(self, cfg: MCPServerConfig, bridge: _BridgeTool):
        # The same session lookup / revive path and error mapping as a
        # ``tools/call`` handler: a bridged tool cached in a registry heals
        # itself after a dead session exactly like a plain MCP tool.
        async def handler(ctx, args):
            live = await self._live_session(cfg)
            if live is None:
                return ToolResult(False, "MCP 服务器已断开",
                                  f"MCP 服务器 {cfg.name} 连接已断开，"
                                  f"{bridge.name} 不可用。")
            try:
                ok, content = await bridge.run(cfg, live, args)
            except Exception as exc:  # noqa: BLE001
                return self._call_failure(cfg, exc, label=bridge.name,
                                          what=bridge.name)
            return ToolResult(
                ok=ok,
                summary=f"{cfg.name}·{bridge.name}" + ("" if ok else "（失败）"),
                content=content)

        return handler

    def _make_handler(self, cfg: MCPServerConfig, raw_name: str):
        async def handler(ctx, args):
            live = await self._live_session(cfg)
            if live is None:
                return ToolResult(False, "MCP 服务器已断开",
                                  f"MCP 服务器 {cfg.name} 连接已断开，工具 {raw_name} 不可用。")
            try:
                result = await live.call(
                    "tools/call", {"name": raw_name, "arguments": args},
                    timeout=cfg.timeout)
            except Exception as exc:  # noqa: BLE001
                return self._call_failure(cfg, exc, label=raw_name,
                                          what=f"工具 {raw_name}")
            content = result.get("content") or []
            text = "\n".join(item.get("text", "") for item in content
                             if item.get("type") == "text")
            ok = not result.get("isError", False)
            return ToolResult(
                ok=ok,
                summary=f"{cfg.name}·{raw_name}" + ("" if ok else "（失败）"),
                content=text if text else ("调用成功" if ok else "调用失败"))

        return handler

    async def close(self) -> None:
        for session in self._sessions.values():
            await session.close()
        self._sessions.clear()
        self._auth.clear()
        if self._own_authorizer and self._authorizer is not None:
            # Releases the loopback port, off the loop: joining the listener
            # parks the caller for a moment.
            await _off_loop(cast(LoopbackAuthorizer, self._authorizer).close)

    def status(self) -> dict[str, dict]:
        """Live-ness snapshot: ``{server: {"alive": bool, "pid": int|None}}``."""
        return {
            name: {"alive": s.alive, "pid": s.proc.pid if s.proc else None}
            for name, s in self._sessions.items()
        }
