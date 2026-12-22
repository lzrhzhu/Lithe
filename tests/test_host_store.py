"""Round-2 bundles: storage (JsonlRunStore), host adapter (AgentHost/undo_run/
DictToolAdapter/assemble_messages), and the new memory transforms
(window_with_recap / run_timeline). The LLM is mocked; stores use tmp_path —
nothing touches real data."""
from __future__ import annotations

import json

import pytest

from lithe import (
    AgentContext, EventType, LLMConfig, ToolCategory, ToolRegistry, ToolResult,
    ToolSpec, run_timeline, window_with_recap,
)
from lithe.bundles import (
    AgentHost, DictToolAdapter, JsonlRunStore, StoredMessage,
    assemble_messages, undo_run,
)


def _tc(name, args, cid="c1"):
    return {"id": cid, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def _chat_transport(responses):
    """Fake transport yielding chat-shaped responses, parsed to transport shape."""
    it = iter(list(responses))

    class _T:
        async def complete(self, client, **kw):
            data = next(it)
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            return {"content": msg.get("content") or "",
                    "tool_calls": msg.get("tool_calls") or [], "usage": {}}
    return _T()


class _BoomTransport:
    async def complete(self, client, **kw):
        raise RuntimeError("boom")


# --------------------------------------------------------------------------- #
# JsonlRunStore
# --------------------------------------------------------------------------- #
def test_jsonl_store_run_message_action_roundtrip(tmp_path):
    s = JsonlRunStore(tmp_path)
    s.create_run("r1", "u1", "do task", conversation_id=5, model="m")
    s.add_message(StoredMessage(role="user", content="hi", run_id="r1", user_id="u1"))
    s.add_message(StoredMessage(role="assistant", content="hello", run_id="r1",
                                user_id="u1", tool_calls=[{"id": "c1"}]))
    aid = s.log_action("r1", "u1", "file_write", "a.txt", None, "data",
                       status="applied")
    s.finish_run("r1", "done", 2, 0.001, "hello")

    run = s.get_run("r1", "u1")
    assert run.status == "done" and run.final == "hello"
    assert run.steps == 2 and run.cost == 0.001 and run.conversation_id == 5

    msgs = s.messages_for_run("r1", "u1")
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["tool_calls"] == [{"id": "c1"}]

    acts = s.list_actions("r1", "u1")
    assert len(acts) == 1 and acts[0].kind == "file_write"

    s.set_action_status(aid, "u1", "reverted")
    assert s.get_action(aid, "u1").status == "reverted"
    assert s.list_actions("r1", "u1", status_in=("applied",)) == []


def test_jsonl_store_multi_user_isolation(tmp_path):
    s = JsonlRunStore(tmp_path)
    s.create_run("r1", "u1", "t")
    s.log_action("r1", "u1", "file_write", "a", None, "x")
    assert s.get_run("r1", "u2") is None
    assert s.list_actions("r1", "u2") == []
    assert s.messages_for_run("r1", "u2") == []


def test_jsonl_store_conversations(tmp_path):
    s = JsonlRunStore(tmp_path)
    c = s.create_conversation("u1", "t1")
    assert s.get_conversation(c["id"], "u1")["title"] == "t1"
    s.rename_conversation(c["id"], "u1", "t2")
    assert s.get_conversation(c["id"], "u1")["title"] == "t2"
    other = s.create_conversation("u2", "other")
    assert s.get_conversation(other["id"], "u1") is None  # cross-user hidden
    assert len(s.list_conversations("u1")) == 1
    assert s.delete_conversation(c["id"], "u1") == 1
    assert s.get_conversation(c["id"], "u1") is None
    assert s.list_conversations("u1") == []


def test_jsonl_store_blob_spillover(tmp_path):
    s = JsonlRunStore(tmp_path)
    payload = b"x" * 100
    ref = s.spill(payload)
    assert ref.startswith("sha256:") and s.load(ref) == payload
    assert s.spill(payload) == ref  # content-addressed: idempotent


# --------------------------------------------------------------------------- #
# AgentHost end-to-end (mocked LLM)
# --------------------------------------------------------------------------- #
def _registry(state):
    reg = ToolRegistry()

    async def write(ctx, args):
        state[args["path"]] = args["content"]
        return ToolResult(True, "wrote", f"wrote {args['path']}",
                          ui=[{"type": "file_change", "path": args["path"]}])

    async def read(ctx, args):
        return ToolResult(True, "read", state.get(args["path"], ""))

    reg.register(ToolSpec("write", "w", category=ToolCategory.WRITE), write,
                 reverter=lambda a, c: state.pop(a.target, None))
    reg.register(ToolSpec("read", "r", category=ToolCategory.READ), read)
    return reg


async def test_host_run_envelope_persistence_replay(tmp_path, monkeypatch):
    state: dict = {}
    store = JsonlRunStore(tmp_path)
    transport = _chat_transport([
        {"choices": [{"message": {"content": "",
                                  "tool_calls": [_tc("write", {"path": "a.txt", "content": "hi"})]}}]},
        {"choices": [{"message": {"content": "done"}}]},
    ])
    host = AgentHost(_registry(state),
                     LLMConfig(model="m", base_url="x", api_key="k", transport=transport),
                     store,
                     build_system_prompt=lambda ctx, mode, anchor: "SYS",
                     max_steps=5)

    ctx = AgentContext(run_id="r1", user_id="u1")
    stats: dict = {}
    events = [e async for e in host.run(ctx, "write a.txt=hi",
                                        history=[{"role": "user", "content": "prev"},
                                                 {"role": "assistant", "content": "ok"}],
                                        stats=stats)]

    assert events[0]["type"] == EventType.RUN_START
    assert events[-1]["type"] == EventType.DONE
    assert events[-1]["status"] == "done"
    # the host envelope reports the run's wall-clock length (frontends show
    # "how long did this turn take" straight off the done event)
    assert isinstance(events[-1]["duration_s"], float)
    assert events[-1]["duration_s"] >= 0
    assert stats["duration_s"] == events[-1]["duration_s"]
    assert state == {"a.txt": "hi"}
    assert stats["status"] == "done" and stats["final_text"] == "done"

    msgs = store.messages_for_run("r1", "u1")
    assert [m["role"] for m in msgs] == ["user", "assistant", "tool", "assistant"]
    run = store.get_run("r1", "u1")
    assert run.status == "done" and run.final == "done"

    # the recorded assistant tool_call round-trips through kernel replay
    from lithe import replay_messages
    replayed = replay_messages(msgs[1:])
    assert replayed[-1] == {"role": "assistant", "content": "done"}
    assert replayed[0]["tool_calls"][0]["id"] == "c1"


async def test_host_without_a_step_cap_reports_it_and_runs_past_35(tmp_path):
    """宿主的 ``max_steps=None`` 是不限步：信封里报的是 ``None``（不是一个到不了的
    数），40 步的一轮由模型的回答结束，而不是强制收尾。"""
    store = JsonlRunStore(tmp_path)
    rounds = 40
    transport = _chat_transport(
        [{"choices": [{"message": {"content": "",
                                   "tool_calls": [_tc("read", {"path": "a.txt"}, f"r{i}")]}}]}
         for i in range(rounds)]
        + [{"choices": [{"message": {"content": "done"}}]}])
    host = AgentHost(_registry({}),
                     LLMConfig(model="m", base_url="x", api_key="k",
                               transport=transport),
                     store, max_steps=None)
    events = [e async for e in host.run(AgentContext(run_id="r1", user_id="u1"), "go")]
    assert events[0]["type"] == EventType.RUN_START
    assert events[0]["max_steps"] is None
    done = events[-1]
    assert done["type"] == EventType.DONE
    assert done["status"] == "done" and done["steps"] == rounds + 1
    assert store.get_run("r1", "u1").status == "done"


async def test_done_event_names_the_budget_that_cut(tmp_path, monkeypatch):
    """哪一种预算截断的 run，``done`` 事件和 stats 字典说出来（``budget``）：
    宿主据此提示该提高成本、token 还是时间预算。"""
    from _fakes import Clock, ClockTransport

    class _Spending:
        """每个模型调用报 60 token，并总要再调一次工具。"""

        def __init__(self):
            self.calls = 0

        async def complete(self, client, **kw):
            self.calls += 1
            if self.calls <= 3:
                return {"content": "", "usage": {"total_tokens": 60},
                        "tool_calls": [_tc("read", {"path": "a.txt"}, f"r{self.calls}")]}
            return {"content": "never reached", "usage": {}}

    def host_for(transport, dirname, **budgets):
        return AgentHost(_registry({}),
                         LLMConfig(model="m", base_url="x", api_key="k",
                                   transport=transport),
                         JsonlRunStore(tmp_path / dirname), **budgets)

    transport = _Spending()
    stats: dict = {}
    events = [e async for e in host_for(transport, "tokens",
                                         max_total_tokens=100).run(
        AgentContext(run_id="r1", user_id="u1"), "go", stats=stats)]
    assert events[-1]["status"] == "budget_exceeded"
    assert events[-1]["budget"] == "tokens" and stats["budget"] == "tokens"
    assert transport.calls == 2

    clock = Clock()
    monkeypatch.setattr("lithe.runtime.loop.time", clock)
    transport = ClockTransport(
        clock, 40.0,
        [{"tool_calls": [_tc("read", {"path": "a.txt"}, f"r{i}")]} for i in range(3)]
        + [{"content": "never reached"}])
    stats = {}
    events = [e async for e in host_for(transport, "duration",
                                         max_duration=100.0).run(
        AgentContext(run_id="r2", user_id="u1"), "go", stats=stats)]
    assert events[-1]["status"] == "budget_exceeded"
    assert events[-1]["budget"] == "duration" and stats["budget"] == "duration"
    assert len(transport.calls) == 3


async def test_host_run_error_funneled(tmp_path, monkeypatch):
    store = JsonlRunStore(tmp_path)
    host = AgentHost(_registry({}),
                     LLMConfig(model="m", base_url="x", api_key="k",
                               transport=_BoomTransport()), store,
                     max_steps=3)

    events = [e async for e in host.run(AgentContext(run_id="r9", user_id="u1"), "go")]
    assert any(e["type"] == EventType.ERROR for e in events)
    assert events[-1]["type"] == EventType.DONE and events[-1]["status"] == "failed"
    assert store.get_run("r9", "u1").status == "failed"
    # the diagnostic persists on the run row and rides the done event, so a
    # post-mortem (or a later session reading the store) can say why
    assert store.get_run("r9", "u1").error == "RuntimeError: boom"
    assert events[-1].get("error") == "RuntimeError: boom"
    assert "boom" in [e for e in events if e["type"] == EventType.ERROR][-1]["message"]


async def test_host_run_abandoned_midstream_closes_run(tmp_path):
    """消费方中途断开（GeneratorExit/CancelledError 是 BaseException，
    旧实现绕过 except Exception）：run 不得永远停在 running——以
    abandoned 收尾、stats 同步更新，取消照常传播。"""
    store = JsonlRunStore(tmp_path)
    host = AgentHost(_registry({}),
                     LLMConfig(model="m", base_url="x", api_key="k",
                               transport=_chat_transport([])),
                     store)
    ctx = AgentContext(run_id="r20", user_id="u1")
    stats: dict = {}
    gen = host.run(ctx, "go", stats=stats)
    async for _ev in gen:
        break  # consumer disconnects right after run_start
    await gen.aclose()
    run = store.get_run("r20", "u1")
    assert run.status == "abandoned"
    assert stats["status"] == "abandoned"
    # user turn 在断开前已记录
    assert [m["role"] for m in store.messages_for_run("r20", "u1")] == ["user"]


async def test_done_event_carries_usage_breakdown(tmp_path):
    """DONE 事件带 token/上下文明细，host 前端可直接渲染用量。"""
    store = JsonlRunStore(tmp_path)

    class _UsageTransport:
        async def complete(self, client, **kw):
            return {"content": "done", "tool_calls": [],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 30,
                              "total_tokens": 150, "cost": 0.001}}

    host = AgentHost(_registry({}),
                     LLMConfig(model="m", base_url="x", api_key="k",
                               context_window=1000,
                               transport=_UsageTransport()), store)
    events = [e async for e in host.run(AgentContext(run_id="r10", user_id="u1"), "go")]
    done = events[-1]
    assert done["type"] == EventType.DONE
    assert done["prompt_tokens"] == 120 and done["completion_tokens"] == 30
    assert done["tokens"] == 150 and done["cost"] == 0.001
    assert done["context_tokens"] == 120 and done["context_window"] == 1000
    assert done["context_percent"] == 12.0
    # 运行中的 usage 事件也被转发，前端可实时显示
    assert any(e["type"] == "usage" for e in events)


async def test_host_extra_sinks_attached_to_run(tmp_path):
    """AgentHost(sinks=[...])：额外 sink（指标/动作捕获）随每个 run 挂载。"""
    store = JsonlRunStore(tmp_path)
    captured: list[dict] = []

    class _Capture:
        async def on_event(self, ctx, ev):
            captured.append(ev)

        async def on_record(self, ctx, record):
            pass

    class _Ok:
        async def complete(self, client, **kw):
            return {"content": "done", "tool_calls": [], "usage": {}}

    host = AgentHost(_registry({}),
                     LLMConfig(model="m", base_url="x", api_key="k",
                               transport=_Ok()), store, sinks=[_Capture()])
    events = [e async for e in host.run(AgentContext(run_id="r11", user_id="u1"), "go")]
    assert events[-1]["type"] == EventType.DONE
    # host 级 sink 看到完整生命周期：run_start … done
    assert [e["type"] for e in captured] == ["run_start", "step", "assistant",
                                             "usage", "done"]


# --------------------------------------------------------------------------- #
# undo_run
# --------------------------------------------------------------------------- #
async def test_undo_run_reverts_and_marks(tmp_path):
    store = JsonlRunStore(tmp_path)
    state = {"a.txt": "hi"}
    reg = ToolRegistry()

    async def noop(ctx, args):
        return ToolResult(True, "ok", "ok")

    reg.register(ToolSpec("noop", "n"), noop)
    host = AgentHost(reg, LLMConfig(model="m", base_url="x", api_key="k"), store)

    def rev_file(action, ctx):
        state.pop(action.target, None)

    store.create_run("r1", "u1", "t")
    store.log_action("r1", "u1", "file_write", "a.txt", None, "hi", status="applied")

    report = await undo_run(host, "r1", "u1", reverters={"file_write": rev_file})
    assert report.reverted == 1 and report.ok is True
    assert "a.txt" not in state
    assert store.list_actions("r1", "u1", status_in=("applied",)) == []  # marked reverted


async def test_undo_run_passes_extra_to_reverter_context(tmp_path):
    """A reverter reading a host field (e.g. workspace_for(ctx) needing
    thesis_id) must not KeyError — undo_run has to seed ctx.extra."""
    store = JsonlRunStore(tmp_path)
    seen: dict = {}
    reg = ToolRegistry()

    async def noop(ctx, args):
        return ToolResult(True, "ok", "ok")

    reg.register(ToolSpec("noop", "n"), noop)
    host = AgentHost(reg, LLMConfig(model="m", base_url="x", api_key="k"), store)

    def rev_file(action, ctx):
        seen["root"] = f"/data/{ctx['thesis_id']}"

    store.create_run("r2", "u1", "t")
    store.log_action("r2", "u1", "file_write", "a.txt", None, "hi", status="applied")

    report = await undo_run(host, "r2", "u1",
                      reverters={"file_write": rev_file},
                      extra={"thesis_id": "T9"})
    assert report.reverted == 1 and seen["root"] == "/data/T9"


def test_action_ids_increment_without_rescan(tmp_path):
    """id 计数器进程内递增；跨 store 实例继续（首个写时从文件播种）。"""
    store = JsonlRunStore(tmp_path)
    ids = [store.log_action("r", "u", "k", "t", None, None)
           for _ in range(50)]
    assert ids == list(range(1, 51)), "连续且无重复"

    reopened = JsonlRunStore(tmp_path)
    assert reopened.log_action("r", "u", "k", "t2", None, None) == 51
    assert len(store.list_actions("r", "u")) == 51

    conv_ids = [store.create_conversation("u", f"c{i}")["id"] for i in range(3)]
    assert conv_ids == [1, 2, 3]
    assert JsonlRunStore(tmp_path).create_conversation("u", "d")["id"] == 4


def test_large_action_values_spill_to_blobs(tmp_path):
    """old/new 超阈值外溢为内容寻址 blob；读侧透明还原，actions 文件保持小。"""
    store = JsonlRunStore(tmp_path, spill_threshold=1024)
    big_old = "x" * 20000
    big_new = "y" * 20000
    store.create_run("r3", "u1", "t")
    store.log_action("r3", "u1", "file_write", "big.txt", big_old, big_new)

    # 行本身不含 20KB 内容，只有 blob ref
    raw = (tmp_path / "actions.jsonl").read_text(encoding="utf-8")
    assert len(raw) < 2000 and "blob:sha256:" in raw
    assert len(list((tmp_path / "blobs").iterdir())) == 2

    # 读侧透明还原为完整内容（undo reverter 直接可用）
    actions = store.list_actions("r3", "u1")
    assert actions[0].old_value == big_old and actions[0].new_value == big_new

    # 小值不外溢
    store.log_action("r3", "u1", "file_write", "s.txt", "a", "b")
    assert "blob:" not in (tmp_path / "actions.jsonl").read_text().splitlines()[-1]


def test_spill_disabled_with_zero_threshold(tmp_path):
    store = JsonlRunStore(tmp_path, spill_threshold=0)
    store.create_run("r4", "u1", "t")
    store.log_action("r4", "u1", "file_write", "big.txt", "z" * 5000, "w" * 5000)
    raw = (tmp_path / "actions.jsonl").read_text(encoding="utf-8")
    assert "z" * 100 in raw, "禁用外溢时值原样落盘"


# --------------------------------------------------------------------------- #
# DictToolAdapter
# --------------------------------------------------------------------------- #
async def test_dict_tool_adapter_bridges_ctx_and_result():
    seen: dict = {}

    async def greet(ctx, args):
        seen.update(ctx)
        return {"ok": True, "summary": "greet", "content": f"hi {ctx['student_id']}"}

    specs = [{"type": "function",
              "function": {"name": "greet", "description": "g",
                           "parameters": {"type": "object", "properties": {}}}}]
    reg = DictToolAdapter(specs, {"greet": greet})

    res = await reg.dispatch("greet", {"x": 1},
                             AgentContext(run_id="r1", user_id="u42",
                                          extra={"thesis_id": 7}))
    assert res.ok and res.content == "hi u42"
    assert seen["student_id"] == "u42" and seen["user_id"] == "u42"
    assert seen["thesis_id"] == 7 and seen["run_id"] == "r1"
    # default classification is read-only → visible in anchored mode
    assert {s["function"]["name"] for s in reg.specs_for_mode("anchored")} == {"greet"}


# --------------------------------------------------------------------------- #
# assemble_messages
# --------------------------------------------------------------------------- #
def test_assemble_messages_reconciles_history():
    msgs = assemble_messages(
        "SYS",
        [{"role": "user", "content": "q"},
         {"role": "assistant", "content": "",
          "tool_calls": [{"id": "c1", "function": {"name": "f", "arguments": "{}"}}]},
         {"role": "tool", "tool_call_id": "c1", "content": "r"},
         {"role": "assistant", "content": "   "}],  # empty -> dropped
        "task")
    roles = [m["role"] for m in msgs]
    assert roles == ["system", "user", "assistant", "tool", "user"]
    assert msgs[0] == {"role": "system", "content": "SYS"}
    assert msgs[-1] == {"role": "user", "content": "task"}
    assert msgs[2]["tool_calls"][0]["id"] == "c1"


def test_assemble_messages_drops_orphan_tool_calls():
    """取消留下的孤儿 tool_call（无 tool 结果）与无主 tool 结果都不得进入
    下一次请求——否则 chat API 会 400 拒绝整个 payload。"""
    orphan_call = [{"id": "c9", "function": {"name": "f", "arguments": "{}"}}]
    msgs = assemble_messages(
        None,
        [{"role": "user", "content": "q"},
         {"role": "assistant", "content": "", "tool_calls": orphan_call},
         # run cancelled here: no tool result for c9
         {"role": "assistant", "content": "partial answer"},
         {"role": "tool", "tool_call_id": "ghost", "content": "r"}],
        "task")
    roles = [m["role"] for m in msgs]
    assert roles == ["user", "assistant", "user"]
    assert "tool_calls" not in msgs[1]
    assert all(m["role"] != "tool" for m in msgs)


def test_assemble_messages_keeps_answered_calls_only():
    calls = [{"id": "a", "function": {"name": "f", "arguments": "{}"}},
             {"id": "b", "function": {"name": "g", "arguments": "{}"}}]
    msgs = assemble_messages(
        None,
        [{"role": "user", "content": "q"},
         {"role": "assistant", "content": "", "tool_calls": calls},
         {"role": "tool", "tool_call_id": "a", "content": "ra"}],
        # b never got its result (cancelled mid-step): only a survives
        "task")
    assert msgs[1]["tool_calls"] == [calls[0]]
    assert msgs[2] == {"role": "tool", "tool_call_id": "a", "content": "ra"}


# --------------------------------------------------------------------------- #
# window_with_recap
# --------------------------------------------------------------------------- #
def test_window_with_recap_summarizes_older():
    run_rows = [{"run_id": "r1", "task": "t1", "final": "a1", "status": "done"},
                {"run_id": "r2", "task": "t2", "final": "a2", "status": "done"}]
    recent = [{"role": "user", "content": "t2"},
              {"role": "assistant", "content": "a2"}]
    older_acts = [{"run_id": "r1", "kind": "file_write", "target": "a.md",
                   "status": "applied"}]

    out = window_with_recap(run_rows, recent, older_acts,
                            label_fn=lambda a: f"写入 {a['target']}", limit=1)
    assert out[0]["role"] == "assistant" and "写入 a.md" in out[0]["content"]
    assert out[-1] == {"role": "assistant", "content": "a2"}


def test_window_with_recap_no_older_no_recap():
    out = window_with_recap([{"run_id": "r1", "task": "t", "final": "a", "status": "done"}],
                            [{"role": "user", "content": "t"}], [],
                            label_fn=lambda a: None, limit=12)
    assert out == [{"role": "user", "content": "t"}]


# --------------------------------------------------------------------------- #
# run_timeline
# --------------------------------------------------------------------------- #
def _file_hooks():
    return ({"write_file": "file"},
            lambda a: "file" if a["kind"].startswith("file") else None,
            lambda a: [{"type": "file_change", "path": a["target"]}])


def test_run_timeline_meta_ui_replayed_and_action_discarded():
    run = {"task": "t"}
    messages = [
        {"role": "assistant", "content": "",
         "tool_calls": '[{"id":"c1","function":{"name":"write_file","arguments":"{\\"path\\":\\"a\\"}"}}]'},
        {"role": "tool", "tool_call_id": "c1", "tool_name": "write_file",
         "content": "ok", "meta": {"ok": True, "summary": "wrote",
                                   "ui": [{"type": "file_change", "path": "a"}]}},
        {"role": "assistant", "content": "done"},
    ]
    actions = [{"id": 1, "kind": "file_write", "target": "a", "status": "applied"}]
    tc, ac_cat, ac_ev = _file_hooks()
    evs = run_timeline(run, messages, actions, tool_category=tc,
                       action_category=ac_cat, action_events_fn=ac_ev)
    types = [e["type"] for e in evs]
    assert types[0] == "user"
    assert "tool_call" in types and "tool_result" in types
    # meta.ui replayed verbatim; the matched action is discarded -> exactly one
    assert sum(1 for e in evs if e["type"] == "file_change") == 1
    assert evs[-1] == {"type": "assistant", "text": "done"}


def test_run_timeline_legacy_rebuild_from_actions():
    run = {"task": "t"}
    messages = [
        {"role": "assistant", "content": "",
         "tool_calls": '[{"id":"c1","function":{"name":"write_file","arguments":"{}"}}]'},
        {"role": "tool", "tool_call_id": "c1", "tool_name": "write_file",
         "content": "ok", "meta": {"ok": True}},
    ]
    actions = [{"id": 1, "kind": "file_write", "target": "a", "status": "applied"}]
    tc, ac_cat, ac_ev = _file_hooks()
    evs = run_timeline(run, messages, actions, tool_category=tc,
                       action_category=ac_cat, action_events_fn=ac_ev)
    # no meta.ui → side-effect rebuilt from actions and matched to the tool call
    assert sum(1 for e in evs if e.get("type") == "file_change") == 1
    assert any(e["type"] == "tool_result" for e in evs)


def test_run_timeline_unmatched_action_flushes_at_end():
    run = {"task": "t"}
    messages = [{"role": "assistant", "content": "hi"}]  # no tool call at all
    actions = [{"id": 1, "kind": "file_write", "target": "a", "status": "applied"}]
    tc, ac_cat, ac_ev = _file_hooks()
    evs = run_timeline(run, messages, actions, tool_category=tc,
                       action_category=ac_cat, action_events_fn=ac_ev)
    assert evs[-1] == {"type": "file_change", "path": "a"}  # flushed, not lost


# -- undo_run default reverters (registry revert_kind) ---------------------------

async def test_undo_run_default_reverters_revert_file_writes(tmp_path):
    """零配置路径：register_file_tools 注册的 reverter 现在以 action 的 kind
    （file_write/file_edit）为键挂在 registry 上，undo_run 不传 reverters=
    也能真正回滚——旧实现默认表按工具名 keyed，静默空转还报 ok=True。"""
    from lithe.bundles.workspace import Workspace, register_file_tools

    store = JsonlRunStore(tmp_path)
    reg = ToolRegistry()
    ws = Workspace(tmp_path / "ws")
    register_file_tools(reg, lambda ctx: ws)

    transport = _chat_transport([
        {"choices": [{"message": {"content": "",
                                  "tool_calls": [_tc("write_file",
                                                     {"path": "a.txt",
                                                      "content": "hi"})]}}]},
        {"choices": [{"message": {"content": "done"}}]},
    ])
    host = AgentHost(reg,
                     LLMConfig(model="m", base_url="x", api_key="k",
                               transport=transport),
                     store, max_steps=5)
    events = [e async for e in host.run(AgentContext(run_id="r1", user_id="u1"),
                                        "write a.txt")]
    assert events[-1]["type"] == EventType.DONE
    assert (tmp_path / "ws" / "a.txt").read_text(encoding="utf-8") == "hi"

    report = await undo_run(host, "r1", "u1")  # 不传 reverters=
    assert report.reverted == 1 and report.ok is True
    assert not (tmp_path / "ws" / "a.txt").exists()


async def test_host_persists_reasoning_items_for_replay(tmp_path):
    """StoreSink used to drop an assistant turn's reasoning items on the
    floor, so LLMConfig.reasoning_scope="conversation" had nothing to
    replay from a store. The row carries them verbatim — signature included,
    the part a replay must round-trip exactly."""
    from lithe import replay_messages

    think = [{"type": "thinking", "thinking": "先查配置", "signature": "sig-1"}]

    class _T:
        async def complete(self, client, **kw):
            return {"content": "想好了", "tool_calls": [], "reasoning": think, "usage": {}}

    store = JsonlRunStore(tmp_path)
    host = AgentHost(ToolRegistry(),
                     LLMConfig(model="m", base_url="x", api_key="k", transport=_T()),
                     store)
    events = [e async for e in host.run(AgentContext(run_id="r1", user_id="u1"), "想一想")]
    assert events[-1]["type"] == EventType.DONE

    rows = store.messages_for_run("r1", "u1")
    asst = next(r for r in rows if r["role"] == "assistant")
    assert asst["reasoning"] == think
    assert replay_messages(rows)[-1]["reasoning"] == think
    # a reasoning-less turn adds no key: its row is what it always was
    store.create_run("r2", "u1", "t")
    store.add_message(StoredMessage(role="assistant", content="plain",
                                    run_id="r2", user_id="u1"))
    assert "reasoning" not in store.messages_for_run("r2", "u1")[0]


async def test_host_persists_the_reasoning_source_tag(tmp_path):
    """A chat-shaped reasoning item's ``source`` is what tells a frontend
    whether the chain may be replayed on the next request. It is an extra
    key on the item, so it has to survive the store AND the replay
    validation (``memory._parse_reasoning`` keeps the keys it does not
    know) — a tag lost in storage turns every replayed turn into
    "display-only, never replayable"."""
    from lithe import replay_messages

    item = [{"type": "reasoning", "thinking": "先想", "source": "reasoning_content"}]

    class _T:
        async def complete(self, client, **kw):
            return {"content": "答", "tool_calls": [], "reasoning": item, "usage": {}}

    store = JsonlRunStore(tmp_path)
    host = AgentHost(ToolRegistry(),
                     LLMConfig(model="m", base_url="x", api_key="k", transport=_T()),
                     store)
    events = [e async for e in host.run(AgentContext(run_id="r1", user_id="u1"), "想一想")]
    assert events[-1]["type"] == EventType.DONE

    rows = store.messages_for_run("r1", "u1")
    asst = next(r for r in rows if r["role"] == "assistant")
    assert asst["reasoning"] == item
    replayed = replay_messages(rows)[-1]
    assert replayed["reasoning"] == item
    # the stored form is the same JSON either way (one column or a parsed list)
    assert replay_messages([{**asst, "reasoning": json.dumps(item)}])[-1][
        "reasoning"] == item


# -- prompt-builder failures funnel into the error envelope ----------------------

async def test_host_prompt_builder_failure_closes_run_failed(tmp_path):
    """run_start 之后、runtime 之前的崩溃（host prompt builder 抛错/盘满）
    必须走错误漏斗：error 事件 + run 落盘 failed，而不是把裸异常抛出
    生成器、run 永远卡在 running。"""
    store = JsonlRunStore(tmp_path)

    def bad_prompt(ctx, mode, anchor):
        raise RuntimeError("host prompt bug")

    host = AgentHost(_registry({}),
                     LLMConfig(model="m", base_url="x", api_key="k"),
                     store, build_system_prompt=bad_prompt, max_steps=3)
    events = [e async for e in host.run(AgentContext(run_id="r5", user_id="u1"),
                                        "go")]
    assert any(e["type"] == EventType.ERROR for e in events)
    assert events[-1]["type"] == EventType.DONE and events[-1]["status"] == "failed"
    assert store.get_run("r5", "u1").status == "failed"


def test_assemble_messages_tolerates_multimodal_history():
    """list 形态的 content（多模态块）不能让 assemble_messages 崩——
    之前的 (content or "").strip() 对 list 会 AttributeError。"""
    hist = [
        {"role": "user", "content": [{"type": "text", "text": "看看这张图"}]},
        {"role": "assistant", "content": [
            {"type": "text", "text": "看到了"}]},
        {"role": "user", "content": "继续"},
    ]
    msgs = assemble_messages("SYS", hist, "next task")
    assert msgs[0] == {"role": "system", "content": "SYS"}
    assert msgs[1]["content"] == hist[0]["content"]  # 原样转发
    assert msgs[-1] == {"role": "user", "content": "next task"}


# -- run ids are globally unique -------------------------------------------------

def test_create_run_rejects_duplicate_run_id(tmp_path):
    """重复 run_id 会让 fold 合成 chimera、list_runs 重复列出，且
    run_final 不带 user_id 时跨用户互写终态——写入侧直接拒绝。"""
    s = JsonlRunStore(tmp_path)
    s.create_run("r1", "u1", "t")
    with pytest.raises(ValueError, match="globally unique"):
        s.create_run("r1", "u1", "again")
    with pytest.raises(ValueError, match="globally unique"):
        s.create_run("r1", "u2", "other user same id")
    assert len(s.list_runs("u1")) == 1


def test_legacy_duplicate_run_headers_list_once(tmp_path):
    """旧数据文件里已存在的重复 run 头：fold 去重，list 不再双列。"""
    import json as _json
    with (tmp_path / "runs.jsonl").open("a", encoding="utf-8") as fh:
        for _ in range(2):
            fh.write(_json.dumps({"kind": "run", "run_id": "r1",
                                  "user_id": "u1", "task": "t",
                                  "status": "running"}) + "\n")
    s2 = JsonlRunStore(tmp_path)
    assert len(s2.list_runs("u1")) == 1


# -- blob refs are validated, not traversed --------------------------------------

def test_blob_load_rejects_forged_refs(tmp_path):
    s = JsonlRunStore(tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("HOST SECRET", encoding="utf-8")
    with pytest.raises(ValueError):
        s.load("sha256:../../secret.txt")
    with pytest.raises(ValueError):
        s.load("sha256:../..%2fsecret")
    # a tool-supplied literal that merely looks like a ref is surfaced
    # verbatim, never rehydrated into file bytes
    forged = "blob:sha256:../../secret.txt"
    s.log_action("r1", "u1", "file_write", "a.txt", forged, "new",
                 status="applied")
    rows = s.list_actions("r1", "u1")
    assert rows[0].old_value == forged
    assert "HOST SECRET" not in str(rows[0].old_value)


# --------------------------------------------------------------------------- #
# store: subagent filter / torn lines / undo mark failures
# --------------------------------------------------------------------------- #

def _store_with_actions(tmp_path):
    from lithe.bundles import JsonlRunStore
    store = JsonlRunStore(tmp_path)
    store.log_action("r", "u", "file_write", "a", None, "1", subagent="w1")
    store.log_action("r", "u", "file_write", "b", None, "2", subagent="w2")
    store.log_action("r", "u", "file_write", "c", None, "3")  # 编排者自身
    return store


def test_list_actions_subagent_filter(tmp_path):
    store = _store_with_actions(tmp_path)
    w1 = store.list_actions("r", "u", subagent="w1")
    assert [a.target for a in w1] == ["a"]
    allr = store.list_actions("r", "u")
    assert [a.target for a in allr] == ["a", "b", "c"]


def test_list_actions_subagent_filter_skips_blob_rehydrate(tmp_path,
                                                            monkeypatch):
    from lithe.bundles import JsonlRunStore
    store = JsonlRunStore(tmp_path)
    big = "v" * (store.spill_threshold + 100)
    store.log_action("r", "u", "k", "a", big, big, subagent="w1")
    store.log_action("r", "u", "k", "b", big, big, subagent="w2")
    unspills = {"n": 0}
    orig = JsonlRunStore._unspill_value

    def counting(self, v):
        if isinstance(v, str) and v.startswith("blob:"):
            unspills["n"] += 1
        return orig(self, v)

    monkeypatch.setattr(JsonlRunStore, "_unspill_value", counting)
    w2 = store.list_actions("r", "u", subagent="w2")
    assert [a.target for a in w2] == ["b"]
    assert unspills["n"] == 2, "只 rehydrate 被选中行的 old/new"


def test_torn_lines_counted_and_logged(tmp_path, caplog):
    store = _store_with_actions(tmp_path)
    with (tmp_path / "actions.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"kind": "action", "id": 99, "broken')  # 撕裂行
    with caplog.at_level("WARNING"):
        acts = store.list_actions("r", "u")
    assert [a.target for a in acts] == ["a", "b", "c"]
    assert store.dropped_lines.get(tmp_path / "actions.jsonl") == 1
    assert any("dropped 1" in r.message for r in caplog.records)


def test_append_after_a_torn_line_terminates_it_first(tmp_path, caplog):
    """The next record used to be glued onto the torn one — both vanished
    from every later read, and those are the undo rows."""
    store = _store_with_actions(tmp_path)
    with (tmp_path / "actions.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"kind": "action", "id": 99, "broken')
    with caplog.at_level("WARNING"):
        store.log_action("r", "u", "k", "after", "old", "new")
    fresh = JsonlRunStore(tmp_path)  # a new process reading the same files
    assert [a.target for a in fresh.list_actions("r", "u")] == ["a", "b", "c", "after"]
    assert any("torn line" in r.message for r in caplog.records)


def test_two_store_instances_never_mint_the_same_id(tmp_path):
    """Two processes on one store (two CLI windows, two app workers) each
    seeded an in-memory counter once and each minted id 5: two actions under
    one id, one of them lost to undo."""
    a = JsonlRunStore(tmp_path)
    b = JsonlRunStore(tmp_path)
    a.create_run("r", "u", "t")
    b.create_run("r2", "u", "t")
    ids = [a.log_action("r", "u", "k", f"a{i}", "old", "new") for i in range(3)]
    ids += [b.log_action("r2", "u", "k", f"b{i}", "old", "new") for i in range(3)]
    ids += [a.log_action("r", "u", "k", "a9", "old", "new")]
    assert len(set(ids)) == len(ids) == 7
    fresh = JsonlRunStore(tmp_path)
    assert sorted(x.id for x in fresh.list_actions("r", "u")
                  + fresh.list_actions("r2", "u")) == sorted(ids)
    # conversation ids too, and the duplicate-run guard across instances
    assert a.create_conversation("u", "one")["id"] == 1
    assert b.create_conversation("u", "two")["id"] == 2
    with pytest.raises(ValueError, match="globally unique"):
        b.create_run("r", "u", "dup")
    # the lock files do not accumulate
    assert not list(tmp_path.glob("*.lock"))


def test_subagent_empty_string_sentinel_returns_the_orchestrator_rows(tmp_path):
    store = JsonlRunStore(tmp_path)
    store.log_action("r", "u", "k", "own", "old", "new")
    store.log_action("r", "u", "k", "delegated", "old", "new", subagent="w:1")
    assert [a.target for a in store.list_actions("r", "u", subagent="")] == ["own"]
    assert [a.target for a in store.list_actions("r", "u", subagent="w:1")] == ["delegated"]


def test_run_scoped_reads_skip_other_runs_blobs(tmp_path, monkeypatch):
    store = JsonlRunStore(tmp_path)
    big = "v" * (store.spill_threshold + 100)
    for run in ("r1", "r2", "r3"):
        store.log_action(run, "u", "k", run, big, big)
    unspills = {"n": 0}
    orig = JsonlRunStore._unspill_value

    def counting(self, v):
        if isinstance(v, str) and v.startswith("blob:"):
            unspills["n"] += 1
        return orig(self, v)

    monkeypatch.setattr(JsonlRunStore, "_unspill_value", counting)
    assert [a.target for a in store.list_actions("r2", "u")] == ["r2"]
    assert unspills["n"] == 2
    aid = store.list_actions("r3", "u")[0].id          # +2 → 4
    assert store.get_action(aid, "u").target == "r3"   # +2 → 6, never r1/r2's
    assert unspills["n"] == 6


def test_blob_spill_is_atomic_and_verified(tmp_path):
    store = JsonlRunStore(tmp_path)
    ref = store.spill(b"payload")
    assert store.load(ref) == b"payload"
    assert not list((tmp_path / "blobs").glob("*.tmp"))
    # a truncated file under the digest name must not be served as the value
    path = tmp_path / "blobs" / ref.split(":", 1)[1]
    path.write_bytes(b"pay")
    with pytest.raises(ValueError, match="corrupt"):
        store.load(ref)


async def test_undo_run_reports_status_mark_failure(tmp_path):
    from lithe.bundles import AgentHost, JsonlRunStore
    from lithe.bundles.host import undo_run

    class _FailingMark(JsonlRunStore):
        def set_action_status(self, action_id, user_id, status):
            raise OSError("disk full")

    store = _FailingMark(tmp_path)
    store.create_run("r", "u", "t")
    store.log_action("r", "u", "k", "target", "old", "new")
    reg = ToolRegistry()
    host = AgentHost(reg, LLMConfig(model="m", base_url="x", api_key="k"),
                     store)
    calls = {"n": 0}

    def revert(action, ctx):
        calls["n"] += 1

    report = await undo_run(host, "r", "u", reverters={"k": revert})
    assert calls["n"] == 1, "reverter 本身执行成功"
    assert not report.ok
    assert report.errors and "标记撤销状态失败" in report.errors[0]


async def test_undo_run_guard_holds_back_actions_with_a_reason(tmp_path):
    """Reverters restore blindly; a host that can tell (the file changed since
    the run) holds the action back instead of clobbering the user's edit."""
    from lithe.bundles import AgentHost, JsonlRunStore
    from lithe.bundles.host import undo_run

    store = JsonlRunStore(tmp_path)
    store.create_run("r", "u", "t")
    store.log_action("r", "u", "k", "kept", "old-kept", "new-kept")
    store.log_action("r", "u", "k", "edited", "old-edited", "new-edited")
    host = AgentHost(ToolRegistry(),
                     LLMConfig(model="m", base_url="x", api_key="k"), store)
    reverted: list[str] = []

    def revert(action, ctx):
        reverted.append(action.target)

    report = await undo_run(
        host, "r", "u", reverters={"k": revert},
        guard=lambda a: "edited since the run" if a.target == "edited" else None)
    assert reverted == ["kept"]
    assert report.ok and report.reverted == 1 and report.skipped == 1
    assert report.skipped_reasons == ["k edited：edited since the run"]
    # the held-back row stays revertible: a forced undo still finds it
    assert [a.target for a in store.list_actions(
        "r", "u", status_in=("applied", "approved"))] == ["edited"]


def test_store_fsync_option_roundtrip(tmp_path):
    from lithe.bundles import JsonlRunStore
    store = JsonlRunStore(tmp_path, fsync=True)
    store.create_run("r", "u", "t")
    assert store.get_run("r", "u").task == "t"
