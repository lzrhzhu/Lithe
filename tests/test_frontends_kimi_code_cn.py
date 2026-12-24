"""The Kimi Code frontend (:mod:`lithe.transports.vendors.kimi_code_cn`):
what its documentation says the endpoint adds to chat-completions.

Nothing here was asked of the endpoint — no Kimi Code key was at hand when
the frontend was written, and the subscription is for interactive use — so
nothing here claims what the endpoint does.
``tests/test_frontends_conformance.py`` runs the frontend through the one
exercise on the synthetic replies; these are the rules the documentation
states, held to the wire over ``httpx.MockTransport``:

- the chain goes back on every assistant turn of the replay span — with
  ``tools`` or without, the rule being stated of the message — each turn's
  own chain, an empty string where it has none; and what never goes back;
- the body is the protocol's own, and nothing is probed: a 400 is raised as
  it came;
- a stream asks for its usage up front and is read by the codec;
- address and auth, the kernel's own name, and no session on the wire;
- through the runtime: ``transport="kimi_code_cn"`` resolves, a tool loop
  completes on an endpoint that holds the documented rule — where the
  generic fallback, which never sends a chain back, is refused — and the
  preset's entries reach the wire (``minimal`` said as the model's own
  ``low``, ``off`` where the model takes it).
"""
from __future__ import annotations

import copy
import json

import httpx
import pytest

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory, ToolRegistry,
    ToolResult, ToolSpec,
)
from lithe.bundles.providers import apply_preset, effort_levels
from lithe.transports import make_transport
from lithe.transports.vendors import frontend_names
from lithe.transports.vendors.kimi_code_cn import BASE_URL, KimiCodeCnTransport, chain_of, outbound

from _fakes import mock_client, tc

_USER = [{"role": "user", "content": "hi"}]
_TOOLS = [{"type": "function", "function": {
    "name": "get_weather", "description": "Get the current weather for a city",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                   "required": ["city"]}}}]
_PATH = "/chat/completions"
BOTH = pytest.mark.parametrize("stream", [False, True], ids=["plain", "stream"])
# Headers httpx itself puts on a request, and the kernel's own name that
# every request carries: everything else is the frontend's.
_HTTPX_OWN = frozenset({"host", "content-length", "connection", "user-agent",
                        "accept", "accept-encoding"})
_USAGE = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
_CALL = tc("get_weather", {"city": "Paris"}, cid="call_1")
# What the documentation says the endpoint answers a turn without the field
_REFUSED = ("thinking is enabled but reasoning_content is missing "
            "in assistant tool call message at index 2")


def _chain(text: str, source: str = "reasoning_content") -> dict:
    return {"type": "reasoning", "thinking": text, "source": source}


def _loop(reasoning=...) -> list[dict]:
    """The second request of a tool loop, as the runtime builds it: the
    user's turn, the assistant's call with the reasoning items it was given
    (``...``: none), the tool's answer."""
    turn = {"role": "assistant", "content": "", "tool_calls": [copy.deepcopy(_CALL)]}
    if reasoning is not ...:
        turn["reasoning"] = reasoning
    return [{"role": "user", "content": "Weather in Paris? Use the tool."}, turn,
            {"role": "tool", "tool_call_id": "call_1", "content": '{"temp_c": 11}'}]


def _earlier_loop() -> list[dict]:
    """A closed tool loop behind a new user message, then the live one."""
    return [
        {"role": "user", "content": "Earlier: weather in Rome?"},
        {"role": "assistant", "content": "",
         "tool_calls": [tc("get_weather", {"city": "Rome"}, cid="call_0")],
         "reasoning": [_chain("old chain")]},
        {"role": "tool", "tool_call_id": "call_0", "content": "11C"},
        {"role": "assistant", "content": "It is 11C in Rome.",
         "reasoning": [_chain("old answer chain")]},
        *_loop([_chain("the chain")]),
    ]


def _plain(message: dict, finish: str = "stop") -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": finish}],
                                     "usage": dict(_USAGE)})


def _streamed(message: dict, finish: str = "stop") -> httpx.Response:
    """A chat stream carrying one message: its chain, its text, its tool
    call (arguments in two fragments), then the usage and ``[DONE]``."""
    deltas: list[dict] = [{"role": "assistant", "reasoning_content": "", "content": ""}]
    if message.get("reasoning_content"):
        deltas.append({"reasoning_content": message["reasoning_content"]})
    for piece in message.get("content") or "":
        deltas.append({"content": piece})
    for call in message.get("tool_calls") or []:
        arguments = call["function"]["arguments"]
        half = len(arguments) // 2
        deltas.append({"tool_calls": [{"index": 0, "id": call["id"], "type": "function",
                                       "function": {"name": call["function"]["name"], "arguments": ""}}]})
        deltas.append({"tool_calls": [{"index": 0, "function": {"arguments": arguments[:half]}}]})
        deltas.append({"tool_calls": [{"index": 0, "function": {"arguments": arguments[half:]}}]})
    chunks: list = [{"choices": [{"index": 0, "delta": delta}]} for delta in deltas]
    chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                   "usage": dict(_USAGE)})
    text = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


def _ok(message: dict | None = None, finish: str = "stop"):
    """One reply, plain or streamed as the request asked."""
    def reply(request: httpx.Request) -> httpx.Response:
        given = dict(message or {"role": "assistant", "content": "ok", "reasoning_content": "a chain"})
        return _streamed(given, finish) if json.loads(request.content).get("stream") else _plain(given, finish)
    return reply


async def _sent(*, messages=None, stream=False, reply=None, **kw):
    """One call through the frontend over a scripted endpoint: the requests
    it put on the wire, the unified result, the text deltas."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return (reply or _ok())(request)

    async with mock_client(handler) as client:
        transport = KimiCodeCnTransport()
        call = {"base_url": BASE_URL, "api_key": "k", "model": "k3.1-pro",
                "messages": _USER if messages is None else messages, **kw}
        result, deltas = None, []
        if stream:
            async for part in transport.complete_stream(client, **call):
                if "result" in part:
                    result = part["result"]
                elif part.get("delta"):
                    deltas.append(part["delta"])
        else:
            result = await transport.complete(client, **call)
    return sent, result, deltas


def _body(request: httpx.Request) -> dict:
    return json.loads(request.content)


def _turns(request: httpx.Request) -> list[dict]:
    return [m for m in _body(request)["messages"] if m["role"] == "assistant"]


# --- the chain goes back -----------------------------------------------------------


@BOTH
async def test_the_tool_call_turn_goes_back_with_its_chain(stream):
    sent, result, _ = await _sent(messages=_loop([_chain("the chain")]), tools=_TOOLS, stream=stream)
    assert result["content"] == "ok"
    # the kernel's reasoning items are not the wire's spelling: one field is
    assert _turns(sent[0]) == [{"role": "assistant", "content": "", "tool_calls": [_CALL],
                                "reasoning_content": "the chain"}]


@BOTH
@pytest.mark.parametrize("reasoning", [
    ..., [], [_chain("leaked", "think_tag")], [_chain("a summary", "reasoning_details")],
    [_chain("a relay's", "reasoning")], [{"type": "reasoning", "thinking": "stored before the tag"}],
    [_chain("   ")],
], ids=["nothing", "no items", "think_tag", "reasoning_details", "reasoning", "untagged", "blank"])
async def test_a_turn_without_a_chain_of_its_own_goes_back_with_an_empty_string(stream, reasoning):
    # the documentation refuses the turn without the field; an empty one is
    # what says "no chain" — the reading the protocol's own takes, asked of
    # no endpoint
    sent, _, _ = await _sent(messages=_loop(reasoning), tools=_TOOLS, stream=stream)
    assert _turns(sent[0])[0]["reasoning_content"] == ""


@BOTH
async def test_the_chains_of_the_endpoint_on_one_turn_are_joined_and_nothing_else_is(stream):
    messages = _loop([_chain("first"), _chain("leaked", "think_tag"), _chain("second")])
    sent, _, _ = await _sent(messages=messages, tools=_TOOLS, stream=stream)
    assert _turns(sent[0])[0]["reasoning_content"] == "first\nsecond"


@BOTH
async def test_without_tools_the_chain_goes_back_all_the_same(stream):
    # the kernel's forced wrap-up call sends a tool loop's history with no
    # tools list; the rule is stated of the assistant message, not of the
    # request — unlike DeepSeek's endpoint, where none is read without tools
    for tools, choice in ((None, None), ([], "none")):
        sent, _, _ = await _sent(messages=_loop([_chain("the chain")]), tools=tools,
                                 tool_choice=choice, stream=stream)
        assert _turns(sent[0])[0]["reasoning_content"] == "the chain"


@BOTH
async def test_turns_before_the_last_user_message_carry_nothing_by_default(stream):
    # the kernel's default scope is the live loop
    sent, _, _ = await _sent(messages=_earlier_loop(), tools=_TOOLS, stream=stream)
    assert [turn.get("reasoning_content") for turn in _turns(sent[0])] == [None, None, "the chain"]


@BOTH
async def test_scope_conversation_sends_every_turn_s_chain(stream):
    sent, _, _ = await _sent(messages=_earlier_loop(), tools=_TOOLS,
                             reasoning_scope="conversation", stream=stream)
    assert [turn["reasoning_content"] for turn in _turns(sent[0])] == [
        "old chain", "old answer chain", "the chain"]


@BOTH
async def test_replay_turned_off_sends_nothing_even_in_the_loop(stream):
    # the host's word is kept; the endpoint then answers as the
    # documentation says it does to a turn without the field
    sent, _, _ = await _sent(messages=_loop([_chain("the chain")]), tools=_TOOLS,
                             include_reasoning=False, stream=stream)
    assert all("reasoning_content" not in m for m in _body(sent[0])["messages"])


@BOTH
async def test_an_unknown_scope_is_refused_before_anything_is_sent(stream):
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _plain({"role": "assistant", "content": "ok"})

    async with mock_client(handler) as client:
        call = dict(base_url=BASE_URL, api_key="k", model="k3.1-pro",
                    messages=_loop([_chain("the chain")]), tools=_TOOLS, reasoning_scope="session")
        with pytest.raises(ValueError, match="reasoning_scope"):
            if stream:
                async for _ in KimiCodeCnTransport().complete_stream(client, **call):
                    pass
            else:
                await KimiCodeCnTransport().complete(client, **call)
    assert sent == []


@BOTH
async def test_the_caller_s_messages_are_untouched(stream):
    messages = _loop([_chain("the chain")])
    before = copy.deepcopy(messages)
    await _sent(messages=messages, tools=_TOOLS, stream=stream)
    assert messages == before


@BOTH
async def test_what_the_plain_protocol_never_sends_is_not_sent_here_either(stream):
    stray = {"role": "assistant", "content": "earlier answer", "reasoning_content": "stray",
             "reasoning_details": [{"x": 1}], "reasoning": "a relay's"}
    messages = [{"role": "user", "content": "earlier"}, stray, *_loop([_chain("the chain")])]
    messages[-1]["is_error"] = True
    before = copy.deepcopy(messages)
    sent, _, _ = await _sent(messages=messages, tools=_TOOLS, stream=stream)
    wire = _body(sent[0])["messages"]
    # [user, stray turn, user, the call, the tool's answer]
    assert wire[1] == {"role": "assistant", "content": "earlier answer"}
    assert wire[3]["reasoning_content"] == "the chain"
    assert "is_error" not in wire[4]
    assert messages == before


@BOTH
async def test_a_reasoning_content_put_on_a_turn_by_hand_is_not_the_kernel_s_chain(stream):
    # the kernel's chain rides its reasoning items; a bare field is the plain
    # protocol's to drop, as it always was
    live = _loop()
    live[1]["reasoning_content"] = "by hand"
    sent, _, _ = await _sent(messages=live, tools=_TOOLS, stream=stream)
    assert _turns(sent[0])[0]["reasoning_content"] == ""


@pytest.mark.parametrize("message", [
    {"role": "assistant", "content": "a"}, {"role": "assistant", "reasoning": None},
    {"role": "assistant", "reasoning": "not a list"},
    {"role": "assistant", "reasoning": {"source": "reasoning_content", "thinking": "x"}},
    {"role": "assistant", "reasoning": ["not an item", 3]},
])
def test_a_message_without_items_has_no_chain(message):
    assert chain_of(message) is None


def test_an_index_outside_the_conversation_changes_nothing():
    messages = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "a"}]
    assert outbound(messages, frozenset({0, 7})) == messages


# --- the body ----------------------------------------------------------------------


async def test_the_body_is_the_protocol_s_own():
    messages = [{"role": "system", "content": "SYS"}, *_USER]
    (request,), _, _ = await _sent(
        messages=messages, max_tokens=64, temperature=0.2, reasoning_effort="high",
        extra_body={"top_p": 0.9, "thinking": {"type": "disabled"}, "max_tokens": 5, "model": "other"})
    body = _body(request)
    assert body["model"] == "k3.1-pro" and body["messages"] == messages
    assert body["max_tokens"] == 64 and "max_completion_tokens" not in body
    assert body["temperature"] == 0.2 and body["top_p"] == 0.9
    assert body["reasoning_effort"] == "high"
    assert body["thinking"] == {"type": "disabled"}
    # nothing is advertised and nothing is forced on a no-tool call
    for absent in ("tools", "tool_choice", "stream", "stream_options"):
        assert absent not in body


async def test_tool_choice_travels_only_beside_tools():
    (request,), _, _ = await _sent(tools=_TOOLS, tool_choice="auto")
    assert _body(request)["tools"] == _TOOLS and _body(request)["tool_choice"] == "auto"
    (request,), _, _ = await _sent(tools=None, tool_choice="none")
    assert "tools" not in _body(request) and "tool_choice" not in _body(request)


@BOTH
async def test_nothing_is_probed_a_400_is_raised_as_it_came(stream):
    """The spellings sent are the protocol's own and nothing is known to
    replace them with, so a 400 naming another one is not answered by a
    retry — which the generic fallback, for whoever answers, does make."""
    calls: list[httpx.Request] = []

    def asking(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'max_tokens' "
                                                            "is not supported for this model."}})

    with pytest.raises(httpx.HTTPStatusError, match="max_tokens"):
        await _sent(stream=stream, reply=asking, max_tokens=64)
    assert len(calls) == 1

    async with mock_client(asking) as client:
        fallback = make_transport("chat")
        call = dict(base_url=BASE_URL, api_key="k", model="k3.1-pro",
                    messages=[dict(m) for m in _USER], max_tokens=64)
        with pytest.raises(httpx.HTTPStatusError):
            if stream:
                async for _ in fallback.complete_stream(client, **call):
                    pass
            else:
                await fallback.complete(client, **call)
    assert len(calls) > 1, "the fallback replays the 400 in the other spelling"


async def test_a_400_on_a_stream_is_not_replayed_without_stream_options():
    calls: list[httpx.Request] = []

    def refusing(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, json={"error": {"message": "refused"}})

    with pytest.raises(httpx.HTTPStatusError, match="refused"):
        await _sent(stream=True, reply=refusing)
    assert len(calls) == 1
    assert _body(calls[0])["stream_options"] == {"include_usage": True}


async def test_the_retry_loop_is_the_protocol_s():
    calls: list[httpx.Request] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429, headers={"retry-after": "0"}) if len(calls) == 1 else _ok()(request)

    sent, result, _ = await _sent(reply=flaky, attempts=2)
    assert len(sent) == 2 and result["content"] == "ok"


# --- a stream -----------------------------------------------------------------------


async def test_a_stream_asks_for_its_usage_up_front():
    (request,), _, _ = await _sent(stream=True)
    assert _body(request)["stream"] is True
    assert _body(request)["stream_options"] == {"include_usage": True}


async def test_a_stream_is_read_by_the_codec():
    _, result, deltas = await _sent(stream=True)
    assert deltas == ["o", "k"] and result["content"] == "ok"
    assert result["reasoning"] == [{"type": "reasoning", "thinking": "a chain",
                                    "source": "reasoning_content"}]
    assert result["finish_reason"] == "stop" and result["tool_calls"] == []


async def test_a_streamed_tool_call_comes_back_assembled_with_its_chain():
    reply = _ok({"role": "assistant", "content": "", "reasoning_content": "think it through",
                 "tool_calls": [tc("get_weather", {"city": "Paris"}, cid="call_9")]}, "tool_calls")
    _, result, deltas = await _sent(stream=True, tools=_TOOLS, reply=reply)
    assert deltas == []
    assert result["tool_calls"] == [{"id": "call_9", "type": "function",
                                     "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'}}]
    assert result["reasoning"][0]["thinking"] == "think it through"
    assert result["finish_reason"] == "tool_calls"


# --- address, auth, name, session ---------------------------------------------------


@pytest.mark.parametrize("root, url", [
    (BASE_URL, BASE_URL + _PATH),
    (BASE_URL + "/", BASE_URL + _PATH),
    ("https://api.kimi.ai/coding/v1", "https://api.kimi.ai/coding/v1" + _PATH),
], ids=["china", "china-trailing-slash", "overseas"])
async def test_the_address_is_the_root_with_the_protocol_path_under_it(root, url):
    (request,), _, _ = await _sent(base_url=root)
    assert str(request.url) == url


async def test_the_key_travels_as_a_bearer_with_the_kernel_s_real_name():
    # Kimi Code counts an altered client identifier a violation: what goes
    # out is the kernel's own name, and a host's real one when it sets it
    (request,), _, _ = await _sent(extra_headers={"X-Title": "an app"})
    assert request.headers["authorization"] == "Bearer k"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["x-title"] == "an app"
    from lithe import __version__
    assert request.headers.get_list("user-agent") == [f"lithe/{__version__}"]


@BOTH
async def test_no_session_goes_on_the_wire(stream):
    # the documentation names no session header
    (request,), _, _ = await _sent(session_id="run-7", stream=stream)
    assert set(request.headers) - _HTTPX_OWN == {"authorization", "content-type"}


# --- through the runtime ------------------------------------------------------------


def _registry() -> ToolRegistry:
    reg = ToolRegistry()

    async def get_weather(ctx, args):
        return ToolResult(True, "weather", '{"temp_c": 11}')

    reg.register(ToolSpec("get_weather", "Get the current weather for a city",
                          {"type": "object", "properties": {"city": {"type": "string"}},
                           "required": ["city"]}, ToolCategory.READ), get_weather)
    return reg


def _strict(seen: list, *, chain: str = "the chain"):
    """An endpoint holding the rule the documentation states: a request is
    refused, in the documentation's words, when an assistant turn after the
    last user message carries no ``reasoning_content`` string — with
    ``tools`` or without. Its first reply calls the tool with ``chain`` on
    it; its second answers."""
    refuse = {"error": {"message": _REFUSED, "type": "invalid_request_error"}}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        messages = body.get("messages") or []
        last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
        if any(not isinstance(m.get("reasoning_content"), str)
               for m in messages[last_user + 1:] if m.get("role") == "assistant"):
            return httpx.Response(400, json=refuse)
        step = sum(1 for m in messages if m.get("role") == "assistant")
        message = {"role": "assistant", "content": "It is 11C and cloudy." if step else "",
                   "reasoning_content": chain if step == 0 else ""}
        if step == 0:
            message["tool_calls"] = [copy.deepcopy(_CALL)]
        finish = "tool_calls" if step == 0 else "stop"
        return _streamed(message, finish) if body.get("stream") else _plain(message, finish)

    return handler


async def _run(handler, transport: str, *, stream: bool) -> tuple[RunStats, list[dict]]:
    registry, stats = _registry(), RunStats()
    async with mock_client(handler) as client:
        rt = AgentRuntime(registry, LLMConfig(model="k3.1-pro", base_url=BASE_URL, api_key="k",
                                              transport=transport, stream=stream), http_client=client)
        events = [e async for e in rt.run(AgentContext(run_id="run-1", user_id="u"),
                                          [{"role": "user", "content": "Weather in Paris? Use the tool."}],
                                          registry.specs_for_mode(), stats=stats)]
    return stats, events


@BOTH
async def test_through_the_runtime_a_tool_loop_completes_where_the_fallback_is_refused(stream):
    """The same strict endpoint, the same two requests. The generic fallback
    never sends a chain back and is answered 400 in the documentation's
    words; this frontend sends the first reply's chain and the loop completes."""
    seen: list[dict] = []
    stats, events = await _run(_strict(seen), "chat", stream=stream)
    assert stats.status == "failed" and _REFUSED in stats.error
    assert events[-1]["type"] == "error" and events[-1]["code"] == 400
    assert all("reasoning_content" not in m for m in seen[0]["messages"])

    seen = []
    stats, events = await _run(_strict(seen), "kimi_code_cn", stream=stream)
    assert stats.status == "done", stats.error
    assert stats.final_text == "It is 11C and cloudy."
    assert len(seen) == 2
    assert seen[0]["tools"] and seen[0]["tool_choice"] == "auto"
    turns = [m for m in seen[1]["messages"] if m["role"] == "assistant"]
    assert [turn["reasoning_content"] for turn in turns] == ["the chain"]
    assert "reasoning" not in turns[0]
    assert [e["text"] for e in events if e["type"] == "reasoning"] == ["the chain"]


@BOTH
async def test_through_the_runtime_a_turn_that_had_no_chain_still_completes(stream):
    seen: list[dict] = []
    stats, _ = await _run(_strict(seen, chain=""), "kimi_code_cn", stream=stream)
    assert stats.status == "done", stats.error
    turns = [m for m in seen[1]["messages"] if m["role"] == "assistant"]
    assert [turn["reasoning_content"] for turn in turns] == [""]


def test_the_frontend_is_registered_under_its_name():
    assert "kimi_code_cn" in frontend_names()
    assert isinstance(make_transport("kimi_code_cn"), KimiCodeCnTransport)
    with pytest.raises(ValueError, match="kimi_code_cn"):
        make_transport("kimi_code")


def test_the_preset_s_address_is_the_frontend_s():
    cfg = LLMConfig(**apply_preset("kimi_code_cn", model="k3.1-pro", api_key="k"))
    assert cfg.base_url == BASE_URL and cfg.model == "k3.1-pro"
    assert cfg.transport == "kimi_code_cn" and cfg.document_format == "none"
    assert isinstance(make_transport(cfg.transport), KimiCodeCnTransport)


def test_the_entries_are_what_the_documentation_says_of_each_model():
    """条目读自 2026-12-13 的官方文档（k3.2-flash 一条读自 2026-12-24），没有向端点问过：
    五个不下线的模型 ID 各一条；effort 表四档写全：minimal 端点不认，说成 low，medium 要的
    是 high；K3.1 Pro 两个和 K3.2 Flash 关不掉思考，off 写 never；上下文长度取能调用该模型
    的档位都有的那一个；不写输出上限。"""
    def entry(model):
        return LLMConfig(**apply_preset("kimi_code_cn", model=model, api_key="k"))

    assert effort_levels("kimi_code_cn", "k3.1-pro") == (
        "high", "low", "max", "medium", "minimal", "xhigh")
    # K3.2 Flash takes the K3.1 Pro pair's table, read of the page on 2026-12-24
    assert effort_levels("kimi_code_cn", "k3.2-flash") == effort_levels("kimi_code_cn", "k3.1-pro")
    for model in ("k3.1-pro", "k3.1-pro-highspeed", "k3.2-flash"):
        assert entry(model).max_tokens is None
        for asked, said in (("minimal", "low"), ("low", "low"), ("medium", "high"),
                            ("high", "high"), ("max", "max"), ("xhigh", "max")):
            word = apply_preset("kimi_code_cn", model=model, api_key="k",
                                reasoning_effort=asked)
            assert word["reasoning_effort"] == said and "extra_body" not in word, (model, asked)
        # thinking cannot be switched off on the pair nor on K3.2 Flash: refused here, naming
        # the model
        with pytest.raises(ValueError, match=model):
            apply_preset("kimi_code_cn", model=model, api_key="k", reasoning_effort="off")
    # the million is the Pro pair's on Pro and above alone, K3.2 Flash's on every plan that
    # has the model
    assert entry("k3.1-pro").context_window == entry("k3.1-pro-highspeed").context_window == 262144
    assert entry("k3.2-flash").context_window == 1048576
    coding = entry("kimi-for-coding")
    assert coding.context_window == 1048576 and coding.max_tokens is None
    assert effort_levels("kimi_code_cn", "kimi-for-coding") == (
        "high", "low", "max", "medium", "minimal", "off", "xhigh")
    off = apply_preset("kimi_code_cn", model="kimi-for-coding", api_key="k", reasoning_effort="off")
    assert off["reasoning_effort"] == "none" and "max_tokens" not in off
    fast = entry("kimi-for-coding-highspeed")
    assert fast.context_window == 262144
    # "does not support adjustable thinking effort": only off gives a host something to ask
    assert effort_levels("kimi_code_cn", "kimi-for-coding-highspeed") == ("off",)
    for asked in ("low", "medium", "high"):
        nothing = apply_preset("kimi_code_cn", model="kimi-for-coding-highspeed",
                               api_key="k", reasoning_effort=asked)
        assert "reasoning_effort" not in nothing and "extra_body" not in nothing, asked
    # the pair that is retiring (still listed on 2026-12-24, with no date), and a mistyped
    # id: the platform's fields alone
    for model in ("k3", "k3-256k", "k3.1pro"):
        bare = apply_preset("kimi_code_cn", model=model, api_key="k")
        assert not {"context_window", "max_tokens", "reasoning_effort"} & set(bare)
    from lithe.bundles.providers import PRESETS
    assert "没有向端点问过任何一件事" in PRESETS["kimi_code_cn"]["notes"]


@BOTH
async def test_through_the_runtime_the_preset_s_entries_reach_the_wire(stream):
    """条目经预设到达线路：minimal 说成模型自己的 low，medium 要的是 high，kimi-for-coding
    的 off 说成 reasoning_effort: none；K3.1 Pro 和 K3.2 Flash 的 off 写 never，宿主要它时
    apply_preset 报错，到不了线路。"""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        # as the documentation says: no chain once thinking is off
        message = {"role": "assistant", "content": "ok"}
        if body.get("reasoning_effort") != "none":
            message["reasoning_content"] = "a chain"
        return _streamed(message) if body.get("stream") else _plain(message)

    for model, effort, expected in (("k3.1-pro", "minimal", "low"), ("k3.1-pro", "medium", "high"),
                                    ("k3.2-flash", "medium", "high"), ("k3.2-flash", "max", "max"),
                                    ("kimi-for-coding", "minimal", "low"),
                                    ("kimi-for-coding", "off", "none"), ("kimi-for-coding", None, None)):
        kwargs = apply_preset("kimi_code_cn", model=model, api_key="k", stream=stream,
                              reasoning_effort=effort)
        before = len(seen)
        async with mock_client(handler) as client:
            rt = AgentRuntime(ToolRegistry(), LLMConfig(**kwargs), http_client=client)
            stats = RunStats()
            async for _ in rt.run(AgentContext(run_id="run-1", user_id="u"),
                                  [{"role": "user", "content": "hi"}], [], stats=stats):
                pass
        assert stats.status == "done", (model, effort, stats.error)
        assert len(seen) == before + 1, (model, effort)
        request = seen[-1]
        assert request["model"] == model and request.get("reasoning_effort") == expected, (model, effort)
        assert "max_tokens" not in request
    with pytest.raises(ValueError, match="k3.1-pro"):
        apply_preset("kimi_code_cn", model="k3.1-pro", api_key="k", reasoning_effort="off")
