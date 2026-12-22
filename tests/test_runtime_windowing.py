"""Mid-run context windowing: shrinking old tool outputs under a character
budget, escalating to dropping whole old exchanges under an omission note
(pairing always valid, system/user never dropped), the trim announcing
itself, an optional recap of what a drop removed, token-calibrated budgets
from measured chars/token ratios, message size accounting, and the
trim-and-retry when the gateway rejects the request for exceeding the
context window."""
from __future__ import annotations

import httpx

import pytest

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory,
    ToolRegistry, ToolResult, ToolSpec,
)

from _fakes import FakeTransport, echo, resp, tc


# --- mid-run context budget ----------------------------------------------------

async def test_context_budget_trims_old_tool_results():
    async def big_echo(ctx, args):
        return ToolResult(True, "echoed", "x" * 3000)

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), big_echo)
    rt = AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k",
                       transport=FakeTransport([
                           resp(tool_calls=[tc(cid="c1")]),
                           resp(tool_calls=[tc(cid="c2")]),
                           resp(tool_calls=[tc(cid="c3")]),
                           resp("done")],
                       )),
        context_budget=6000)
    ctx = AgentContext(run_id="r", user_id="u")
    messages = [{"role": "user", "content": "hi"}]
    stats = RunStats()
    events = [e async for e in rt.run(ctx, messages, reg.specs_for_mode(),
                                      stats=stats)]
    assert any(e["type"] == "assistant" for e in events) and stats.status == "done"
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    assert len(tool_msgs) == 3
    # 最老的工具结果被压缩（保首尾），最新的原样保留
    assert len(tool_msgs[0]["content"]) < 600 and "已截断" in tool_msgs[0]["content"]
    assert len(tool_msgs[1]["content"]) == 3000
    assert len(tool_msgs[2]["content"]) == 3000
    # 结构有效性：每个 tool_call id 仍配对一个 tool 消息
    tc_ids = [tc["id"] for m in messages if m.get("role") == "assistant"
              for tc in (m.get("tool_calls") or [])]
    assert sorted(tc_ids) == sorted(m["tool_call_id"] for m in tool_msgs)


async def test_context_budget_none_disables_trimming():
    async def big_echo(ctx, args):
        return ToolResult(True, "echoed", "y" * 3000)

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), big_echo)
    rt = AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k",
                       transport=FakeTransport([
                           resp(tool_calls=[tc(cid="c1")]),
                           resp(tool_calls=[tc(cid="c2")]),
                           resp("done")])),
        context_budget=None)
    ctx = AgentContext(run_id="r", user_id="u")
    messages = [{"role": "user", "content": "hi"}]
    _ = [e async for e in rt.run(ctx, messages, reg.specs_for_mode())]
    assert all(len(m["content"]) == 3000
               for m in messages if m.get("role") == "tool")


async def test_running_context_size_stays_accurate():
    """增量计量的 chars 与全量重扫一致（含 trim 之后）。"""
    from lithe.runtime import _context_size

    async def big_echo(ctx, args):
        return ToolResult(True, "echoed", "z" * 2500)

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), big_echo)
    rt = AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k",
                       transport=FakeTransport([
                           resp(tool_calls=[tc(cid="c1")]),
                           resp(tool_calls=[tc(cid="c2")]),
                           resp(tool_calls=[tc(cid="c3")]),
                           resp("done")])),
        context_budget=6000)
    ctx = AgentContext(run_id="r", user_id="u")
    messages = [{"role": "user", "content": "hi"}]
    events = [e async for e in rt.run(ctx, messages, reg.specs_for_mode())]
    # 每一步上报的 context_chars 都等于该时刻的真实全量大小
    usages = [e for e in events if e["type"] == "usage"]
    assert len(usages) == 4
    # 语义：context_chars = 本次调用发送的载荷大小（不含当步模型回复自身，
    # 那是在调用之后才 append 的），与全量重扫 messages[:-1] 一致
    assert usages[-1]["context_chars"] == _context_size(messages[:-1])
    assert usages[0]["context_chars"] < usages[-1]["context_chars"]


# --- context trim escalation: drop old exchanges when shrinking isn't enough ----

def _mk_exchange(cid: str, asst_text: str, tool_text: str = "r") -> list[dict]:
    return [
        {"role": "assistant", "content": asst_text,
         "tool_calls": [{"id": cid, "type": "function",
                         "function": {"name": "echo", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": cid, "content": tool_text},
    ]


def _pairing_valid(messages: list[dict]) -> bool:
    """每个 assistant tool_call id 恰有一个配对的 tool 消息，反之亦然。"""
    call_ids = [tc.get("id") for m in messages if m.get("role") == "assistant"
                for tc in (m.get("tool_calls") or [])]
    result_ids = [m.get("tool_call_id") for m in messages
                  if m.get("role") == "tool"]
    return sorted(call_ids) == sorted(result_ids)


def test_trim_context_drops_old_exchanges_when_shrinking_insufficient():
    """超限来自不可收缩的正文（assistant 长文本）时：整轮丢弃最旧交换、
    以一条省略注记替代，配对保持有效，system/user 永不丢弃。"""
    from lithe.runtime import _OMITTED_TURNS_NOTE, _context_size, _trim_context

    messages = [{"role": "system", "content": "sys"},
                {"role": "user", "content": "task"}]
    for cid, ch in (("c1", "a"), ("c2", "b"), ("c3", "c"), ("c4", "d")):
        messages += _mk_exchange(cid, ch * 1500)
    assert _context_size(messages) > 4500

    result = _trim_context(messages, budget=4500)

    assert result <= 4500
    notes = [m for m in messages if m.get("content") == _OMITTED_TURNS_NOTE]
    assert len(notes) == 1 and notes[0]["role"] == "assistant"
    # 最旧两轮被整轮丢弃；最新两轮原样保留
    remaining_calls = {tc["id"] for m in messages
                       if m.get("role") == "assistant"
                       for tc in (m.get("tool_calls") or [])}
    assert remaining_calls == {"c3", "c4"}
    assert _pairing_valid(messages)
    # system / user 消息永不丢弃；注记位于保留内容之前
    assert messages[0]["role"] == "system" and messages[1]["role"] == "user"
    note_idx = messages.index(notes[0])
    kept_start = next(i for i, m in enumerate(messages)
                      if m.get("tool_call_id") == "c3")
    assert note_idx < kept_start


def test_trim_context_no_drop_when_budget_unreachable():
    """即使丢光所有可丢的交换也到不了预算（超限在受保护的近期内容里）：
    不做无谓丢弃，原样返回超限总量。"""
    from lithe.runtime import _OMITTED_TURNS_NOTE, _context_size, _trim_context

    messages = [{"role": "system", "content": "sys"},
                {"role": "user", "content": "task"}]
    for cid, ch in (("c1", "a"), ("c2", "b"), ("c3", "c"), ("c4", "d")):
        messages += _mk_exchange(cid, ch * 1500)
    before = _context_size(messages)

    result = _trim_context(messages, budget=2000)  # 丢光两轮也远不够

    assert result == before, "无谓的丢弃不得发生"
    assert not any(m.get("content") == _OMITTED_TURNS_NOTE for m in messages)
    assert len([m for m in messages if m.get("role") == "tool"]) == 4
    assert _pairing_valid(messages)


def test_trim_context_omission_note_unique_across_passes():
    """第二轮丢弃时旧注记被移除、新注记补位：上下文里永远至多一条注记。"""
    from lithe.runtime import _OMITTED_TURNS_NOTE, _trim_context

    messages = [{"role": "system", "content": "sys"},
                {"role": "user", "content": "task"}]
    for cid, ch in (("c1", "a"), ("c2", "b"), ("c3", "c"), ("c4", "d")):
        messages += _mk_exchange(cid, ch * 1500)
    _trim_context(messages, budget=4500)
    assert len([m for m in messages
                if m.get("content") == _OMITTED_TURNS_NOTE]) == 1

    messages += _mk_exchange("c5", "e" * 1500)   # 又超预算
    _trim_context(messages, budget=4500)

    notes = [m for m in messages if m.get("content") == _OMITTED_TURNS_NOTE]
    assert len(notes) == 1
    remaining_calls = {tc["id"] for m in messages
                       if m.get("role") == "assistant"
                       for tc in (m.get("tool_calls") or [])}
    assert remaining_calls == {"c4", "c5"}
    assert _pairing_valid(messages)


async def test_context_escalation_drop_reaches_model_context():
    """端到端：正文膨胀且压缩无效时，后续模型调用看到的上下文恰含一条
    省略注记、配对完整，run 正常走完（而不是超窗请求）。"""
    from lithe.runtime import _OMITTED_TURNS_NOTE

    big = "x" * 1500

    class _SnapTransport:
        def __init__(self):
            self.snapshots: list[list[dict]] = []

        async def complete(self, client, **kw):
            self.snapshots.append([dict(m) for m in kw["messages"]])
            n = len(self.snapshots)
            if n >= 6:
                return resp("done")
            return resp(content=big, tool_calls=[tc(cid=f"c{n}")])

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    transport = _SnapTransport()
    rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                     transport=transport),
                      context_budget=4500, max_steps=6)
    ctx = AgentContext(run_id="r", user_id="u")
    stats = RunStats()
    events = [e async for e in rt.run(ctx, [{"role": "user", "content": "hi"}],
                                      reg.specs_for_mode(), stats=stats)]
    assert stats.final_text == "done"
    assert [e["type"] for e in events][-1] in ("assistant", "usage")

    # 第一次调用：尚无注记；任何时刻至多一条；触发丢弃后恰好一条
    assert not any(m.get("content") == _OMITTED_TURNS_NOTE
                   for m in transport.snapshots[0])
    for snap in transport.snapshots:
        assert len([m for m in snap
                    if m.get("content") == _OMITTED_TURNS_NOTE]) <= 1
        assert _pairing_valid(snap)
    assert len([m for m in transport.snapshots[-1]
                if m.get("content") == _OMITTED_TURNS_NOTE]) == 1
    # 最早的一轮确实从后续上下文中消失了
    dropped = transport.snapshots[-1]
    assert not any(m.get("tool_call_id") == "c1" for m in dropped)


# --- the trim says so -----------------------------------------------------------


async def test_budget_trim_is_announced():
    """预算触发的压缩发出 ``context_trimmed``（reason=budget）。以前只有网关拒收后的
    补救才发：模型的上下文悄悄变小，宿主和前端无从得知。"""
    async def big_echo(ctx, args):
        return ToolResult(True, "echoed", "x" * 3000)

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), big_echo)
    rt = AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k",
                       transport=FakeTransport([
                           resp(tool_calls=[tc(cid="c1")]),
                           resp(tool_calls=[tc(cid="c2")]),
                           resp(tool_calls=[tc(cid="c3")]),
                           resp("done")])),
        context_budget=6000)
    messages = [{"role": "user", "content": "hi"}]
    events = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                      messages, reg.specs_for_mode())]
    trims = [e for e in events if e["type"] == "context_trimmed"]
    assert len(trims) == 1, "只在上下文真的变小那一步发一次"
    trim = trims[0]
    assert trim["reason"] == "budget" and trim["step"] == 4
    assert trim["removed_chars"] > 0 and trim["context_chars"] > 0
    assert trim["dropped_exchanges"] == 0, "只缩短了旧工具结果，没有整轮丢弃"
    assert "sent_tokens" not in trim and "summarized" not in trim
    assert _pairing_valid(messages)


async def test_budget_drop_is_announced_with_its_count():
    """整轮丢弃也算进事件：宿主据此知道模型丢了多少段完整对话。"""
    big = "x" * 1500

    class _T:
        def __init__(self):
            self.n = 0

        async def complete(self, client, **kw):
            self.n += 1
            if self.n >= 6:
                return resp("done")
            return resp(content=big, tool_calls=[tc(cid=f"c{self.n}")])

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    events = [e async for e in AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k", transport=_T()),
        context_budget=4500, max_steps=6).run(
            AgentContext(run_id="r", user_id="u"),
            [{"role": "user", "content": "hi"}], reg.specs_for_mode())]
    trims = [e for e in events if e["type"] == "context_trimmed"]
    assert trims and all(e["reason"] == "budget" for e in trims)
    assert all(e["dropped_exchanges"] >= 1 for e in trims)


async def test_nothing_trimmed_announces_nothing():
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    events = [e async for e in AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k",
                       transport=FakeTransport([resp(tool_calls=[tc()]), resp("done")])),
        context_budget=400_000).run(
            AgentContext(run_id="r", user_id="u"),
            [{"role": "user", "content": "hi"}], reg.specs_for_mode())]
    assert not any(e["type"] == "context_trimmed" for e in events)


def test_trim_context_hands_over_what_it_dropped():
    from lithe.runtime import _trim_context

    messages = [{"role": "system", "content": "sys"},
                {"role": "user", "content": "task"}]
    for cid, ch in (("c1", "a"), ("c2", "b"), ("c3", "c"), ("c4", "d")):
        messages += _mk_exchange(cid, ch * 1500)
    dropped: list[dict] = []
    _trim_context(messages, budget=4500, dropped=dropped)
    gone = {m.get("tool_call_id") for m in dropped if m.get("role") == "tool"}
    assert gone == {"c1", "c2"}, "被丢的两轮，原样交出"
    assert [m["content"][0] for m in dropped
            if m.get("role") == "assistant"] == ["a", "b"], "最早的在前"
    kept = {tc["id"] for m in messages if m.get("role") == "assistant"
            for tc in (m.get("tool_calls") or [])}
    assert kept == {"c3", "c4"}
    # nothing dropped: nothing handed over
    again: list[dict] = []
    _trim_context(messages, budget=100_000, dropped=again)
    assert again == []


# --- a recap of what a trim drops -----------------------------------------------


def _escalating_transport(big: str, *, recap=None, recap_usage=None):
    """A six-step run whose assistant prose alone overflows a 4500-char
    budget. With ``recap`` set the transport also answers the recap call —
    the one made without tools; ``"down"`` makes that call fail."""

    class _T:
        def __init__(self):
            self.calls: list[dict] = []
            self.snapshots: list[list[dict]] = []

        async def complete(self, client, **kw):
            self.calls.append(kw)
            if "tools" not in kw:
                if recap == "down":
                    raise httpx.ConnectError("down")
                return {"content": recap, "usage": recap_usage or {}}
            self.snapshots.append([dict(m) for m in kw["messages"]])
            n = len(self.snapshots)
            if n >= 6:
                return {"content": "done", "usage": {
                    "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
            return {"content": big, "tool_calls": [tc(cid=f"c{n}")], "usage": {
                "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}

    return _T()


def _recaps(messages: list[dict]) -> list[dict]:
    from lithe.windowing import _is_recap

    return [m for m in messages if _is_recap(m)]


async def test_dropped_exchanges_can_be_summarized():
    """整轮对话被丢弃之后，宿主的 summarizer 写一段摘要顶替那句固定的省略注记：
    下一次模型调用看到的是「做过什么、结果如何」，而不是一句「结论已体现在后文」。"""
    from lithe.runtime import _OMITTED_TURNS_NOTE
    from lithe.windowing import _RECAP_HEAD

    seen: list[str] = []

    async def summarizer(ctx, transcript):
        seen.append(transcript)
        return "RECAP: read the config, gave up on the cache"

    big = "x" * 1500
    transport = _escalating_transport(big)
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                     transport=transport),
                      context_budget=4500, summarizer=summarizer)
    stats = RunStats()
    events = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                      [{"role": "user", "content": "hi"}],
                                      reg.specs_for_mode(), stats=stats)]
    assert stats.status == "done" and seen
    # the summarizer is shown what left: the assistant's words and the calls
    assert f"[assistant] {big[:100]}" in seen[0]
    assert "[tool call] echo({})" in seen[0] and "[tool result] {}" in seen[0]
    # the note's place is taken by the recap, headed so the model knows
    # these are not its own words
    last = transport.snapshots[-1]
    recaps = _recaps(last)
    assert len(recaps) == 1
    assert recaps[0]["content"] == (
        f"{_RECAP_HEAD}\nRECAP: read the config, gave up on the cache")
    assert not any(m.get("content") == _OMITTED_TURNS_NOTE for m in last)
    assert _pairing_valid(last)
    for snap in transport.snapshots:
        assert len(_recaps(snap)) <= 1, "任何时刻至多一条摘要"
    trim = [e for e in events if e["type"] == "context_trimmed"][-1]
    assert trim["summarized"] is True and trim["dropped_exchanges"] >= 1


async def test_an_earlier_recap_is_carried_forward_not_stacked():
    """第二次丢弃时，上一段摘要交给 summarizer 一并写进新摘要：上下文里永远只有
    一条，而不是越积越多。"""
    seen: list[str] = []

    async def summarizer(ctx, transcript):
        seen.append(transcript)
        return f"RECAP #{len(seen)}"

    transport = _escalating_transport("x" * 1500)
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                     transport=transport),
                      context_budget=4500, summarizer=summarizer)
    _ = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                 [{"role": "user", "content": "hi"}],
                                 reg.specs_for_mode())]
    assert len(seen) >= 2, "六步里至少丢弃两次"
    assert not seen[0].startswith("[earlier recap]")
    for i, transcript in enumerate(seen[1:], start=1):
        assert transcript.startswith("[earlier recap] "), "上一段摘要交给了下一次"
        assert f"RECAP #{i}" in transcript
        assert f"RECAP #{i - 1}" not in transcript, "只交上一段，不是越积越多"
    recaps = _recaps(transport.snapshots[-1])
    assert len(recaps) == 1 and f"RECAP #{len(seen)}" in recaps[0]["content"]


async def test_model_summarizer_writes_the_recap_and_its_usage_is_counted():
    """``summarizer="model"``：run 自己的模型写摘要——一次不带工具的调用，走 loop
    调用走的同一个前端；它的 usage 计入本次运行，并发一个 source=compaction 的事件。"""
    from lithe.runtime.loop import _SUMMARIZE_PROMPT

    transport = _escalating_transport(
        "x" * 1500, recap="RECAP",
        recap_usage={"prompt_tokens": 300, "completion_tokens": 50,
                     "total_tokens": 350})
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                     transport=transport,
                                     extra_body={"seed": 7},
                                     default_headers={"X-Title": "t"}),
                      context_budget=4500, summarizer="model")
    stats = RunStats()
    events = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                      [{"role": "user", "content": "hi"}],
                                      reg.specs_for_mode(), stats=stats)]
    assert stats.status == "done"
    recap_calls = [c for c in transport.calls if "tools" not in c]
    assert len(recap_calls) >= 1, "每次整轮丢弃之前问一次模型"
    call = recap_calls[0]
    assert call["messages"][0] == {"role": "system", "content": _SUMMARIZE_PROMPT}
    assert call["messages"][1]["role"] == "user"
    assert "[tool call] echo({})" in call["messages"][1]["content"]
    assert "tool_choice" not in call and "max_tokens" not in call
    # the run's endpoint truth goes with it: vendor fields, gateway headers,
    # the session a frontend may key its cache by
    assert call["extra_body"] == {"seed": 7}
    assert call["extra_headers"] == {"X-Title": "t"}
    assert call["session_id"] == "r"
    usage = [e for e in events if e["type"] == "usage"
             and e.get("source") == "compaction"]
    assert len(usage) == len(recap_calls)
    assert all(u["total_tokens"] == 350 for u in usage)
    assert stats.total_tokens == 15 * 6 + 350 * len(recap_calls)
    assert stats.prompt_tokens == 60 + 300 * len(recap_calls)
    recaps = _recaps(transport.snapshots[-1])
    assert len(recaps) == 1 and recaps[0]["content"].endswith("\nRECAP")


async def test_a_summarizer_that_fails_or_answers_nothing_keeps_the_note():
    """摘要写不出来（抛异常、答空、模型调用失败）不影响 run：注记照旧，下一次
    丢弃时再试。"""
    from lithe.runtime import _OMITTED_TURNS_NOTE

    async def boom(ctx, transcript):
        raise RuntimeError("summarizer down")

    async def mute(ctx, transcript):
        return "   "

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    for summarizer in (boom, mute, "model"):
        transport = _escalating_transport(
            "x" * 1500, recap="down" if summarizer == "model" else None)
        rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                         transport=transport),
                          context_budget=4500, summarizer=summarizer)
        stats = RunStats()
        events = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                          [{"role": "user", "content": "hi"}],
                                          reg.specs_for_mode(), stats=stats)]
        assert stats.status == "done", "写不出摘要不等于 run 失败"
        last = transport.snapshots[-1]
        assert any(m.get("content") == _OMITTED_TURNS_NOTE for m in last)
        assert not _recaps(last)
        assert all("summarized" not in e for e in events
                   if e["type"] == "context_trimmed")


async def test_a_recap_that_spends_the_budget_ends_the_run():
    """摘要也是一次模型调用：它把预算用完时，这一步自己的模型调用不再发出。"""
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    transport = _escalating_transport(
        "x" * 1500, recap="RECAP",
        recap_usage={"prompt_tokens": 300, "completion_tokens": 50,
                     "total_tokens": 350})
    rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                     transport=transport),
                      context_budget=4500, max_total_tokens=100,
                      summarizer="model")
    stats = RunStats()
    _ = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                 [{"role": "user", "content": "hi"}],
                                 reg.specs_for_mode(), stats=stats)]
    assert stats.status == "budget_exceeded" and stats.budget == "tokens"
    assert len(transport.snapshots) == 3, "摘要调用之后不再有 loop 调用"
    assert "成本或 token 预算" in stats.final_text


async def test_a_long_recap_is_clipped():
    """摘要比它顶替的注记还长就白压缩了：进上下文的部分有上限。"""
    from lithe.runtime.loop import _RECAP_CAP
    from lithe.windowing import _RECAP_HEAD

    async def verbose(ctx, transcript):
        return "y" * 10_000

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    transport = _escalating_transport("x" * 1500)
    rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                     transport=transport),
                      context_budget=4500, summarizer=verbose)
    _ = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                 [{"role": "user", "content": "hi"}],
                                 reg.specs_for_mode())]
    recaps = _recaps(transport.snapshots[-1])
    assert len(recaps) == 1
    assert recaps[0]["content"] == f"{_RECAP_HEAD}\n" + "y" * _RECAP_CAP + "…"


def test_transcript_is_bounded_to_its_most_recent_part():
    from lithe.runtime.loop import _TRANSCRIPT_CAP, _transcript

    text = _transcript(_mk_exchange("c1", "a" * 5000, "r" * 5000) * 20)
    assert len(text) <= _TRANSCRIPT_CAP + 40
    assert text.startswith("（更早的部分已略）")
    assert text.endswith("…"), "每条也有上限，最新的部分留在最后"


def test_an_unknown_summarizer_name_is_refused():
    with pytest.raises(ValueError, match="summarizer"):
        AgentRuntime(ToolRegistry(),
                     LLMConfig(model="m", base_url="x", api_key="k"),
                     summarizer="other-model")


async def test_host_hands_its_summarizer_to_the_run(tmp_path):
    from lithe.bundles import AgentHost, JsonlRunStore

    seen: list[str] = []

    async def summarizer(ctx, transcript):
        seen.append(transcript)
        return "RECAP"

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    host = AgentHost(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                    transport=_escalating_transport("x" * 1500)),
                     JsonlRunStore(tmp_path), context_budget=4500,
                     summarizer=summarizer)
    events = [e async for e in host.run(AgentContext(run_id="r1", user_id="u1"),
                                        "go")]
    assert seen and events[-1]["status"] == "done"


async def test_token_calibrated_trim_uses_measured_ratio():
    """token 口径预算：按实测 chars/token 比率把 token 窗口换算成字符预算，
    第二步对旧工具结果触发压缩（旧 400k 字符预算下不会触发）。"""
    big = "x" * 20000

    async def _big_echo(**kw):
        return ToolResult(True, "done", big)

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), _big_echo)

    class _T:
        def __init__(self):
            self.calls = []

        async def complete(self, client, **kw):
            self.calls.append(kw["messages"])
            # 第一次调用报大 prompt（与字符数失配）：把 cpt 校准得很小，
            # 使 window×threshold×cpt 预算低于当前对话体积
            if len(self.calls) == 1:
                return {"content": "", "tool_calls": [tc()],
                        "usage": {"prompt_tokens": 100000}}
            return {"content": "done", "usage": {"prompt_tokens": 50000}}

    t = _T()
    rt = AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k",
                       context_window=1000, transport=t),
        context_budget=None, context_token_threshold=0.5)
    ctx = AgentContext(run_id="r", user_id="u")
    events = [e async for e in rt.run(ctx, [{"role": "user", "content": "hi"}],
                                      reg.specs_for_mode())]
    assert [e["type"] for e in events][-1] in ("assistant", "usage")
    # 第二次调用的 messages 中，旧工具结果已被压缩（远小于原 20000 字符）
    tool_msgs = [m for m in t.calls[1] if m.get("role") == "tool"]
    assert tool_msgs and all(len(m["content"]) < 20000 for m in tool_msgs)



def test_message_size_counts_list_content():
    from lithe.runtime import _message_size

    url = "data:image/png;base64," + "A" * 100
    m = {"role": "user", "content": [
        {"type": "text", "text": "hello"},
        {"type": "image_url", "image_url": {"url": url}},
    ]}
    assert _message_size(m) == 5 + len(url)
    assert _message_size({"role": "user", "content": "hello"}) == 5


# --- the gateway rejects the request: context window exceeded ------------------


def _overflow_response(body, status=400) -> httpx.Response:
    request = httpx.Request("POST", "https://gw/v1/messages")
    return httpx.Response(status, request=request,
                          json={"error": {"message": body}})


class _Rejects:
    """Refuses the first ``times`` calls like a full context window, answers
    the rest; records what each call sent. ``complete`` and
    ``complete_stream`` behave alike (nothing is delivered before the 400)."""

    def __init__(self, body, *, times=1, status=400):
        self._response = _overflow_response(body, status)
        self._times = times
        self.calls: list[list[dict]] = []

    def _gate(self, messages) -> None:
        self.calls.append([dict(m) for m in messages])
        if len(self.calls) <= self._times:
            raise httpx.HTTPStatusError("HTTP 400", request=self._response.request,
                                        response=self._response)

    async def complete(self, client, **kw):
        self._gate(kw["messages"])
        return resp("done")

    async def complete_stream(self, client, **kw):
        self._gate(kw["messages"])
        yield {"result": resp("done")}


def _chars(messages: list[dict]) -> int:
    """The runtime's own measure of a message list (content plus the
    ``tool_calls`` JSON), so a test's ``before`` is what it will report."""
    from lithe.runtime import _context_size

    return _context_size(messages)


def _three_big_exchanges() -> list[dict]:
    messages = [{"role": "user", "content": "hi"}]
    for cid in ("c1", "c2", "c3"):
        messages += _mk_exchange(cid, "a", "x" * 5000)
    return messages


async def test_context_window_rejection_trims_and_retries_once():
    """网关因超出上下文窗口拒绝请求：按它给出的 token 数定量裁剪一次后重发，
    run 继续——以前不论裁剪策略能救多少，run 都直接失败。"""
    t = _Rejects("prompt is too long: 7600 tokens > 8000 maximum")
    rt = AgentRuntime(ToolRegistry(),
                      LLMConfig(model="m", base_url="x", api_key="k", transport=t),
                      context_budget=None)  # the regular trim is off: only the recovery trims
    ctx = AgentContext(run_id="r", user_id="u")
    stats = RunStats()
    messages = _three_big_exchanges()
    before = _chars(messages)
    events = [e async for e in rt.run(ctx, messages, [], stats=stats)]
    assert stats.status == "done" and len(t.calls) == 2
    trimmed = next(e for e in events if e["type"] == "context_trimmed")
    assert trimmed["reason"] == "overflow"
    assert trimmed["sent_tokens"] == 7600 and trimmed["limit_tokens"] == 8000
    assert trimmed["removed_chars"] == before - trimmed["context_chars"] > 0
    resent = t.calls[1]
    # the window's worth at the ratio the rejected payload itself measured
    # (15200 chars / 7600 tokens), less the trim policy's 20% headroom
    assert _chars(resent) < before and _pairing_valid(resent)
    assert resent[-1]["content"] == "x" * 5000  # what the model works from stays


async def test_context_window_rejection_retries_once_only():
    t = _Rejects("Your input exceeds the context window of this model.",
                 times=5)  # no digits in the body: the trim falls back to half
    rt = AgentRuntime(ToolRegistry(),
                      LLMConfig(model="m", base_url="x", api_key="k", transport=t),
                      context_budget=None)
    ctx = AgentContext(run_id="r", user_id="u")
    stats = RunStats()
    messages = _three_big_exchanges()
    events = [e async for e in rt.run(ctx, messages, [], stats=stats)]
    assert stats.status == "failed" and len(t.calls) == 2
    trimmed = next(e for e in events if e["type"] == "context_trimmed")
    assert trimmed["sent_tokens"] is None and trimmed["limit_tokens"] is None
    assert _chars(t.calls[1]) < _chars(t.calls[0])
    assert any(e["type"] == "error" for e in events)


async def test_context_window_rejection_recovers_on_the_stream_path():
    t = _Rejects("prompt is too long: 7600 tokens > 8000 maximum")
    rt = AgentRuntime(ToolRegistry(),
                      LLMConfig(model="m", base_url="x", api_key="k", transport=t,
                                stream=True),
                      context_budget=None)
    ctx = AgentContext(run_id="r", user_id="u")
    stats = RunStats()
    events = [e async for e in rt.run(ctx, _three_big_exchanges(), [], stats=stats)]
    assert stats.status == "done" and len(t.calls) == 2
    assert any(e["type"] == "context_trimmed" for e in events)


async def test_unrelated_400_sheds_no_context():
    """与窗口无关的 400（未知参数、坏消息）不得为此丢上下文：照旧一次即败。"""
    t = _Rejects("unknown parameter: seed")
    rt = AgentRuntime(ToolRegistry(),
                      LLMConfig(model="m", base_url="x", api_key="k", transport=t),
                      context_budget=None)
    ctx = AgentContext(run_id="r", user_id="u")
    stats = RunStats()
    events = [e async for e in rt.run(ctx, _three_big_exchanges(), [], stats=stats)]
    assert stats.status == "failed" and len(t.calls) == 1
    assert not any(e["type"] == "context_trimmed" for e in events)


def test_context_overflow_is_recognized_by_its_words_and_numbers():
    from lithe.runtime.loop import _context_overflow

    def exc(body, status=400):
        return httpx.HTTPStatusError("HTTP 400", request=httpx.Request("POST", "https://g"),
                                     response=_overflow_response(body, status))

    # Anthropic names both numbers, the sent one first
    assert _context_overflow(exc("prompt is too long: 213456 tokens > 200000 maximum")) \
        == (213456, 200000)
    # OpenAI chat-completions: the limit first, the sent count after
    assert _context_overflow(exc("This model's maximum context length is 128000 tokens. "
                                 "However, your messages resulted in 130000 tokens")) \
        == (130000, 128000)
    # a shape without digits still counts, with no numbers to size the trim
    assert _context_overflow(exc("Your input exceeds the context window of this model.")) \
        == (None, None)
    assert _context_overflow(exc("max_tokens: 64001 > 64000, which is the maximum "
                                 "allowed number of output tokens")) is None
    assert _context_overflow(exc("prompt is too long: 10 tokens > 9 maximum", status=500)) is None


# --- one bound on a tool result: entering the context, and again on replay -------


async def test_huge_tool_result_is_bounded_in_context_and_in_the_record():
    """A 120k-char tool result enters the context — and the store — at
    DEFAULT_TOOL_RESULT_CAP, head + tail. Replay applies the same bound, so
    what a turn replays is exactly what the previous turn sent, whatever
    the tool (no bundled or foreign tool needs its own ceiling for the
    prompt cache's sake); the record equals the message."""
    from lithe.memory import DEFAULT_TOOL_RESULT_CAP, replay_messages

    from _fakes import Sink

    async def huge(ctx, args):
        return ToolResult(True, "big", "A" * 60_000 + "MIDDLE" + "B" * 60_000)

    reg = ToolRegistry()
    reg.register(ToolSpec("huge", "h", category=ToolCategory.READ), huge)
    sink = Sink()
    rt = AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k",
                       transport=FakeTransport([resp(tool_calls=[tc("huge", {}, "c1")]),
                                                resp("done")])),
        sinks=[sink], context_budget=None)
    messages = [{"role": "user", "content": "hi"}]
    events = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                       messages, reg.specs_for_mode())]
    assert events[-1]["type"] in ("assistant", "usage")
    sent = next(m for m in messages if m.get("role") == "tool")["content"]
    assert len(sent) <= DEFAULT_TOOL_RESULT_CAP + 60
    assert "MIDDLE" not in sent
    assert sent.startswith("A" * 50) and sent.endswith("B" * 50)
    recorded = next(r for r in sink.records if r.get("role") == "tool")["content"]
    assert recorded == sent
    replayed = replay_messages([
        {"role": "assistant", "content": "",
         "tool_calls": [{"id": "c1", "type": "function",
                         "function": {"name": "huge", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": recorded},
    ])[1]["content"]
    assert replayed == sent
