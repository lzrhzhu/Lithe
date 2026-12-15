"""The Moonshot CN frontend (:mod:`lithe.transports.vendors.moonshot_cn`): what
it adds to the chat-completions protocol, checked on the wire.

``tests/test_frontends_conformance.py`` runs every frontend through one
exercise against recorded replies; these are the rules that are this
frontend's alone, which no protocol states:

- the chain goes back on the assistant turns the kernel's replay policy
  names, and for every model — the rule is the endpoint's, so there is no
  model table — but only where the turn has one to give: this endpoint
  requires none, so nothing is made up for a turn without a chain;
- which chain (the reasoning item tagged ``reasoning_content``), and that
  nothing else goes back;
- the body is the protocol's own in this endpoint's spelling — the output
  limit as ``max_completion_tokens`` — and nothing is probed: a 400 is raised
  as it came;
- a stream asks for its usage up front and is read by the codec;
- address and auth, and no session on the wire;
- through the runtime: ``transport="moonshot_cn"`` resolves, a tool loop
  sends the first reply's chain back, and the preset's entry reaches the
  wire (no output limit, ``off`` said as the model's own
  ``reasoning_effort: "none"`` where the model takes it);
- the recorded pack is what ``examples/verify_vendors.py`` records.

Nothing here touches the network: ``httpx.MockTransport`` answers each
request.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import re
from pathlib import Path

import httpx
import pytest

from lithe import AgentContext, AgentRuntime, LLMConfig, RunStats
from lithe.bundles.providers import PRESETS, apply_preset, known_providers
from lithe.transports import ChatCompletionsTransport, make_transport
from lithe.transports.vendors import frontend_names
from lithe.transports.vendors.moonshot_cn import BASE_URL, MoonshotCnTransport, chain_of, outbound

from _conformance import (
    ASK, TEXT_ASK, TOOL_CALL_ARGS, TOOL_RESULT, _registry, call_of, call_of_stream,
    recorded_moonshot_cn,
)
from _fakes import mock_client, tc

_USER = [{"role": "user", "content": "hi"}]
_TOOLS = [{"type": "function", "function": {
    "name": "get_weather", "description": "Get the current weather for a city",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                   "required": ["city"]}}}]
_PATH = "/chat/completions"
K3, PRO = "kimi-k3", "kimi-k3.1-pro"
BOTH = pytest.mark.parametrize("stream", [False, True], ids=["plain", "stream"])
# Headers httpx itself puts on a request; everything else is the frontend's.
_HTTPX_OWN = frozenset({"host", "content-length", "connection", "user-agent",
                        "accept", "accept-encoding"})
# Shaped as the endpoint sends it: the token fields, a reasoning-token detail
# and the cache's detail block.
_USAGE = {"prompt_tokens": 176, "completion_tokens": 85, "total_tokens": 261,
          "completion_tokens_details": {"reasoning_tokens": 38},
          "prompt_tokens_details": {"cache_write_tokens": 256}}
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
    return httpx.Response(200, json={"id": "chatcmpl-s", "object": "chat.completion",
                                     "model": K3, "choices": [{"index": 0, "message": message,
                                                              "finish_reason": finish}],
                                     "usage": dict(_USAGE)})


def _streamed(message: dict, finish: str = "stop") -> httpx.Response:
    """A chat stream carrying one message, as the endpoint frames it: the
    chain, the answer, an empty chain delta after it, the tool call
    (arguments in fragments), then the finish chunk with the usage inside
    its choice, a usage chunk with no choices, and ``[DONE]``."""
    deltas: list[dict] = [{"role": "assistant", "content": ""}]
    if message.get("reasoning_content"):
        deltas.append({"reasoning_content": message["reasoning_content"]})
    for piece in message.get("content") or "":
        deltas.append({"content": piece})
    if message.get("reasoning_content"):
        deltas.append({"reasoning_content": ""})
    for call in message.get("tool_calls") or []:
        arguments = call["function"]["arguments"]
        half = len(arguments) // 2
        deltas.append({"tool_calls": [{"index": 0, "id": call["id"], "type": "function",
                                        "function": {"name": call["function"]["name"], "arguments": ""}}]})
        deltas.append({"tool_calls": [{"index": 0, "function": {"arguments": arguments[:half]}}]})
        deltas.append({"tool_calls": [{"index": 0, "function": {"arguments": arguments[half:]}}]})
    chunks: list = [{"id": "chatcmpl-s", "object": "chat.completion.chunk", "model": K3,
                     "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
                    for delta in deltas]
    chunks.append({"id": "chatcmpl-s", "object": "chat.completion.chunk", "model": K3,
                   "choices": [{"index": 0, "delta": {}, "finish_reason": finish,
                                "usage": dict(_USAGE)}]})
    chunks.append({"id": "chatcmpl-s", "object": "chat.completion.chunk", "model": K3,
                   "choices": [], "usage": dict(_USAGE)})
    text = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


def _ok(message: dict | None = None, finish: str = "stop"):
    """One reply, plain or streamed as the request asked."""
    def reply(request: httpx.Request) -> httpx.Response:
        given = dict(message or {"role": "assistant", "content": "ok", "reasoning_content": "a chain"})
        return _streamed(given, finish) if json.loads(request.content).get("stream") else _plain(given, finish)
    return reply


async def _sent(*, messages=None, stream=False, reply=None, model=K3, **kw):
    """One call through the frontend over a scripted endpoint: the requests
    it put on the wire, the unified result, the text deltas."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return (reply or _ok())(request)

    async with mock_client(handler) as client:
        transport = MoonshotCnTransport()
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


# --- which chain --------------------------------------------------------------------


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


# --- the chain goes back ---------------------------------------------------------------


@BOTH
async def test_the_tool_call_turn_goes_back_with_its_chain(stream):
    sent, result, _ = await _sent(messages=_loop([_chain("the chain")]), tools=_TOOLS, stream=stream)
    assert result["content"] == "ok"
    # the kernel's reasoning items are not the wire's spelling: one field is
    assert _turns(sent[0]) == [{"role": "assistant", "content": "", "tool_calls": [_CALL],
                                "reasoning_content": "the chain"}]


@BOTH
@pytest.mark.parametrize("model", [
    K3, PRO, "kimi-k2.6", "kimi-k2.7-code", "kimi-k2.7-code-highspeed",
    # the rule is the endpoint's, not a model's: a model nobody named gets it too
    "some-model-no-one-named", "",
], ids=["kimi-k3", "kimi-k3.1-pro", "kimi-k2.6", "kimi-k2.7-code",
        "kimi-k2.7-code-highspeed", "unnamed", "empty"])
async def test_the_rule_is_the_endpoint_s_so_every_model_gets_its_chain_back(stream, model):
    sent, _, _ = await _sent(model=model, messages=_loop([_chain("the chain")]), tools=_TOOLS,
                             stream=stream)
    assert _chains(sent[0]) == ["the chain"]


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
    # whether or not the request has tools — the endpoint counts it either
    # way — and a closed turn is dropped by the default scope and kept by
    # "conversation"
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
        call = dict(base_url=BASE_URL, api_key="k", model=K3,
                    messages=_loop([_chain("the chain")]), tools=_TOOLS, reasoning_scope="session")
        with pytest.raises(ValueError, match="reasoning_scope"):
            if stream:
                async for _ in MoonshotCnTransport().complete_stream(client, **call):
                    pass
            else:
                await MoonshotCnTransport().complete(client, **call)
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
    loop = outbound(messages, include_reasoning=True, reasoning_scope="loop")
    assert loop == [*plain[:5], {**plain[5], "reasoning_content": "the chain"}, plain[6]]
    # with the whole conversation in scope, on every turn that has one
    every = outbound(messages, include_reasoning=True, reasoning_scope="conversation")
    assert every == [plain[0], {**plain[1], "reasoning_content": "old chain"}, plain[2],
                    {**plain[3], "reasoning_content": "old answer chain"}, *loop[4:]]
    # replay turned off, or nothing of the endpoint's to give: the protocol's
    # own rule, alone
    bare = _loop([_chain("leaked", "think_tag")])
    assert outbound(messages, include_reasoning=False, reasoning_scope="loop") == plain
    assert outbound(bare, include_reasoning=True, reasoning_scope="loop") == \
        openai_chat._chat_outbound(bare)


# --- the body ------------------------------------------------------------------------


async def test_the_body_is_the_protocol_s_own_in_this_endpoint_s_spelling():
    messages = [{"role": "system", "content": "SYS"}, *_USER]
    (request,), _, _ = await _sent(
        messages=messages, max_tokens=64, temperature=1.0, reasoning_effort="high",
        extra_body={"top_p": 0.95, "thinking": {"type": "disabled"}, "model": "other"})
    body = _body(request)
    assert body["model"] == K3 and body["messages"] == messages
    # the output limit in the spelling the endpoint documents
    assert body["max_completion_tokens"] == 64 and "max_tokens" not in body
    # the sampling parameter as the host gave it: this endpoint's refusals
    # are its own to make, in its own words
    assert body["temperature"] == 1.0 and body["top_p"] == 0.95
    # the reasoning knob is sent as it was given, and nothing is translated
    assert body["reasoning_effort"] == "high"
    assert body["thinking"] == {"type": "disabled"}
    # nothing is advertised and nothing is forced on a no-tool call
    for absent in ("tools", "tool_choice", "stream", "stream_options"):
        assert absent not in body


async def test_the_output_limit_is_sent_in_the_endpoint_s_spelling_and_only_when_set():
    (request,), _, _ = await _sent(max_tokens=4096)
    assert _body(request)["max_completion_tokens"] == 4096 and "max_tokens" not in _body(request)
    (request,), _, _ = await _sent()
    assert "max_completion_tokens" not in _body(request) and "max_tokens" not in _body(request)


async def test_a_host_s_own_max_tokens_travels_as_given():
    # a field the host put in extra_body is the host's, whichever spelling
    (request,), _, _ = await _sent(extra_body={"max_tokens": 5})
    assert _body(request)["max_tokens"] == 5 and "max_completion_tokens" not in _body(request)


async def test_a_temperature_the_host_set_is_forwarded_not_fixed_up():
    # the endpoint answers 400 "invalid temperature: only 1 is allowed for
    # this model"; that answer is the host's to read, not the frontend's to
    # prevent by changing the request
    (request,), _, _ = await _sent(temperature=0.3)
    assert _body(request)["temperature"] == 0.3


async def test_tool_choice_travels_only_beside_tools():
    (request,), _, _ = await _sent(tools=_TOOLS, tool_choice="auto")
    assert _body(request)["tools"] == _TOOLS and _body(request)["tool_choice"] == "auto"
    (request,), _, _ = await _sent(tools=None, tool_choice="none")
    assert "tools" not in _body(request) and "tool_choice" not in _body(request)


_ASKING = {"error": {"message": "Unsupported parameter: 'max_completion_tokens' is not supported "
                                "for this model. Use 'max_tokens' instead.", "type": "invalid_request_error"}}


@BOTH
async def test_nothing_is_probed_a_400_is_raised_as_it_came(stream):
    """The spellings are known here, so a 400 naming another one is not
    answered by a retry — which the generic fallback, for whoever answers,
    does make."""
    calls: list[httpx.Request] = []

    def asking(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, json=_ASKING)

    with pytest.raises(httpx.HTTPStatusError, match="max_tokens"):
        await _sent(stream=stream, reply=asking, max_tokens=64)
    assert len(calls) == 1

    async with mock_client(asking) as client:
        fallback = ChatCompletionsTransport()
        call = dict(base_url=BASE_URL, api_key="k", model=K3,
                    messages=[dict(m) for m in _USER], max_tokens=64)
        with pytest.raises(httpx.HTTPStatusError):
            if stream:
                async for _ in fallback.complete_stream(client, **call):
                    pass
            else:
                await fallback.complete(client, **call)
    assert len(calls) > 1, "the fallback replays the 400 in the other spelling"


async def test_a_400_on_a_stream_is_not_replayed_without_stream_options():
    # the endpoint ignores stream_options beside stream: false; a 400 is
    # about what it says, not about that field
    calls: list[httpx.Request] = []

    def refusing(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, json={"error": {
            "message": "invalid temperature: only 1 is allowed for this model",
            "type": "invalid_request_error"}})

    with pytest.raises(httpx.HTTPStatusError, match="only 1 is allowed"):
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
    assert (usage["prompt_tokens"], usage["completion_tokens"], usage["total_tokens"]) == (176, 85, 261)
    assert usage["reasoning_tokens"] == 38
    # the cache's detail block passes through, as the vendor sent it
    assert usage["prompt_tokens_details"] == {"cache_write_tokens": 256}


async def test_a_streamed_tool_call_comes_back_assembled_with_its_chain():
    reply = _ok({"role": "assistant", "content": "", "reasoning_content": "think it through",
                 "tool_calls": [tc("get_weather", {"city": "Paris"}, cid="call_9")]}, "tool_calls")
    _, result, deltas = await _sent(stream=True, tools=_TOOLS, reply=reply)
    assert deltas == []
    assert result["tool_calls"] == [{"id": "call_9", "type": "function",
                                     "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'}}]
    assert result["reasoning"][0]["thinking"] == "think it through"
    assert result["finish_reason"] == "tool_calls"


@BOTH
async def test_a_reply_made_without_thinking_lifts_no_reasoning(stream):
    reply = _ok({"role": "assistant", "content": "391"})
    _, result, _ = await _sent(reply=reply, stream=stream)
    assert result["content"] == "391" and result["reasoning"] == []


# --- address, auth, session -----------------------------------------------------------


@pytest.mark.parametrize("root, url", [
    (BASE_URL, BASE_URL + _PATH),
    (BASE_URL + "/", BASE_URL + _PATH),
    # a router in front of the endpoint: the same path under it
    ("https://router.example.com/moonshot/v1", "https://router.example.com/moonshot/v1" + _PATH),
])
async def test_the_address_is_the_root_with_the_protocol_path_under_it(root, url):
    (request,), _, _ = await _sent(base_url=root)
    assert str(request.url) == url


async def test_the_key_travels_as_a_bearer_and_the_host_s_headers_ride_along():
    (request,), _, _ = await _sent(extra_headers={"X-Title": "an app"})
    assert request.headers["authorization"] == "Bearer k"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["x-title"] == "an app"
    assert set(request.headers) - _HTTPX_OWN == {"authorization", "content-type", "x-title"}


@BOTH
async def test_no_session_goes_on_the_wire(stream):
    # the endpoint asks for no conversation identifier: its cache is keyed by
    # the prefix, and prompt_cache_key was measured to part nothing
    (request,), _, _ = await _sent(session_id="run-7", stream=stream)
    assert set(request.headers) - _HTTPX_OWN == {"authorization", "content-type"}
    assert "prompt_cache_key" not in _body(request)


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
                                              transport="moonshot_cn", stream=stream),
                          http_client=client)
        events = [e async for e in rt.run(AgentContext(run_id="run-1", user_id="u"),
                                          [{"role": "user", "content": "Weather in Paris? Use the tool."}],
                                          registry.specs_for_mode(), stats=stats)]
    return stats, events


@BOTH
@pytest.mark.parametrize("model", [K3, "some-model-no-one-named"], ids=["kimi-k3", "unnamed"])
async def test_through_the_runtime_the_first_reply_s_chain_goes_back(stream, model):
    """The same talking endpoint, the same two requests: the chain step 1's
    reply gave goes back on step 2, whichever the model, and both chains are
    shown on the way."""
    seen: list[dict] = []
    stats, events = await _run(_talking(seen), model, stream=stream)
    assert stats.status == "done", stats.error
    assert stats.final_text == "It is 11C and cloudy."
    assert len(seen) == 2
    assert seen[0]["tools"] and seen[0]["tool_choice"] == "auto"
    turns = [m for m in seen[1]["messages"] if m["role"] == "assistant"]
    assert [turn.get("reasoning_content") for turn in turns] == ["the chain"]
    assert "reasoning" not in turns[0]
    assert [e["text"] for e in events if e["type"] == "reasoning"] == ["the chain", "the answer chain"]


def test_the_frontend_is_registered_under_a_name_that_says_cn():
    assert "moonshot_cn" in frontend_names()
    assert isinstance(make_transport("moonshot_cn"), MoonshotCnTransport)
    with pytest.raises(ValueError, match="moonshot_cn"):
        make_transport("moonshot")


def test_the_preset_names_the_frontend_and_the_verified_platform():
    kwargs = apply_preset("moonshot_cn", model=K3, api_key="k")
    cfg = LLMConfig(**kwargs)
    # the name says cn and so does the default address: the mainland-China
    # root, never the international platform's
    assert cfg.transport == "moonshot_cn" and cfg.base_url == BASE_URL
    assert cfg.base_url == "https://api.moonshot.cn/v1"
    assert "moonshot_cn" in known_providers()
    assert isinstance(make_transport(cfg.transport), MoonshotCnTransport)
    # the notes say which platform was checked, and never reach a config
    assert "中国大陆" in PRESETS["moonshot_cn"]["notes"]
    assert "none" == kwargs["document_format"]
    assert "notes" not in kwargs


@BOTH
async def test_through_the_runtime_the_preset_s_entry_reaches_the_wire(stream):
    """条目经预设到达线路：输出上限不写，线路上就没有 max_completion_tokens；off 一档
    说成模型自己的 reasoning_effort: none；目录没有的 medium 要的是 high；kimi-k2.6 除
    off 外各档什么都不发。关不掉的 kimi-k2.7-code 的 off 写 never，宿主要它时
    apply_preset 报错，到不了线路。"""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        # as the endpoint answers: no chain once thinking is off
        message = {"role": "assistant", "content": "ok"}
        if body.get("reasoning_effort") != "none":
            message["reasoning_content"] = "a chain"
        return _streamed(message) if body.get("stream") else _plain(message)

    # (the model, the effort asked for, what goes out)
    for model, effort, expected in ((K3, None, None), (K3, "off", "none"),
                                    (K3, "medium", "high"), (K3, "high", "high"),
                                    ("kimi-k2.6", "off", "none"),
                                    ("kimi-k2.6", "low", None)):
        kwargs = apply_preset("moonshot_cn", model=model, api_key="k",
                              stream=stream, reasoning_effort=effort)
        assert "max_tokens" not in kwargs, (model, effort)
        before = len(seen)
        registry, stats = _registry(), RunStats()
        async with mock_client(handler) as client:
            rt = AgentRuntime(registry, LLMConfig(**kwargs), http_client=client)
            async for _ in rt.run(AgentContext(run_id="run-1", user_id="u"),
                                  [{"role": "user", "content": "hi"}], [], stats=stats):
                pass
        assert stats.status == "done", stats.error
        assert len(seen) == before + 1, (model, effort)
        request = seen[-1]
        assert request["model"] == model, (model, effort)
        assert not {"max_tokens", "max_completion_tokens"} & set(request), (model, effort)
        assert request.get("reasoning_effort") == expected, (model, effort)
    with pytest.raises(ValueError, match="kimi-k2.7-code"):
        apply_preset("moonshot_cn", model="kimi-k2.7-code", api_key="k",
                     reasoning_effort="off")


def test_the_older_preset_is_left_as_it_was():
    # pointing an existing preset at its vendor's frontend is the plan's
    # next step, not this one's
    assert apply_preset("moonshot", model=K3, api_key="k")["transport"] == "chat"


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
    result = await MoonshotCnTransport().complete(
        None, base_url=BASE_URL, api_key="k", model=K3,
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
    endpoint by ``examples/verify_vendors.py moonshot_cn --record``: one probe
    set, nothing set on the requests, and nothing spliced — every reply is one
    recorded generation."""
    recorder = _recorder()
    assert (recorder.ASK, recorder.TEXT_ASK, recorder.TOOL_RESULT) == (ASK, TEXT_ASK, TOOL_RESULT)
    tool = _registry().spec("get_weather")
    assert (recorder.WEATHER["description"], recorder.WEATHER["parameters"]) == (
        tool.description, tool.parameters)
    pack = recorded_moonshot_cn()
    assert pack["models"] == recorder.MS_RECORD_MODELS
    assert pack["root"] == recorder.MS_ROOT == BASE_URL
    assert "_spliced" not in pack
    route = pack["chat"]
    assert sorted(route) == ["step1", "step1_sse", "step2", "step2_sse", "text", "text_sse"]
    # the turn whose chain goes back had one, and it made the probe's one
    # call — on the plain reply and on the stream's own generation alike
    assert _message(route["step1"]).get("reasoning_content")
    call = call_of("chat", route["step1"])
    assert call["name"] == "get_weather" and json.loads(call["arguments"]) == TOOL_CALL_ARGS
    streamed = call_of_stream("chat", route["step1_sse"])
    assert streamed["name"] == "get_weather"
    assert json.loads(streamed["arguments"]) == TOOL_CALL_ARGS
    assert _message(route["text"]).get("reasoning_content")
    assert _message(route["step2"]).get("content")
    # and nothing of the account is in the file: the endpoint names the
    # organization, the project and the key in its 429 bodies
    assert not re.search(r"(org|proj|ak)-[0-9a-z]{16,}", json.dumps(pack))
