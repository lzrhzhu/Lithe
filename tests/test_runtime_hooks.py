"""Hooks around every model call the runtime makes. A before-hook sees what
is about to go out and may send other messages / tools / sampling / effort
in its place, never another step or model; an after-hook sees what came
back and may send another result. One that raises fails that call like a
transport error does. The recap of dropped exchanges passes the same hooks
under its own purpose."""
from __future__ import annotations

import inspect

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory,
    ToolRegistry, ToolSpec,
)

from _fakes import KwTransport, StreamTransport, echo, resp, tc

MESSAGES = [{"role": "user", "content": "hi"}]


def _runtime(transport, reg, *, cfg=None, **kw):
    return AgentRuntime(
        reg, LLMConfig(model="m", base_url="https://x/v1", api_key="k",
                       transport=transport, **(cfg or {})), **kw)


def _registry():
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    return reg


class _Hooks:
    """Records both hooks' calls; answers what ``before`` / ``after`` say."""

    def __init__(self, before=None, after=None):
        self.seen_before: list[dict] = []
        self.seen_after: list[tuple[dict, dict]] = []
        self.before = before
        self.after = after

    async def on_before(self, ctx, call):
        self.seen_before.append(dict(call))
        return await _settled(self.before(call) if self.before else None)

    async def on_after(self, ctx, call, result):
        self.seen_after.append((dict(call), result))
        return await _settled(self.after(result) if self.after else None)


async def _settled(value):
    """A hook written for the test may be a plain function or a coroutine
    function; both are read the same way."""
    return await value if inspect.isawaitable(value) else value


async def _drive(rt, reg, sinks=None, messages=None):
    ctx = AgentContext(run_id="r", user_id="u")
    stats = RunStats()
    events = [e async for e in rt.run(ctx, messages or [dict(m) for m in MESSAGES],
                                      reg.specs_for_mode(), stats=stats)]
    return ctx, stats, events


async def test_before_hook_sees_the_call_and_none_leaves_it():
    reg = _registry()
    transport = KwTransport([{"content": "done"}])
    hooks = _Hooks()
    messages = [{"role": "user", "content": "hi"}]
    rt = _runtime(transport, reg, before_model_call=hooks.on_before)
    ctx, stats, _events = await _drive(rt, reg, messages=messages)
    assert stats.status == "done"
    (call,) = hooks.seen_before
    assert call["purpose"] == "loop" and call["step"] == 1
    assert call["model"] == "m" and call["stream"] is False
    assert call["messages"] == messages
    assert call["tools"] == reg.specs_for_mode()
    assert call["tool_choice"] == "auto"
    assert call["max_tokens"] is None and call["temperature"] is None
    assert call["reasoning_effort"] is None and call["extra_body"] is None
    assert transport.calls[0]["messages"] == messages
    assert transport.calls[0]["tools"] == reg.specs_for_mode()


async def test_before_hook_overrides_reach_the_transport():
    reg = _registry()
    transport = KwTransport([{"content": "done"}])
    other = [{"role": "user", "content": "redacted"}]

    def swap(call):
        return {"messages": other, "tools": [], "max_tokens": 99,
                "temperature": 0.2, "reasoning_effort": "low",
                "extra_body": {"seed": 7}}

    hooks = _Hooks(before=swap)
    rt = _runtime(transport, reg, cfg={"max_tokens": 4096},
                  before_model_call=hooks.on_before)
    messages = [{"role": "user", "content": "hi"}]
    ctx, stats, _events = await _drive(rt, reg, messages=messages)
    assert stats.status == "done"
    sent = transport.calls[0]
    assert sent["messages"] is other and sent["tools"] == []
    assert sent["max_tokens"] == 99 and sent["temperature"] == 0.2
    assert sent["reasoning_effort"] == "low" and sent["extra_body"] == {"seed": 7}
    # the hook's list is what the model saw for that call; the runtime
    # keeps its own — the answer is recorded on the run's conversation
    assert messages[1] == {"role": "assistant", "content": "done"}
    assert hooks.seen_before[0]["max_tokens"] == 4096


async def test_before_hook_cannot_override_the_step_the_model_or_the_stream():
    for bad in ({"model": "other"}, {"step": 9}, {"purpose": "x"},
                {"stream": True}, {"nope": 1}):
        reg = _registry()
        transport = KwTransport([{"content": "done"}])
        hooks = _Hooks(before=lambda call, bad=bad: bad)
        rt = _runtime(transport, reg, before_model_call=hooks.on_before)
        ctx, stats, events = await _drive(rt, reg)
        assert transport.calls == [], "a refused override sends nothing"
        assert stats.status == "failed"
        assert "may override only" in stats.error
        assert events[-1]["type"] == "error" and "may override only" in events[-1]["message"]


async def test_before_hook_must_answer_none_or_a_dict():
    reg = _registry()
    transport = KwTransport([{"content": "done"}])
    hooks = _Hooks(before=lambda call: "nope")
    rt = _runtime(transport, reg, before_model_call=hooks.on_before)
    ctx, stats, _events = await _drive(rt, reg)
    assert stats.status == "failed" and "before_model_call" in stats.error
    assert transport.calls == []


async def test_after_hook_sees_the_result_and_may_replace_it():
    reg = _registry()
    transport = KwTransport([{"content": "original", "tool_calls": [],
                              "usage": {"prompt_tokens": 3, "completion_tokens": 1}}])
    replacement = {"content": "rewritten", "tool_calls": [],
                   "usage": {"prompt_tokens": 30, "completion_tokens": 10}}

    def swap(result):
        assert result["content"] == "original"
        return replacement

    hooks = _Hooks(after=swap)
    rt = _runtime(transport, reg, after_model_call=hooks.on_after)
    ctx, stats, events = await _drive(rt, reg)
    assert stats.final_text == "rewritten" and stats.total_tokens == 40
    assert [e["text"] for e in events if e["type"] == "assistant"] == ["rewritten"]
    (call, _result), = hooks.seen_after
    assert call["purpose"] == "loop" and call["step"] == 1


async def test_after_hook_must_answer_none_or_a_dict():
    reg = _registry()
    transport = KwTransport([{"content": "fine"}])
    hooks = _Hooks(after=lambda result: 3)
    rt = _runtime(transport, reg, after_model_call=hooks.on_after)
    ctx, stats, _events = await _drive(rt, reg)
    assert stats.status == "failed" and "after_model_call" in stats.error


async def test_a_raising_hook_fails_the_run_with_its_message():
    reg = _registry()
    transport = KwTransport([{"content": "unseen"}])

    async def boom(call):
        raise PermissionError("prompt blocked by policy")

    hooks = _Hooks(before=boom)
    rt = _runtime(transport, reg, before_model_call=hooks.on_before)
    ctx, stats, events = await _drive(rt, reg)
    assert stats.status == "failed"
    assert "PermissionError" in stats.error and "prompt blocked" in stats.error
    assert transport.calls == []
    assert "prompt blocked" in events[-1]["message"]

    async def late(ctx, call, result):
        raise RuntimeError("redactor down")

    transport = KwTransport([{"content": "paid for"}])
    rt = _runtime(transport, reg, after_model_call=late)
    ctx, stats, events = await _drive(rt, reg)
    assert stats.status == "failed" and "redactor down" in stats.error


async def test_a_streaming_call_passes_the_hooks_once_each():
    reg = _registry()
    transport = StreamTransport(["he", "llo"], resp("hello"))
    hooks = _Hooks()
    rt = _runtime(transport, reg, cfg={"stream": True},
                  before_model_call=hooks.on_before,
                  after_model_call=hooks.on_after)
    ctx, stats, events = await _drive(rt, reg)
    assert stats.final_text == "hello"
    assert [e["text"] for e in events if e["type"] == "assistant_delta"] == ["he", "llo"]
    assert len(hooks.seen_before) == 1 and hooks.seen_before[0]["stream"] is True
    assert len(hooks.seen_after) == 1 and hooks.seen_after[0][1]["content"] == "hello"


async def test_hooks_run_once_per_model_call_not_per_step():
    """Every actual call passes them: the retry after an empty answer too."""
    reg = _registry()
    transport = KwTransport([{"content": ""}, {"content": "second time"}])
    hooks = _Hooks()
    rt = _runtime(transport, reg, before_model_call=hooks.on_before,
                  after_model_call=hooks.on_after)
    ctx, stats, _events = await _drive(rt, reg)
    assert stats.final_text == "second time"
    assert [c["step"] for c in hooks.seen_before] == [1, 1]
    assert [r["content"] for _c, r in hooks.seen_after] == ["", "second time"]


async def test_a_tool_round_shows_the_next_call_what_the_run_recorded():
    reg = _registry()
    transport = KwTransport([{"tool_calls": [tc("echo", {"n": 1})]},
                             {"content": "done"}])
    hooks = _Hooks()
    rt = _runtime(transport, reg, before_model_call=hooks.on_before)
    ctx, stats, _events = await _drive(rt, reg)
    second = hooks.seen_before[1]
    # the live list: by now it ends in the final answer
    assert [m["role"] for m in second["messages"]][:3] == ["user", "assistant", "tool"]
    assert second["step"] == 2


# --- the recap of dropped exchanges --------------------------------------------


def _escalating(big="x" * 1500, recap="RECAP"):
    class _T:
        def __init__(self):
            self.calls: list[dict] = []
            self.steps = 0

        async def complete(self, client, **kw):
            self.calls.append(kw)
            if "tools" not in kw:
                return {"content": recap, "usage": {"prompt_tokens": 300,
                                                    "completion_tokens": 50,
                                                    "total_tokens": 350}}
            self.steps += 1
            if self.steps >= 6:
                return {"content": "done", "usage": {
                    "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
            return {"content": big, "tool_calls": [tc(cid=f"c{self.steps}")],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                              "total_tokens": 15}}

    return _T()


async def test_the_recap_passes_the_hooks_under_its_own_purpose():
    reg = _registry()
    transport = _escalating()
    hooks = _Hooks()
    rt = _runtime(transport, reg, summarizer="model", context_budget=4500,
                  before_model_call=hooks.on_before, after_model_call=hooks.on_after)
    ctx, stats, events = await _drive(rt, reg)
    assert stats.status == "done" and stats.total_tokens > 6 * 15
    purposes = [c["purpose"] for c in hooks.seen_before]
    assert purposes.count("compaction") >= 1
    assert purposes.count("loop") == len(transport.calls) - purposes.count("compaction")
    recap = next(c for c in hooks.seen_before if c["purpose"] == "compaction")
    assert recap["tools"] is None and recap["tool_choice"] is None
    assert recap["stream"] is False and recap["model"] == "m"
    after = [c["purpose"] for c, _r in hooks.seen_after]
    assert after.count("compaction") == purposes.count("compaction")
    # and the recap still reaches the context and the usage is still counted
    assert any(e["type"] == "context_trimmed" and e.get("summarized") for e in events)


async def test_a_hook_may_rewrite_the_recap():
    reg = _registry()
    transport = _escalating()
    hooks = _Hooks(after=lambda result: (
        {"content": "REWRITTEN", "usage": result.get("usage")}
        if result.get("content") == "RECAP" else None))
    rt = _runtime(transport, reg, summarizer="model", context_budget=4500,
                  after_model_call=hooks.on_after)
    ctx, stats, events = await _drive(rt, reg)
    assert stats.status == "done"
    recapped = [r["content"] for c, r in hooks.seen_after
                if c["purpose"] == "compaction"]
    assert len(recapped) >= 1 and set(recapped) == {"RECAP"}
    last_call = [c for c in transport.calls if "tools" in c][-1]
    assert any("REWRITTEN" in str(m.get("content")) for m in last_call["messages"])
