"""Wire fingerprint: every request the built-in protocols put on the wire,
recorded exactly, for one scripted run.

``capture_one()`` drives one two-step tool loop (the model calls a tool,
the tool answers, the model answers) through a built-in protocol, streaming
on or off, over a scripted gateway, and returns each HTTP request as the
transport sent it — method, URL, the headers the transport set, the JSON
body — plus what the run made of the replies; ``capture()`` does so for
every protocol both ways. The kernel's promise to its hosts is that a
change to how transports are organized leaves this byte-for-byte what it
was; ``tests/test_wire_fingerprint.py`` holds the transport layer to a
recorded ``capture()``.
"""
from __future__ import annotations

import asyncio
import json

import httpx

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory, ToolRegistry,
    ToolResult, ToolSpec,
)

# Headers httpx itself puts on a request (its client defaults, the
# connection, the body length): not the transport's doing, and not stable
# across httpx versions. Every other header is the transport's.
_HTTPX_MANAGED = frozenset({
    "host", "content-length", "connection", "user-agent", "accept",
    "accept-encoding",
})

BASE_URLS = {
    "chat": "http://gw/v1",
    "responses": "http://gw/v1/responses",
    "messages": "http://gw/v1",
}

_ECHO_PARAMS = {"type": "object", "properties": {"x": {"type": "integer"}}}
_MESSAGES = [
    {"role": "system", "content": "SYS"},
    {"role": "user", "content": "你好"},
]
# The tool result as the echo tool returns it — CJK and all, so the JSON
# encoding of the body is part of the fingerprint too.
_TOOL_RESULT = "echoed:{'x': 1}"


def _frame(data: dict, event: str | None = None) -> str:
    head = f"event: {event}\n" if event else ""
    return f"{head}data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _sse(*frames: str) -> httpx.Response:
    class _Body:
        def __init__(self, text: str) -> None:
            self._chunks = [text.encode("utf-8")]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._chunks:
                raise StopAsyncIteration
            return self._chunks.pop()

    return httpx.Response(200, content=_Body("".join(frames)),
                          headers={"content-type": "text/event-stream"})


def _json_body(body: dict) -> httpx.Response:
    return httpx.Response(200, json=body)


def _step1(protocol: str, *, stream: bool) -> httpx.Response:
    """The model's first reply: a call to ``echo`` with ``{"x": 1}``."""
    call = {"type": "function_call", "call_id": "c1", "name": "echo",
            "arguments": '{"x": 1}'}
    if protocol == "chat":
        if stream:
            return _sse(
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1",'
                '"function":{"name":"echo","arguments":"{\\"x\\":1}"}}]}}]}\n\n',
                'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}],'
                '"usage":{"prompt_tokens":11,"completion_tokens":3,'
                '"total_tokens":14}}\n\n',
                "data: [DONE]\n\n",
            )
        return _json_body({"choices": [{"message": {
            "role": "assistant", "content": "", "tool_calls": [{
                "id": "c1", "type": "function",
                "function": {"name": "echo", "arguments": '{"x": 1}'}}]},
            "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 3,
                      "total_tokens": 14}})
    if protocol == "responses":
        if stream:
            return _sse(
                _frame({"type": "response.output_item.done", "item": call},
                       "response.output_item.done"),
                _frame({"type": "response.completed", "response": {
                    "output": [call], "status": "completed",
                    "usage": {"input_tokens": 11, "output_tokens": 3,
                              "total_tokens": 14}}},
                       "response.completed"),
            )
        return _json_body({"output": [call], "status": "completed",
                           "usage": {"input_tokens": 11, "output_tokens": 3,
                                     "total_tokens": 14}})
    if stream:
        return _sse(
            _frame({"type": "message_start", "index": 0, "message": {
                "usage": {"input_tokens": 11, "output_tokens": 1}}},
                   "message_start"),
            _frame({"type": "content_block_start", "index": 0,
                    "content_block": {"type": "tool_use", "id": "c1",
                                      "name": "echo", "input": {}}},
                   "content_block_start"),
            _frame({"type": "content_block_delta", "index": 0, "delta": {
                "type": "input_json_delta", "partial_json": '{"x": 1}'}},
                   "content_block_delta"),
            _frame({"type": "message_delta", "delta": {"stop_reason": "tool_use"},
                    "usage": {"output_tokens": 3}}, "message_delta"),
            _frame({"type": "message_stop"}, "message_stop"),
        )
    return _json_body({"content": [{"type": "tool_use", "id": "c1", "name": "echo",
                                    "input": {"x": 1}}],
                       "stop_reason": "tool_use",
                       "usage": {"input_tokens": 11, "output_tokens": 3}})


def _step2(protocol: str, *, stream: bool) -> httpx.Response:
    """The model's final reply: ``完成``."""
    if protocol == "chat":
        if stream:
            return _sse(
                'data: {"choices":[{"delta":{"content":"完"}}]}\n\n',
                'data: {"choices":[{"delta":{"content":"成"},"finish_reason":"stop"}],'
                '"usage":{"prompt_tokens":21,"completion_tokens":2,'
                '"total_tokens":23}}\n\n',
                "data: [DONE]\n\n",
            )
        return _json_body({"choices": [{"message": {"role": "assistant",
                                                    "content": "完成"},
                                        "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 21, "completion_tokens": 2,
                                     "total_tokens": 23}})
    if protocol == "responses":
        if stream:
            return _sse(
                _frame({"type": "response.output_text.delta", "delta": "完"},
                       "response.output_text.delta"),
                _frame({"type": "response.output_text.delta", "delta": "成"},
                       "response.output_text.delta"),
                _frame({"type": "response.completed", "response": {
                    "status": "completed",
                    "output": [{"type": "message", "role": "assistant",
                                "content": [{"type": "output_text", "text": "完成"}]}],
                    "usage": {"input_tokens": 21, "output_tokens": 2,
                              "total_tokens": 23}}},
                       "response.completed"),
            )
        return _json_body({"output": [{"type": "message", "role": "assistant",
                                       "content": [{"type": "output_text",
                                                    "text": "完成"}]}],
                           "status": "completed",
                           "usage": {"input_tokens": 21, "output_tokens": 2,
                                     "total_tokens": 23}})
    if stream:
        return _sse(
            _frame({"type": "message_start", "message": {
                "usage": {"input_tokens": 21, "output_tokens": 1}}},
                   "message_start"),
            _frame({"type": "content_block_start", "index": 0,
                    "content_block": {"type": "text", "text": ""}},
                   "content_block_start"),
            _frame({"type": "content_block_delta", "index": 0,
                    "delta": {"type": "text_delta", "text": "完"}},
                   "content_block_delta"),
            _frame({"type": "content_block_delta", "index": 0,
                    "delta": {"type": "text_delta", "text": "成"}},
                   "content_block_delta"),
            _frame({"type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 2}}, "message_delta"),
            _frame({"type": "message_stop"}, "message_stop"),
        )
    return _json_body({"content": [{"type": "text", "text": "完成"}],
                       "stop_reason": "end_turn",
                       "usage": {"input_tokens": 21, "output_tokens": 2}})


def _record(request: httpx.Request) -> dict:
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in _HTTPX_MANAGED}
    return {"method": request.method, "url": str(request.url),
            "headers": dict(sorted(headers.items())),
            "body": json.loads(request.content)}


def capture_one(protocol: str, *, stream: bool, **config) -> dict:
    """One run: the requests it put on the wire, and what it made of the
    replies. ``config`` are extra :class:`LLMConfig` keyword arguments, for
    proving that a setting which must not reach the wire does not."""
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(_record(request))
        step = _step2 if len(requests) > 1 else _step1
        return step(protocol, stream=stream)

    reg = ToolRegistry()

    async def echo(ctx, args):
        return ToolResult(True, "echoed", _TOOL_RESULT)

    reg.register(ToolSpec("echo", "Echo a value back", _ECHO_PARAMS,
                          ToolCategory.READ), echo)
    cfg = LLMConfig(model="m", base_url=BASE_URLS[protocol], api_key="k",
                    transport=protocol, stream=stream, temperature=0.3,
                    max_tokens=256, reasoning_effort="low",
                    extra_body={"top_p": 0.9}, default_headers={"X-Extra": "1"},
                    **config)
    stats = RunStats()
    async def drive() -> list[str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            rt = AgentRuntime(reg, cfg, http_client=client)
            types = []
            # a fresh copy: the runtime appends its turns to the list in place
            async for ev in rt.run(AgentContext(run_id="r", user_id="u"),
                                   [dict(m) for m in _MESSAGES],
                                   reg.specs_for_mode(), stats=stats):
                types.append(ev["type"] + (":" + ev["text"] if "delta" in ev["type"] else ""))
            return types

    events = asyncio.run(drive())
    return {"requests": requests,
            "run": {"status": stats.status, "final_text": stats.final_text,
                    "events": events}}


def capture() -> dict:
    """The fingerprint: ``{protocol: {"stream" | "plain": {...}}}``."""
    return {
        protocol: {
            "stream" if stream else "plain": capture_one(protocol, stream=stream)
            for stream in (False, True)
        }
        for protocol in BASE_URLS
    }


if __name__ == "__main__":
    # Re-record after an INTENTIONAL wire change, on a tree the change is
    # wanted from, from the repository root:
    #     python -m tests._wire_fingerprint > tests/wire_fingerprint.json
    # (Running the file by its path would record an INSTALLED lithe, not the
    # checkout: ``tests/`` would be sys.path[0] and the repository root
    # nowhere on it.)
    from pathlib import Path

    import lithe

    checkout = Path(__file__).resolve().parents[1]
    if not Path(lithe.__file__).resolve().is_relative_to(checkout):
        raise SystemExit(
            f"refusing to record from {lithe.__file__}: not this checkout. "
            f"Run `python -m tests._wire_fingerprint` from {checkout}")
    print(json.dumps(capture(), ensure_ascii=False, indent=1, sort_keys=True))
