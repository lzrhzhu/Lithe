"""The declared shapes of the kernel's events: every event a run emits fits
the TypedDict declared for its tag, every tag has a shape, ``run_start``
announces the vocabulary's version, and the validator tells an addition
(no problem) from a key gone missing or changed (a problem)."""
from __future__ import annotations

import asyncio
import httpx
from itertools import count

from lithe import (
    EVENTS_VERSION, AgentContext, AgentRuntime, EventType, LLMConfig,
    RunStats, ToolCategory, ToolRegistry, ToolResult, ToolSpec,
    validate_event,
)
from lithe.bundles import AgentHost, JsonlRunStore
from lithe.events import EVENT_TYPES, event_types

from _fakes import BoomTransport, KwTransport, StreamTransport, echo, tc


def _rt(transport, reg=None, **kw):
    cfg_kw = kw.pop("cfg", {})
    return AgentRuntime(
        reg or ToolRegistry(),
        LLMConfig(model="m", base_url="https://x/v1", api_key="k",
                  transport=transport, **cfg_kw), **kw)


def _registry():
    async def boom(ctx, args):
        raise RuntimeError("炸了")

    async def sees(ctx, args):
        return ToolResult(True, "saw", "a cat",
                          usage={"prompt_tokens": 5, "completion_tokens": 1,
                                 "total_tokens": 6})

    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    reg.register(ToolSpec("boom", "b", category=ToolCategory.READ), boom)
    reg.register(ToolSpec("sees", "s", category=ToolCategory.READ), sees)
    return reg


_runs = count()


async def _drive(rt, reg, **kw):
    ctx = AgentContext(run_id=f"r{next(_runs)}", user_id="u")
    stats = RunStats()
    return [e async for e in rt.run(ctx, [{"role": "user", "content": "hi"}],
                                   reg.specs_for_mode(), stats=stats, **kw)]


def _http_error(status, body="oops"):
    request = httpx.Request("POST", "https://x/v1/chat/completions")
    response = httpx.Response(status, text=body, request=request)
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=response)


class _OnceFailing:
    """Raises *errors* in order; every other call answers like KwTransport."""

    def __init__(self, errors, results):
        self._errors = list(errors)
        self._inner = KwTransport(results)
        self.calls: list[dict] = []

    async def complete(self, client, **kw):
        self.calls.append(kw)
        if self._errors:
            raise self._errors.pop(0)
        return await self._inner.complete(client, **kw)


class _Escalating:
    """Six tool rounds of prose that overflow a 4500-char budget; a call
    without tools (the recap) is answered with a text."""

    def __init__(self):
        self.steps = 0

    async def complete(self, client, **kw):
        if "tools" not in kw:
            return {"content": "RECAP", "usage": {"prompt_tokens": 3,
                                                  "completion_tokens": 1,
                                                  "total_tokens": 4}}
        self.steps += 1
        usage = {"prompt_tokens": 100, "completion_tokens": 5, "total_tokens": 105}
        if self.steps >= 6:
            return {"content": "done", "usage": usage}
        return {"content": "x" * 1500, "tool_calls": [tc(cid=f"c{self.steps}")],
                "usage": usage}


async def _every_kind(tmp_path):
    """One list holding at least one event of every kind the kernel emits."""
    reg = _registry()
    out: list[dict] = []

    # the host's envelope, a tool round with a side call's usage, a failed
    # tool, and the done event with its totals
    store = JsonlRunStore(tmp_path / "runs")
    wire = KwTransport([
        {"tool_calls": [tc("echo"), tc("sees", cid="c2"), tc("boom", cid="c3")],
         "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}},
        {"content": "finished", "usage": {"prompt_tokens": 20, "completion_tokens": 4,
                                          "total_tokens": 24}},
    ])
    out += [e async for e in AgentHost(
        reg, LLMConfig(model="m", base_url="https://x/v1", api_key="k",
                       transport=wire), store, max_steps=5).run(
        AgentContext(run_id="h1", user_id="u"), "hi")]
    # the same, cut by its token budget: the done event names the cap
    cut = KwTransport([{"tool_calls": [tc()], "usage": {"prompt_tokens": 8,
                                                        "completion_tokens": 4,
                                                        "total_tokens": 12}}])
    out += [e async for e in AgentHost(
        reg, LLMConfig(model="m", base_url="https://x/v1", api_key="k",
                       transport=cut), JsonlRunStore(tmp_path / "cut"),
        max_total_tokens=5).run(AgentContext(run_id="h2", user_id="u"), "hi")]

    # the runtime's own envelope, streamed, with reasoning; a run cut by
    # its token budget
    stream = StreamTransport(["he", "llo"], {
        "content": "hello", "tool_calls": [],
        "reasoning": [{"type": "reasoning",
                       "summary": [{"type": "summary_text", "text": "thinking"}]}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}})
    out += await _drive(_rt(stream, reg, emit_envelope=True, cfg={"stream": True}), reg)
    budget = KwTransport([{"content": "partial", "usage": {
        "prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12}}])
    out += await _drive(_rt(budget, reg, max_total_tokens=5, emit_envelope=True), reg)

    # a forced toolless wrap-up at the step cap
    wrap = KwTransport([{"tool_calls": [tc()]}, {"content": "收尾"}])
    out += await _drive(_rt(wrap, reg, max_steps=2), reg)

    # cancelled before the first call; a steering message injected
    stop = asyncio.Event()
    stop.set()
    out += await _drive(_rt(KwTransport([{"content": "never"}]), reg), reg, stop=stop)
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait("别动 src/")
    steering = KwTransport([{"tool_calls": [tc(cid="c9")]}, {"content": "ok"}])
    out += await _drive(_rt(steering, reg), reg, inbox=inbox)

    # a failed call with the gateway's status, and one without
    out += await _drive(_rt(_OnceFailing([_http_error(401)], []), reg), reg)
    out += await _drive(_rt(BoomTransport(), reg), reg)

    # a move to the fallback endpoint
    primary = _OnceFailing([_http_error(503)], [])
    backup = KwTransport([{"content": "from the backup"}])
    out += await _drive(_rt(primary, reg, fallbacks=[
        LLMConfig(model="backup", base_url="https://backup/v1", api_key="k",
                  transport=backup)]), reg)

    # a trim before a call, under a recap, and the recovery after a
    # context rejection
    out += await _drive(_rt(_Escalating(), reg, context_budget=4500,
                            summarizer="model"), reg)
    overflow = _OnceFailing([_http_error(
        400, "prompt is too long: 213456 tokens > 200000 maximum")],
        [{"content": "fits now"}])
    out += await _drive(_rt(overflow, reg), reg)
    return out


async def test_every_event_fits_its_declared_shape(tmp_path):
    events = await _every_kind(tmp_path)
    assert len(events) > 80
    problems = [(e["type"], problem) for e in events for problem in validate_event(e)]
    assert problems == []
    # and the list really exercised every shape, or the line above is empty
    unexercised = set(EVENT_TYPES) - {e["type"] for e in events}
    assert unexercised == set(), f"shape never exercised: {sorted(unexercised)}"


async def test_seq_is_one_per_run_and_strictly_increasing(tmp_path):
    events = await _every_kind(tmp_path)
    last: dict[str, int] = {}
    for e in events:
        if "seq" in e:
            run = e["run_id"]
            assert e["seq"] == last.get(run, -1) + 1, e
            last[run] = e["seq"]
    # the host's own envelope carries the run id and no seq
    start = next(e for e in events if e["type"] == "run_start" and "task" in e)
    assert start["run_id"] == "h1" and "seq" not in start


def test_every_tag_has_a_shape_and_no_shape_without_a_tag():
    tags = {getattr(EventType, name) for name in dir(EventType) if name.isupper()}
    assert set(EVENT_TYPES) == tags
    assert event_types() == EVENT_TYPES and event_types() is not EVENT_TYPES


def test_validate_event_names_what_is_missing_or_wrong():
    assert validate_event({"type": "step", "step": 1}) == []
    assert validate_event({"type": "step"}) == ["step: missing step"]
    assert validate_event({"type": "step", "step": "1"}) == [
        "step: step should be <class 'int'>, got '1'"]
    # a count is never a flag, whatever Python says of True == 1
    assert validate_event({"type": "step", "step": True}) == [
        "step: step should be <class 'int'>, got True"]
    assert validate_event({"type": "tool_result", "step": 1, "id": "c", "name": "x",
                           "ok": False, "summary": "s"}) == []
    assert validate_event({"type": "tool_result", "step": 1, "id": "c", "name": "x",
                           "ok": False, "summary": "s", "elapsed_ms": "3"}) == [
        "tool_result: elapsed_ms should be <class 'int'>, got '3'"]
    assert validate_event({"type": "done", "steps": 1, "status": "done", "cost": 0,
                           "tokens": 0, "duration_s": 0}) == []
    assert validate_event({"type": "usage", "step": 1, "source": "tool",
                           "prompt_tokens": 1, "completion_tokens": 0,
                           "cached_tokens": 0, "cache_write_tokens": 0,
                           "total_tokens": 1, "cost": 0.0}) == []
    assert validate_event({"type": "context_trimmed", "step": 1, "reason": "overflow",
                           "removed_chars": 5, "context_chars": 3,
                           "dropped_exchanges": 0, "sent_tokens": None,
                           "limit_tokens": 9}) == []


def test_an_addition_is_within_a_version_and_a_removal_is_not():
    # a key no shape declares is how a version grows
    assert validate_event({"type": "assistant", "text": "x", "lang": "fr"}) == []
    # a key a shape requires gone is a break
    assert validate_event({"type": "assistant"}) == ["assistant: missing text"]


def test_a_tag_the_kernel_does_not_emit_is_never_a_problem():
    assert validate_event({"type": "file_change", "path": "x", "action": "write"}) == []
    assert validate_event({"type": "subagent_progress"}) == []
    assert validate_event({"text": "no tag"}) == []
    assert validate_event({"type": 3}) == []
    assert validate_event("nope") == ["an event is a dict, got str"]


async def test_run_start_announces_the_version_of_the_vocabulary(tmp_path):
    events = await _every_kind(tmp_path)
    starts = [e for e in events if e["type"] == "run_start"]
    assert len(starts) >= 3
    assert {e["events_version"] for e in starts} == {EVENTS_VERSION}
    assert starts[0]["task"] == "hi" and starts[0]["max_steps"] == 5
    assert {"run_start", "done"} <= {e["type"] for e in events}
    # nothing else needs to say it: one announcement per stream is enough
    assert all("events_version" not in e for e in events if e["type"] != "run_start")
