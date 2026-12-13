"""The OpenCode Go frontend (:mod:`lithe.transports.vendors.opencode_go`):
what it adds to the three protocols, checked on the wire.

``tests/test_frontends_conformance.py`` runs every frontend through one
exercise against recorded replies; these are the rules that are this
frontend's alone, which no protocol states:

- which path a model takes (the model table), whichever root the host
  names, and how an address that already names a protocol's root pins that
  protocol instead;
- the session header: the run's value, never a fixed one, and none at all
  without one — and through the runtime, the run's id;
- auth: Bearer on every path, beside the Messages protocol's own
  ``x-api-key``, with a host's own ``Authorization`` kept;
- the client's name (``User-Agent``), unless the host already sends one;
- composition: every call reaches exactly one protocol frontend, with the
  address, the key, the model and the headers decided here and everything
  else as it was given; the body is that frontend's own;
- the preset: ``apply_preset("opencode_go")`` is a runnable configuration
  whose name and default address both say Go — the one root that was
  verified — and the pay-as-you-go root is the same frontend under another
  address.

Nothing here touches the network: ``httpx.MockTransport`` answers each
protocol in its own shape, and stand-ins stand in for the protocol
frontends where the call itself is what is under test.
"""
from __future__ import annotations

import json

import httpx
import pytest

from lithe import AgentContext, AgentRuntime, LLMConfig, RunStats, ToolRegistry, __version__
from lithe.bundles.providers import PRESETS, apply_preset, known_providers
from lithe.transports import make_transport
from lithe.transports.vendors.opencode_go import BASE_URL, OpenCodeGoTransport, route

from _fakes import mock_client

_MESSAGE = [{"role": "user", "content": "hi"}]

# The pay-as-you-go root: the same gateway under another address, as its
# catalog says — the frontend takes any root through ``base_url``.
PAYG = "https://opencode.ai/inference"

# the frontend's own table, for a model no preset entry names: model → (the
# API it is sent to, the root its frontend takes, its endpoint). The entries
# of the ``opencode_go`` preset decide before it (Go's catalog makes Qwen and
# MiniMax native to Messages and Grok to Responses)
_MODELS = {
    "claude-haiku-5-5": ("messages", "/anthropic/v1", "/anthropic/v1/messages"),
    "gpt-6-luna": ("responses", "/openai/v1/responses", "/openai/v1/responses"),
    "deepseek-v4.1-flash": ("chat", "/openai/v1", "/openai/v1/chat/completions"),
    "qwen3.8-flash": ("chat", "/openai/v1", "/openai/v1/chat/completions"),
    "minimax-m3": ("chat", "/openai/v1", "/openai/v1/chat/completions"),
}


def _reply(request: httpx.Request) -> httpx.Response:
    """Each protocol's own minimal answer, by the path the request took."""
    path = request.url.path
    if path.endswith("/responses"):
        return httpx.Response(200, json={
            "status": "completed", "output": [{"type": "message", "role": "assistant",
                                               "content": [{"type": "output_text", "text": "ok"}]}],
            "usage": {"input_tokens": 1, "output_tokens": 1}})
    if path.endswith("/messages"):
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1}})
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})


async def _sent(model: str, *, base_url: str = BASE_URL,
                messages: list | None = None, **kw) -> httpx.Request:
    """One call through the frontend; the one request it put on the wire."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _reply(request)

    async with mock_client(handler) as client:
        result = await OpenCodeGoTransport().complete(
            client, base_url=base_url, api_key="k", model=model,
            messages=[dict(m) for m in (messages or _MESSAGE)], **kw)
    (request,) = sent
    assert result["content"] == "ok"
    return request


# --- which path a model takes ------------------------------------------------------


@pytest.mark.parametrize("root", [BASE_URL, PAYG],
                         ids=["go", "pay-as-you-go"])
@pytest.mark.parametrize("model", sorted(_MODELS))
async def test_a_model_takes_the_path_it_is_native_to(root, model):
    api, frontend_root, endpoint = _MODELS[model]
    assert route(root, model) == (api, root + frontend_root)
    request = await _sent(model, base_url=root)
    assert str(request.url) == root + endpoint


@pytest.mark.parametrize("address, model, endpoint", [
    (BASE_URL + "/anthropic/v1", "gpt-6-luna", "/anthropic/v1/messages"),
    (BASE_URL + "/openai/v1/responses", "claude-haiku-5-5", "/openai/v1/responses"),
    (BASE_URL + "/openai/v1", "claude-haiku-5-5", "/openai/v1/chat/completions"),
    # a trailing slash is the same address; the longest path is matched first,
    # so the Responses endpoint is not taken for the chat root it ends with
    (BASE_URL + "/openai/v1/responses/", "gpt-6-luna", "/openai/v1/responses"),
    (BASE_URL + "/", "gpt-6-luna", "/openai/v1/responses"),
])
async def test_an_address_that_names_a_protocol_s_root_pins_that_protocol(
    address, model, endpoint,
):
    request = await _sent(model, base_url=address)
    assert str(request.url) == BASE_URL + endpoint


# --- which protocol: the address, the call, the model table ------------------------


@pytest.mark.parametrize("model, named, endpoint", [
    ("qwen3.8-flash", "messages", "/anthropic/v1/messages"),
    ("qwen3.8-flash", "responses", "/openai/v1/responses"),
    ("claude-haiku-5-5", "chat", "/openai/v1/chat/completions"),
    ("gpt-6-luna", "chat", "/openai/v1/chat/completions"),
])
async def test_a_protocol_named_for_the_call_beats_the_model_table(model, named, endpoint):
    """``LLMConfig.protocol``：预设条目或宿主点名的协议，优先于前端的模型表。"""
    assert route(BASE_URL, model, named)[0] == named
    request = await _sent(model, protocol=named)
    assert str(request.url) == BASE_URL + endpoint
    assert request.headers["authorization"] == "Bearer k"


@pytest.mark.parametrize("address, named, endpoint", [
    (BASE_URL + "/openai/v1", "messages", "/openai/v1/chat/completions"),
    (BASE_URL + "/anthropic/v1", "chat", "/anthropic/v1/messages"),
])
async def test_an_address_that_names_a_protocol_s_root_beats_a_named_protocol(
    address, named, endpoint,
):
    """地址本身指明了协议的根时，以地址为准：地址是宿主写下的字面路径。"""
    request = await _sent("gpt-6-luna", base_url=address, protocol=named)
    assert str(request.url) == BASE_URL + endpoint


async def test_a_protocol_the_gateway_does_not_serve_is_refused_by_name():
    with pytest.raises(ValueError, match="protocol"):
        route(BASE_URL, "gpt-6-luna", "grpc")
    with pytest.raises(ValueError, match="protocol"):
        await _sent("gpt-6-luna", protocol="grpc")


async def test_the_named_protocol_is_spent_on_the_choice_of_path():
    """协议在前端里用掉：协议前端收到的调用里没有这个参数，和会话标识一样。"""
    frontends = {api: _Protocol(api) for api in ("chat", "responses", "messages")}
    transport = OpenCodeGoTransport()
    transport._frontends = frontends
    given = dict(api_key="k", messages=[dict(m) for m in _MESSAGE], session_id="s-1")
    result = await transport.complete(
        None, base_url=BASE_URL, model="minimax-m3", protocol="messages", **given)
    assert result["content"] == "via messages"
    parts = [p async for p in transport.complete_stream(
        None, base_url=BASE_URL, model="gpt-6-luna", protocol="chat", **given)]
    assert parts[-1]["result"]["content"] == "via chat"
    assert [len(f.calls) for f in frontends.values()] == [1, 0, 1]
    for frontend in frontends.values():
        for call in frontend.calls:
            assert not {"protocol", "session_id"} & set(call)


async def test_through_the_runtime_the_config_s_protocol_picks_the_path():
    cfg = LLMConfig(model="qwen3.8-flash", base_url=BASE_URL, api_key="k",
                    transport="opencode_go", protocol="messages")
    sent: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _reply(request)

    stats = RunStats()
    async with mock_client(handler) as client:
        rt = AgentRuntime(ToolRegistry(), cfg, http_client=client)
        async for _ in rt.run(AgentContext(run_id="run-7", user_id="u"),
                              [dict(m) for m in _MESSAGE], [], stats=stats):
            pass
    assert stats.status == "done", stats.error
    (request,) = sent
    assert str(request.url) == BASE_URL + "/anthropic/v1/messages"


async def test_the_preset_s_protocol_reaches_the_wire():
    """预设条目里的协议路径经 LLMConfig.protocol 到达线路，不再只靠前端的模型表；
    宿主点名的协议盖过条目的。"""
    for model, endpoint in (("claude-haiku-5-5", "/anthropic/v1/messages"),
                            ("gpt-6-luna", "/openai/v1/responses"),
                            ("qwen3.8-flash", "/anthropic/v1/messages"),
                            ("minimax-m3", "/anthropic/v1/messages"),
                            ("grok-4.7", "/openai/v1/responses"),
                            ("kimi-k3", "/openai/v1/chat/completions")):
        cfg = LLMConfig(**apply_preset("opencode_go", model=model, api_key="k"))
        request = await _sent(cfg.model, protocol=cfg.protocol)
        assert str(request.url) == BASE_URL + endpoint, model
    cfg = LLMConfig(**apply_preset("opencode_go", model="claude-haiku-5-5", api_key="k",
                                   protocol="chat"))
    request = await _sent(cfg.model, protocol=cfg.protocol)
    assert str(request.url) == BASE_URL + "/openai/v1/chat/completions"


# --- the session header ------------------------------------------------------------


@pytest.mark.parametrize("model", sorted(_MODELS))
async def test_the_session_id_goes_out_as_the_session_header(model):
    request = await _sent(model, session_id="s-1")
    assert request.headers["x-opencode-session"] == "s-1"


async def test_with_no_session_id_no_session_header_is_sent():
    # not even one a host put in its headers by hand: the header is a run's
    # own, and a fixed value would fold every run into one session
    request = await _sent("gpt-6-luna",
                          extra_headers={"x-opencode-session": "static"})
    assert "x-opencode-session" not in request.headers


async def test_the_run_s_session_wins_over_a_static_header():
    request = await _sent("gpt-6-luna", session_id="run-s",
                          extra_headers={"X-Opencode-Session": "static"})
    assert request.headers.get_list("x-opencode-session") == ["run-s"]


async def test_through_the_runtime_a_run_speaks_under_its_own_id():
    """``transport="opencode_go"`` resolves through the registry, and a run
    whose host set no session puts its id in the header: the first frontend
    to put ``session_id`` on any wire."""
    assert isinstance(make_transport("opencode_go"), OpenCodeGoTransport)
    sent: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _reply(request)

    cfg = LLMConfig(model="gpt-6-luna", base_url=BASE_URL, api_key="k",
                    transport="opencode_go")
    stats = RunStats()
    async with mock_client(handler) as client:
        rt = AgentRuntime(ToolRegistry(), cfg, http_client=client)
        async for _ in rt.run(AgentContext(run_id="run-7", user_id="u"),
                              [dict(m) for m in _MESSAGE], [], stats=stats):
            pass
    assert stats.status == "done", stats.error
    (request,) = sent
    assert request.headers["x-opencode-session"] == "run-7"
    assert str(request.url) == BASE_URL + "/openai/v1/responses"


# --- auth and the client's name ----------------------------------------------------


@pytest.mark.parametrize("model", sorted(_MODELS))
async def test_bearer_on_every_path(model):
    request = await _sent(model)
    assert request.headers["authorization"] == "Bearer k"


async def test_the_messages_path_carries_the_protocol_s_own_key_beside_the_bearer():
    request = await _sent("claude-haiku-5-5")
    assert request.headers["authorization"] == "Bearer k"
    assert request.headers["x-api-key"] == "k"
    # on the other two paths the protocol has no second auth header
    request = await _sent("gpt-6-luna")
    assert "x-api-key" not in request.headers


@pytest.mark.parametrize("spelling", ["Authorization", "authorization"])
async def test_a_host_s_own_authorization_on_the_messages_path_is_kept(spelling):
    request = await _sent("claude-haiku-5-5",
                          extra_headers={spelling: "Bearer host-key"})
    assert request.headers.get_list("authorization") == ["Bearer host-key"]
    assert request.headers["x-api-key"] == "k"


@pytest.mark.parametrize("model", sorted(_MODELS))
async def test_the_client_names_itself_unless_the_host_already_does(model):
    request = await _sent(model)
    assert request.headers.get_list("user-agent") == [f"lithe/{__version__}"]
    for spelling in ("User-Agent", "user-agent"):
        request = await _sent(model, extra_headers={spelling: "host/1.0"})
        assert request.headers.get_list("user-agent") == ["host/1.0"]


# --- composition -------------------------------------------------------------------


async def test_the_body_is_the_protocol_frontend_s_own():
    messages = [{"role": "system", "content": "SYS"}, *_MESSAGE]

    request = await _sent("deepseek-v4.1-flash", messages=messages,
                          max_tokens=64, temperature=0.2, extra_body={"top_p": 0.9})
    body = json.loads(request.content)
    assert body["model"] == "deepseek-v4.1-flash" and "input" not in body
    assert body["messages"][0] == {"role": "system", "content": "SYS"}
    assert body["max_tokens"] == 64 and body["temperature"] == 0.2
    assert body["top_p"] == 0.9

    request = await _sent("gpt-6-luna", messages=messages, max_tokens=64)
    body = json.loads(request.content)
    assert body["model"] == "gpt-6-luna" and "messages" not in body
    assert body["instructions"] == "SYS"
    assert body["input"] == [{"role": "user",
                              "content": [{"type": "input_text", "text": "hi"}]}]
    assert body["max_output_tokens"] == 64 and "temperature" not in body

    request = await _sent("claude-haiku-5-5", messages=messages, max_tokens=64)
    body = json.loads(request.content)
    assert body["model"] == "claude-haiku-5-5" and "input" not in body
    assert body["max_tokens"] == 64


class _Protocol:
    """A stand-in for a protocol frontend: writes down each call it is given."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[dict] = []

    def _result(self) -> dict:
        return {"content": f"via {self.name}", "tool_calls": [], "usage": {},
                "reasoning": []}

    async def complete(self, client, **kw):
        self.calls.append(kw)
        return self._result()

    async def complete_stream(self, client, **kw):
        self.calls.append(kw)
        yield {"delta": "ok"}
        yield {"result": self._result()}


async def test_a_call_reaches_exactly_one_protocol_frontend_the_rest_untouched():
    frontends = {api: _Protocol(api) for api in ("chat", "responses", "messages")}
    transport = OpenCodeGoTransport()
    transport._frontends = frontends
    given = dict(api_key="k", messages=[dict(m) for m in _MESSAGE], max_tokens=64,
                 temperature=0.2, reasoning_effort="low", extra_body={"top_p": 0.9})

    result = await transport.complete(
        None, base_url=BASE_URL, model="gpt-6-luna", session_id="s-1", **given)
    assert result["content"] == "via responses"
    parts = [p async for p in transport.complete_stream(
        None, base_url=BASE_URL, model="deepseek-v4.1-flash",
        session_id="s-1", **given)]
    assert parts[-1]["result"]["content"] == "via chat"
    assert [len(f.calls) for f in frontends.values()] == [1, 1, 0]

    for call, model, root in (
        (frontends["responses"].calls[0], "gpt-6-luna", "/openai/v1/responses"),
        (frontends["chat"].calls[0], "deepseek-v4.1-flash", "/openai/v1"),
    ):
        # decided here: the address, the session header (the kernel's own
        # name is the protocol frontend's to put on, as on any other wire)
        assert call["base_url"] == BASE_URL + root
        assert call["extra_headers"] == {"x-opencode-session": "s-1"}
        # ...and everything else as it was given
        assert {k: v for k, v in call.items() if k != "extra_headers"} == {
            **given, "model": model, "base_url": BASE_URL + root}
    # the session id was spent here, as the header: no protocol frontend is
    # asked about it
    assert not any("session_id" in call for f in frontends.values() for call in f.calls)


# --- the preset --------------------------------------------------------------------


def test_the_preset_names_the_frontend_and_the_verified_root():
    cfg = LLMConfig(**apply_preset("opencode_go", model="gpt-6-luna", api_key="k"))
    # the name says Go and so does the default address: the one root that
    # was checked, never the pay-as-you-go one
    assert cfg.transport == "opencode_go" and cfg.base_url == BASE_URL
    assert cfg.base_url.endswith("/go") and "opencode_go" in known_providers()
    assert isinstance(make_transport(cfg.transport), OpenCodeGoTransport)
    # the pay-as-you-go root is the same frontend under another address
    other = LLMConfig(**apply_preset("opencode_go", model="gpt-6-luna", api_key="k",
                                     base_url=PAYG))
    assert route(other.base_url, other.model) == ("responses", PAYG + "/openai/v1/responses")


@pytest.mark.parametrize("root", [BASE_URL, PAYG], ids=["go", "pay-as-you-go"])
def test_every_model_entry_s_protocol_is_the_path_taken_for_it(root):
    """条目说的协议路径就是前端为这个模型走的路径：条目按 Go 自己的目录写模型
    的原生接口，前端的模型表只管没有条目的模型。"""
    roots = {"chat": "/openai/v1", "responses": "/openai/v1/responses",
             "messages": "/anthropic/v1"}
    for model, entry in PRESETS["opencode_go"]["models"].items():
        protocol, url = route(root, model, entry["protocol"])
        assert protocol == entry["protocol"], model
        assert url == root + roots[protocol], model
    # the frontend's own table agrees with the catalog's on the two families
    # it was written for, and decides alone for a model no entry names
    for model, entry in PRESETS["opencode_go"]["models"].items():
        if model.startswith(("claude-", "gpt-")):
            assert route(root, model)[0] == entry["protocol"], model
    assert route(root, "some-model-no-entry-names")[0] == "chat"


@pytest.mark.parametrize("root", [BASE_URL, PAYG], ids=["go", "pay-as-you-go"])
def test_the_entry_decides_over_the_frontend_s_table(root):
    """目录说 qwen 和 minimax-m3 原生是 Messages、grok 原生是 Responses，和前端
    按前缀选的 chat 不同：有条目时以条目为准。"""
    for model, path in (("qwen3.8-flash", "/anthropic/v1"), ("minimax-m3", "/anthropic/v1"),
                        ("grok-4.7", "/openai/v1/responses")):
        assert route(root, model)[0] == "chat", model
        cfg = LLMConfig(**apply_preset("opencode_go", model=model, api_key="k"))
        assert route(root, model, cfg.protocol) == (cfg.protocol, root + path), model
