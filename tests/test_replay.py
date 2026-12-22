"""lithe.bundles.replay: a recorded run replayed through the real host,
runtime and tools with the model's answers fixed — what a recording keeps,
the request fingerprint and its drift signal, scoring against a Case's
expectations, and the suite summary. Everything is offline: the "model" is
a scripted transport, the tools read a dict, the recording-side store is a
JsonlRunStore under tmp_path."""
from __future__ import annotations

import hashlib
import json

import pytest

from lithe import (
    AgentContext, AgentRuntime, EventType, LLMConfig, RunStats, ToolCategory,
    ToolRegistry, ToolResult, ToolSpec,
)
from lithe.bundles import AgentHost, JsonlRunStore, StoredMessage
from lithe.bundles.replay import (
    RECORDING_FORMAT, Case, NullRunStore, RecordingTransport, ReplayDrift,
    ReplayTransport, call_fingerprint, evaluate, evaluate_suite,
    load_recording,
)
from lithe.transports import make_transport

from _fakes import BoomTransport, FakeTransport, Sink, StreamTransport, tc

_TASK = "summarize the notes"
_FINAL = "a is alpha, b is beta"


def _result(content="", tool_calls=None, *, prompt=10, completion=5, cost=0.001):
    """A transport result carrying usage, as a real transport returns it: the
    cost is the gateway's, so a replay prices the run from the recording."""
    return {"content": content, "tool_calls": list(tool_calls or []),
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion,
                      "total_tokens": prompt + completion, "cost": cost},
            "finish_reason": "stop"}


# Two tool rounds, then the answer: lookup a, lookup b (with an extra
# argument the subset match must tolerate), final text.
_SCRIPT = [
    _result("", [tc("lookup", {"key": "a"}, "c1")]),
    _result("", [tc("lookup", {"key": "b", "verbose": False}, "c2")]),
    _result(_FINAL, prompt=20, completion=8, cost=0.002),
]

_SPECS_MSG = [{"role": "system", "content": "SYS"}, {"role": "user", "content": _TASK}]


def _registry(notes=None, *, failing=(), log=None):
    """``lookup`` answers from a dict, so a test can change what a tool
    returns between the recording and the replay (and appends every call to
    ``log`` when given); ``fail`` always fails."""
    notes = {"a": "alpha", "b": "beta"} if notes is None else notes

    async def lookup(ctx, args):
        if log is not None:
            log.append((ctx.run_id, dict(args)))
        if args["key"] in failing:
            return ToolResult(False, "no such note", f"note {args['key']} is missing")
        return ToolResult(True, "looked up", notes.get(args["key"], "nothing"))

    async def fail(ctx, args):
        return ToolResult(False, "refused", "no such note")

    reg = ToolRegistry()
    reg.register(ToolSpec("lookup", "Look a note up.",
                          {"type": "object",
                           "properties": {"key": {"type": "string"}},
                           "required": ["key"]},
                          ToolCategory.READ), lookup)
    reg.register(ToolSpec("fail", "Always fails.", category=ToolCategory.READ), fail)
    return reg


def _cfg(**kw):
    """A config whose own transport must never be called by an evaluation."""
    return LLMConfig(model="m", base_url="x", api_key="k",
                     transport=BoomTransport(), **kw)


async def _record(registry, transport, store, *, task=_TASK, system_prompt="SYS",
                  stream=False, history=None, **host_kw):
    """Run the scripted task through a real AgentHost with ``transport``
    wrapped in a RecordingTransport. The recorded run must itself have
    completed, or the recording means nothing."""
    rec = RecordingTransport(transport)
    host = AgentHost(registry, LLMConfig(model="m", base_url="x", api_key="k",
                                         transport=rec, stream=stream),
                     store, **host_kw)
    events = [e async for e in host.run(AgentContext(run_id="live", user_id="u"), task,
                                         history=history, system_prompt=system_prompt)]
    assert events[-1]["type"] == EventType.DONE and events[-1]["status"] == "done"
    return rec


async def _recorded(tmp_path, registry=None, script=None):
    """The scripted two-round run, recorded against fresh tools."""
    return await _record(registry or _registry(), FakeTransport(script or _SCRIPT),
                         JsonlRunStore(tmp_path / "live"))


async def _run(transport, registry, messages, tools, *, stream=False):
    """Drive AgentRuntime directly with ``transport``: the events and stats."""
    rt = AgentRuntime(registry, LLMConfig(model="m", base_url="x", api_key="k",
                                          transport=transport, stream=stream))
    ctx = AgentContext(run_id="r", user_id="u")
    stats = RunStats()
    # a copy: the runtime appends the run's turns to the list it is given
    events = [e async for e in rt.run(ctx, list(messages), tools, stats=stats)]
    return events, stats


def _final_text(events):
    return [e["text"] for e in events if e["type"] == "assistant"][-1]


# --- what a recording keeps ------------------------------------------------------


async def test_recording_captures_two_tool_rounds(tmp_path):
    rec = await _recorded(tmp_path)
    assert len(rec.calls) == 3
    # call 1: system + task. The digests pin the definitions of "tail" and
    # "context" — the last message, and the whole list, each over sorted JSON.
    digest = lambda value: hashlib.sha256(  # noqa: E731
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    assert rec.calls[0]["fingerprint"] == {
        "n_messages": 2, "tail": digest(_SPECS_MSG[-1]),
        "context": digest(_SPECS_MSG), "tools": ["fail", "lookup"],
        "tool_choice": "auto"}
    # call 2: system + task + the tool-call turn + the tool result of the
    # round just run — the last of which is what a changed tool output moves
    call2 = _SPECS_MSG + [
        {"role": "assistant", "content": "", "tool_calls": [tc("lookup", {"key": "a"}, "c1")]},
        {"role": "tool", "tool_call_id": "c1", "content": "alpha"}]
    assert rec.calls[1]["fingerprint"] == call_fingerprint(
        messages=call2, tools=_registry().specs_for_mode(), tool_choice="auto")
    assert [c["fingerprint"]["n_messages"] for c in rec.calls] == [2, 4, 6]
    # the response is the unified shape the runtime reads, and only that
    assert rec.calls[0]["response"] == {
        "content": "", "tool_calls": [tc("lookup", {"key": "a"}, "c1")],
        "reasoning": [], "usage": _SCRIPT[0]["usage"], "finish_reason": "stop"}
    assert rec.calls[0]["response"]["tool_calls"][0] is not _SCRIPT[0]["tool_calls"][0]
    assert rec.calls[2]["response"]["content"] == _FINAL


def test_fingerprint_keeps_counts_and_digests_only():
    assert call_fingerprint(messages=[]) == {
        "n_messages": 0, "tail": None, "context": None, "tools": None,
        "tool_choice": None}
    forced = {"type": "function", "function": {"name": "lookup"}}
    fp = call_fingerprint(
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "b"}},
               {"type": "function", "function": {"name": "a"}},
               {"name": "builtin"}],
        tool_choice=forced)
    assert fp["tools"] == ["a", "b", "builtin"], "sorted, a top-level name included"
    assert fp["tool_choice"] == forced and fp["tool_choice"] is not forced
    # the same message built with its keys in another order digests the same
    other = call_fingerprint(messages=[{"content": "hi", "role": "user"}])
    assert other["tail"] == fp["tail"] and other["context"] == fp["context"]
    assert call_fingerprint(messages=[{"role": "user", "content": "ho"}])["tail"] != fp["tail"]


async def test_a_reworded_system_prompt_drifts_on_the_first_call():
    """The last message is the same task; only the whole-list digest sees
    that the prompt above it changed."""
    first = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}]
    entry = {"fingerprint": call_fingerprint(messages=first),
             "response": {"content": "x", "tool_calls": []}}
    reworded = {"messages": [{"role": "system", "content": "SYS, reworded"},
                             first[1]],
                "tools": None, "tool_choice": None}
    with pytest.raises(ReplayDrift, match=(
            r"drift at call 1: context [0-9a-f]{16} vs [0-9a-f]{16} "
            r"\(recorded vs replayed\)")):
        await ReplayTransport([entry]).complete(None, **reworded)


async def test_recording_keeps_what_the_model_said_not_what_the_runtime_made_of_it(tmp_path):
    """The runtime fills a missing tool-call id into the very result dict it
    was handed; the entry must still hold the call as it came back, and a
    replay must hand out fresh copies the runtime can mutate in turn."""
    nameless = {"type": "function",
                "function": {"name": "lookup", "arguments": '{"key": "a"}'}}
    rec = await _record(_registry(), FakeTransport([_result("", [nameless]), _SCRIPT[2]]),
                        JsonlRunStore(tmp_path))
    assert "id" not in rec.calls[0]["response"]["tool_calls"][0]
    assert "id" in nameless, "the runtime did mutate the object it was handed"
    request = {"messages": _SPECS_MSG, "tools": _registry().specs_for_mode(),
               "tool_choice": "auto"}
    first = await ReplayTransport(rec.calls).complete(None, **request)
    assert "id" not in first["tool_calls"][0]
    first["tool_calls"][0]["id"] = "mutated-by-a-replaying-runtime"
    again = await ReplayTransport(rec.calls).complete(None, **request)
    assert "id" not in again["tool_calls"][0]


def test_wrapper_streams_only_when_the_wrapped_transport_does():
    plain = RecordingTransport(FakeTransport(_SCRIPT))
    assert not hasattr(plain, "complete_stream")
    streaming = RecordingTransport(StreamTransport(["a", "b"], _SCRIPT[2]))
    assert callable(streaming.complete_stream)
    # never wrapped in the legacy shim: complete takes **kwargs
    assert make_transport(plain) is plain and make_transport(streaming) is streaming
    assert plain.to_dict() == {"format": RECORDING_FORMAT, "version": 1, "calls": []}


class _LegacyTransport:
    """A host transport written before the protocol grew ``session_id`` and
    ``protocol``: every older keyword by name, no ``**kwargs``."""

    def __init__(self):
        self.calls = []

    async def complete(self, client, *, base_url, api_key, model, messages,
                       tools=None, tool_choice=None, max_tokens=None,
                       temperature=None, attempts=1, sleep_429=0.0, sleep_err=0.0,
                       include_reasoning=True, reasoning_scope="loop",
                       reasoning_effort=None, extra_body=None, extra_headers=None):
        self.calls.append(messages)
        return _SCRIPT[len(self.calls) - 1]


async def test_a_legacy_host_transport_inside_the_wrapper_is_adapted():
    """make_transport never wraps the recorder (it takes **kwargs), so the
    adaptation an older host transport needs has to happen inside it."""
    legacy = _LegacyTransport()
    rec = RecordingTransport(legacy)
    assert make_transport(rec) is rec
    reg = _registry()
    events, stats = await _run(rec, reg, _SPECS_MSG, reg.specs_for_mode())
    assert stats.status == "done" and len(legacy.calls) == len(rec.calls) == 3
    assert _final_text(events) == _FINAL
    # a protocol name resolves the way the runtime would resolve it
    assert callable(getattr(RecordingTransport("chat"), "complete_stream", None))

async def _saved(tmp_path):
    """The scripted run recorded for real and saved; the path and the recording."""
    rec = await _recorded(tmp_path)
    path = tmp_path / "recordings" / "lookup.json"
    rec.save(path)
    return path, rec


async def test_save_and_load_round_trip(tmp_path):
    path, rec = await _saved(tmp_path)
    raw = path.read_bytes()
    assert b"\r\n" not in raw, "LF line endings whatever the platform"
    document = json.loads(raw.decode("utf-8"))
    assert document["format"] == RECORDING_FORMAT and document["version"] == 1
    assert document == rec.to_dict() and document["calls"] == rec.calls
    assert RecordingTransport.load(path).calls == rec.calls
    assert load_recording(path) == rec.calls
    # what a replay hands out never reaches the loaded entries
    loaded = load_recording(path)
    request = {"messages": _SPECS_MSG, "tools": _registry().specs_for_mode(),
               "tool_choice": "auto"}
    answer = await ReplayTransport(loaded).complete(None, **request)
    answer["tool_calls"].clear()
    assert len(loaded[0]["response"]["tool_calls"]) == 1
    # a file read from a path again (Case does this) replays like the list
    report = await evaluate(Case("from path", _TASK, str(path), system_prompt="SYS",
                                 expect_final=_FINAL), _registry(), _cfg())
    assert report.passed


async def test_a_recording_read_from_a_file_forwards_to_nothing(tmp_path):
    path, _rec = await _saved(tmp_path)
    loaded = RecordingTransport.load(path)
    assert len(loaded.calls) == 3
    with pytest.raises(RuntimeError, match="wraps no transport"):
        await loaded.complete(None, messages=[])


def test_load_rejects_what_is_not_a_recording(tmp_path):
    bad = tmp_path / "bad.json"

    def write(text):
        bad.write_text(text, encoding="utf-8")

    write('{"format": "something-else", "version": 1, "calls": []}')
    with pytest.raises(ValueError, match="not a lithe replay recording"):
        load_recording(bad)
    write(json.dumps({"format": RECORDING_FORMAT, "version": 2, "calls": []}))
    with pytest.raises(ValueError, match="version 2"):
        load_recording(bad)
    write(json.dumps({"format": RECORDING_FORMAT, "version": 1, "calls": [{}]}))
    with pytest.raises(ValueError, match="call 1 is not a recorded call"):
        load_recording(bad)
    write(json.dumps({"format": RECORDING_FORMAT, "version": 1}))
    with pytest.raises(ValueError, match="list of calls"):
        load_recording(bad)
    write("not json at all")
    with pytest.raises(ValueError, match="invalid JSON"):
        load_recording(bad)
    with pytest.raises(FileNotFoundError):
        load_recording(tmp_path / "never-written.json")


# --- a replay scored ----------------------------------------------------------------


def _by_name(report):
    return {check.name: check for check in report.checks}


async def test_replaying_with_the_same_tools_passes_every_check(tmp_path):
    rec = await _recorded(tmp_path)
    case = Case(
        "two lookups", _TASK, rec.calls, system_prompt="SYS",
        expect_status="done", expect_final=_FINAL, expect_final_contains="beta",
        # a subset of the second call's arguments; a bare name for any arguments
        expect_tool_calls=[("lookup", {"key": "a"}), "lookup"],
        expect_no_tool_errors=True, expect_max_cost=0.0041)
    # _cfg()'s own transport raises if called: the evaluation never uses it
    report = await evaluate(case, _registry(), _cfg())
    assert [(c.name, c.ok) for c in report.checks] == [
        ("completed", True), ("status", True), ("final", True),
        ("final_contains", True), ("tool_calls", True),
        ("no_tool_errors", True), ("max_cost", True)]
    assert report.passed and report.error is None
    assert report.status == "done" and report.final_text == _FINAL
    assert report.tool_calls == [("lookup", {"key": "a"}),
                                 ("lookup", {"key": "b", "verbose": False})]
    assert report.tool_errors == []
    # cost from the recorded usage: 0.001 + 0.001 + 0.002
    assert report.stats["cost"] == pytest.approx(0.004)
    assert report.stats["model_calls"] == 3 and report.stats["steps"] == 3
    assert report.stats["tokens"] == 15 + 15 + 28
    checks = _by_name(report)
    assert checks["completed"].detail == "status 'done', 3 steps, 3 model calls"
    assert checks["max_cost"].detail == "cost 0.004 <= 0.0041"
    assert checks["tool_calls"].detail == "2 tool calls: lookup, lookup"


async def test_only_set_expectations_become_checks(tmp_path):
    rec = await _recorded(tmp_path)
    report = await evaluate(Case("bare", _TASK, rec.calls, system_prompt="SYS"),
                            _registry(), _cfg())
    assert [c.name for c in report.checks] == ["completed"]
    assert report.passed and report.to_dict()["checks"] == [
        {"name": "completed", "ok": True, "detail": "status 'done', 3 steps, 3 model calls"}]


async def test_a_changed_tool_output_drifts_the_next_call_and_fails_completed(tmp_path):
    rec = await _recorded(tmp_path)
    case = Case("changed tool output", _TASK, rec.calls, system_prompt="SYS",
                expect_status="done", expect_final=_FINAL,
                expect_tool_calls=["lookup", "lookup"], expect_no_tool_errors=True,
                expect_max_cost=1.0)
    report = await evaluate(
        case, _registry({"a": "alpha, revised", "b": "beta"}), _cfg())
    assert not report.passed and report.status == "failed"
    completed = report.checks[0]
    assert completed.name == "completed" and not completed.ok
    assert completed.detail.startswith("replay drift at call 2: tail ")
    assert completed.detail.endswith(" (recorded vs replayed)")
    assert report.error == completed.detail
    # the first round did run, with the real tool; the rest is not comparable
    assert report.tool_calls == [("lookup", {"key": "a"})] and report.tool_errors == []
    assert report.stats["model_calls"] == 1 and report.final_text == ""
    checks = _by_name(report)
    assert checks["status"].detail == "status 'failed', expected 'done'"
    for name in ("final", "tool_calls", "no_tool_errors", "max_cost"):
        assert not checks[name].ok
        assert checks[name].detail == (
            "could not be judged: the run stopped early (see 'completed')")


# --- the drift signal ------------------------------------------------------------------


async def _entries():
    """The scripted run's entries, recorded through AgentRuntime (no store)."""
    reg = _registry()
    rec = RecordingTransport(FakeTransport(_SCRIPT))
    events, stats = await _run(rec, reg, _SPECS_MSG, reg.specs_for_mode())
    assert stats.status == "done" and _final_text(events) == _FINAL
    return rec.calls


def _request(messages=None, tools=None, tool_choice="auto"):
    return {"messages": list(_SPECS_MSG) if messages is None else list(messages),
            "tools": _registry().specs_for_mode() if tools is None else tools,
            "tool_choice": tool_choice}


async def test_drift_message_names_the_call_and_how_the_request_differs():
    entries = await _entries()
    # a longer history, a trim undone: another message sent
    longer = _request(_SPECS_MSG + [{"role": "user", "content": "and also the rest"}])
    transport = ReplayTransport(entries)
    with pytest.raises(ReplayDrift, match=r"replay drift at call 1: n_messages 2 vs 3") as caught:
        await transport.complete(None, **longer)
    assert caught.value.call == 1 and transport.drift is caught.value
    assert transport.index == 0, "a drifted call is not an answered one"
    # every difference of one request, in the fingerprint's order
    with pytest.raises(ReplayDrift, match=(
            r"tools \['fail', 'lookup'\] vs none; tool_choice auto vs none")):
        await ReplayTransport(entries).complete(None, **_request(tools=[], tool_choice="none"))
    with pytest.raises(ReplayDrift, match=r"n_messages 2 vs 1; tail [0-9a-f]{16} vs [0-9a-f]{16}"):
        await ReplayTransport(entries).complete(
            None, **_request([{"role": "user", "content": "another task"}]))


async def test_the_second_call_drifts_when_what_the_tool_answered_changed():
    entries = await _entries()
    replay = ReplayTransport(entries)
    await replay.complete(None, **_request())
    # the same turn count as recorded, a different last message
    changed = _request(_SPECS_MSG + [
        {"role": "assistant", "content": "", "tool_calls": [tc("lookup", {"key": "a"}, "c1")]},
        {"role": "tool", "tool_call_id": "c1", "content": "CHANGED"}])
    with pytest.raises(ReplayDrift, match=(
            r"replay drift at call 2: tail [0-9a-f]{16} vs [0-9a-f]{16}; "
            r"context [0-9a-f]{16} vs [0-9a-f]{16} \(recorded vs replayed\)")):
        await replay.complete(None, **changed)
    assert replay.index == 1


async def test_the_runtime_reports_a_drift_as_a_failed_model_call():
    entries = await _entries()
    replay = ReplayTransport(entries)
    reg = _registry({"a": "changed"})
    events, stats = await _run(replay, reg, _SPECS_MSG, reg.specs_for_mode())
    assert stats.status == "failed" and stats.final_text == ""
    assert str(replay.drift).startswith("replay drift at call 2")
    assert stats.error == "ReplayDrift: " + str(replay.drift)
    assert "ReplayDrift" in [e for e in events if e["type"] == "error"][-1]["message"]


async def test_non_strict_replay_answers_in_order_whatever_was_asked():
    entries = await _entries()
    replay = ReplayTransport(entries, strict=False)
    reg = _registry({"a": "changed", "b": "changed too"})
    events, stats = await _run(replay, reg, _SPECS_MSG, reg.specs_for_mode())
    # every request after the first differed; the recorded answers came anyway
    assert replay.index == 3 and replay.drift is None
    assert stats.status == "done" and _final_text(events) == _FINAL
    assert stats.total_cost == pytest.approx(0.004)


async def test_running_past_the_end_of_the_recording_raises(tmp_path):
    entries = await _entries()
    with pytest.raises(ReplayDrift,
                       match="replay exhausted at call 1: the recording holds 0 calls") as caught:
        await ReplayTransport([]).complete(None, **_request())
    assert caught.value.call == 1
    # non-strict answers whatever is asked — but only what was recorded
    replay = ReplayTransport(entries[:1], strict=False)
    await replay.complete(None, **_request())
    with pytest.raises(ReplayDrift,
                       match="replay exhausted at call 2: the recording holds 1 calls"):
        await replay.complete(None, **_request())
    # through evaluate it fails `completed` like a drift does
    report = await evaluate(Case("truncated", _TASK, entries[:1], system_prompt="SYS",
                                 expect_status="done"), _registry(), _cfg())
    completed = report.checks[0]
    assert not completed.ok
    assert completed.detail == "replay exhausted at call 2: the recording holds 1 calls"
    assert report.status == "failed" and report.stats["model_calls"] == 1


# --- wrong expectations, failed tools ------------------------------------------------


async def test_wrong_expectations_fail_with_useful_details(tmp_path):
    rec = await _recorded(tmp_path)
    case = Case("wrong expectations", _TASK, rec.calls, system_prompt="SYS",
                expect_status="max_steps", expect_final="nope",
                expect_final_contains="gamma",
                expect_tool_calls=[("lookup", {"key": "a"}), ("lookup", {"key": "z"})],
                expect_max_cost=0.0001)
    report = await evaluate(case, _registry(), _cfg())
    assert report.status == "done" and report.error is None, "the replay itself is fine"
    checks = _by_name(report)
    assert not report.passed and checks["completed"].ok
    assert checks["status"].detail == "status 'done', expected 'max_steps'"
    assert checks["final"].detail == f"final text {_FINAL!r}, expected 'nope'"
    assert checks["final_contains"].detail == (
        f"final text {_FINAL!r} does not contain 'gamma'")
    assert checks["tool_calls"].detail == (
        'tool call 2 is lookup({"key": "b", "verbose": false}), '
        'expected lookup with {"key": "z"}')
    assert checks["max_cost"].detail == "cost 0.004 > 0.0001"


async def test_tool_calls_match_in_order_and_as_many(tmp_path):
    rec = await _recorded(tmp_path)

    async def detail(expect_tool_calls):
        report = await evaluate(Case("calls", _TASK, rec.calls, system_prompt="SYS",
                                     expect_tool_calls=expect_tool_calls),
                                _registry(), _cfg())
        return _by_name(report)["tool_calls"]

    # an extra call the case did not list is a tool that should not have run
    fewer = await detail("lookup")
    assert not fewer.ok
    assert fewer.detail == "2 tool calls (lookup, lookup), expected 1 (lookup)"
    wrong_name = await detail(["fail", "lookup"])
    assert wrong_name.detail == (
        'tool call 1 is lookup({"key": "a"}), expected fail (any arguments)')
    # each pair's arguments are a subset of the actual ones
    both = await detail([("lookup", {"key": "a"}), ("lookup", {"key": "b"})])
    assert both.ok and both.detail == "2 tool calls: lookup, lookup"
    assert (await detail([("lookup", {}), ("lookup", {"verbose": False, "key": "b"})])).ok
    assert not (await detail([("lookup", {"key": "a", "extra": 1}), "lookup"])).ok


async def test_a_miswritten_tool_expectation_is_refused_before_the_run(tmp_path):
    rec = await _recorded(tmp_path)
    with pytest.raises(ValueError, match="a single pair included in a list"):
        await evaluate(Case("bad", _TASK, rec.calls, system_prompt="SYS",
                            expect_tool_calls=("lookup", {"key": "a"})),
                       _registry(), _cfg())


async def test_failed_tool_results_are_reported_and_can_be_forbidden(tmp_path):
    """A run recorded with a failing tool replays cleanly — the failure text
    is what the model was shown, so it is in the fingerprint — and the case
    decides whether a failed tool is acceptable."""
    reg = _registry(failing={"b"})
    rec = await _recorded(tmp_path, registry=reg)
    tolerated = await evaluate(Case("tolerates a failure", _TASK, rec.calls,
                                    system_prompt="SYS", expect_final=_FINAL),
                               _registry(failing={"b"}), _cfg())
    assert tolerated.passed and tolerated.tool_errors == ["lookup: note b is missing"]
    assert "no_tool_errors" not in _by_name(tolerated)
    forbidden = await evaluate(Case("no failures", _TASK, rec.calls, system_prompt="SYS",
                                    expect_no_tool_errors=True),
                               _registry(failing={"b"}), _cfg())
    check = _by_name(forbidden)["no_tool_errors"]
    assert not check.ok and check.detail == "1 failed tool results: lookup: note b is missing"


# --- streaming -----------------------------------------------------------------------


async def test_streaming_recording_replays_through_complete_stream(tmp_path):
    rec = await _record(_registry(), StreamTransport(["a is ", "alpha"], _SCRIPT[2]),
                        JsonlRunStore(tmp_path / "live"), system_prompt=None, stream=True)
    assert len(rec.calls) == 1 and rec.calls[0]["response"]["content"] == _FINAL
    assert rec.calls[0]["fingerprint"]["n_messages"] == 1
    replay = ReplayTransport(rec.calls)
    reg = _registry()
    sink = Sink()
    rt = AgentRuntime(reg, LLMConfig(model="m", base_url="x", api_key="k",
                                     transport=replay, stream=True),
                      sinks=[sink])
    stats = RunStats()
    events = [e async for e in rt.run(AgentContext(run_id="r", user_id="u"),
                                      [{"role": "user", "content": _TASK}],
                                      reg.specs_for_mode(), stats=stats)]
    # one delta carrying the whole recorded text, then the full assistant event
    assert [e["text"] for e in events if e["type"] == "assistant_delta"] == [_FINAL]
    assert _final_text(events) == _FINAL and stats.final_text == _FINAL
    assert stats.status == "done" and replay.index == 1
    assert sink.records == [{"role": "assistant", "content": _FINAL, "tool_calls": None}]
    # through evaluate, with a streaming config
    report = await evaluate(Case("streamed", _TASK, rec, system_prompt=None,
                                 expect_final=_FINAL),
                            _registry(), _cfg(stream=True))
    assert report.passed and report.stats["model_calls"] == 1


async def test_a_recording_made_without_streaming_replays_on_the_streaming_path(tmp_path):
    """ReplayTransport always offers complete_stream, so a stream=True config
    replays a recording made through complete; a tool-call round has no text
    and so yields no delta."""
    entries = await _entries()
    replay = ReplayTransport(entries)
    reg = _registry()
    events, stats = await _run(replay, reg, _SPECS_MSG, reg.specs_for_mode(), stream=True)
    assert [e["text"] for e in events if e["type"] == "assistant_delta"] == [_FINAL]
    assert stats.status == "done" and replay.index == 3
    # and the other way round: stream=True over a wrapper whose inner does not
    # stream records through complete, one entry per call
    rec = await _record(_registry(), FakeTransport(_SCRIPT), JsonlRunStore(tmp_path),
                        stream=True)
    assert len(rec.calls) == 3


# --- a suite, and what else a case carries ---------------------------------------------


async def test_suite_summary_names_cases_and_failing_checks(tmp_path):
    rec = await _recorded(tmp_path)
    cases = [
        Case("clean replay", _TASK, rec.calls, system_prompt="SYS", expect_final=_FINAL),
        Case("wrong expectation", _TASK, rec.calls, system_prompt="SYS",
             expect_status="max_steps", expect_final="nope"),
        Case("truncated", _TASK, rec.calls[:1], system_prompt="SYS",
             expect_status="done", expect_final=_FINAL),
    ]
    suite = await evaluate_suite(cases, _registry(), _cfg())
    assert [r.name for r in suite.reports] == [
        "clean replay", "wrong expectation", "truncated"]
    assert suite.passed == 1 and suite.failed == 2
    assert suite.summary() == "\n".join([
        "1 of 3 cases passed",
        "  ok   clean replay",
        "  FAIL wrong expectation",
        "        status: status 'done', expected 'max_steps'",
        "        final: final text 'a is alpha, b is beta', expected 'nope'",
        "  FAIL truncated",
        "        completed: replay exhausted at call 2: the recording holds 1 calls",
        "        status: status 'failed', expected 'done'",
        "        final: could not be judged: the run stopped early (see 'completed')",
    ])
    data = suite.to_dict()
    assert (data["total"], data["passed"], data["failed"]) == (3, 1, 2)
    assert json.loads(json.dumps(data)) == data, "plain JSON data"
    assert data["cases"][0]["tool_calls"] == [
        {"name": "lookup", "args": {"key": "a"}},
        {"name": "lookup", "args": {"key": "b", "verbose": False}}]
    assert data["cases"][1]["checks"][1] == {
        "name": "status", "ok": False, "detail": "status 'done', expected 'max_steps'"}


async def test_runtime_options_reach_the_runtime(tmp_path):
    rec = await _recorded(tmp_path)
    one_step = await evaluate(
        Case("one step", _TASK, rec.calls, system_prompt="SYS",
             expect_status="max_steps", runtime={"max_steps": 1}),
        _registry(), _cfg())
    assert one_step.passed
    assert one_step.stats["steps"] == 1 and one_step.stats["model_calls"] == 1
    assert one_step.final_text != _FINAL, "the forced wrap-up, not the recorded answer"
    cheap = await evaluate(
        Case("cheap", _TASK, rec.calls, system_prompt="SYS",
             expect_status="budget_exceeded", runtime={"max_cost": 0.0005}),
        _registry(), _cfg())
    assert cheap.passed and cheap.stats["budget"] == "cost" and cheap.tool_calls == []
    # a key the host does not know is a failing case, not a crash
    typo = await evaluate(Case("typo", _TASK, rec.calls, system_prompt="SYS",
                               runtime={"max_stpes": 3}), _registry(), _cfg())
    completed = typo.checks[0]
    assert not typo.passed and not completed.ok
    assert completed.detail.startswith("TypeError: ") and "max_stpes" in completed.detail
    assert typo.status == "" and typo.stats["model_calls"] == 0


async def test_a_case_may_name_its_recording_by_list_document_transport_or_path(tmp_path):
    path, rec = await _saved(tmp_path)
    for recording in (rec.calls, rec.to_dict(), rec, str(path), path):
        report = await evaluate(Case("form", _TASK, recording, system_prompt="SYS",
                                     expect_final=_FINAL), _registry(), _cfg())
        assert report.passed, type(recording)


async def test_history_is_part_of_what_the_model_was_shown(tmp_path):
    history = [{"role": "user", "content": "what are a and b?"},
               {"role": "assistant", "content": "two notes"}]
    rec = await _record(_registry(), FakeTransport(_SCRIPT), JsonlRunStore(tmp_path),
                        history=history)
    assert rec.calls[0]["fingerprint"]["n_messages"] == 4
    same = await evaluate(Case("with history", _TASK, rec, system_prompt="SYS",
                               history=history, expect_final=_FINAL),
                          _registry(), _cfg())
    assert same.passed
    without = await evaluate(Case("without history", _TASK, rec, system_prompt="SYS",
                                  expect_final=_FINAL), _registry(), _cfg())
    assert without.checks[0].detail.startswith(
        "replay drift at call 1: n_messages 4 vs 2; context ")
    assert without.checks[0].detail.endswith(" (recorded vs replayed)")


async def test_the_replay_runs_the_registry_s_real_tools(tmp_path):
    """Tools execute for real, in the model's order, against the registry the
    case was evaluated with — which is why that registry should point at
    throwaway state."""
    log = []
    rec = await _recorded(tmp_path, registry=_registry(log=log))
    report = await evaluate(Case("real tools", _TASK, rec.calls, system_prompt="SYS",
                                 expect_final=_FINAL), _registry(log=log), _cfg())
    assert report.passed
    assert log == [("live", {"key": "a"}),
                   ("live", {"key": "b", "verbose": False}),
                   ("replay-real tools", {"key": "a"}),
                   ("replay-real tools", {"key": "b", "verbose": False})]


def test_null_store_takes_everything_the_host_writes_and_keeps_nothing():
    store = NullRunStore()
    store.create_run("r", "u", "task", conversation_id=3, model="m")
    store.add_message(StoredMessage(role="user", content="hi", run_id="r", user_id="u"))
    store.finish_run("r", "done", 1, 0.5, "final", prompt_tokens=1, completion_tokens=2,
                     cached_tokens=0, total_tokens=3, error=None)
    assert store.log_action("r", "u", "file_write", "a.txt", None, "new") == 0
    assert vars(store) == {}
