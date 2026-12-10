"""Anthropic Messages wire: system/turns translation with tool_result
batching and role merging, thinking-block replay, image blocks,
prompt-cache breakpoints (and their 400 degradation), thinking budgets and
SSE stream accumulation -- all offline via scripted clients and mocked
httpx."""
from __future__ import annotations

import json

import httpx
import pytest

from lithe.transports import (
    MessagesTransport,
    _blocks_to_result,
    _messages_to_anthropic,
    _tool_choice_to_anthropic,
    _tools_to_anthropic,
    make_transport,
)

from _fakes import Client, Resp, drain, mock_client, sse


# -- messages transport (Anthropic Messages API) --------------------------------

_ANTH_THINK = {"type": "thinking", "thinking": "先查配置", "signature": "sig1"}


def test_messages_to_anthropic_react_loop():
    system, turns = _messages_to_anthropic(
        [
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "go"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c1", "function": {"name": "echo", "arguments": '{"x":1}'}}
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "result"},
        ]
    )
    assert system == "SYS"
    # user → text block；assistant tool_call → tool_use block（input 为 dict）
    # tool 结果 → 紧随其后的 user turn 里的 tool_result block
    assert turns == [
        {"role": "user", "content": [{"type": "text", "text": "go"}]},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "c1", "name": "echo", "input": {"x": 1}}
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "c1", "content": "result"}
            ],
        },
    ]


def test_messages_merges_same_role_and_batches_tool_results():
    _, turns = _messages_to_anthropic(
        [
            {"role": "user", "content": "part1"},
            {"role": "user", "content": [{"type": "text", "text": "part2"}]},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c1", "function": {"name": "a", "arguments": "{}"}},
                    {"id": "c2", "function": {"name": "b", "arguments": "{}"}},
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "r1"},
            {"role": "tool", "tool_call_id": "c2", "content": "r2"},
            {"role": "user", "content": "next"},
        ]
    )
    # 相邻同角色合并（协议要求 user/assistant 交替）
    assert turns[0]["content"] == [
        {"type": "text", "text": "part1"},
        {"type": "text", "text": "part2"},
    ]
    # 并行工具结果汇入同一条 user 消息，并与其后的用户文本合并
    assert turns[2]["role"] == "user"
    kinds = [(b["type"], b.get("tool_use_id")) for b in turns[2]["content"]]
    assert kinds == [("tool_result", "c1"), ("tool_result", "c2"), ("text", None)]


def test_messages_replays_thinking_in_active_loop_only():
    msgs = [
        {"role": "user", "content": "旧问题"},
        {"role": "assistant", "content": "旧答案", "reasoning": [_ANTH_THINK]},
        {"role": "user", "content": "新问题"},
        {
            "role": "assistant",
            "content": "",
            "reasoning": [_ANTH_THINK],
            "tool_calls": [
                {"id": "c1", "function": {"name": "echo", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "r"},
    ]
    _, turns = _messages_to_anthropic(msgs)

    def _think_turns(ts):
        return [
            t
            for t in ts
            if t["role"] == "assistant"
            and any(b.get("type") == "thinking" for b in t["content"])
        ]

    assert len(_think_turns(turns)) == 1  # 旧轮丢弃，本轮保留
    loop_turn = next(t for t in turns if any(b.get("id") == "c1" for b in t["content"]))
    assert loop_turn["content"][0] == _ANTH_THINK  # thinking 在 tool_use 前，原样回传
    # conversation scope 保留新旧两轮
    _, turns2 = _messages_to_anthropic(msgs, reasoning_scope="conversation")
    assert len(_think_turns(turns2)) == 2
    # 关闭回放则全部不带
    _, turns3 = _messages_to_anthropic(msgs, include_reasoning=False)
    assert not _think_turns(turns3)
    # 非法 scope 直接拒绝
    with pytest.raises(ValueError):
        _messages_to_anthropic(msgs, reasoning_scope="bogus")


def test_messages_image_blocks():
    _, turns = _messages_to_anthropic(
        [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "看图"},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64,QUJD"},
                    },
                    {"type": "image_url", "image_url": {"url": "https://x/img.png"}},
                ],
            },
        ]
    )
    blocks = turns[0]["content"]
    assert blocks[0] == {"type": "text", "text": "看图"}
    assert blocks[1] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"},
    }
    assert blocks[2] == {
        "type": "image",
        "source": {"type": "url", "url": "https://x/img.png"},
    }
    # 无法映射的块 loud fail，不静默丢弃
    with pytest.raises(ValueError):
        _messages_to_anthropic(
            [
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": "ftp://x"}}],
                }
            ]
        )


def test_messages_document_blocks():
    """文档块（documents bundle 的内联 file 块）译成 Messages 的 document 块：
    base64 来源带着 data URL 里的媒体类型，标题是文件名。上传得到的 file_id 在
    Messages 协议里没有对应物：如实报错，不悄悄丢掉文档。"""
    _, turns = _messages_to_anthropic(
        [{"role": "user", "content": [
            {"type": "file", "file": {"filename": "plan.pdf",
                                      "file_data": "data:application/pdf;base64,QUJD"}},
            {"type": "text", "text": "结论是什么"}]}])
    assert turns[0]["content"] == [
        {"type": "document", "title": "plan.pdf",
         "source": {"type": "base64", "media_type": "application/pdf", "data": "QUJD"}},
        {"type": "text", "text": "结论是什么"}]
    with pytest.raises(ValueError, match="file_data"):
        _messages_to_anthropic(
            [{"role": "user", "content": [{"type": "file", "file": {"file_id": "f-1"}}]}])


def test_messages_tools_and_choice_mapping():
    tools = _tools_to_anthropic(
        [
            {
                "type": "function",
                "function": {
                    "name": "echo",
                    "description": "d",
                    "parameters": {"type": "object"},
                },
            }
        ]
    )
    assert tools == [
        {"name": "echo", "description": "d", "input_schema": {"type": "object"}}
    ]
    assert _tool_choice_to_anthropic("auto") == {"type": "auto"}
    assert _tool_choice_to_anthropic("required") == {"type": "any"}
    assert _tool_choice_to_anthropic("none") is None
    assert _tool_choice_to_anthropic(
        {"type": "function", "function": {"name": "echo"}}
    ) == {"type": "tool", "name": "echo"}


def test_parse_anthropic_blocks():
    from lithe.transports import _parse_anthropic

    res = _parse_anthropic(
        {
            "content": [
                {"type": "thinking", "thinking": "想一下", "signature": "s"},
                {"type": "text", "text": "hi"},
                {"type": "tool_use", "id": "t1", "name": "echo", "input": {"x": 1}},
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 7, "output_tokens": 3},
        }
    )
    assert res["content"] == "hi"
    assert res["tool_calls"] == [
        {
            "id": "t1",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"x": 1}'},
        }
    ]
    assert res["reasoning"][0]["type"] == "thinking"
    assert res["finish_reason"] == "tool_calls"
    assert res["usage"]["prompt_tokens"] == 7
    assert res["usage"]["total_tokens"] == 10
    # stop_reason 映射：max_tokens → length；end_turn → None
    res2 = _parse_anthropic(
        {"content": [{"type": "text", "text": "cut"}], "stop_reason": "max_tokens"}
    )
    assert res2["finish_reason"] == "length"
    res3 = _parse_anthropic(
        {
            "content": [{"type": "tool_use", "id": "t", "name": "e", "input": None}],
            "stop_reason": "end_turn",
        }
    )
    assert res3["finish_reason"] is None
    assert res3["tool_calls"][0]["function"]["arguments"] == "{}"


async def test_messages_transport_complete_translates_and_parses():
    body = {
        "content": [
            {"type": "text", "text": "hello"},
            {"type": "tool_use", "id": "t1", "name": "echo", "input": {"x": 1}},
        ],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 4, "output_tokens": 5},
    }
    client = Client(body)
    t = MessagesTransport()
    result = await t.complete(
        client,
        base_url="https://gw.example/v1",
        api_key="k",
        model="claude-x",
        messages=[
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "hi"},
        ],
        tools=[{"type": "function", "function": {"name": "echo", "parameters": {}}}],
        tool_choice="auto",
        max_tokens=100,
        temperature=0.5,
    )
    assert result["content"] == "hello"
    assert result["tool_calls"][0]["function"]["arguments"] == '{"x": 1}'
    assert result["usage"]["total_tokens"] == 9
    p = client.payload
    assert client.url == "https://gw.example/v1/messages"
    # system 尾带缓存断点（覆盖 tools+system 前缀），文本等价于原字符串；
    # 稳定前缀的断点带 1 小时 TTL（用户在两轮之间的思考常超过 5 分钟）
    assert p["system"] == [
        {"type": "text", "text": "SYS",
         "cache_control": {"type": "ephemeral", "ttl": "1h"}}
    ]
    assert p["max_tokens"] == 100 and p["temperature"] == 0.5
    # 空 parameters 兜底为最小合法 schema（协议要求 input_schema 非空）；
    # 断点收尾 system 后 tools 本身无需再标记
    assert p["tools"] == [
        {"name": "echo", "description": "", "input_schema": {"type": "object"}}
    ]
    assert p["tool_choice"] == {"type": "auto"}


async def test_messages_transport_headers_and_default_max_tokens():
    seen = {}

    class _HC:
        async def post(self, url, json=None, headers=None):
            seen["url"] = url
            seen["headers"] = headers
            seen["payload"] = json
            return Resp(200, {"content": [{"type": "text", "text": "ok"}]})

    t = MessagesTransport()
    res = await t.complete(
        _HC(),
        base_url="https://gw/v1",
        api_key="sk",
        model="m",
        messages=[{"role": "user", "content": "hi"}],
    )
    assert res["content"] == "ok"
    assert seen["url"] == "https://gw/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk"
    assert seen["headers"]["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in seen["headers"]
    # 协议必填 max_tokens：未设置时内核默认 4096；无工具时 tools/tool_choice 均不带
    assert seen["payload"]["max_tokens"] == 4096
    assert "tools" not in seen["payload"]
    assert "tool_choice" not in seen["payload"]


async def test_messages_reasoning_effort_maps_to_thinking_budget():
    seen = {}

    class _HC:
        async def post(self, url, json=None, headers=None):
            seen[dict(json)["max_tokens"]] = json
            return Resp(200, {"content": [{"type": "text", "text": "ok"}]})

    t = MessagesTransport()
    await t.complete(
        _HC(),
        base_url="https://gw/v1",
        api_key="k",
        model="m",
        messages=[{"role": "user", "content": "hi"}],
        reasoning_effort="high",
        max_tokens=2048,
        temperature=0.3,
    )
    p = next(iter(seen.values()))
    assert p["thinking"] == {"type": "enabled", "budget_tokens": 16384}
    assert "temperature" not in p  # 思考开启时协议钉死 temperature
    assert p["max_tokens"] == 16384 + 4096  # max_tokens 必须大于预算 → 抬升
    # minimal / 未知档位：不开启思考，temperature 保留
    seen.clear()
    await t.complete(
        _HC(),
        base_url="https://gw/v1",
        api_key="k",
        model="m",
        messages=[{"role": "user", "content": "hi"}],
        reasoning_effort="minimal",
        temperature=0.3,
    )
    p2 = next(iter(seen.values()))
    assert "thinking" not in p2 and p2["temperature"] == 0.3
    assert p2["max_tokens"] == 4096


async def test_messages_payload_omits_tools_when_choice_none():
    client = Client({"content": [{"type": "text", "text": "ok"}]})
    t = MessagesTransport()
    await t.complete(
        client,
        base_url="https://gw/v1",
        api_key="k",
        model="m",
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "e", "parameters": {}}}],
        tool_choice="none",
    )
    # 协议无法表达"带 tools 但不用"：none 连 tools 一起省略
    assert "tools" not in client.payload
    assert "tool_choice" not in client.payload


async def test_messages_400_drops_thinking_input():
    payloads = []

    class _C:
        def __init__(self):
            self.n = 0

        async def post(self, url, json=None, headers=None):
            payloads.append(json)
            self.n += 1
            if self.n == 1:
                return Resp(400, {})
            return Resp(200, {"content": [{"type": "text", "text": "ok"}]})

    t = MessagesTransport()
    msgs = [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": "",
            "reasoning": [_ANTH_THINK],
            "tool_calls": [
                {"id": "c1", "function": {"name": "echo", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "r"},
    ]
    result = await t.complete(
        _C(),
        base_url="https://gw/v1",
        api_key="k",
        model="m",
        messages=msgs,
        reasoning_scope="conversation",
    )
    assert result["content"] == "ok"
    assert any(
        b.get("type") == "thinking"
        for t_ in payloads[0]["messages"]
        for b in t_["content"]
    )
    assert not any(
        b.get("type") == "thinking"
        for t_ in payloads[1]["messages"]
        for b in t_["content"]
    )


def _cache_marked(block: dict) -> bool:
    return block.get("cache_control") == {"type": "ephemeral"}


def _cache_marked_1h(block: dict) -> bool:
    return block.get("cache_control") == {"type": "ephemeral", "ttl": "1h"}


def _any_mark(payload: dict, marked) -> bool:
    """Any block (system, tools, messages) carrying *marked*'s marker."""
    blocks = [b for b in (payload.get("system") or []) if isinstance(b, dict)]
    blocks += [b for b in (payload.get("tools") or []) if isinstance(b, dict)]
    blocks += [b for t in payload["messages"] for b in t["content"]]
    return any(marked(b) for b in blocks)


async def test_messages_prompt_cache_breakpoints_roll_on_turn_tails():
    client = Client({"content": [{"type": "text", "text": "ok"}]})
    t = MessagesTransport()
    msgs = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "function": {"name": "echo", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "r"},
    ]
    tools = [{"type": "function", "function": {"name": "echo", "parameters": {}}}]
    await t.complete(
        client,
        base_url="https://gw/v1",
        api_key="k",
        model="m",
        messages=msgs,
        tools=tools,
    )
    p = client.payload
    # 前缀顺序 tools→system→messages：断点收尾 system 即覆盖 tools+system，
    # tools 本身不重复标记；前缀断点 1 小时，滚动的消息断点 5 分钟
    assert p["system"] == [
        {"type": "text", "text": "SYS",
         "cache_control": {"type": "ephemeral", "ttl": "1h"}}
    ]
    assert not any(_cache_marked(b) or _cache_marked_1h(b) for b in p["tools"])
    turns = p["messages"]
    assert [t_["role"] for t_ in turns] == ["user", "assistant", "user"]
    # 只有最后两个 turn 的尾块带断点（上一轮写下的条目＝下一轮的读命中）
    assert not any(_cache_marked(b) for b in turns[0]["content"])
    assert not any(_cache_marked(b) for b in turns[1]["content"][:-1])
    assert _cache_marked(turns[1]["content"][-1])  # tool_use 尾
    assert not any(_cache_marked(b) for b in turns[2]["content"][:-1])
    assert _cache_marked(turns[2]["content"][-1])  # tool_result 尾
    # 协议上限 4 个断点：system + 两个 turn 尾 = 3；长 TTL 在短 TTL 之前
    n_marks = (
        sum(_cache_marked(b) for t_ in turns for b in t_["content"]) + 1
    )  # + system
    assert n_marks <= 4
    # 主机侧 spec 对象不被就地污染（前缀字节稳定性）
    assert "cache_control" not in tools[0]


async def test_messages_prompt_cache_no_system_marks_last_tool():
    client = Client({"content": [{"type": "text", "text": "ok"}]})
    t = MessagesTransport()
    tools = [{"type": "function", "function": {"name": "e", "parameters": {}}}]
    await t.complete(
        client,
        base_url="https://gw/v1",
        api_key="k",
        model="m",
        messages=[{"role": "user", "content": "hi"}],
        tools=tools,
    )
    p = client.payload
    assert "system" not in p
    assert _cache_marked_1h(p["tools"][-1])
    assert "cache_control" not in tools[0]
    # 只有一个 turn：仅该 turn 尾块带断点
    assert _cache_marked(p["messages"][0]["content"][-1])


def _rejecting_client(statuses, body=None):
    """Posts back the given statuses in order, then 200; records payloads."""
    posts = []

    class _C:
        def __init__(self):
            self.n = 0

        async def post(self, url, json=None, headers=None):
            posts.append(json)
            self.n += 1
            if self.n <= len(statuses):
                return Resp(statuses[self.n - 1], body or {})
            return Resp(200, {"content": [{"type": "text", "text": "ok"}]})

    return _C(), posts


# A system prompt, so the prefix breakpoint (the one that carries the TTL)
# exists alongside the rolling message ones.
_SYS_HI = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}]


async def test_messages_400_on_ttl_falls_back_to_5m_and_remembers_per_gateway():
    """A gateway that takes cache_control but not ``ttl``: the retry keeps
    every breakpoint on 5 minutes, and that shape is what later calls to
    the same gateway send from the start — from any transport instance
    (AgentHost builds a fresh one per run; instance memory re-paid the
    diagnostic 400 every turn). Another gateway keeps the 1-hour TTL."""
    client, posts = _rejecting_client([400])
    t = MessagesTransport()
    await t.complete(client, base_url="https://relay/v1", api_key="k", model="m",
                     messages=_SYS_HI)
    assert _any_mark(posts[0], _cache_marked_1h)          # first try: 1h prefix
    assert not _any_mark(posts[1], _cache_marked_1h)      # retry: no 1h left
    assert _cache_marked(posts[1]["system"][-1])          # breakpoints kept
    assert len(posts) == 2 and t._cache_control is True

    later = Client({"content": [{"type": "text", "text": "ok"}]})
    await MessagesTransport().complete(          # a fresh instance
        later, base_url="https://relay/v1", api_key="k", model="m",
        messages=[{"role": "system", "content": "S"},
                  {"role": "user", "content": "again"}])
    assert _cache_marked(later.payload["system"][-1])
    assert not _any_mark(later.payload, _cache_marked_1h)

    other = Client({"content": [{"type": "text", "text": "ok"}]})
    await MessagesTransport().complete(
        other, base_url="https://api.anthropic.com/v1", api_key="k", model="m",
        messages=[{"role": "system", "content": "S"},
                  {"role": "user", "content": "elsewhere"}])
    assert _cache_marked_1h(other.payload["system"][-1])


async def test_messages_400_drops_cache_control_and_remembers_per_gateway():
    """A gateway that takes no cache_control at all: the cascade goes 1h →
    5m → none, and "none" is remembered per gateway for the process."""
    client, posts = _rejecting_client([400, 400])
    t = MessagesTransport()
    await t.complete(client, base_url="https://gw/v1", api_key="k", model="m",
                     messages=_SYS_HI)
    assert _any_mark(posts[0], _cache_marked_1h)
    assert _any_mark(posts[1], _cache_marked) and not _any_mark(posts[1], _cache_marked_1h)
    assert len(posts) == 3
    assert not _any_mark(posts[2], _cache_marked), "400 后摘除断点重试"
    assert t._cache_control is False
    # 进程级、按网关记忆：同一网关的新 transport 实例也不再带断点
    client2 = Client({"content": [{"type": "text", "text": "ok"}]})
    await MessagesTransport().complete(
        client2, base_url="https://gw/v1", api_key="k", model="m",
        messages=[{"role": "user", "content": "again"}])
    assert not _any_mark(client2.payload, _cache_marked)
    other = Client({"content": [{"type": "text", "text": "ok"}]})
    await MessagesTransport().complete(
        other, base_url="https://other/v1", api_key="k", model="m",
        messages=[{"role": "system", "content": "S"},
                  {"role": "user", "content": "elsewhere"}])
    assert _any_mark(other.payload, _cache_marked_1h)


async def test_messages_400_naming_cache_control_skips_the_thinking_drop():
    """A 400 whose body names cache_control is not a thinking problem: the
    retry takes a cache step first and keeps the reasoning chain, instead
    of paying one thinking-less call for a rejection thinking never caused."""
    msgs = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "", "reasoning": [_ANTH_THINK],
         "tool_calls": [{"id": "c1", "function": {"name": "echo", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "r"},
    ]
    posts = []

    def handler(request):
        posts.append(json.loads(request.content))
        if len(posts) == 1:
            return httpx.Response(
                400, text="messages.1.content.0.cache_control: Extra inputs are not permitted")
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}]})

    async with mock_client(handler) as client:
        await MessagesTransport().complete(
            client, base_url="https://gw/v1", api_key="k", model="m", messages=msgs,
            reasoning_scope="conversation", reasoning_effort="high")
    assert len(posts) == 2
    assert posts[1]["thinking"]["type"] == "enabled"
    assert posts[1]["messages"][1]["content"][0]["type"] == "thinking"
    assert not _any_mark(posts[1], _cache_marked_1h) and _any_mark(posts[1], _cache_marked)


# -- thinking modes: manual vs adaptive, and what a model rejects -----------------

_OK = {"content": [{"type": "text", "text": "ok"}]}


def _gw(record, refuse):
    """A gateway over httpx.MockTransport: appends each request body to
    *record*; answers 400 with ``refuse(body)``'s text when it returns one,
    200 otherwise."""
    def handler(request):
        body = json.loads(request.content)
        record.append(body)
        why = refuse(body)
        if why:
            return httpx.Response(400, text=why)
        return httpx.Response(200, json=_OK)
    return mock_client(handler)


async def test_adaptive_mode_is_sent_when_the_preset_names_it():
    """只接受 adaptive 的模型（预设经 extra_body 指明）：发送
    thinking.type=adaptive，等级走 output_config.effort，没有 budget_tokens；
    宿主自己写的 thinking 其它键（如 display）合并在下面。"""
    client = Client(_OK)
    await MessagesTransport().complete(
        client, base_url="https://gw/v1", api_key="k", model="claude-sonnet-5",
        messages=_SYS_HI, reasoning_effort="high",
        extra_body={"thinking": {"type": "adaptive", "display": "summarized"}})
    p = client.payload
    assert p["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert p["output_config"] == {"effort": "high"}
    # manual stays the default for a model the preset said nothing about
    client2 = Client(_OK)
    await MessagesTransport().complete(
        client2, base_url="https://gw/v1", api_key="k", model="claude-sonnet-4-5",
        messages=_SYS_HI, reasoning_effort="high")
    assert client2.payload["thinking"] == {"type": "enabled", "budget_tokens": 16384}
    assert "output_config" not in client2.payload


async def test_manual_thinking_rejected_switches_to_adaptive_and_remembers():
    """没有预设的宿主撞上只接受 adaptive 的模型：第一个 400（正文提到
    thinking）换来 adaptive 模式而不是关掉思考，并按 网关+模型 记住——
    新实例直接用 adaptive；同一网关的另一个模型仍从手动模式开始。"""
    posts: list[dict] = []

    def refuse(body):
        if "budget_tokens" in (body.get("thinking") or {}):
            return "Manual thinking is not supported on this model; use adaptive thinking"
        return None

    async with _gw(posts, refuse) as client:
        await MessagesTransport().complete(
            client, base_url="https://gw/v1", api_key="k", model="claude-sonnet-5",
            messages=_SYS_HI, reasoning_effort="low")
    assert len(posts) == 2
    assert posts[0]["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert posts[1]["thinking"] == {"type": "adaptive"}
    assert posts[1]["output_config"] == {"effort": "low"}

    later = Client(_OK)
    await MessagesTransport().complete(
        later, base_url="https://gw/v1", api_key="k", model="claude-sonnet-5",
        messages=_SYS_HI, reasoning_effort="low")
    assert later.payload["thinking"] == {"type": "adaptive"}
    other = Client(_OK)
    await MessagesTransport().complete(
        other, base_url="https://gw/v1", api_key="k", model="claude-sonnet-4-5",
        messages=_SYS_HI, reasoning_effort="low")
    assert other.payload["thinking"]["type"] == "enabled"


async def test_a_model_with_no_thinking_degrades_to_disabled_and_remembers():
    """既不接受手动也不接受 adaptive 的模型：两次 400 后关掉思考，并记住——
    之后的调用（任何实例）直接发 thinking.disabled，不再逐次付 400。"""
    posts: list[dict] = []

    def refuse(body):
        if (body.get("thinking") or {}).get("type") != "disabled":
            return "Extended thinking is not supported on this model"
        return None

    async with _gw(posts, refuse) as client:
        await MessagesTransport().complete(
            client, base_url="https://gw/v1", api_key="k", model="claude-3-haiku-20240307",
            messages=_SYS_HI, reasoning_effort="low")
    assert [p["thinking"] for p in posts] == [
        {"type": "enabled", "budget_tokens": 2048}, {"type": "adaptive"},
        {"type": "disabled"}]
    later = Client(_OK)
    await MessagesTransport().complete(
        later, base_url="https://gw/v1", api_key="k", model="claude-3-haiku-20240307",
        messages=_SYS_HI, reasoning_effort="low")
    assert later.payload["thinking"] == {"type": "disabled"}
    assert "output_config" not in later.payload


async def test_sampling_rejection_drops_temperature_and_remembers():
    """最新的模型在每个请求上都拒绝非默认 temperature：去掉后重试并按
    网关+模型记住。与 thinking 无关——请求里没有思考也照样。"""
    posts: list[dict] = []

    def refuse(body):
        return "Non-default temperature is not supported on this model" \
            if "temperature" in body else None

    async with _gw(posts, refuse) as client:
        await MessagesTransport().complete(
            client, base_url="https://gw/v1", api_key="k", model="claude-opus-4-8",
            messages=_SYS_HI, temperature=0.3)
    assert len(posts) == 2 and "temperature" not in posts[1]
    later = Client(_OK)
    await MessagesTransport().complete(
        later, base_url="https://gw/v1", api_key="k", model="claude-opus-4-8",
        messages=_SYS_HI, temperature=0.3)
    assert "temperature" not in later.payload
    other = Client(_OK)
    await MessagesTransport().complete(
        other, base_url="https://gw/v1", api_key="k", model="claude-sonnet-4-5",
        messages=_SYS_HI, temperature=0.3)
    assert other.payload["temperature"] == 0.3


async def test_breakpoint_never_lands_on_a_thinking_block():
    """thinking 块不能直接带 cache_control：以它结尾的 turn 在它前面
    最后一个普通块上打断点。"""
    client = Client(_OK)
    await MessagesTransport().complete(
        client, base_url="https://gw/v1", api_key="k", model="m",
        messages=[{"role": "system", "content": "S"},
                  {"role": "assistant", "content": "earlier text",
                   "reasoning": [_ANTH_THINK]},
                  {"role": "user", "content": "go"}],
        reasoning_scope="conversation")
    blocks = client.payload["messages"][0]["content"]
    assert [b["type"] for b in blocks] == ["thinking", "text"]
    assert "cache_control" not in blocks[0] and _cache_marked(blocks[1])


async def test_messages_400_that_never_clears_keeps_prompt_caching():
    """The flag used to flip BEFORE the retry: a 400 with another cause (an
    extra_body field, a bad message) permanently disabled the headline
    caching feature for the runtime. Only a retry that clears proves it."""
    posts = []

    def handler(request):
        posts.append(json.loads(request.content))
        return httpx.Response(400, text="unknown parameter: seed")

    t = MessagesTransport()
    async with mock_client(handler) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await t.complete(
                client, base_url="https://gw/v1", api_key="k", model="m",
                messages=[{"role": "user", "content": "hi"}],
                extra_body={"seed": 7},
            )
    # the whole cascade ran (1h → 5m → none) and nothing cleared it
    assert len(posts) == 3 and t._cache_control is True
    # the next call still carries the breakpoints — with the 1-hour TTL
    client2 = Client({"content": [{"type": "text", "text": "ok"}]})
    await t.complete(client2, base_url="https://gw/v1", api_key="k", model="m",
                     messages=[{"role": "system", "content": "S"},
                               {"role": "user", "content": "again"}])
    assert _cache_marked_1h(client2.payload["system"][-1])


async def test_messages_thinking_drop_disables_thinking_for_the_retry():
    """The API requires a thinking block first in the assistant turn whenever
    thinking is enabled in a tool loop: dropping the blocks while still
    sending thinking=enabled could never clear the 400."""
    payloads = []

    class _C:
        def __init__(self):
            self.n = 0

        async def post(self, url, json=None, headers=None):
            payloads.append(json)
            self.n += 1
            if self.n == 1:
                return Resp(400, {})
            return Resp(200, {"content": [{"type": "text", "text": "ok"}]})

    t = MessagesTransport()
    msgs = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "", "reasoning": [_ANTH_THINK],
         "tool_calls": [{"id": "c1", "function": {"name": "echo", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "r"},
    ]
    result = await t.complete(
        _C(), base_url="https://gw/v1", api_key="k", model="m", messages=msgs,
        reasoning_scope="conversation", reasoning_effort="high",
    )
    assert result["content"] == "ok"
    assert payloads[0]["thinking"]["type"] == "enabled"
    assert payloads[1]["thinking"] == {"type": "disabled"}
    assert not any(
        b.get("type") == "thinking"
        for t_ in payloads[1]["messages"] for b in t_["content"]
    )


async def test_prompt_cache_never_mutates_the_host_system_list():
    """A host's ``extra_body["system"]`` list used to receive the breakpoint
    in place, so the marker kept being sent even after a later downgrade."""
    host_system = [{"type": "text", "text": "HOST SYS"}]
    client = Client({"content": [{"type": "text", "text": "ok"}]})
    await MessagesTransport().complete(
        client, base_url="https://gw/v1/", api_key="k", model="m",
        messages=[{"role": "user", "content": "hi"}],
        extra_body={"system": host_system})
    assert client.payload["system"][-1].get("cache_control") == {
        "type": "ephemeral", "ttl": "1h"}
    assert host_system == [{"type": "text", "text": "HOST SYS"}]
    # trailing slash in base_url does not double up
    assert client.url == "https://gw/v1/messages"


_ANTH_FRAMES = [
    "event: message_start\n"
    'data: {"type":"message_start","message":{"usage":{"input_tokens":10}}}\n\n',
    "event: content_block_start\n"
    'data: {"type":"content_block_start","index":0,'
    '"content_block":{"type":"text","text":""}}\n\n',
    "event: content_block_delta\n"
    'data: {"type":"content_block_delta","index":0,'
    '"delta":{"type":"text_delta","text":"He"}}\n\n',
    "event: content_block_delta\n"
    'data: {"type":"content_block_delta","index":0,'
    '"delta":{"type":"text_delta","text":"y"}}\n\n',
    "event: content_block_start\n"
    'data: {"type":"content_block_start","index":1,'
    '"content_block":{"type":"tool_use","id":"t1","name":"echo"}}\n\n',
    "event: content_block_delta\n"
    'data: {"type":"content_block_delta","index":1,'
    '"delta":{"type":"input_json_delta","partial_json":"{\\"x\\":"}}\n\n',
    "event: content_block_delta\n"
    'data: {"type":"content_block_delta","index":1,'
    '"delta":{"type":"input_json_delta","partial_json":"1}"}}\n\n',
    "event: message_delta\n"
    'data: {"type":"message_delta","delta":{"stop_reason":"tool_use"},'
    '"usage":{"output_tokens":6}}\n\n',
    'event: message_stop\ndata: {"type":"message_stop"}\n\n',
]


async def test_messages_complete_stream_deltas_and_final():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return sse(_ANTH_FRAMES)

    async with mock_client(handler) as client:
        t = MessagesTransport()
        deltas, result = await drain(
            t.complete_stream(
                client,
                base_url="http://gw/v1",
                api_key="k",
                model="m",
                messages=[{"role": "user", "content": "hi"}],
            )
        )
    assert deltas == ["He", "y"]
    assert result["content"] == "Hey"
    # input_json_delta 片段拼接为 chat 形状的 arguments 字符串
    assert result["tool_calls"] == [
        {
            "id": "t1",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"x":1}'},
        }
    ]
    # usage：message_start 的 input + message_delta 的 output
    assert result["usage"]["prompt_tokens"] == 10
    assert result["usage"]["completion_tokens"] == 6
    assert result["finish_reason"] == "tool_calls"
    assert seen[0]["stream"] is True and seen[0]["max_tokens"] == 4096


_ANTH_THINK_FRAMES = [
    "event: message_start\n"
    'data: {"type":"message_start","message":{"usage":{"input_tokens":3}}}\n\n',
    "event: content_block_start\n"
    'data: {"type":"content_block_start","index":0,'
    '"content_block":{"type":"thinking","thinking":""}}\n\n',
    "event: content_block_delta\n"
    'data: {"type":"content_block_delta","index":0,'
    '"delta":{"type":"thinking_delta","thinking":"推理"}}\n\n',
    "event: content_block_delta\n"
    'data: {"type":"content_block_delta","index":0,'
    '"delta":{"type":"signature_delta","signature":"sig"}}\n\n',
    "event: content_block_start\n"
    'data: {"type":"content_block_start","index":1,'
    '"content_block":{"type":"text","text":""}}\n\n',
    "event: content_block_delta\n"
    'data: {"type":"content_block_delta","index":1,'
    '"delta":{"type":"text_delta","text":"答案"}}\n\n',
    "event: message_delta\n"
    'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
    '"usage":{"output_tokens":2}}\n\n',
    'event: message_stop\ndata: {"type":"message_stop"}\n\n',
]


async def test_messages_stream_accumulates_thinking_into_reasoning():
    def handler(request):
        return sse(_ANTH_THINK_FRAMES)

    async with mock_client(handler) as client:
        t = MessagesTransport()
        deltas, result = await drain(
            t.complete_stream(
                client,
                base_url="http://gw/v1",
                api_key="k",
                model="m",
                messages=[{"role": "user", "content": "hi"}],
            )
        )
    assert deltas == ["答案"]  # thinking_delta 不进 delta 通道
    assert result["content"] == "答案"
    assert result["reasoning"] == [
        {"type": "thinking", "thinking": "推理", "signature": "sig"}
    ]
    assert result["finish_reason"] is None


async def test_messages_transport_retries_on_429():
    bodies = [Resp(429, {}), Resp(200, {"content": [{"type": "text", "text": "ok"}]})]

    class _C:
        async def post(self, url, json=None, headers=None):
            return bodies.pop(0)

    t = MessagesTransport()
    result = await t.complete(
        _C(),
        base_url="https://gw/v1",
        api_key="k",
        model="m",
        messages=[{"role": "user", "content": "hi"}],
        attempts=2,
        sleep_429=0.01,
    )
    assert result["content"] == "ok"


def test_make_transport_messages_builtin():
    assert isinstance(make_transport("messages"), MessagesTransport)


# -- stream truncation, non-SSE bodies, failed-result flags ----------------------


async def test_messages_stream_without_message_stop_marks_content_as_cut():
    cut = [f for f in _ANTH_FRAMES
           if "message_stop" not in f and "stop_reason" not in f]
    async with mock_client(lambda req: sse(cut)) as client:
        deltas, result = await drain(MessagesTransport().complete_stream(
            client, base_url="http://gw/v1", api_key="k", model="m",
            messages=[{"role": "user", "content": "hi"}]))
    assert deltas == ["He", "y"] and result["content"] == "Hey"
    assert result["finish_reason"] == "stream_cut"


async def test_messages_stream_without_message_stop_or_content_is_retryable():
    async with mock_client(lambda req: sse([])) as client:
        with pytest.raises(RuntimeError, match="message_stop"):
            await drain(MessagesTransport().complete_stream(
                client, base_url="http://gw/v1", api_key="k", model="m",
                messages=[{"role": "user", "content": "hi"}]))


async def test_messages_stream_non_sse_body_is_not_parsed_as_zero_frames():
    async with mock_client(lambda req: httpx.Response(
            200, json={"error": {"message": "streaming disabled"}},
            headers={"content-type": "application/json"})) as client:
        with pytest.raises(RuntimeError, match="不是 SSE"):
            await drain(MessagesTransport().complete_stream(
                client, base_url="http://gw/v1", api_key="k", model="m",
                messages=[{"role": "user", "content": "hi"}]))


def test_failed_tool_results_carry_is_error():
    system, turns = _messages_to_anthropic([
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "t1", "type": "function",
             "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "非法路径", "is_error": True},
    ])
    results = [b for t in turns for b in t["content"] if b.get("type") == "tool_result"]
    assert results == [{"type": "tool_result", "tool_use_id": "t1",
                        "content": "非法路径", "is_error": True}]


def test_refusal_stop_reason_maps_to_content_filter():
    res = _blocks_to_result(
        [{"type": "text", "text": ""}], {}, "refusal")
    assert res["finish_reason"] == "content_filter"


async def test_thinking_with_replay_off_still_sends_the_thinking_blocks():
    """Thinking on means the API requires a thinking block first in every
    assistant turn of the loop: ``reasoning_replay=False`` alone used to be an
    unrecoverable 400."""
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"})

    loop = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "", "reasoning": [_ANTH_THINK], "tool_calls": [
            {"id": "t1", "type": "function",
             "function": {"name": "echo", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "ok"},
    ]
    async with mock_client(handler) as client:
        await MessagesTransport().complete(
            client, base_url="http://gw/v1", api_key="k", model="m",
            messages=loop, include_reasoning=False, reasoning_effort="high")
    body = seen[0]
    assert body["thinking"]["type"] == "enabled"
    first = body["messages"][1]["content"][0]
    assert first["type"] == "thinking" and first["signature"] == "sig1"
