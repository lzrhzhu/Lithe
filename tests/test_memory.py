"""lithe.memory: pure transforms that rebuild model context from stored
turns, with zero storage access. These pin the replay mechanics (tool-call
pairing, orphan reconciliation, head+tail truncation, recap compression)."""
from __future__ import annotations

import json

from lithe import recap_text, replay_messages, run_timeline, truncate_tool_result


# --- truncate_tool_result ---

def test_truncate_short_unchanged():
    assert truncate_tool_result("short") == "short"


def test_truncate_long_bounded_head_and_tail():
    big = "a" * 1000
    out = truncate_tool_result(big, cap=100)
    assert len(out) < len(big)
    head, _, rest = out.partition("\n…[已截断")
    assert "共 1000 字符" in rest
    tail = rest.partition("]…\n")[2]
    assert head and tail and set(head) == set(tail) == {"a"}
    assert len(head) == len(tail)  # halved between head and tail
    # the bound is on the whole result, marker included
    assert len(out) <= 100


def test_truncate_tool_result_is_idempotent():
    """The bound applied twice is the bound applied once. The runtime caps a
    result when it enters the context and replay caps the stored text again
    with the same number; a second cut into the first one's kept head and
    tail made the replayed turn differ from the sent one — which ends the
    prompt-cache prefix at that block."""
    once = truncate_tool_result("a" * 60_000 + "B" + "b" * 60_000)
    assert len(once) <= 40_000
    assert truncate_tool_result(once) == once


def test_truncate_with_a_cap_too_small_keeps_the_marker():
    out = truncate_tool_result("a" * 1000, cap=5)
    assert "已截断" in out and len(out) < 1000


# --- recap_text ---

def test_recap_empty_when_no_older_runs():
    assert recap_text([], {}) == ""


def test_recap_formats_turns():
    older = [{"run_id": "r1", "task": "做什么", "final": "这样", "status": "done"}]
    recap = recap_text(older, {"r1": ["写入文件 a.md"]})
    assert "更早对话回顾" in recap
    assert "用户问：做什么" in recap
    assert "回复摘要：这样" in recap
    assert "所做改动：写入文件 a.md" in recap


def test_recap_marks_failed_turn():
    older = [{"run_id": "r1", "task": "t", "final": "", "status": "failed"}]
    assert "出错未完成" in recap_text(older, {})


# --- replay_messages ---

def test_replay_simple_user_assistant():
    rows = [{"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"}]
    assert replay_messages(rows) == rows


def test_replay_tool_call_paired():
    rows = [
        {"role": "assistant", "content": "",
         "tool_calls": '[{"id": "c1", "function": {"name": "f", "arguments": "{}"}}]'},
        {"role": "tool", "tool_call_id": "c1", "content": "result"},
    ]
    out = replay_messages(rows)
    assert out[0]["role"] == "assistant"
    assert out[0]["tool_calls"][0]["id"] == "c1"
    assert out[1] == {"role": "tool", "tool_call_id": "c1", "content": "result"}


def test_replay_rehydrates_reasoning():
    item = {"type": "reasoning", "id": "rs_1", "encrypted_content": "ENC"}
    # JSON 字符串形态（单列存储）与解析后列表形态都接受
    rows = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "",
         "tool_calls": json.dumps(
             [{"id": "c1", "function": {"name": "f", "arguments": "{}"}}]),
         "reasoning": json.dumps([item])},
        {"role": "tool", "tool_call_id": "c1", "content": "r"},
    ]
    out = replay_messages(rows)
    assert out[1]["reasoning"] == [item]
    # 损坏/空数据降级为无 reasoning；非 reasoning 条目被丢弃
    assert "reasoning" not in replay_messages(
        [{"role": "assistant", "content": "x", "reasoning": "not json{"}])[0]
    assert "reasoning" not in replay_messages(
        [{"role": "assistant", "content": "x",
          "reasoning": json.dumps([{"type": "message", "id": "m1"}])}])[0]
    # 摘要提取：块列表与纯字符串两种 summary 形态
    from lithe.memory import reasoning_summary_text
    assert reasoning_summary_text(
        [{"type": "reasoning",
          "summary": [{"type": "summary_text", "text": "先查库"}]}]) == "先查库"
    assert reasoning_summary_text(
        [{"type": "reasoning", "summary": "直连字符串"}]) == "直连字符串"
    assert reasoning_summary_text(None) == ""


def test_replay_rehydrates_thinking_blocks():
    """Messages 协议的 thinking 块与 Responses 的 reasoning 项同一通道：
    回放校验放行，摘要可读（redacted 不可读但不报错）。"""
    think = {"type": "thinking", "thinking": "先查配置", "signature": "sig"}
    redacted = {"type": "redacted_thinking", "data": "…"}
    rows = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "",
         "tool_calls": json.dumps(
             [{"id": "c1", "function": {"name": "f", "arguments": "{}"}}]),
         "reasoning": json.dumps([think, redacted])},
        {"role": "tool", "tool_call_id": "c1", "content": "r"},
    ]
    out = replay_messages(rows)
    assert out[1]["reasoning"] == [think, redacted]
    from lithe.memory import reasoning_summary_text
    assert reasoning_summary_text([think, redacted]) == "先查配置"


def test_replay_orphan_tool_call_falls_back_to_text():
    # assistant tool_calls with no matching tool result → tool_calls dropped,
    # text content kept (so the turn isn't lost entirely)
    rows = [{"role": "assistant", "content": "x",
             "tool_calls": '[{"id": "c1", "function": {"name": "f", "arguments": "{}"}}]'}]
    assert replay_messages(rows) == [{"role": "assistant", "content": "x"}]


def test_replay_orphan_tool_result_dropped():
    rows = [{"role": "tool", "tool_call_id": None, "content": "r"}]
    assert replay_messages(rows) == []


def test_replay_legacy_tool_pairing_by_position():
    # tool row without tool_call_id, preceded by assistant tool_calls → paired
    rows = [
        {"role": "assistant", "content": "",
         "tool_calls": '[{"id": "c1", "function": {"name": "f", "arguments": "{}"}}]'},
        {"role": "tool", "tool_call_id": None, "content": "r"},
    ]
    out = replay_messages(rows)
    assert out[1]["tool_call_id"] == "c1"


def test_replay_truncates_large_tool_result():
    big = "x" * 100
    rows = [
        {"role": "assistant", "content": "",
         "tool_calls": '[{"id": "c1", "function": {"name": "f", "arguments": "{}"}}]'},
        {"role": "tool", "tool_call_id": "c1", "content": big},
    ]
    out = replay_messages(rows, tool_result_cap=10)
    assert "已截断" in out[1]["content"]
    assert len(out[1]["content"]) < len(big)


def test_replay_prepends_recap_note():
    rows = [{"role": "user", "content": "hi"}]
    out = replay_messages(rows, recap="RECAP")
    assert out[0] == {"role": "assistant", "content": "RECAP"}
    assert out[1]["role"] == "user"


def test_replay_accepts_parsed_tool_calls_list():
    # tool_calls may already be a list (in-memory data), not just a JSON string
    rows = [
        {"role": "assistant", "content": "",
         "tool_calls": [{"id": "c1", "function": {"name": "f", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "r"},
    ]
    out = replay_messages(rows)
    assert out[0]["tool_calls"][0]["id"] == "c1"


# --------------------------------------------------------------------------- #
# memory: window-start orphans / timeline ok=unknown
# --------------------------------------------------------------------------- #

def test_replay_window_starting_at_tool_row_drops_orphan():
    rows = [
        {"role": "tool", "tool_call_id": "c-old", "content": "stale"},
        {"role": "assistant", "content": "",
         "tool_calls": [{"id": "c1",
                         "function": {"name": "f", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "fresh"},
    ]
    out = replay_messages(rows)
    assert out[0]["role"] == "assistant", "首消息不得是孤儿 tool 行"
    assert all(m.get("tool_call_id") != "c-old" for m in out)


def test_replay_legacy_positional_pairing_still_works():
    rows = [
        {"role": "assistant", "content": "",
         "tool_calls": [{"id": "c1",
                         "function": {"name": "f", "arguments": "{}"}}]},
        {"role": "tool", "content": "r1"},  # 无 id，按位置配对
    ]
    out = replay_messages(rows)
    assert out[1]["tool_call_id"] == "c1"


def test_run_timeline_missing_meta_reports_ok_unknown():
    msgs = [{"role": "tool", "content": "工具调用失败：x", "tool_name": "t",
             "tool_call_id": "c1"}]
    events = run_timeline({}, msgs, [],
                          tool_category={"t": "file"},
                          action_category=lambda a: None,
                          action_events_fn=lambda a: [])
    tr = events[0]
    assert tr["ok"] is None, "缺 meta 时 ok 未知，而不是嗅探错误前缀"
