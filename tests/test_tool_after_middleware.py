"""After-middleware: the chain sees every result a dispatch returns — the
handler's as much as a validation failure, a refused call or a timeout —
and may replace it; one that raises keeps the result and gets out of the
way; a replacement never makes a side call's usage vanish."""
from __future__ import annotations

import asyncio

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory,
    ToolRegistry, ToolResult, ToolSpec,
)

from _fakes import KwTransport, Sink, echo, tc

CTX = AgentContext(run_id="r", user_id="u")

SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}}


def _registry(handler=echo, **spec_kw):
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", SCHEMA, ToolCategory.READ, **spec_kw), handler)
    return reg


def _run(reg, transport, **kw):
    rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                     transport=transport), **kw)
    ctx = AgentContext(run_id="r", user_id="u")
    return ctx, rt


async def test_sees_the_handler_result_and_may_replace_it():
    reg = _registry()
    seen = []

    async def redact(ctx, name, args, result):
        seen.append((ctx.run_id, name, args, result.content))
        return ToolResult(True, "echoed", result.content.replace("secret", "***"))

    reg.add_after_middleware(redact)
    res = await reg.dispatch("echo", {"n": 1, "note": "secret"}, CTX)
    assert res.content == "{'n': 1, 'note': '***'}"
    assert seen == [("r", "echo", {"n": 1, "note": "secret"},
                     "{'n': 1, 'note': 'secret'}")]


async def test_chain_runs_in_order_each_seeing_what_the_previous_left():
    reg = _registry()
    order = []

    async def first(ctx, name, args, result):
        order.append("first")
        return ToolResult(True, "one", "ONE")

    async def second(ctx, name, args, result):
        order.append(("second", result.content))
        return None

    reg.add_after_middleware(first)
    reg.add_after_middleware(second)
    res = await reg.dispatch("echo", {"n": 1}, CTX)
    assert order == ["first", ("second", "ONE")]
    assert res.content == "ONE"
    assert reg.after_middlewares == (first, second)


async def test_a_dict_verdict_replaces_and_none_keeps():
    reg = _registry()

    async def as_dict(ctx, name, args, result):
        return {"ok": False, "summary": "s", "content": "replaced"}

    async def keep(ctx, name, args, result):
        return None

    reg.add_after_middleware(as_dict)
    reg.add_after_middleware(keep)
    res = await reg.dispatch("echo", {"n": 1}, CTX)
    assert (res.ok, res.summary, res.content) == (False, "s", "replaced")


async def test_sees_every_failed_result_too():
    reg = _registry()

    async def refuse(ctx, name, args):
        if name == "echo":
            return ToolResult(False, "待确认", "需要用户确认。")
        return None

    reg.add_middleware(refuse)

    async def hang(ctx, args):
        await asyncio.sleep(5)

    reg.register(ToolSpec("hang", "h", category=ToolCategory.READ, timeout=0.05), hang)
    reg.register(ToolSpec("boom", "b", category=ToolCategory.READ),
                 _raiser)
    seen: list[tuple[str, str]] = []

    async def note(ctx, name, args, result):
        seen.append((name, result.summary))

    reg.add_after_middleware(note)
    for name, args in (("nope", {}), ("echo", {}), ("echo", {"n": "x"}),
                       ("echo", "junk"), ("echo", {"n": 1}), ("boom", {}),
                       ("hang", {})):
        await reg.dispatch(name, args, CTX)
    ctx = AgentContext(run_id="r", user_id="u", disabled_tools=frozenset({"echo"}))
    await reg.dispatch("echo", {"n": 1}, ctx)
    assert seen == [
        ("nope", "工具调用失败"), ("echo", "待确认"),
        ("echo", "参数校验失败"), ("echo", "参数校验失败"),
        ("echo", "待确认"), ("boom", "工具调用失败"),
        ("hang", "执行超时"), ("echo", "工具调用失败"),
    ]


async def _raiser(ctx, args):
    raise RuntimeError("boom")


async def test_the_chain_sees_the_args_the_handler_was_called_with():
    reg = _registry()

    async def fill(ctx, name, args):
        return {**args, "n": 7}

    reg.add_transform(fill)
    seen = []

    async def note(ctx, name, args, result):
        seen.append(args)

    reg.add_after_middleware(note)
    await reg.dispatch("echo", {}, CTX)
    assert seen == [{"n": 7}]


async def test_elapsed_ms_is_the_handler_phase_and_none_before_it():
    reg = _registry()

    async def slow(ctx, args):
        await asyncio.sleep(0.05)
        return ToolResult(True, "slow", "ok")

    reg.register(ToolSpec("slow", "s", category=ToolCategory.READ), slow)
    timings: list[str] = []

    async def timed(ctx, name, args, result, *, elapsed_ms=None):
        timings.append(f"{name}:{elapsed_ms}")

    reg.add_after_middleware(timed)
    await reg.dispatch("echo", {"n": "wrong"}, CTX)
    await reg.dispatch("slow", {}, CTX)
    assert timings[0] == "echo:None"
    name, _, ms = timings[1].partition(":")
    assert name == "slow" and int(ms) >= 40


async def test_one_that_raises_or_answers_stray_keeps_the_result_and_the_chain_goes_on():
    reg = _registry()

    async def broken(ctx, name, args, result):
        raise RuntimeError("redactor down")

    async def stray(ctx, name, args, result):
        return "not a result"

    async def count(ctx, name, args, result):
        seen.append(result.content)

    seen: list[str] = []
    reg.add_after_middleware(broken)
    reg.add_after_middleware(stray)
    reg.add_after_middleware(count)
    res = await reg.dispatch("echo", {"n": 1}, CTX)
    assert res.content == seen[0] and res.ok


async def test_a_replacement_carries_the_original_usage():
    usage = {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}

    async def sees(ctx, args):
        return ToolResult(True, "saw", "a cat", usage=usage)

    async def redact(ctx, name, args, result):
        return ToolResult(True, "saw", "[image]")

    reg = ToolRegistry()
    reg.register(ToolSpec("see", "s", category=ToolCategory.READ), sees)
    reg.add_after_middleware(redact)
    res = await reg.dispatch("see", {}, CTX)
    assert res.content == "[image]" and res.usage == usage


async def test_the_runtime_feeds_the_model_the_replaced_result_and_counts_the_usage():
    usage = {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}

    async def sees(ctx, args):
        return ToolResult(True, "saw", "the cat sat on the mat", usage=usage)

    async def redact(ctx, name, args, result):
        return ToolResult(True, "saw", "redacted")

    reg = ToolRegistry()
    reg.register(ToolSpec("see", "s", category=ToolCategory.READ), sees)
    reg.add_after_middleware(redact)
    transport = KwTransport([
        {"tool_calls": [tc("see", {})]},
        {"content": "done", "usage": {"prompt_tokens": 10, "completion_tokens": 2,
                                      "total_tokens": 12}},
    ])
    ctx, rt = _run(reg, transport)
    sink = Sink()
    rt.sinks.append(sink)
    stats = RunStats()
    [e async for e in rt.run(ctx, [{"role": "user", "content": "hi"}],
                             reg.specs_for_mode(), stats=stats)]
    # KwTransport keeps the live list; after the run it ends in the final
    # assistant turn — the tool turn is the one before it.
    tool_turn = transport.calls[-1]["messages"][-2]
    assert tool_turn["role"] == "tool" and tool_turn["content"] == "redacted"
    assert [r["content"] for r in sink.records if r["role"] == "tool"] == ["redacted"]
    side = [e for e in sink.events if e["type"] == "usage" and e.get("source") == "tool"]
    assert len(side) == 1 and side[0]["tool"] == "see"
    assert stats.total_tokens == 12 + 6, "替换结果不能让旁路调用的用量消失"


async def test_no_after_middleware_leaves_dispatch_as_it_was():
    reg = _registry()
    res = await reg.dispatch("echo", {"n": 1}, CTX)
    assert res == ToolResult(True, "echoed", "{'n': 1}")
