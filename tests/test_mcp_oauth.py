"""lithe.bundles.mcp: OAuth for streamable-http servers (MCP Authorization
specification, protocol 2025-06-18).

Everything runs offline through ``httpx.MockTransport``: a scripted MCP
server that answers 401 until a bearer token it issued is presented, and a
scripted authorization server behind it (protected-resource metadata,
authorization-server metadata, dynamic registration, token endpoint). The
flow is driven step by step — discovery, registration, the authorizer's
code, the exchange, the retried request — through every way it can fail,
and the loopback authorizer is exercised over a real loopback socket with
no browser.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import http.client
import json
import logging
import threading
import traceback
import webbrowser
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import pytest

from _fakes import mock_async_clients
from lithe import AgentContext, ToolRegistry
from lithe.bundles.mcp import (LoopbackAuthorizer, MCPManager, MCPServerConfig,
                               MemoryTokenStore)

MCP = "https://mcp.test"
RESOURCE = f"{MCP}/mcp"
AS = "https://auth.test"
CODE = "good-code"
SECRET = "s3cret-client-secret"
LISTENER = "lithe-mcp-oauth-callback"


def _json(status: int, body: dict, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json=body, headers=headers or {})


class FakeOAuthServer:
    """One MockTransport handler playing the MCP server and its authorization
    server.

    State the test flips: ``access`` (access tokens the MCP server accepts),
    ``refresh`` (refresh tokens the authorization server honours), ``fail``
    (the step that answers with an error), ``registration`` (the registration
    endpoint offered, or None), ``always_401`` (reject even a fresh token),
    ``header`` / ``path_aware`` (where the metadata is published).
    """

    def __init__(self, *, header: bool = True, path_aware: bool = True,
                 as_path: str = "") -> None:
        self.header = header
        self.path_aware = path_aware
        self.as_path = as_path
        self.registration: str | None = f"{AS}/register"
        self.fail: str | None = None
        self.always_401 = False
        self.metadata_at = "aware"
        self.issuer: str | None = None
        self.metadata_overrides: dict = {}
        self.access: set[str] = set()
        self.refresh: set[str] = set()
        self.issued = 0
        self.requests: list[httpx.Request] = []
        self.registrations: list[dict] = []
        self.grants: list[dict] = []
        self.mcp_auth: list[str | None] = []
        self.deleted_with: str | None = None

    @property
    def prm_url(self) -> str:
        suffix = self.path_aware and "/mcp" or ""
        return f"{MCP}/.well-known/oauth-protected-resource{suffix}"

    @property
    def issuer_url(self) -> str:
        return f"{AS}{self.as_path}"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "mcp.test" \
                and not request.url.path.startswith("/.well-known/"):
            return self._mcp(request)
        if request.url.host in ("mcp.test", "auth.test"):
            return self._authorization_server(request)
        return _json(404, {"error": "unknown host"})

    def _mcp(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/mcp":
            return _json(404, {"error": "not found"})
        if request.method == "DELETE":
            self.deleted_with = request.headers.get("authorization")
            return httpx.Response(204)
        auth = request.headers.get("authorization")
        self.mcp_auth.append(auth)
        token = auth[len("Bearer "):] if auth and auth.startswith("Bearer ") else None
        if token not in self.access or self.always_401:
            extra = {"WWW-Authenticate": f'Bearer resource_metadata="{self.prm_url}"'} \
                if self.header else {}
            return _json(401, {"error": "unauthorized"}, extra)
        msg = json.loads(request.content)
        method = msg.get("method")
        if method == "initialize":
            return self._rpc(msg, {"protocolVersion": msg["params"]["protocolVersion"],
                                   "capabilities": {"tools": {}},
                                   "serverInfo": {"name": "fake-oauth"}},
                             {"Mcp-Session-Id": "sess-7"})
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return self._rpc(msg, {"tools": [
                {"name": "echo", "description": "回显",
                 "inputSchema": {"type": "object",
                                 "properties": {"text": {"type": "string"}}},
                 "annotations": {"readOnlyHint": True}}]})
        if method == "tools/call":
            text = (msg["params"].get("arguments") or {}).get("text", "")
            return self._rpc(msg, {"content": [{"type": "text", "text": f"echo:{text}"}]})
        return self._rpc(msg, None, error=f"unknown {method}")

    @staticmethod
    def _rpc(msg: dict, result: dict | None, headers: dict | None = None,
             *, error: str | None = None) -> httpx.Response:
        body: dict = {"jsonrpc": "2.0", "id": msg.get("id")}
        if error is None:
            body["result"] = result
        else:
            body["error"] = {"code": -32601, "message": error}
        return _json(200, body, headers)

    def _authorization_server(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/.well-known/oauth-protected-resource"):
            if self.fail == "prm" or path != self.prm_url.removeprefix(MCP):
                return _json(404, {"error": "not found"})
            return _json(200, {"resource": RESOURCE,
                               "authorization_servers": [self.issuer_url],
                               "bearer_methods_supported": ["header"]})
        if path == "/register":
            return self._register(request)
        if path == "/token":
            return self._token(request)
        if path in ("/.well-known/oauth-authorization-server" + self.as_path.rstrip("/"),
                    "/.well-known/oauth-authorization-server",
                    "/.well-known/openid-configuration",
                    self.as_path.rstrip("/") + "/.well-known/openid-configuration"):
            return self._metadata(path)
        return _json(404, {"error": "not found"})

    def _metadata(self, path: str) -> httpx.Response:
        """Publish at one location only (``metadata_at``), so the test sees
        which candidate the flow tried: the path-aware form and the root form
        coincide for an issuer without a path, as do the two OpenID ones."""
        root = self.as_path.rstrip("/")
        oidc = "/.well-known/openid-configuration"
        wanted = self.metadata_at
        if path == "/.well-known/oauth-authorization-server" + root:
            ok = wanted in (("aware",) if root else ("aware", "root"))
        elif path == "/.well-known/oauth-authorization-server":
            ok = wanted == "root"
        elif path == root + oidc:
            ok = wanted in (("appended",) if root else ("oidc", "appended"))
        else:
            ok = path == oidc and wanted == "oidc"
        if self.fail == "as" or not ok:
            return _json(404, {"error": "not found"})
        return _json(200, {
            "issuer": self.issuer or self.issuer_url,
            "authorization_endpoint": f"{AS}/authorize",
            "token_endpoint": f"{AS}/token",
            "registration_endpoint": self.registration,
            "response_types_supported": ["code"],
            "code_challenge_methods_supported": ["S256"],
            **self.metadata_overrides,
        })

    def _register(self, request: httpx.Request) -> httpx.Response:
        if self.registration is None:
            return _json(404, {"error": "not found"})
        if self.fail == "register":
            return _json(400, {"error": "invalid_redirect_uri",
                               "error_description": "redirect uri not allowed"})
        self.registrations.append(json.loads(request.content))
        return _json(200, {"client_id": "dyn-1", "client_name": "lithe-mcp",
                           "redirect_uris": ["http://127.0.0.1:1/callback"]})

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {key: values[-1]
                for key, values in parse_qs(request.content.decode()).items()}
        self.grants.append({"form": form,
                            "auth": request.headers.get("authorization")})
        if self.fail == "token":
            return _json(400, {"error": "invalid_grant",
                               "error_description": "code expired"})
        if self.fail == "token_down":
            return _json(503, {"error": "temporarily_unavailable"})
        grant = form.get("grant_type")
        if grant == "authorization_code" and form.get("code") == CODE:
            return _json(200, self._issue())
        if grant == "refresh_token" and form.get("refresh_token") in self.refresh:
            return _json(200, self._issue())
        return _json(400, {"error": "invalid_grant",
                           "error_description": "bad grant"})

    def _issue(self) -> dict:
        self.issued += 1
        access, refresh = f"access-{self.issued}", f"refresh-{self.issued}"
        self.access.add(access)
        self.refresh.add(refresh)
        return {"access_token": access, "token_type": "Bearer", "expires_in": 3600,
                "refresh_token": refresh, "scope": "read"}


class FakeAuthorizer:
    """Records the URL it was given and hands back a code — or the whole
    callback URL, or an error — like a host's real one would."""

    redirect_uri = "http://127.0.0.1:1/callback"

    def __init__(self, *, error: Exception | None = None, full_url: bool = False,
                 bad_state: bool = False) -> None:
        self.urls: list[str] = []
        self.error = error
        self.full_url = full_url
        self.bad_state = bad_state

    async def authorize(self, url: str) -> str:
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        if self.full_url or self.bad_state:
            state = "wrong-state" if self.bad_state else _query(url)["state"]
            return f"{self.redirect_uri}?code={CODE}&state={state}"
        return CODE


def _query(url: str) -> dict[str, str]:
    return {key: values[-1] for key, values in parse_qs(urlsplit(url).query).items()}


def _cfg(**over) -> MCPServerConfig:
    kw = {"name": "fake", "url": RESOURCE, "timeout": 5.0, "startup_timeout": 5.0,
          "oauth": True}
    kw.update(over)
    return MCPServerConfig(**kw)


def _steps(sent: list[httpx.Request]) -> list[str]:
    return [f"{request.method} {request.url.host}{request.url.path}"
            for request in sent]


def _ctx() -> AgentContext:
    return AgentContext(run_id="r", user_id="u")


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _loopback_get(port: int, path: str) -> tuple[int, str]:
    """A real loopback HTTP request, straight to the socket: no proxy, no httpx."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8")
    finally:
        conn.close()


def _listeners() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == LISTENER]


def _auth_url(auth: LoopbackAuthorizer, state: str = "st-1") -> str:
    return (f"https://auth.test/authorize?state={state}"
            f"&redirect_uri={quote(auth.redirect_uri)}")


# -- the flow, step by step --------------------------------------------------------


async def _attach(server: FakeOAuthServer, monkeypatch, *, authorizer=None,
                  store=None, **cfg_over) -> tuple[MCPManager, ToolRegistry, dict,
                                                   FakeAuthorizer, MemoryTokenStore]:
    mock_async_clients(monkeypatch, server)
    authorizer = authorizer if authorizer is not None else FakeAuthorizer()
    store = store if store is not None else MemoryTokenStore()
    mgr = MCPManager([_cfg(**cfg_over)], authorizer=authorizer, token_store=store)
    reg = ToolRegistry()
    return mgr, reg, await mgr.attach(reg), authorizer, store


@pytest.mark.parametrize("header,path_aware", [(True, True), (True, False),
                                               (False, True), (False, False)])
async def test_full_flow_discovers_registers_authorizes_and_retries(
        monkeypatch, header, path_aware):
    """401 → (WWW-Authenticate | well-known fallback) → authorization server
    metadata → dynamic registration → code → token → the retried request
    carries the bearer."""
    server = FakeOAuthServer(header=header, path_aware=path_aware)
    mgr, reg, report, authorizer, store = await _attach(server, monkeypatch)
    try:
        assert report["fake"] == ["fake__echo"], report
        steps = _steps(server.requests)
        assert steps[0] == "POST mcp.test/mcp", "initialize 先被 401 拒绝"
        prm_gets = [s for s in steps if "oauth-protected-resource" in s]
        if header:
            assert prm_gets == [f"GET mcp.test{server.prm_url.removeprefix(MCP)}"]
        elif path_aware:
            assert prm_gets == ["GET mcp.test/.well-known/oauth-protected-resource/mcp"]
        else:
            assert prm_gets == ["GET mcp.test/.well-known/oauth-protected-resource/mcp",
                                "GET mcp.test/.well-known/oauth-protected-resource"]
        prm_pos = max(i for i, s in enumerate(steps) if "oauth-protected-resource" in s)
        assert steps[prm_pos + 1:-4] == [
            "GET auth.test/.well-known/oauth-authorization-server",
            "POST auth.test/register"]
        assert steps[-4:] == ["POST auth.test/token"] + ["POST mcp.test/mcp"] * 3

        assert server.registrations == [{
            "client_name": "lithe-mcp",
            "redirect_uris": [authorizer.redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none"}]

        assert len(authorizer.urls) == 1
        auth_query = _query(authorizer.urls[0])
        assert authorizer.urls[0].startswith("https://auth.test/authorize?")
        assert auth_query["response_type"] == "code"
        assert auth_query["client_id"] == "dyn-1"
        assert auth_query["redirect_uri"] == authorizer.redirect_uri
        assert auth_query["resource"] == RESOURCE
        assert auth_query["code_challenge_method"] == "S256"
        assert auth_query["state"]

        grant = server.grants[0]
        form = grant["form"]
        assert grant["auth"] is None, "公共客户端不带 Authorization 头"
        assert form["grant_type"] == "authorization_code"
        assert form["code"] == CODE and form["client_id"] == "dyn-1"
        assert form["resource"] == RESOURCE
        assert form["redirect_uri"] == authorizer.redirect_uri
        assert _s256(form["code_verifier"]) == auth_query["code_challenge"]

        assert store.get("fake")["access_token"] == "access-1"
        assert store.get("fake")["client_id"] == "dyn-1"
        assert server.mcp_auth == [None] + ["Bearer access-1"] * 3

        again = await reg.dispatch("fake__echo", {"text": "再"}, _ctx())
        assert again.ok and again.content == "echo:再"
        assert len(authorizer.urls) == 1, "已有令牌：不再授权"
        assert server.issued == 1
        assert server.mcp_auth[-1] == "Bearer access-1"
    finally:
        await mgr.close()
    assert _steps(server.requests)[-1] == "DELETE mcp.test/mcp", "close 发 DELETE 结束会话"
    assert server.requests[-1].headers["authorization"] == "Bearer access-1"


@pytest.mark.parametrize("as_path,metadata_at,expected", [
    ("/tenant", "aware", "/.well-known/oauth-authorization-server/tenant"),
    ("/tenant", "root", "/.well-known/oauth-authorization-server"),
    ("/tenant", "appended", "/tenant/.well-known/openid-configuration"),
    ("", "oidc", "/.well-known/openid-configuration"),
])
async def test_authorization_server_metadata_location_fallbacks(
        monkeypatch, as_path, metadata_at, expected):
    """path-aware form first, then the root form, then OpenID discovery."""
    server = FakeOAuthServer(as_path=as_path)
    server.metadata_at = metadata_at
    mgr, _, report, _, _ = await _attach(server, monkeypatch)
    try:
        assert report["fake"] == ["fake__echo"], report
        tried = [s for s in _steps(server.requests) if s.startswith("GET auth.test")]
        assert tried[-1] == f"GET auth.test{expected}"
        assert tried.index(tried[-1]) == len(tried) - 1
    finally:
        await mgr.close()


async def test_scopes_and_configured_redirect_uri_reach_the_authorization_request(
        monkeypatch):
    server = FakeOAuthServer()
    mgr, _, report, authorizer, _ = await _attach(
        server, monkeypatch, oauth_scopes="read write",
        oauth_redirect_uri="http://127.0.0.1:43210/callback")
    try:
        assert report["fake"] == ["fake__echo"]
        assert _query(authorizer.urls[0])["scope"] == "read write"
        assert server.registrations[0]["redirect_uris"] == [
            "http://127.0.0.1:43210/callback"]
        assert server.grants[0]["form"]["redirect_uri"] == "http://127.0.0.1:43210/callback"
    finally:
        await mgr.close()


async def test_full_callback_url_from_the_authorizer_is_accepted(monkeypatch):
    """An authorizer may hand back the whole callback URL; the flow extracts the code."""
    server = FakeOAuthServer()
    mgr, _, report, _, store = await _attach(
        server, monkeypatch, authorizer=FakeAuthorizer(full_url=True))
    try:
        assert report["fake"] == ["fake__echo"]
        assert store.get("fake")["access_token"] == "access-1"
    finally:
        await mgr.close()


# -- refresh, pre-registered clients, concurrency ---------------------------------


async def test_second_401_refreshes_instead_of_reauthorizing(monkeypatch):
    server = FakeOAuthServer()
    mgr, reg, report, authorizer, store = await _attach(server, monkeypatch)
    try:
        assert report["fake"] == ["fake__echo"]
        server.access.clear()  # the access token expired; the refresh token lives on
        res = await reg.dispatch("fake__echo", {"text": "x"}, _ctx())
        assert res.ok and res.content == "echo:x"
        assert len(authorizer.urls) == 1, "有刷新令牌：不再打开授权"
        grants = [g["form"]["grant_type"] for g in server.grants]
        assert grants == ["authorization_code", "refresh_token"]
        refresh = server.grants[1]["form"]
        assert refresh["refresh_token"] == "refresh-1"
        assert refresh["resource"] == RESOURCE
        assert refresh["client_id"] == "dyn-1"
        assert store.get("fake")["access_token"] == "access-2"
        assert store.get("fake")["refresh_token"] == "refresh-2"
        assert server.mcp_auth[-2:] == ["Bearer access-1", "Bearer access-2"]
    finally:
        await mgr.close()


async def test_rejected_refresh_token_falls_back_to_authorization(monkeypatch):
    """A revoked refresh token must not be a dead end: the user signs in again."""
    server = FakeOAuthServer()
    mgr, reg, report, authorizer, _ = await _attach(server, monkeypatch)
    try:
        server.access.clear()
        server.refresh.clear()
        assert (await reg.dispatch("fake__echo", {"text": "x"}, _ctx())).ok
        assert len(authorizer.urls) == 2, "刷新被拒后重新走授权码流程"
        assert [g["form"]["grant_type"] for g in server.grants] == [
            "authorization_code", "refresh_token", "authorization_code"]
        assert server.mcp_auth[-2:] == ["Bearer access-1", "Bearer access-2"]
    finally:
        await mgr.close()


async def test_authorization_server_down_during_refresh_keeps_tokens_and_raises(
        monkeypatch):
    """A 5xx on refresh is not "token invalid": fail clearly, keep the store."""
    server = FakeOAuthServer()
    mgr, reg, report, authorizer, store = await _attach(server, monkeypatch)
    try:
        server.access.clear()
        server.fail = "token_down"
        res = await reg.dispatch("fake__echo", {"text": "x"}, _ctx())
        assert res.ok is False and res.summary == "MCP 调用失败"
        assert "刷新访问令牌被拒绝" in res.content and "HTTP 503" in res.content
        assert len(authorizer.urls) == 1
        assert store.get("fake") is not None, "服务端故障不等于令牌失效"
    finally:
        await mgr.close()


async def test_preregistered_confidential_client_skips_registration(monkeypatch):
    server = FakeOAuthServer()
    server.registration = None
    mgr, _, report, _, store = await _attach(
        server, monkeypatch, oauth_client_id="pre-1", oauth_client_secret=SECRET)
    try:
        assert report["fake"] == ["fake__echo"]
        assert server.registrations == []
        assert "POST auth.test/register" not in _steps(server.requests)
        grant = server.grants[0]
        expected = "Basic " + base64.b64encode(f"pre-1:{SECRET}".encode()).decode()
        assert grant["auth"] == expected, "机密客户端用 client_secret_basic"
        assert grant["form"]["client_id"] == "pre-1"
        assert "client_secret" not in grant["form"], "秘密不进表单"
        assert store.get("fake")["client_id"] == "pre-1"
    finally:
        await mgr.close()


async def test_token_survives_a_session_restart(monkeypatch):
    """The store is the manager's, not the session's: a rebuilt session sends
    the token its predecessor obtained."""
    server = FakeOAuthServer()
    mgr, _, report, authorizer, _ = await _attach(server, monkeypatch)
    try:
        assert report["fake"] == ["fake__echo"]
        await mgr._sessions["fake"].close()
        assert await mgr.revive("fake")
        assert server.mcp_auth[-2:] == ["Bearer access-1", "Bearer access-1"]
        assert len(authorizer.urls) == 1
    finally:
        await mgr.close()


async def test_parallel_401s_authorize_once(monkeypatch):
    """READ 工具并行分发：两个同时撞上 401 的请求只授权一次。"""
    server = FakeOAuthServer()
    mgr, reg, report, authorizer, _ = await _attach(server, monkeypatch)
    try:
        assert report["fake"] == ["fake__echo"]
        server.access.clear()
        server.refresh.clear()
        results = await asyncio.gather(
            reg.dispatch("fake__echo", {"text": "a"}, _ctx()),
            reg.dispatch("fake__echo", {"text": "b"}, _ctx()),
            reg.dispatch("fake__echo", {"text": "c"}, _ctx()),
        )
        assert [r.content for r in results] == ["echo:a", "echo:b", "echo:c"]
        assert len(authorizer.urls) == 2, "本轮三个并发 401 只授权一次"
        assert len(server.registrations) == 1
    finally:
        await mgr.close()


async def test_stored_token_wins_over_a_static_header(monkeypatch):
    server = FakeOAuthServer()
    mgr, _, report, _, _ = await _attach(
        server, monkeypatch, headers={"Authorization": "Bearer static-key"})
    try:
        assert report["fake"] == ["fake__echo"]
        assert server.mcp_auth == ["Bearer static-key"] + ["Bearer access-1"] * 3
    finally:
        await mgr.close()


# -- failures: clear errors, nothing stored ----------------------------------------


@pytest.mark.parametrize("fail,needle,authorizations", [
    ("prm", "找不到受保护资源元数据", 0),
    ("as", "找不到授权服务器元数据", 0),
    ("register", "动态客户端注册被拒绝", 0),
    ("token", "授权码换取令牌被拒绝", 1),
    ("none", "不支持动态客户端注册", 0),
    ("issuer", "issuer", 0),
    ("types", "response_types_supported", 0),
    ("pkce", "PKCE S256", 0),
    ("https", "HTTPS", 0),
])
async def test_flow_failures_are_clear_and_store_no_token(
        monkeypatch, fail, needle, authorizations):
    """Each step can fail on its own; every failure names the step in its
    message, reaches the host through the attach report, and leaves the
    store empty."""
    server = FakeOAuthServer()
    if fail == "none":
        server.registration = None
    elif fail == "issuer":
        server.issuer = "https://other.test"
    elif fail == "types":
        server.metadata_overrides = {"response_types_supported": ["token"]}
    elif fail == "pkce":
        server.metadata_overrides = {"code_challenge_methods_supported": ["plain"]}
    elif fail == "https":
        server.metadata_overrides = {"token_endpoint": "http://auth.test/token"}
    else:
        server.fail = fail
    mgr, _, report, authorizer, store = await _attach(server, monkeypatch)
    try:
        assert isinstance(report["fake"], str) and "启动失败" in report["fake"]
        assert needle in report["fake"], report["fake"]
        assert store.get("fake") is None, "失败不得留下令牌"
        assert len(authorizer.urls) == authorizations
    finally:
        await mgr.close()


async def test_token_the_server_keeps_rejecting_is_reported_not_looped(monkeypatch):
    """A token the authorization server issued but the MCP server refuses:
    the request is retried once and then reported — no second authorization,
    no loop."""
    server = FakeOAuthServer()
    server.always_401 = True
    mgr, _, report, authorizer, _ = await _attach(server, monkeypatch)
    try:
        assert "401" in report["fake"] and "仍拒绝访问令牌" in report["fake"]
        assert len(authorizer.urls) == 1
        assert len(server.grants) == 1
        assert _steps(server.requests).count("POST mcp.test/mcp") == 2, "原请求只重试一次"
    finally:
        await mgr.close()


async def test_no_registration_and_no_client_tells_the_host_what_to_configure(
        monkeypatch):
    server = FakeOAuthServer()
    server.registration = None
    mgr, _, report, _, _ = await _attach(server, monkeypatch)
    try:
        message = report["fake"]
        assert "oauth_client_id" in message and "oauth_redirect_uri" in message
        assert "https://auth.test" in message, "只出现 scheme://host"
    finally:
        await mgr.close()


async def test_authorizer_raising_gives_its_error_and_stores_no_token(monkeypatch):
    server = FakeOAuthServer()
    denied = RuntimeError("用户在授权页面点了拒绝")
    mgr, _, report, authorizer, store = await _attach(
        server, monkeypatch, authorizer=FakeAuthorizer(error=denied))
    try:
        assert "获取授权码失败：用户在授权页面点了拒绝" in report["fake"]
        assert store.get("fake") is None
        assert len(authorizer.urls) == 1
    finally:
        await mgr.close()


async def test_a_refused_authorization_is_not_asked_for_again_at_once(monkeypatch):
    """Nobody at the machine: the next call inside the while fails with the
    same error at once, instead of waiting out the authorizer's timeout
    again; after the while the flow starts over."""
    server = FakeOAuthServer()
    authorizer = FakeAuthorizer(error=RuntimeError("用户在授权页面点了拒绝"))
    mgr, _, report, authorizer, store = await _attach(
        server, monkeypatch, authorizer=authorizer)
    try:
        first = report["fake"]
        assert "获取授权码失败" in first and len(authorizer.urls) == 1
        for _ in range(3):
            again = await mgr.attach(ToolRegistry())
            assert again["fake"] == first, "同一分钟内带着同样的错误立刻失败"
        assert len(authorizer.urls) == 1, "没有再次打开授权页"
        # the while over: the flow is started again
        mgr._server_auth(mgr.configs["fake"])._refused = (0.0, "expired")
        third = await mgr.attach(ToolRegistry())
        assert len(authorizer.urls) == 2 and "获取授权码失败" in third["fake"]
        assert store.get("fake") is None
    finally:
        await mgr.close()


async def test_authorizer_timing_out_is_not_read_as_a_call_timeout(monkeypatch):
    """A custom authorizer raising asyncio.TimeoutError must surface as an
    authorization failure, not as ``MCP 调用超时``."""
    server = FakeOAuthServer()
    mgr, _, report, _, store = await _attach(
        server, monkeypatch, authorizer=FakeAuthorizer(error=asyncio.TimeoutError()))
    try:
        assert "获取授权码失败" in report["fake"]
        assert "调用超时" not in report["fake"]
        assert store.get("fake") is None
    finally:
        await mgr.close()


async def test_state_mismatch_is_refused(monkeypatch):
    server = FakeOAuthServer()
    mgr, _, report, authorizer, store = await _attach(
        server, monkeypatch, authorizer=FakeAuthorizer(full_url=True, bad_state=True))
    try:
        assert "state" in report["fake"] and "拒绝" in report["fake"]
        assert store.get("fake") is None
        assert server.grants == [], "state 不对：根本不去换令牌"
    finally:
        await mgr.close()


async def test_oauth_off_gives_only_the_hint(monkeypatch):
    server = FakeOAuthServer()
    authorizer = FakeAuthorizer()
    store = MemoryTokenStore()
    mock_async_clients(monkeypatch, server)
    mgr = MCPManager([_cfg(oauth=False)], authorizer=authorizer, token_store=store)
    try:
        report = await mgr.attach(ToolRegistry())
        assert isinstance(report["fake"], str) and "启动失败" in report["fake"]
        assert "HTTP 401" in report["fake"]
        assert "oauth=True" in report["fake"], "提示宿主可以开启 OAuth"
        assert _steps(server.requests) == ["POST mcp.test/mcp"], "不发现、不注册、不授权"
        assert authorizer.urls == [] and store.get("fake") is None
    finally:
        await mgr.close()


async def test_secrets_never_reach_logs_or_exception_chains(monkeypatch, caplog):
    """Every secret of the flow — the client secret, the Basic header, every
    token, the PKCE verifier, the state, the code — must appear in no log
    line, no raised message and no chained exception, on the failing path as
    on the succeeding one."""
    server = FakeOAuthServer()
    authorizer = FakeAuthorizer()
    mock_async_clients(monkeypatch, server)
    mgr = MCPManager([_cfg(oauth_client_id="pre-1", oauth_client_secret=SECRET,
                           oauth_scopes="read write")],
                     authorizer=authorizer, token_store=MemoryTokenStore())
    reg = ToolRegistry()

    def _secrets() -> list[str]:
        found = [SECRET, "Basic ", "pre-1:", CODE]
        found += sorted(server.access) + sorted(server.refresh)
        for url in authorizer.urls:
            query = _query(url)
            found += [query["state"], query["code_challenge"]]
        for grant in server.grants:
            found += [grant["form"].get("code_verifier") or "",
                      grant["form"].get("refresh_token") or "", grant["auth"] or ""]
        return [secret for secret in found if secret]

    with caplog.at_level(logging.DEBUG):
        try:
            report = await mgr.attach(reg)
            assert report["fake"] == ["fake__echo"], report
            # The failing path, call by call: a 401 whose refresh token is
            # dead and whose re-authorization is refused; then a token
            # endpoint that answers 503, raised with its full chain rendered.
            server.access.clear()
            server.refresh.clear()
            authorizer.error = RuntimeError("用户离开")
            res = await reg.dispatch("fake__echo", {"text": "x"}, _ctx())
            assert res.ok is False
            authorizer.error = None
            server.fail = "token_down"
            # A refused authorization holds the next calls off for a minute
            # (they fail with its error, as the line above just saw); what
            # follows is what a call after that minute does.
            mgr._server_auth(mgr.configs["fake"])._refused = None
            with pytest.raises(RuntimeError) as raised:
                await mgr._sessions["fake"].call("tools/list")
            chain = "".join(traceback.format_exception(
                raised.type, raised.value, raised.tb))
        finally:
            await mgr.close()
    text = caplog.text + str(raised.value) + chain + res.content
    assert caplog.text.strip(), "流程确实写了日志"
    secrets = _secrets()
    assert len(secrets) >= 10
    for secret in secrets:
        assert secret not in text, f"秘密泄漏：{secret[:12]}…"
    assert "用户离开" in res.content, "错误原因仍然可读"
    assert "HTTP 503" in str(raised.value)


# -- the loopback authorizer, over a real loopback socket --------------------------


async def test_loopback_authorizer_resolves_the_code_and_stops_its_thread(capsys):
    auth = LoopbackAuthorizer(open_browser=False, timeout=5.0)
    assert _listeners() == []
    task = asyncio.create_task(auth.authorize(_auth_url(auth)))
    try:
        status, body = await asyncio.to_thread(
            _loopback_get, urlsplit(auth.redirect_uri).port,
            "/callback?code=abc&state=st-1")
        assert status == 200 and "授权完成" in body
        assert await asyncio.wait_for(task, 5.0) == "abc"
    finally:
        auth.close()
    assert _listeners() == [], "回调到达后监听线程必须结束"
    assert auth.redirect_uri.startswith("http://127.0.0.1:") and \
        auth.redirect_uri.endswith("/callback")
    out = capsys.readouterr().out
    assert "https://auth.test/authorize" in out, "授权地址打印给用户"


async def test_loopback_authorizer_refuses_a_state_mismatch():
    auth = LoopbackAuthorizer(open_browser=False, timeout=5.0)
    port = urlsplit(auth.redirect_uri).port
    task = asyncio.create_task(auth.authorize(_auth_url(auth)))
    try:
        status, body = await asyncio.to_thread(
            _loopback_get, port, "/callback?code=abc&state=WRONG")
        assert status == 400 and "state 不匹配" in body
        status, _ = await asyncio.to_thread(_loopback_get, port, "/favicon.ico")
        assert status == 404
        await asyncio.sleep(0.05)
        assert not task.done(), "错误 state 或无关请求不得完成授权"
        status, _ = await asyncio.to_thread(
            _loopback_get, port, "/callback?code=abc&state=st-1")
        assert status == 200
        assert await asyncio.wait_for(task, 5.0) == "abc"
    finally:
        auth.close()
    assert _listeners() == []


async def test_loopback_authorizer_times_out_with_a_clear_error():
    auth = LoopbackAuthorizer(open_browser=False, timeout=0.3)
    with pytest.raises(RuntimeError, match="超时"):
        await auth.authorize(_auth_url(auth))
    assert _listeners() == [], "超时后监听线程必须结束"
    auth.close()


async def test_loopback_authorizer_reports_a_refused_authorization():
    auth = LoopbackAuthorizer(open_browser=False, timeout=5.0)
    task = asyncio.create_task(auth.authorize(_auth_url(auth)))
    try:
        status, body = await asyncio.to_thread(
            _loopback_get, urlsplit(auth.redirect_uri).port,
            "/callback?error=access_denied&error_description=<script>x</script>"
            "&state=st-1")
        assert status == 400 and "<script>" not in body
        with pytest.raises(RuntimeError, match="access_denied"):
            await asyncio.wait_for(task, 5.0)
    finally:
        auth.close()
    assert _listeners() == []


async def test_loopback_authorizer_cancellation_leaves_no_thread():
    auth = LoopbackAuthorizer(open_browser=False, timeout=30.0)
    task = asyncio.create_task(auth.authorize(_auth_url(auth)))
    await asyncio.sleep(0.1)
    assert len(_listeners()) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _listeners() == [], "取消后监听线程必须结束"
    auth.close()


async def test_close_aborts_a_pending_authorization():
    auth = LoopbackAuthorizer(open_browser=False, timeout=30.0)
    task = asyncio.create_task(auth.authorize(_auth_url(auth)))
    await asyncio.sleep(0.1)
    auth.close()
    with pytest.raises(RuntimeError, match="中止"):
        await asyncio.wait_for(task, 5.0)
    assert _listeners() == []
    # closed is not broken: the next authorization binds a fresh port
    task = asyncio.create_task(auth.authorize(_auth_url(auth)))
    status, _ = await asyncio.to_thread(
        _loopback_get, urlsplit(auth.redirect_uri).port,
        "/callback?code=again&state=st-1")
    assert status == 200 and await asyncio.wait_for(task, 5.0) == "again"
    auth.close()


async def test_loopback_authorizer_follows_a_pinned_loopback_port():
    """A config's ``oauth_redirect_uri`` with an explicit port is listened on."""
    auth = LoopbackAuthorizer(open_browser=False, timeout=5.0)
    port = urlsplit(auth.redirect_uri).port
    url = (f"https://auth.test/authorize?state=s"
           f"&redirect_uri={quote(f'http://127.0.0.1:{port}/callback')}")
    task = asyncio.create_task(auth.authorize(url))
    try:
        status, _ = await asyncio.to_thread(
            _loopback_get, port, "/callback?code=abc&state=s")
        assert status == 200
        assert await asyncio.wait_for(task, 5.0) == "abc"
    finally:
        auth.close()


async def test_loopback_authorizer_refuses_a_non_loopback_redirect():
    auth = LoopbackAuthorizer(open_browser=False, timeout=1.0)
    with pytest.raises(RuntimeError, match="LoopbackAuthorizer"):
        await auth.authorize("https://auth.test/authorize?state=s"
                             "&redirect_uri=https://app.example.com/cb")
    assert _listeners() == []
    auth.close()


async def test_default_authorizer_end_to_end_without_a_browser(monkeypatch, capsys):
    """No authorizer given: the manager builds the loopback one, registers
    its redirect URI dynamically, and the callback — driven here in place of
    the browser — completes the flow. ``close()`` releases the port."""
    server = FakeOAuthServer()
    seen: dict = {}

    def fake_open(url: str) -> bool:
        query = _query(url)
        redirect = urlsplit(query["redirect_uri"])
        seen["status"], _ = _loopback_get(
            redirect.port, f"{redirect.path}?code={CODE}&state={query['state']}")
        return True

    monkeypatch.setattr(webbrowser, "open", fake_open)
    mock_async_clients(monkeypatch, server)
    mgr = MCPManager([_cfg(oauth=True)])
    try:
        report = await mgr.attach(ToolRegistry())
        assert report["fake"] == ["fake__echo"], report
        registered = server.registrations[0]["redirect_uris"][0]
        assert registered.startswith("http://127.0.0.1:") and registered.endswith("/callback")
        assert seen["status"] == 200
        assert "https://auth.test/authorize" in capsys.readouterr().out
        assert isinstance(mgr.authorizer, LoopbackAuthorizer)
    finally:
        await mgr.close()
    assert mgr.authorizer._server is None, "close() 释放回环端口"
    assert _listeners() == []


async def test_host_supplied_authorizer_is_not_closed_by_the_manager(monkeypatch):
    """Ownership: the manager closes only the authorizer it built itself."""
    auth = LoopbackAuthorizer(open_browser=False, timeout=5.0)
    port = urlsplit(auth.redirect_uri).port
    server = FakeOAuthServer()
    mock_async_clients(monkeypatch, server)
    mgr = MCPManager([_cfg(oauth=False)], authorizer=auth)
    await mgr.close()
    assert auth._server is not None and auth._server.server_port == port
    auth.close()


async def test_no_console_and_no_browser_do_not_break_the_flow(monkeypatch):
    """A windowed host (``sys.stdout`` is None) whose browser will not start
    still gets its callback through — print and browser are conveniences."""
    import sys

    def broken_open(url: str) -> bool:
        raise OSError("no browser here")

    monkeypatch.setattr(webbrowser, "open", broken_open)
    monkeypatch.setattr(sys, "stdout", None)
    auth = LoopbackAuthorizer(open_browser=True, timeout=5.0)
    task = asyncio.create_task(auth.authorize(_auth_url(auth)))
    try:
        status, _ = await asyncio.to_thread(
            _loopback_get, urlsplit(auth.redirect_uri).port,
            "/callback?code=abc&state=st-1")
        assert status == 200 and await asyncio.wait_for(task, 5.0) == "abc"
    finally:
        monkeypatch.undo()
        auth.close()


async def test_listener_cleanup_runs_even_when_the_executor_is_gone(monkeypatch):
    """The listener must not outlive a cancellation that also takes the
    executor away with it: the cleanup falls back to running inline."""
    from lithe.bundles.mcp import _off_loop

    ran: list[int] = []

    async def gone(fn):
        raise RuntimeError("cannot schedule new futures after shutdown")

    async def cancelled(fn):
        raise asyncio.CancelledError()

    monkeypatch.setattr(asyncio, "to_thread", gone)
    await _off_loop(lambda: ran.append(1))
    assert ran == [1]
    monkeypatch.setattr(asyncio, "to_thread", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await _off_loop(lambda: ran.append(2))
    assert ran == [1, 2], "内联执行清理后再传播取消"
