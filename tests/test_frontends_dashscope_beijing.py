"""The DashScope Beijing frontend (:mod:`lithe.transports.vendors.dashscope_beijing`):
what it adds to the chat-completions protocol, checked on the wire.

``tests/test_frontends_conformance.py`` runs every frontend through one
exercise against recorded replies; these are the rules that are this
frontend's alone, which no protocol states:

- the model table: which models read a reasoning chain sent back (Kimi K3
  as Model Studio hosts it), and that a model the table does not name is
  sent none — the request it gets is then the generic fallback's, byte for
  byte;
- which turns carry ``reasoning_content`` for a model that reads it (the
  kernel's replay policy), which chain (the reasoning item tagged
  ``reasoning_content``), and that nothing is made up for a turn without
  one;
- the body is the protocol's own, and nothing is probed: a 400 is raised as
  it came;
- a stream asks for its usage up front and is read by the codec;
- address and auth, and no session on the wire;
- through the runtime: ``transport="dashscope_beijing"`` resolves, and a
  tool loop sends the first reply's chain back on Kimi K3 and not on a Qwen
  model;
- the recorded pack is what ``examples/verify_vendors.py`` records.

Nothing here touches the network: ``httpx.MockTransport`` answers each
request.
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from lithe import AgentContext, AgentRuntime, LLMConfig, RunStats
from lithe.bundles.providers import PRESETS, apply_preset, known_providers
from lithe.transports import ChatCompletionsTransport, make_transport
from lithe.transports.vendors import frontend_names
from lithe.transports.vendors.dashscope_beijing import (
    BASE_URL, REPLAYING_PREFIXES, DashScopeBeijingTransport, chain_of, outbound, replays,
)

from _conformance import (
    ASK, TEXT_ASK, TOOL_CALL_ARGS, TOOL_RESULT, _registry, call_of, call_of_stream,
    recorded_dashscope,
)
from _fakes import mock_client, tc

_USER = [{"role": "user", "content": "hi"}]
_TOOLS = [{"type": "function", "function": {
    "name": "get_weather", "description": "Get the current weather for a city",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                   "required": ["city"]}}}]
_PATH = "/chat/completions"
KIMI, QWEN = "kimi-k3", "qwen3.8-flash"
BOTH = pytest.mark.parametrize("stream", [False, True], ids=["plain", "stream"])
# Headers httpx itself puts on a request; everything else is the frontend's.
_HTTPX_OWN = frozenset({"host", "content-length", "connection", "user-agent",
                        "accept", "accept-encoding"})
# Shaped as the endpoint sends it: the token fields, a cached-token detail,
# a reasoning-token detail.
_USAGE = {"prompt_tokens": 76, "completion_tokens": 52, "total_tokens": 128,
          "prompt_tokens_details": {"cached_tokens": 0, "text_tokens": 76},
          "completion_tokens_details": {"reasoning_tokens": 46, "text_tokens": 52}}
_CALL = tc("get_weather", {"city": "Paris"}, cid="call_1")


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
    call (arguments in two fragments), then the usage chunk with no
    choices and ``[DONE]`` — the frames the endpoint sends."""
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
    chunks.append({"choices": [], "usage": dict(_USAGE)})
    text = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


def _ok(message: dict | None = None, finish: str = "stop"):
    """One reply, plain or streamed as the request asked."""
    def reply(request: httpx.Request) -> httpx.Response:
        given = dict(message or {"role": "assistant", "content": "ok", "reasoning_content": "a chain"})
        return _streamed(given, finish) if json.loads(request.content).get("stream") else _plain(given, finish)
    return reply


async def _sent(*, messages=None, stream=False, reply=None, model=KIMI, **kw):
    """One call through the frontend over a scripted endpoint: the requests
    it put on the wire, the unified result, the text deltas."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return (reply or _ok())(request)

    async with mock_client(handler) as client:
        transport = DashScopeBeijingTransport()
        call = {"base_url": BASE_URL, "api_key": "k", "model": model,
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


def _chains(request: httpx.Request) -> list:
    return [turn.get("reasoning_content") for turn in _turns(request)]


# --- the model table -----------------------------------------------------------------


@pytest.mark.parametrize("model, reads", [
    ("kimi-k3", True), ("kimi-k3.1-pro", True),
    # Moonshot's own deployment through the same console: not the model checked
    ("kimi/kimi-k3", False), ("kimi/kimi-k3.1-pro", False),
    ("kimi-k2.6", False), ("kimi-k2.5", False),
    ("qwen3.8-flash", False), ("qwen4-max", False), ("qwen3.5-27b", False), ("qwen-plus", False),
    ("deepseek-v4-pro", False), ("deepseek-v4.1-flash", False), ("glm-5.3", False),
    ("some-model-no-one-named", False), ("", False),
])
def test_the_table_names_kimi_k3_and_nothing_else(model, reads):
    assert replays(model) is reads


def test_the_table_is_a_table_of_prefixes():
    assert REPLAYING_PREFIXES == ("kimi-k3",)
    assert all(replays(model) for model in REPLAYING_PREFIXES)


@pytest.mark.parametrize("message, chain", [
    ({"role": "assistant", "reasoning": [_chain(" the chain ")]}, "the chain"),
    ({"role": "assistant", "reasoning": [_chain("first"), _chain("second")]}, "first\nsecond"),
    # only what this endpoint sent: other sources are display-only
    ({"role": "assistant", "reasoning": [_chain("leaked", "think_tag")]}, None),
    ({"role": "assistant", "reasoning": [_chain("（模型思考中；…）", "reasoning_details")]}, None),
    ({"role": "assistant", "reasoning": [_chain("a relay's", "reasoning")]}, None),
    ({"role": "assistant", "reasoning": [{"type": "reasoning", "thinking": "before the tag"}]}, None),
    ({"role": "assistant", "reasoning": [_chain("   "), _chain("\n")]}, None),
    ({"role": "assistant", "reasoning": [_chain("kept"), _chain("leaked", "think_tag")]}, "kept"),
    # nothing to read a chain from
    ({"role": "assistant"}, None), ({"role": "assistant", "reasoning": None}, None),
    ({"role": "assistant", "reasoning": []}, None), ({"role": "assistant", "reasoning": "a chain"}, None),
    ({"role": "assistant", "reasoning": {"source": "reasoning_content", "thinking": "x"}}, None),
    ({"role": "assistant", "reasoning": ["not an item", 3, None]}, None),
    ({"role": "assistant", "reasoning": [_chain(7)]}, None),
    ({"role": "assistant", "reasoning": [_chain({"not": "text"})]}, None),
])
def test_the_chain_is_what_the_endpoint_sent_as_reasoning_content(message, chain):
    assert chain_of(message) == chain


# --- the chain goes back -------------------------------------------------------------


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
async def test_a_turn_without_a_chain_of_its_own_goes_back_without_one(stream, reasoning):
    # nothing is made up for it: this endpoint requires no chain, so an
    # empty one is not put in the place of one the model never gave
    sent, _, _ = await _sent(messages=_loop(reasoning), tools=_TOOLS, stream=stream)
    assert "reasoning_content" not in _turns(sent[0])[0]


@BOTH
async def test_the_chains_of_the_endpoint_on_one_turn_are_joined_and_nothing_else_is(stream):
    messages = _loop([_chain("first"), _chain("leaked", "think_tag"), _chain("second")])
    sent, _, _ = await _sent(messages=messages, tools=_TOOLS, stream=stream)
    assert _chains(sent[0]) == ["first\nsecond"]


@BOTH
async def test_turns_before_the_last_user_message_carry_nothing_by_default(stream):
    # the kernel's default scope is the live loop
    sent, _, _ = await _sent(messages=_earlier_loop(), tools=_TOOLS, stream=stream)
    assert _chains(sent[0]) == [None, None, "the chain"]


@BOTH
async def test_scope_conversation_sends_every_turn_s_chain(stream):
    sent, _, _ = await _sent(messages=_earlier_loop(), tools=_TOOLS,
                             reasoning_scope="conversation", stream=stream)
    assert _chains(sent[0]) == ["old chain", "old answer chain", "the chain"]


@BOTH
async def test_replay_turned_off_sends_nothing_even_in_the_loop(stream):
    # the host's word is kept
    sent, _, _ = await _sent(messages=_loop([_chain("the chain")]), tools=_TOOLS,
                             include_reasoning=False, stream=stream)
    assert _chains(sent[0]) == [None]


@BOTH
async def test_which_turns_replay_is_the_kernel_s_policy_tools_or_no_tools(stream):
    # tools are no part of the rule: a live-loop turn carries its chain
    # whether or not the request has tools, and a closed turn — a plain
    # follow-up's — is dropped by the default scope and kept by "conversation"
    follow_up = [{"role": "user", "content": "17*23?"},
                 {"role": "assistant", "content": "391", "reasoning": [_chain("the chain")]},
                 {"role": "user", "content": "times 2?"}]
    sent, _, _ = await _sent(messages=follow_up, stream=stream)
    assert _chains(sent[0]) == [None]
    sent, _, _ = await _sent(messages=follow_up, reasoning_scope="conversation", stream=stream)
    assert _chains(sent[0]) == ["the chain"]
    sent, _, _ = await _sent(messages=_loop([_chain("the chain")]), stream=stream)
    assert _chains(sent[0]) == ["the chain"]


@BOTH
async def test_an_unknown_scope_is_refused_before_anything_is_sent(stream):
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _plain({"role": "assistant", "content": "ok"})

    async with mock_client(handler) as client:
        call = dict(base_url=BASE_URL, api_key="k", model=KIMI,
                    messages=_loop([_chain("the chain")]), tools=_TOOLS, reasoning_scope="session")
        with pytest.raises(ValueError, match="reasoning_scope"):
            if stream:
                async for _ in DashScopeBeijingTransport().complete_stream(client, **call):
                    pass
            else:
                await DashScopeBeijingTransport().complete(client, **call)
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
async def test_a_reasoning_content_put_on_a_turn_by_hand_is_replaced_by_the_kernel_s_chain(stream):
    # the kernel's chain rides its reasoning items; a bare field is the plain
    # protocol's to drop, and what this frontend sends is the endpoint's own
    live = _loop([_chain("the chain")])
    live[1]["reasoning_content"] = "by hand"
    sent, _, _ = await _sent(messages=live, tools=_TOOLS, stream=stream)
    assert _chains(sent[0]) == ["the chain"]
    bare = _loop()
    bare[1]["reasoning_content"] = "by hand"
    sent, _, _ = await _sent(messages=bare, tools=_TOOLS, stream=stream)
    assert _chains(sent[0]) == [None]


def test_outbound_starts_from_the_protocol_s_rule_and_adds_the_chain():
    from lithe.transports import openai_chat

    messages = _earlier_loop()
    plain = openai_chat._chat_outbound(messages)
    # a model the table does not name: the protocol's own rule, nothing else
    assert outbound(messages, QWEN, include_reasoning=True, reasoning_scope="loop") == plain
    # Kimi K3: that rule, and the chain on the live loop's turn
    kimi = outbound(messages, KIMI, include_reasoning=True, reasoning_scope="loop")
    assert kimi == [*plain[:5], {**plain[5], "reasoning_content": "the chain"}, plain[6]]
    # with the whole conversation in scope, on every turn that has one
    every = outbound(messages, KIMI, include_reasoning=True, reasoning_scope="conversation")
    assert every == [plain[0], {**plain[1], "reasoning_content": "old chain"}, plain[2],
                    {**plain[3], "reasoning_content": "old answer chain"}, *kimi[4:]]


@BOTH
@pytest.mark.parametrize("model", ["qwen3.8-flash", "qwen4-max", "qwen3.5-27b", "qwen-plus",
                                   "deepseek-v4-pro", "kimi/kimi-k3", "kimi-k2.6"])
async def test_a_model_the_table_does_not_name_gets_the_fallback_s_request_byte_for_byte(stream, model):
    """Nothing is made up for a model the table does not name: what goes to
    the wire is what the generic chat frontend sends — address, headers and
    body — with a chain on the turn and the host's own fields both present."""
    messages = _earlier_loop()
    messages[-1]["is_error"] = True

    async def run(transport) -> list[httpx.Request]:
        sent: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return _ok()(request)

        call = dict(base_url=BASE_URL, api_key="k", model=model,
                    messages=copy.deepcopy(messages), tools=_TOOLS, tool_choice="auto",
                    max_tokens=64, temperature=0.2, reasoning_effort="low",
                    extra_body={"enable_thinking": True, "thinking_budget": 50})
        async with mock_client(handler) as client:
            if stream:
                async for _ in transport.complete_stream(client, **call):
                    pass
            else:
                await transport.complete(client, **call)
        return sent

    mine, fallback = await run(DashScopeBeijingTransport()), await run(ChatCompletionsTransport())
    assert len(mine) == len(fallback) == 1
    for name in ("method", "url", "content", "headers"):
        assert getattr(mine[0], name) == getattr(fallback[0], name), name


# --- the body ------------------------------------------------------------------------


async def test_the_body_is_the_protocol_s_own_with_the_host_s_fields_as_given():
    messages = [{"role": "system", "content": "SYS"}, *_USER]
    (request,), _, _ = await _sent(
        model=QWEN, messages=messages, max_tokens=64, temperature=0.2, reasoning_effort="high",
        extra_body={"top_p": 0.9, "enable_thinking": False, "thinking_budget": 50,
                    "max_tokens": 5, "model": "other"})
    body = _body(request)
    assert body["model"] == QWEN and body["messages"] == messages
    assert body["max_tokens"] == 64 and "max_completion_tokens" not in body
    assert body["temperature"] == 0.2 and body["top_p"] == 0.9
    # the reasoning knob is sent as it was given, and the switch is the host's
    assert body["reasoning_effort"] == "high"
    assert body["enable_thinking"] is False and body["thinking_budget"] == 50
    assert "thinking" not in body
    # nothing is advertised and nothing is forced on a no-tool call
    for absent in ("tools", "tool_choice", "stream", "stream_options"):
        assert absent not in body


async def test_tool_choice_travels_only_beside_tools():
    (request,), _, _ = await _sent(tools=_TOOLS, tool_choice="auto")
    assert _body(request)["tools"] == _TOOLS and _body(request)["tool_choice"] == "auto"
    (request,), _, _ = await _sent(tools=None, tool_choice="none")
    assert "tools" not in _body(request) and "tool_choice" not in _body(request)


_ASKING = {"error": {"message": "Unsupported parameter: 'max_tokens' is not supported for this "
                                "model. Use 'max_completion_tokens' instead."}}


@BOTH
async def test_nothing_is_probed_a_400_is_raised_as_it_came(stream):
    """The spellings are known here, so a 400 naming another one is not
    answered by a retry — which the generic fallback, for whoever answers,
    does make."""
    calls: list[httpx.Request] = []

    def asking(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, json=_ASKING)

    with pytest.raises(httpx.HTTPStatusError, match="max_completion_tokens"):
        await _sent(stream=stream, reply=asking, max_tokens=64)
    assert len(calls) == 1

    async with mock_client(asking) as client:
        fallback = ChatCompletionsTransport()
        call = dict(base_url=BASE_URL, api_key="k", model=QWEN,
                    messages=[dict(m) for m in _USER], max_tokens=64)
        with pytest.raises(httpx.HTTPStatusError):
            if stream:
                async for _ in fallback.complete_stream(client, **call):
                    pass
            else:
                await fallback.complete(client, **call)
    assert len(calls) > 1, "the fallback replays the 400 in the other spelling"


async def test_a_400_on_a_stream_is_not_replayed_without_stream_options():
    # the endpoint takes ``stream_options`` on a stream; a 400 is about what
    # it says, not about that field
    calls: list[httpx.Request] = []

    def refusing(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, json={"error": {
            "message": "'reasoning_effort' must be one of: 'none', 'minimal'"}})

    with pytest.raises(httpx.HTTPStatusError, match="must be one of"):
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


# --- a stream -------------------------------------------------------------------------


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
    usage = result["usage"]
    assert (usage["prompt_tokens"], usage["completion_tokens"], usage["total_tokens"]) == (76, 52, 128)
    assert usage["cached_tokens"] == 0 and usage["reasoning_tokens"] == 46


async def test_a_streamed_tool_call_comes_back_assembled_with_its_chain():
    reply = _ok({"role": "assistant", "content": "", "reasoning_content": "think it through",
                 "tool_calls": [tc("get_weather", {"city": "Paris"}, cid="call_9")]}, "tool_calls")
    _, result, deltas = await _sent(stream=True, tools=_TOOLS, reply=reply)
    assert deltas == []
    assert result["tool_calls"] == [{"id": "call_9", "type": "function",
                                     "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'}}]
    assert result["reasoning"][0]["thinking"] == "think it through"
    assert result["finish_reason"] == "tool_calls"


async def test_a_reply_without_a_chain_lifts_no_reasoning():
    reply = _ok({"role": "assistant", "content": "391"})
    _, result, _ = await _sent(reply=reply)
    assert result["content"] == "391" and result["reasoning"] == []


# --- address, auth, session -----------------------------------------------------------


@pytest.mark.parametrize("root, url", [
    (BASE_URL, BASE_URL + _PATH),
    (BASE_URL + "/", BASE_URL + _PATH),
    # the region's workspace-specific domain, or a router: the same path under it
    ("https://ws-1.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
     "https://ws-1.cn-beijing.maas.aliyuncs.com/compatible-mode/v1" + _PATH),
])
async def test_the_address_is_the_root_with_the_protocol_path_under_it(root, url):
    (request,), _, _ = await _sent(base_url=root)
    assert str(request.url) == url


async def test_the_key_travels_as_a_bearer_and_the_host_s_headers_ride_along():
    (request,), _, _ = await _sent(extra_headers={"X-DashScope-Custom-Data": "run-1"})
    assert request.headers["authorization"] == "Bearer k"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["x-dashscope-custom-data"] == "run-1"
    assert set(request.headers) - _HTTPX_OWN == {"authorization", "content-type",
                                                  "x-dashscope-custom-data"}


@BOTH
async def test_no_session_goes_on_the_wire(stream):
    # the endpoint asks for no conversation identifier, and its cache needed none
    (request,), _, _ = await _sent(session_id="run-7", stream=stream)
    assert set(request.headers) - _HTTPX_OWN == {"authorization", "content-type"}


# --- through the runtime --------------------------------------------------------------


def _talking(seen: list) -> object:
    """An endpoint answering as the live one does: its first reply calls
    the tool with a chain on it, its second answers, with a chain too."""
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        step = sum(1 for m in body["messages"] if m.get("role") == "assistant")
        message = {"role": "assistant", "content": "It is 11C and cloudy." if step else "",
                   "reasoning_content": "the chain" if step == 0 else "the answer chain"}
        if step == 0:
            message["tool_calls"] = [copy.deepcopy(_CALL)]
        finish = "tool_calls" if step == 0 else "stop"
        return _streamed(message, finish) if body.get("stream") else _plain(message, finish)
    return handler


async def _run(handler, model: str, *, stream: bool) -> tuple[RunStats, list[dict]]:
    registry, stats = _registry(), RunStats()
    async with mock_client(handler) as client:
        rt = AgentRuntime(registry, LLMConfig(model=model, base_url=BASE_URL, api_key="k",
                                              transport="dashscope_beijing", stream=stream),
                          http_client=client)
        events = [e async for e in rt.run(AgentContext(run_id="run-1", user_id="u"),
                                          [{"role": "user", "content": "Weather in Paris? Use the tool."}],
                                          registry.specs_for_mode(), stats=stats)]
    return stats, events


@BOTH
@pytest.mark.parametrize("model, chains", [(KIMI, ["the chain"]), (QWEN, [None])],
                         ids=["kimi-k3", "qwen3.8-flash"])
async def test_through_the_runtime_the_rule_is_the_model_s(stream, model, chains):
    """The same talking endpoint, the same two requests. The chain step 1's
    reply gave goes back on step 2 for Kimi K3 and for a Qwen model does
    not; both show it on the way."""
    seen: list[dict] = []
    stats, events = await _run(_talking(seen), model, stream=stream)
    assert stats.status == "done", stats.error
    assert stats.final_text == "It is 11C and cloudy."
    assert len(seen) == 2
    assert seen[0]["tools"] and seen[0]["tool_choice"] == "auto"
    turns = [m for m in seen[1]["messages"] if m["role"] == "assistant"]
    assert [turn.get("reasoning_content") for turn in turns] == chains
    assert "reasoning" not in turns[0]
    assert [e["text"] for e in events if e["type"] == "reasoning"] == ["the chain", "the answer chain"]


def test_the_frontend_is_registered_under_a_name_that_says_beijing():
    assert "dashscope_beijing" in frontend_names()
    assert isinstance(make_transport("dashscope_beijing"), DashScopeBeijingTransport)
    with pytest.raises(ValueError, match="dashscope_beijing"):
        make_transport("dashscope")


def test_the_preset_names_the_frontend_and_the_verified_region():
    kwargs = apply_preset("dashscope_beijing", model=KIMI, api_key="k")
    cfg = LLMConfig(**kwargs)
    # the name says Beijing and so does the default address: the one region
    # that was checked, never another region's root
    assert cfg.transport == "dashscope_beijing" and cfg.base_url == BASE_URL
    assert cfg.base_url.endswith("/compatible-mode/v1")
    assert "dashscope_beijing" in known_providers()
    assert isinstance(make_transport(cfg.transport), DashScopeBeijingTransport)
    # the notes say which region was checked, and never reach a config
    assert "北京" in PRESETS["dashscope_beijing"]["notes"]
    assert "notes" not in kwargs


async def test_the_client_function_is_looked_up_where_a_test_can_stand_in(monkeypatch):
    """Like the protocol's own frontend: the client function is found on its
    module at call time, so a stand-in patched there is the one called — and
    it sees what goes to the wire."""
    calls: list[dict] = []

    async def stand_in(client, **kw):
        calls.append(kw)
        return {"choices": [{"message": {"role": "assistant", "content": "via the stand-in"},
                             "finish_reason": "stop"}]}

    monkeypatch.setattr("lithe.transports.openai_chat.chat_completion", stand_in)
    result = await DashScopeBeijingTransport().complete(
        None, base_url=BASE_URL, api_key="k", model=KIMI,
        messages=_loop([_chain("the chain")]), tools=_TOOLS)
    assert result["content"] == "via the stand-in"
    (call,) = calls
    assert call["messages"][1]["reasoning_content"] == "the chain"
    assert call["payload_extra"]["tools"] == _TOOLS and call["log_name"] == "assistant"


# --- the recorded pack ------------------------------------------------------------------


def _recorder():
    """``examples/verify_vendors.py`` loaded as a module: a script, not a package."""
    path = Path(__file__).resolve().parents[1] / "examples" / "verify_vendors.py"
    spec = importlib.util.spec_from_file_location("verify_vendors", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _message(reply: dict) -> dict:
    return reply["choices"][0]["message"]


def test_the_pack_is_what_the_recorder_records():
    """The replies replayed by the conformance suite were taken from the
    endpoint by ``examples/verify_vendors.py dashscope_beijing --record``:
    one probe set, one model per rule of the frontend's table, and nothing
    spliced — every reply is one recorded generation."""
    recorder = _recorder()
    assert (recorder.ASK, recorder.TEXT_ASK, recorder.TOOL_RESULT) == (ASK, TEXT_ASK, TOOL_RESULT)
    tool = _registry().spec("get_weather")
    assert (recorder.WEATHER["description"], recorder.WEATHER["parameters"]) == (
        tool.description, tool.parameters)
    pack = recorded_dashscope()
    assert pack["models"] == recorder.DASH_RULE_MODELS
    assert pack["root"] == recorder.DASHSCOPE_BEIJING == BASE_URL
    assert "_spliced" not in pack
    for rule, replays_chain in (("strip", False), ("replay", True)):
        route = pack[rule]
        assert sorted(route) == ["step1", "step1_sse", "step2", "step2_sse", "text", "text_sse"]
        assert replays(pack["models"][rule]) is replays_chain
        # the turn whose chain the rule drops or sends had one, and it made
        # the probe's one call — on the plain reply and on the stream's own
        # generation alike
        assert _message(route["step1"]).get("reasoning_content")
        call = call_of("chat", route["step1"])
        assert call["name"] == "get_weather" and json.loads(call["arguments"]) == TOOL_CALL_ARGS
        streamed = call_of_stream("chat", route["step1_sse"])
        assert streamed["name"] == "get_weather"
        assert json.loads(streamed["arguments"]) == TOOL_CALL_ARGS
        assert _message(route["text"]).get("reasoning_content")
        assert _message(route["step2"]).get("content")
