"""Frontend conformance: one scripted exercise, every frontend through it.

A compiler is checked by running one test suite through every language's
frontend; this is that suite for transports. Each frontend hands in a
*sample pack* — the replies its endpoint gives to three requests (a plain
answer, a turn that calls a tool, the answer after the tool's result), each
plain and as SSE, plus the facts of its wire (the URL, the auth header, the
session header, whether reasoning goes back) — and :func:`drive` runs the
same two requests through it over a scripted gateway. ``PACKS`` holds one
per built-in protocol (synthetic, protocol-shaped replies), one per
route of the OpenCode Go frontend (real replies recorded from the live Go
root, ``samples_opencode_go.json``), one for DeepSeek's official endpoint
(real replies recorded from it, ``samples_deepseek.json``), two for
 DashScope's Beijing region (real replies recorded from it, one per rule of
its model table, ``samples_dashscope_beijing.json``) and one for Moonshot's
mainland-China endpoint (real replies recorded from it,
``samples_moonshot_cn.json``); one more, for the Kimi Code frontend, runs on
the synthetic replies because nothing was recorded from that endpoint — the
frontend was read of its documentation — and so holds it to the protocol's
shape and to its one rule alone;
``tests/test_frontends_conformance.py`` asserts
the six behaviors on every run. A new vendor is a new frontend and one pack,
and a test fails while a registered frontend has none.

Nothing here touches the network: the gateway is ``httpx.MockTransport``
serving the pack.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory, ToolRegistry,
    ToolResult, ToolSpec,
)
from lithe.transports import ChatCompletionsTransport, MessagesTransport, ResponsesTransport
from lithe.transports.vendors import FRONTENDS
from lithe.transports.vendors.dashscope_beijing import (
    BASE_URL as DASHSCOPE_URL, DashScopeBeijingTransport,
)
from lithe.transports.vendors.deepseek import BASE_URL as DEEPSEEK_URL, DeepSeekTransport
from lithe.transports.vendors.kimi_code_cn import (
    BASE_URL as KIMI_CODE_CN_URL, KimiCodeCnTransport,
)
from lithe.transports.vendors.moonshot_cn import BASE_URL as MOONSHOT_CN_URL, MoonshotCnTransport
from lithe.transports.vendors.opencode_go import BASE_URL, OpenCodeGoTransport

SAMPLES = Path(__file__).with_name("samples_opencode_go.json")
DEEPSEEK_SAMPLES = Path(__file__).with_name("samples_deepseek.json")
DASHSCOPE_SAMPLES = Path(__file__).with_name("samples_dashscope_beijing.json")
MOONSHOT_CN_SAMPLES = Path(__file__).with_name("samples_moonshot_cn.json")

ASK = "What's the weather in Paris right now? Use the tool."
TEXT_ASK = "What is 17*23? Answer with the number only."
TOOL_RESULT = '{"temp_c": 11, "sky": "cloudy"}'
TOOL_CALL_ARGS = {"city": "Paris"}

# Headers httpx itself puts on a request; everything else is the frontend's.
# The ``User-Agent`` is kept apart, as the list of values the wire carried:
# it names the kernel, so each recorded request has it once as ``user_agent``.
_HTTPX_MANAGED = frozenset({"host", "content-length", "connection", "user-agent",
                            "accept", "accept-encoding"})


# -- synthetic replies, shaped as each protocol's own specification has them ----


def _two(text: str) -> list[str]:
    """A text in two pieces, so streams have more than one delta."""
    return [text[:1], text[1:]] if len(text) > 1 else [text]


def _chat(message: dict, finish: str) -> dict:
    return {"id": "chatcmpl-s", "object": "chat.completion", "model": "m",
            "choices": [{"index": 0, "finish_reason": finish, "message": message}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25,
                      "completion_tokens_details": {"reasoning_tokens": 3}}}


def _chat_sse(message: dict, finish: str, usage: dict) -> str:
    frames: list[dict] = [{"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}]

    def delta(d: dict) -> None:
        frames.append({"choices": [{"index": 0, "delta": d}]})

    for piece in _two(message.get("reasoning_content") or ""):
        delta({"reasoning_content": piece})
    for piece in _two(message.get("content") or ""):
        delta({"content": piece})
    for tc in message.get("tool_calls") or []:
        delta({"tool_calls": [{"index": 0, "id": tc["id"], "type": "function",
                               "function": {"name": tc["function"]["name"], "arguments": ""}}]})
        for piece in _two(tc["function"]["arguments"]):
            delta({"tool_calls": [{"index": 0, "function": {"arguments": piece}}]})
    frames.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                   "usage": usage})
    return "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + "data: [DONE]\n\n"


_R_REASONING = {"id": "rs_s1", "type": "reasoning", "encrypted_content": "ENC", "summary": []}
_R_CALL = {"id": "fc_s1", "type": "function_call", "call_id": "call_s1", "status": "completed",
           "name": "get_weather", "arguments": '{"city":"Paris"}'}
_R_USAGE = {"input_tokens": 20, "output_tokens": 5, "total_tokens": 25,
            "output_tokens_details": {"reasoning_tokens": 3}}


def _resp(output: list[dict]) -> dict:
    return {"id": "resp_s", "object": "response", "status": "completed", "model": "m",
            "output": output, "usage": dict(_R_USAGE)}


def _resp_sse(body: dict) -> str:
    out = []
    for item in body["output"]:
        out.append(f"event: response.output_item.done\n"
                   f"data: {json.dumps({'type': 'response.output_item.done', 'item': item})}\n\n")
        if item["type"] == "message":
            for part in item["content"]:
                for piece in _two(part["text"]):
                    out.append("event: response.output_text.delta\n"
                               f"data: {json.dumps({'type': 'response.output_text.delta', 'delta': piece})}\n\n")
    out.append("event: response.completed\n"
               f"data: {json.dumps({'type': 'response.completed', 'response': body})}\n\n")
    return "".join(out)


_M_THINK = {"type": "thinking", "thinking": "先想", "signature": "sig_s1"}
_M_USE = {"type": "tool_use", "id": "toolu_s1", "name": "get_weather", "input": {"city": "Paris"}}
_M_USAGE = {"input_tokens": 20, "output_tokens": 5}


def _msg(content: list[dict], stop: str) -> dict:
    return {"id": "msg_s", "type": "message", "role": "assistant", "model": "m",
            "content": content, "stop_reason": stop, "usage": dict(_M_USAGE)}


def _msg_sse(body: dict) -> str:
    out = [f"event: message_start\ndata: {json.dumps({'type': 'message_start', 'message': {'id': 'msg_s', 'usage': {'input_tokens': 20, 'output_tokens': 1}}})}\n\n"]
    for i, block in enumerate(body["content"]):
        kind = block["type"]
        start = {"type": "thinking", "thinking": "", "signature": ""} if kind == "thinking" else (
            {"type": "tool_use", "id": block["id"], "name": block["name"], "input": {}} if kind == "tool_use"
            else {"type": "text", "text": ""})
        out.append(f"event: content_block_start\ndata: {json.dumps({'type': 'content_block_start', 'index': i, 'content_block': start})}\n\n")
        deltas = []
        if kind == "thinking":
            deltas = [{"type": "thinking_delta", "thinking": piece} for piece in _two(block["thinking"])]
            deltas.append({"type": "signature_delta", "signature": block["signature"]})
        elif kind == "tool_use":
            args = json.dumps(block["input"])
            deltas = [{"type": "input_json_delta", "partial_json": piece} for piece in _two(args)]
        else:
            deltas = [{"type": "text_delta", "text": piece} for piece in _two(block["text"])]
        for d in deltas:
            out.append(f"event: content_block_delta\ndata: {json.dumps({'type': 'content_block_delta', 'index': i, 'delta': d})}\n\n")
        out.append(f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': i})}\n\n")
    out.append(f"event: message_delta\ndata: {json.dumps({'type': 'message_delta', 'delta': {'stop_reason': body['stop_reason']}, 'usage': dict(_M_USAGE)})}\n\n")
    out.append("event: message_stop\ndata: {\"type\": \"message_stop\"}\n\n")
    return "".join(out)


def synthetic(protocol: str) -> dict:
    """Replies for the three requests, plain and as SSE, on one protocol."""
    if protocol == "chat":
        bodies = {
            "text": _chat({"role": "assistant", "content": "391", "reasoning_content": "先想"}, "stop"),
            "step1": _chat({"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_s1", "type": "function",
                "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'}}]}, "tool_calls"),
            "step2": _chat({"role": "assistant", "content": "完成"}, "stop"),
        }
        sse = {k: _chat_sse(b["choices"][0]["message"], b["choices"][0]["finish_reason"], b["usage"])
               for k, b in bodies.items()}
    elif protocol == "responses":
        bodies = {
            "text": _resp([_R_REASONING, {"type": "message", "role": "assistant",
                                          "content": [{"type": "output_text", "text": "391"}]}]),
            "step1": _resp([_R_REASONING, _R_CALL]),
            "step2": _resp([{"type": "message", "role": "assistant",
                             "content": [{"type": "output_text", "text": "完成"}]}]),
        }
        sse = {k: _resp_sse(b) for k, b in bodies.items()}
    else:
        bodies = {
            "text": _msg([_M_THINK, {"type": "text", "text": "391"}], "end_turn"),
            "step1": _msg([_M_THINK, _M_USE], "tool_use"),
            "step2": _msg([_M_THINK, {"type": "text", "text": "完成"}], "end_turn"),
        }
        sse = {k: _msg_sse(b) for k, b in bodies.items()}
    return {**bodies, **{f"{k}_sse": v for k, v in sse.items()}}


def recorded() -> dict:
    """The OpenCode gateway's real replies, by route, as recorded on its Go root."""
    return json.loads(SAMPLES.read_text(encoding="utf-8"))


def recorded_deepseek() -> dict:
    """DeepSeek's official endpoint's real replies, as recorded from it."""
    return json.loads(DEEPSEEK_SAMPLES.read_text(encoding="utf-8"))


def recorded_dashscope() -> dict:
    """DashScope's Beijing-region endpoint's real replies, as recorded from
    it: one route per rule of the frontend's model table."""
    return json.loads(DASHSCOPE_SAMPLES.read_text(encoding="utf-8"))


def recorded_moonshot_cn() -> dict:
    """Moonshot's mainland-China endpoint's real replies, as recorded from it."""
    return json.loads(MOONSHOT_CN_SAMPLES.read_text(encoding="utf-8"))


# -- what a sample says, read with the protocol's own eyes -----------------------


def content_of(protocol: str, body: dict) -> str:
    if protocol == "chat":
        return body["choices"][0]["message"].get("content") or ""
    if protocol == "responses":
        return "".join(part["text"] for item in body["output"] if item["type"] == "message"
                       for part in item["content"])
    return "".join(b["text"] for b in body["content"] if b["type"] == "text")


def call_of(protocol: str, body: dict) -> dict:
    """The tool call a sample makes: ``{"id", "name", "arguments"}``."""
    if protocol == "chat":
        tc = body["choices"][0]["message"]["tool_calls"][0]
        return {"id": tc["id"], "name": tc["function"]["name"],
                "arguments": tc["function"]["arguments"]}
    if protocol == "responses":
        fc = next(i for i in body["output"] if i["type"] == "function_call")
        return {"id": fc["call_id"], "name": fc["name"], "arguments": fc["arguments"]}
    tu = next(b for b in body["content"] if b["type"] == "tool_use")
    return {"id": tu["id"], "name": tu["name"], "arguments": json.dumps(tu["input"])}


def _sse_payloads(text: str):
    """The JSON payload of each frame of an SSE sample, in order."""
    for frame in _frames(text):
        data = "\n".join(line[5:].strip() for line in frame.splitlines()
                         if line.startswith("data:"))
        if data and data != "[DONE]":
            yield json.loads(data)


def call_of_stream(protocol: str, sse: str) -> dict:
    """The tool call a *streamed* sample makes, read off its SSE text.

    A recorded stream is another generation of the turn than its plain
    reply, and so carries another call id: a streamed run is held to the
    stream's own call, never to the plain sample's.
    """
    call = {"id": None, "name": None, "arguments": ""}
    for data in _sse_payloads(sse):
        if protocol == "chat":
            for tc in ((data.get("choices") or [{}])[0].get("delta") or {}).get("tool_calls") or []:
                call["id"] = tc.get("id") or call["id"]
                fn = tc.get("function") or {}
                call["name"] = fn.get("name") or call["name"]
                call["arguments"] += fn.get("arguments") or ""
        elif protocol == "responses":
            item = data.get("item") or {}
            if data.get("type") == "response.output_item.done" and item.get("type") == "function_call":
                call = {"id": item["call_id"], "name": item["name"], "arguments": item["arguments"]}
        else:
            block = data.get("content_block") or {}
            if data.get("type") == "content_block_start" and block.get("type") == "tool_use":
                call["id"], call["name"] = block["id"], block["name"]
            delta = data.get("delta") or {}
            if delta.get("type") == "input_json_delta":
                call["arguments"] += delta.get("partial_json") or ""
    assert call["id"] and call["name"], f"the {protocol} stream sample makes no tool call"
    return call


def wire_kinds(protocol: str, body: dict) -> list[str]:
    """The conversation a request carries, as markers in order: ``user`` (a
    plain user turn), ``reasoning`` (a reasoning item sent back), ``call``
    (the assistant's tool call), ``result`` (the tool's answer)."""
    if protocol == "chat":
        out: list[str] = []
        for m in body["messages"]:
            role = m.get("role")
            if role == "tool":
                out.append("result")
            elif role == "assistant":
                if any(k in m for k in ("reasoning", "reasoning_content", "reasoning_details")):
                    out.append("reasoning")
                out.append("call" if m.get("tool_calls") else "assistant")
            elif role == "user":
                out.append("user")
        return out
    if protocol == "responses":
        table = {"function_call": "call", "function_call_output": "result", "reasoning": "reasoning"}
        return [table.get(i.get("type"), i.get("role", "item")) for i in body["input"]]
    out = []
    for turn in body["messages"]:
        if turn["role"] == "user":
            out += ["result" if b["type"] == "tool_result" else "user" for b in turn["content"]]
            continue
        for b in turn["content"]:
            if b["type"] in ("thinking", "redacted_thinking"):
                out.append("reasoning")
            elif b["type"] == "tool_use":
                out.append("call")
    return out


def wire_tool_result(protocol: str, body: dict) -> tuple[str | None, str | None]:
    """``(the call id the result answers, the result text)`` on the wire."""
    if protocol == "chat":
        tool = next(m for m in body["messages"] if m["role"] == "tool")
        return tool["tool_call_id"], tool["content"]
    if protocol == "responses":
        out = next(i for i in body["input"] if i.get("type") == "function_call_output")
        return out["call_id"], out["output"]
    block = next(b for t in body["messages"] if t["role"] == "user" for b in t["content"]
                 if b["type"] == "tool_result")
    return block["tool_use_id"], block["content"]


# -- the packs -------------------------------------------------------------------


@dataclass
class Pack:
    name: str
    protocol: str
    make: Callable[[], Any]          # a fresh transport instance
    base_url: str
    url: str                         # the full request URL the frontend must produce
    samples: dict
    replays_reasoning: bool          # does step 2 carry step 1's reasoning back?
    model: str = "m"
    session_id: str | None = None    # what the runtime is configured with
    session_header: str | None = None  # the header a frontend must put it in
    auth: dict = field(default_factory=dict)  # header name (lowercase) → value, on every request
    frontend: type | None = None     # the registered frontend class, for the coverage test


def _builtin(name: str, protocol: str, cls: type, base_url: str, url: str, auth: dict, replays: bool) -> Pack:
    return Pack(name, protocol, cls, base_url, url, synthetic(protocol), replays, auth=auth)


def _opencode_go(recorded_routes: dict) -> list[Pack]:
    """The OpenCode Go frontend on the gateway's Go root: what was recorded from it."""
    root = BASE_URL
    paths = {"chat": "/openai/v1/chat/completions", "responses": "/openai/v1/responses",
             "messages": "/anthropic/v1/messages"}
    packs = []
    for api in ("chat", "responses", "messages"):
        samples = {k: v for k, v in recorded_routes[api].items()
                   if not k.startswith("step1_with_reasoning")}
        if api == "responses":
            # The model gave no reasoning item before a tool call, so the
            # pack carries the spliced pair instead: a reasoning item to
            # hand back on this path, plain and streamed.
            samples["step1"] = recorded_routes["responses"]["step1_with_reasoning"]
            samples["step1_sse"] = recorded_routes["responses"]["step1_with_reasoning_sse"]
        # The Messages replies were recorded from qwen3.8-flash, which this
        # frontend's model table sends to chat (the catalog disagrees on
        # Qwen between the two roots); the address names the Messages root,
        # which pins the protocol — the way a host asks for it.
        base_url = root + ("/anthropic/v1" if api == "messages" else "")
        packs.append(Pack(
            f"opencode_go:{api}", api, OpenCodeGoTransport, base_url, root + paths[api], samples,
            replays_reasoning=api != "chat",
            model=recorded_routes["models"][api],
            session_id="ses_conformance-1", session_header="x-opencode-session",
            auth={"authorization": "Bearer k"}, frontend=OpenCodeGoTransport))
    return packs


def _deepseek(recorded_pack: dict) -> Pack:
    """The DeepSeek frontend on the official endpoint's chat-completions path:
    what was recorded from it. The frontend sends a model as it is given, so
    the pack's is the one recorded."""
    return Pack(
        "deepseek:chat", "chat", DeepSeekTransport, DEEPSEEK_URL,
        DEEPSEEK_URL + "/chat/completions", recorded_pack["chat"],
        replays_reasoning=True, model=recorded_pack["models"]["chat"],
        auth={"authorization": "Bearer k"}, frontend=DeepSeekTransport)


def _dashscope_beijing(recorded_routes: dict) -> list[Pack]:
    """The DashScope Beijing frontend's two rules, on what was recorded from
    the endpoint: a Qwen model, which is sent no chain, and Kimi K3, which
    is sent the chain of each turn the kernel's replay policy names."""
    return [
        Pack(f"dashscope_beijing:{rule}", "chat", DashScopeBeijingTransport, DASHSCOPE_URL,
             DASHSCOPE_URL + "/chat/completions", recorded_routes[rule],
             replays_reasoning=replays, model=recorded_routes["models"][rule],
             auth={"authorization": "Bearer k"}, frontend=DashScopeBeijingTransport)
        for rule, replays in (("strip", False), ("replay", True))
    ]


def _moonshot_cn(recorded_pack: dict) -> Pack:
    """The Moonshot CN frontend on the mainland-China endpoint's
    chat-completions path: what was recorded from it. The chain of the
    tool-call turn goes back on the request that follows it."""
    return Pack(
        "moonshot_cn:chat", "chat", MoonshotCnTransport, MOONSHOT_CN_URL,
        MOONSHOT_CN_URL + "/chat/completions", recorded_pack["chat"],
        replays_reasoning=True, model=recorded_pack["models"]["chat"],
        auth={"authorization": "Bearer k"}, frontend=MoonshotCnTransport)


def _kimi_code_cn() -> Pack:
    """The Kimi Code frontend on the subscription API's mainland-China
    root, on the synthetic replies: nothing was recorded from that endpoint
    (the frontend was read of its documentation), so the pack holds it to
    the protocol's shape and to its one rule — the chain goes back — and to
    nothing the endpoint alone could confirm. The tool-call turn is given a
    chain of its own, as the endpoint's documentation says a thinking one
    carries, so that the rule has something to carry."""
    samples = synthetic("chat")
    step1 = samples["step1"]
    message = step1["choices"][0]["message"]
    message["reasoning_content"] = "先想再调用"
    samples["step1_sse"] = _chat_sse(message, step1["choices"][0]["finish_reason"], step1["usage"])
    return Pack(
        "kimi_code_cn:chat", "chat", KimiCodeCnTransport, KIMI_CODE_CN_URL,
        KIMI_CODE_CN_URL + "/chat/completions", samples,
        replays_reasoning=True, auth={"authorization": "Bearer k"},
        frontend=KimiCodeCnTransport)


PACKS: list[Pack] = [
    _builtin("chat", "chat", ChatCompletionsTransport, "http://gw/v1",
             "http://gw/v1/chat/completions", {"authorization": "Bearer k"}, False),
    _builtin("responses", "responses", ResponsesTransport, "http://gw/v1/responses",
             "http://gw/v1/responses", {"authorization": "Bearer k"}, True),
    _builtin("messages", "messages", MessagesTransport, "http://gw/v1",
             "http://gw/v1/messages", {"x-api-key": "k"}, True),
    *_opencode_go(recorded()),
    _deepseek(recorded_deepseek()),
    *_dashscope_beijing(recorded_dashscope()),
    _moonshot_cn(recorded_moonshot_cn()),
    _kimi_code_cn(),
]


# -- driving one pack --------------------------------------------------------------


class _Tap:
    """The frontend under test, with every result it returns kept, the text
    deltas of each streamed call, and whether that call's stream generator
    was closed before it finished."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.results: list[dict] = []
        self.deltas: list[list[str]] = []   # one list per streamed call
        self.stream_closed = False
        self.stream_finished = False

    async def complete(self, client, **kw):
        result = await self._inner.complete(client, **kw)
        self.results.append(result)
        return result

    async def complete_stream(self, client, **kw) -> AsyncIterator[dict]:
        deltas: list[str] = []
        self.deltas.append(deltas)
        self.stream_closed = self.stream_finished = False
        try:
            async with contextlib.aclosing(self._inner.complete_stream(client, **kw)) as stream:
                async for part in stream:
                    if "result" in part:
                        self.results.append(part["result"])
                    elif part.get("delta"):
                        deltas.append(part["delta"])
                    yield part
            self.stream_finished = True
        finally:
            self.stream_closed = True


@dataclass
class Run:
    requests: list[dict]
    events: list[dict]
    tap: _Tap
    final_text: str
    status: str


def _frames(text: str) -> list[str]:
    """SSE text split at frame boundaries (a blank line)."""
    out, buf = [], []
    for line in text.splitlines(keepends=True):
        buf.append(line)
        if line.strip() == "":
            out.append("".join(buf))
            buf = []
    out.append("".join(buf))
    return [f for f in out if f]


def _registry() -> ToolRegistry:
    reg = ToolRegistry()

    async def get_weather(ctx, args):
        return ToolResult(True, "weather", TOOL_RESULT)

    reg.register(ToolSpec(
        "get_weather", "Get the current weather for a city",
        {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
        ToolCategory.READ), get_weather)
    return reg


async def drive(pack: Pack, *, stream: bool, kind: str = "loop", slow: bool = False,
                cancel_after_first_delta: bool = False, session_id: str | None = None,
                default_headers: dict | None = None,
                client_headers: dict | None = None) -> Run:
    """Run the pack's exercise through :class:`AgentRuntime` over a scripted gateway.

    ``kind="loop"`` is the two-request tool loop (step 1, step 2);
    ``kind="text"`` the single no-tool call. ``slow`` hands the SSE out frame
    by frame with a pause between, for a cancellation to land mid-stream.
    ``default_headers`` is the host's ``LLMConfig.default_headers`` and
    ``client_headers`` the defaults of the client the host injects, for
    asking whose word a header is.
    """
    requests: list[dict] = []

    def reply(sample: str, is_stream: bool):
        if not is_stream:
            return httpx.Response(200, json=pack.samples[sample])
        text = pack.samples[f"{sample}_sse"]
        if not slow:
            return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})
        frames = _frames(text)

        async def body():
            for frame in frames:
                await asyncio.sleep(0.01)
                yield frame.encode("utf-8")

        return httpx.Response(200, content=body(), headers={"content-type": "text/event-stream"})

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append({
            "method": request.method, "url": str(request.url),
            "headers": {k: v for k, v in request.headers.items() if k.lower() not in _HTTPX_MANAGED},
            "user_agent": request.headers.get_list("user-agent"),
            "body": body,
        })
        sample = "text" if kind == "text" else ("step1" if len(requests) == 1 else "step2")
        return reply(sample, bool(body.get("stream")))

    tap = _Tap(pack.make())
    cfg = LLMConfig(model=pack.model, base_url=pack.base_url, api_key="k", transport=tap,
                    stream=stream, session_id=pack.session_id if session_id is None else session_id,
                    default_headers=default_headers)
    reg = _registry()
    saw_delta = {"v": False}
    events: list[dict] = []
    stats = RunStats()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                 headers=client_headers) as client:
        rt = AgentRuntime(reg, cfg, http_client=client)
        messages = [{"role": "user", "content": ASK if kind == "loop" else TEXT_ASK}]
        async for ev in rt.run(AgentContext(run_id="r", user_id="u"), messages,
                               reg.specs_for_mode() if kind == "loop" else [],
                               stats=stats, stop=lambda: saw_delta["v"]):
            events.append(ev)
            if ev["type"] == "assistant_delta" and cancel_after_first_delta:
                saw_delta["v"] = True
    return Run(requests, events, tap, stats.final_text, stats.status)


def uncovered_frontends() -> list[str]:
    """Registered vendor frontends with no pack."""
    return sorted(name for name, factory in FRONTENDS.items()
                  if not any(p.frontend is factory for p in PACKS))
