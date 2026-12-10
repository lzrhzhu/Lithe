"""``session_id``: the neutral conversation identifier a frontend may put on
the wire, and the compatibility promise made to custom transports that
predate it.

Three ways the value is decided: the host's ``LLMConfig.session_id``; the
host's ``AgentContext.extra["session_id"]`` — the cross-run spelling, which
``AgentHost.run`` applies to that run's config (the
``extra["conversation_id"]`` convention) — over it; and, when the host set
neither, the run's id, so every step of one run shares one value with zero
host setup. A subagent speaks under the same session as the run it belongs
to.

Nothing here puts the value on a wire: which endpoint wants it, and where
it goes, is each frontend's knowledge, and no built-in frontend uses one.
``tests/test_wire_fingerprint.py`` holds the built-in protocols' requests
to their recording with a session id set.

A host transport written before the keyword existed must keep working
unchanged: ``make_transport`` wraps one whose methods take neither
``session_id`` nor ``**kwargs`` and drops the keyword on its way in. The
protocol has grown one keyword since, ``protocol`` (which of a
multi-protocol gateway's paths a model takes); a transport written between
the two is owed the same.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, ToolCategory, ToolRegistry,
    ToolResult, ToolSpec,
)
from lithe.bundles import (
    AgentHost, JsonlRunStore, SubagentEngine, SubagentRoster, SubagentSpec,
)
from lithe.bundles.host import llm_config_for_run
from lithe.transports import (
    ChatCompletionsTransport, MessagesTransport, ResponsesTransport,
    make_transport,
)

from _fakes import resp, tc

_MESSAGE = [{"role": "user", "content": "hi"}]


async def _drive(rt, ctx=None, tools=None):
    ctx = ctx or AgentContext(run_id="run-1", user_id="u")
    return [e async for e in rt.run(ctx, [dict(m) for m in _MESSAGE], tools or [])]


class _Recorder:
    """A current transport (``**kwargs``): writes down every keyword it got."""

    def __init__(self, *responses):
        self._it = iter(responses or ({"content": "ok"},))
        self.calls: list[dict] = []
        self.stream_calls: list[dict] = []

    async def complete(self, client, **kw):
        self.calls.append(kw)
        r = next(self._it)
        return {"content": r.get("content", ""),
                "tool_calls": r.get("tool_calls", []), "usage": {},
                "finish_reason": "stop"}

    async def complete_stream(self, client, **kw):
        self.stream_calls.append(kw)
        yield {"delta": "ok"}
        yield {"result": await self.complete(client, **kw)}


class _OldTransport:
    """A host transport written against the 0.2.3 protocol: the keyword
    parameters spelled out, no ``session_id``, no ``**kwargs``."""

    marker = "the host's own attribute"

    def __init__(self):
        self.calls: list[dict] = []
        self.finished = False
        self.closed_early = False

    async def complete(
        self, client, *, base_url, api_key, model, messages, tools=None,
        tool_choice=None, max_tokens=None, temperature=None, attempts=1,
        sleep_429=0.0, sleep_err=0.0, include_reasoning=True,
        reasoning_scope="loop", reasoning_effort=None, extra_body=None,
        extra_headers=None,
    ):
        self.calls.append(dict(messages=messages, model=model))
        return resp("old transport, still fine")

    async def complete_stream(
        self, client, *, base_url, api_key, model, messages, tools=None,
        tool_choice=None, max_tokens=None, temperature=None, attempts=1,
        sleep_429=0.0, sleep_err=0.0, include_reasoning=True,
        reasoning_scope="loop", reasoning_effort=None, extra_body=None,
        extra_headers=None,
    ):
        self.calls.append(dict(messages=messages, model=model, stream=True))
        try:
            for i in range(10):
                await asyncio.sleep(0.01)
                yield {"delta": f"chunk{i} "}
            self.finished = True
            yield {"result": resp("full text")}
        finally:
            self.closed_early = not self.finished


# --- where the value comes from -------------------------------------------------


async def test_the_configured_session_id_reaches_the_frontend():
    assert LLMConfig(model="m", base_url="x", api_key="k").session_id is None
    rec = _Recorder()
    rt = AgentRuntime(None, LLMConfig(model="m", base_url="x", api_key="k",
                                      transport=rec, session_id="cfg-s"))
    events = await _drive(rt)
    assert next(e for e in events if e["type"] == "assistant")
    assert rec.calls[0]["session_id"] == "cfg-s"
    # the streamed call carries it too
    rec = _Recorder()
    rt = AgentRuntime(None, LLMConfig(model="m", base_url="x", api_key="k",
                                      transport=rec, stream=True,
                                      session_id="cfg-s"))
    await _drive(rt)
    assert rec.stream_calls[0]["session_id"] == "cfg-s"


async def test_the_run_id_is_the_fallback_and_one_run_shares_it():
    reg = ToolRegistry()

    async def echo(ctx, args):
        return ToolResult(True, "echoed", "ok")

    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    rec = _Recorder({"tool_calls": [tc("echo", {"x": 1})]}, {"content": "done"},
                    {"content": "again"}, {"content": "nameless"})
    cfg = LLMConfig(model="m", base_url="x", api_key="k", transport=rec)
    rt = AgentRuntime(reg, cfg)

    events = await _drive(rt, AgentContext(run_id="run-42", user_id="u"),
                          reg.specs_for_mode())
    assert next(e for e in events if e["type"] == "assistant")["text"] == "done"
    assert [c["session_id"] for c in rec.calls] == ["run-42", "run-42"]

    # the next run of the same runtime carries its own id
    await _drive(rt, AgentContext(run_id="run-43", user_id="u"))
    assert rec.calls[-1]["session_id"] == "run-43"
    # the host's config object is never written to
    assert cfg.session_id is None

    # a nameless run carries no session, rather than an empty one
    await _drive(rt, AgentContext(run_id="", user_id="u"))
    assert rec.calls[-1]["session_id"] is None


def test_llm_config_for_run_copies_and_only_when_needed():
    cfg = LLMConfig(model="m", base_url="x", api_key="k")
    ctx = AgentContext(run_id="r", user_id="u")
    # nothing on the context: the host's config itself, not a copy
    assert llm_config_for_run(cfg, ctx) is cfg
    # the context says what the config already says: still no copy
    said = replace(cfg, session_id="s")
    assert llm_config_for_run(said, AgentContext(run_id="r", user_id="u",
                                                 extra={"session_id": "s"})) is said
    # a different value: a per-run copy, the shared object untouched
    run_cfg = llm_config_for_run(cfg, AgentContext(run_id="r", user_id="u",
                                                   extra={"session_id": "s"}))
    assert run_cfg is not cfg and run_cfg.session_id == "s"
    assert cfg.session_id is None and run_cfg.model == "m"


async def test_the_context_session_id_is_applied_per_run(tmp_path):
    store = JsonlRunStore(tmp_path)
    rec = _Recorder()
    cfg = LLMConfig(model="m", base_url="x", api_key="k", transport=rec,
                    session_id="cfg-s")
    host = AgentHost(ToolRegistry(), cfg, store)

    # the context's value — the cross-run one — wins over the config's
    events = [e async for e in host.run(
        AgentContext(run_id="r1", user_id="u", extra={"session_id": "ctx-s"}),
        "想一想")]
    assert events[-1]["type"] == "done"
    assert rec.calls[-1]["session_id"] == "ctx-s"

    # the next run, without the key, is back on the config's value: the
    # override lived in that one run's config, never in the host's
    events = [e async for e in host.run(AgentContext(run_id="r2", user_id="u"),
                                        "再想想")]
    assert rec.calls[-1]["session_id"] == "cfg-s"
    assert host.llm_config is cfg and cfg.session_id == "cfg-s"

    # with neither, the run's id
    plain = AgentHost(ToolRegistry(), replace(cfg, session_id=None), store)
    events = [e async for e in plain.run(AgentContext(run_id="r3", user_id="u"),
                                         "想想")]
    assert rec.calls[-1]["session_id"] == "r3"


async def test_a_subagent_speaks_under_the_same_session(tmp_path):
    """A delegation inherits the session both ways — the host's config
    (through ``_llm_for``'s ``dataclasses.replace``) and the context key —
    and falls back to the run's id like anyone else."""
    for configured, on_context, expected in ((None, "ctx-s", "ctx-s"),
                                             ("cfg-s", None, "cfg-s"),
                                             (None, None, "r")):
        store = JsonlRunStore(tmp_path / f"{configured}-{on_context}")
        rec = _Recorder({"content": "done"})
        host = AgentHost(ToolRegistry(),
                         LLMConfig(model="m", base_url="x", api_key="k",
                                   transport=rec, session_id=configured),
                         store)
        engine = SubagentEngine(host, SubagentRoster([
            SubagentSpec("w", "worker", "d", [], "你是工人。")]))
        ctx = AgentContext(run_id="r", user_id="u",
                           extra={"session_id": on_context} if on_context else {})
        stats, _ = await engine.run("w", "task", ctx)
        assert stats.status == "done", (configured, on_context, stats.error)
        assert [c["session_id"] for c in rec.calls] == [expected]


# --- a host transport that predates the keyword ---------------------------------


async def test_a_transport_predating_session_id_keeps_working():
    old = _OldTransport()
    # what the runtime now sends would be a TypeError mid-run, unwrapped
    with pytest.raises(TypeError):
        await old.complete(None, session_id="run-1")

    rt = AgentRuntime(None, LLMConfig(model="m", base_url="x", api_key="k",
                                      transport=old))
    events = await _drive(rt)
    answer = next(e for e in events if e["type"] == "assistant")
    assert answer["text"] == "old transport, still fine"
    assert len(old.calls) == 1 and "session_id" not in old.calls[0]
    # everything else arrived as it always did
    assert old.calls[0]["model"] == "m"


class _SessionEraTransport:
    """A host transport written when ``session_id`` existed and ``protocol``
    did not: the one spelled out, the other neither spelled nor absorbed."""

    def __init__(self):
        self.calls: list[dict] = []

    async def complete(
        self, client, *, base_url, api_key, model, messages, tools=None,
        tool_choice=None, max_tokens=None, temperature=None, attempts=1,
        sleep_429=0.0, sleep_err=0.0, include_reasoning=True,
        reasoning_scope="loop", reasoning_effort=None, extra_body=None,
        extra_headers=None, session_id=None,
    ):
        self.calls.append(dict(model=model, session_id=session_id))
        return resp("written after session_id, before protocol")


async def test_a_transport_predating_only_protocol_keeps_working():
    old = _SessionEraTransport()
    rt = AgentRuntime(None, LLMConfig(model="m", base_url="x", api_key="k",
                                      transport=old, protocol="chat"))
    events = await _drive(rt)
    answer = next(e for e in events if e["type"] == "assistant")
    assert answer["text"] == "written after session_id, before protocol"
    # the keyword it knows arrived; the one it predates never reached it
    assert old.calls == [{"model": "m", "session_id": "run-1"}]


async def test_a_current_transport_is_given_the_protocol():
    rec = _Recorder()
    rt = AgentRuntime(None, LLMConfig(model="m", base_url="x", api_key="k",
                                      transport=rec, protocol="messages"))
    await _drive(rt)
    assert rec.calls[0]["protocol"] == "messages"
    assert rec.stream_calls == []


def test_make_transport_wraps_only_what_cannot_take_the_keyword():
    builtin = ChatCompletionsTransport()
    assert make_transport(builtin) is builtin
    assert isinstance(make_transport("responses"), ResponsesTransport)
    assert isinstance(make_transport("messages"), MessagesTransport)
    # a host transport with ``**kwargs`` absorbs the keyword: as-is
    recorder = _Recorder()
    assert make_transport(recorder) is recorder

    old = _OldTransport()
    wrapped = make_transport(old)
    assert wrapped is not old
    # the wrapper is transparent: the host's own attributes read through
    assert wrapped.marker == old.marker
    assert not hasattr(wrapped, "never_there")
    # a transport without complete_stream still reads as without one
    class _PlainOnly(_OldTransport):
        complete_stream = None
    assert getattr(make_transport(_PlainOnly()), "complete_stream", None) is None


async def test_a_legacy_stream_transport_is_relayed_and_closed_on_cancel():
    """The wrapper relays a legacy ``complete_stream`` without the keyword,
    and a cancellation mid-generation still closes the legacy stream instead
    of paying for the rest of it."""
    old = _OldTransport()
    rt = AgentRuntime(ToolRegistry(),
                      LLMConfig(model="m", base_url="x", api_key="k",
                                transport=old, stream=True))
    saw_delta = {"v": False}
    events = []
    async for ev in rt.run(AgentContext(run_id="r", user_id="u"),
                           [dict(m) for m in _MESSAGE], [],
                           stop=lambda: saw_delta["v"]):
        events.append(ev)
        if ev["type"] == "assistant_delta":
            saw_delta["v"] = True

    assert events[-1]["type"] == "cancelled"
    assert old.closed_early is True and old.finished is False
    assert len(old.calls) == 1 and old.calls[0]["stream"] is True

    # run to completion through the same wrapper: deltas and result arrive
    old = _OldTransport()
    rt = AgentRuntime(ToolRegistry(),
                      LLMConfig(model="m", base_url="x", api_key="k",
                                transport=old, stream=True))
    events = await _drive(rt)
    deltas = [e for e in events if e["type"] == "assistant_delta"]
    assert len(deltas) == 10
    assert events[-2]["type"] == "assistant" and old.finished is True
