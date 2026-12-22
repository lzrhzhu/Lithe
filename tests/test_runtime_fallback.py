"""The fallback chain: a call the primary endpoint cannot serve now is made
again at the next endpoint and the run stays there; what does not qualify
(a bad request, a refused key, a context rejection); each endpoint through
its own config; the move announced in an event and on the record."""
from __future__ import annotations

import httpx
import pytest

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory,
    ToolRegistry, ToolSpec,
)
from lithe.bundles import AgentHost, JsonlRunStore

from _fakes import echo, tc


def _http_error(status, body="oops"):
    request = httpx.Request("POST", "https://primary/v1/chat/completions")
    response = httpx.Response(status, text=body, request=request)
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=response)


def _cfg(model, transport, **kw):
    return LLMConfig(model=model, base_url=f"https://{model}/v1", api_key="k",
                     transport=transport, **kw)


class _Endpoint:
    """Raises *errors* in order, then answers *results* (else a final text
    naming the model it was asked as)."""

    def __init__(self, errors=(), results=()):
        self._errors = list(errors)
        self._results = list(results)
        self.calls: list[dict] = []
        self.clients: list = []

    async def complete(self, client, **kw):
        self.calls.append(kw)
        self.clients.append(client)
        if self._errors:
            raise self._errors.pop(0)
        if self._results:
            out = dict(self._results.pop(0))
            out.setdefault("tool_calls", [])
            return out
        return {"content": f"answered by {kw['model']}", "tool_calls": []}


def _registry():
    reg = ToolRegistry()
    reg.register(ToolSpec("echo", "e", category=ToolCategory.READ), echo)
    return reg


async def _run(rt, reg, run_id="r"):
    ctx = AgentContext(run_id=run_id, user_id="u")
    stats = RunStats()
    events = [e async for e in rt.run(ctx, [{"role": "user", "content": "hi"}],
                                      reg.specs_for_mode(), stats=stats)]
    return stats, events


def _moves(events):
    return [(e["step"], e["previous"], e["model"], e["error"])
            for e in events if e["type"] == "model_fallback"]


async def test_a_transient_failure_moves_the_run_and_it_stays_there():
    reg = _registry()
    primary = _Endpoint([_http_error(503)])
    backup = _Endpoint(results=[{"tool_calls": [tc()]}, {"content": "all set"}])
    rt = AgentRuntime(reg, _cfg("primary", primary),
                      fallbacks=[_cfg("backup", backup)], max_steps=5)
    stats, events = await _run(rt, reg)
    assert stats.status == "done" and stats.final_text == "all set"
    assert stats.fallbacks == ["backup"]
    assert _moves(events) == [(1, "primary", "backup", "HTTPStatusError: HTTP 503")]
    moved = next(e for e in events if e["type"] == "model_fallback")
    assert moved["run_id"] == "r" and moved["seq"] == 1
    # the step's own events follow the move, on the new endpoint
    assert [e["type"] for e in events][:4] == ["step", "model_fallback", "usage",
                                               "tool_call"]
    assert len(primary.calls) == 1, "a primary that is down is not asked again"
    assert len(backup.calls) == 2
    assert all(c["model"] == "backup" for c in backup.calls)


async def test_each_endpoint_is_taken_once_in_order():
    reg = _registry()
    primary = _Endpoint([_http_error(503)])
    second = _Endpoint([httpx.ConnectError("down")])
    third = _Endpoint()
    rt = AgentRuntime(reg, _cfg("primary", primary),
                      fallbacks=[_cfg("second", second), _cfg("third", third)],
                      max_steps=5)
    stats, events = await _run(rt, reg)
    assert stats.status == "done" and stats.final_text == "answered by third"
    assert stats.fallbacks == ["second", "third"]
    assert _moves(events) == [
        (1, "primary", "second", "HTTPStatusError: HTTP 503"),
        (1, "second", "third", "ConnectError: down"),
    ]


async def test_an_exhausted_chain_fails_as_it_did_without_one():
    reg = _registry()
    primary = _Endpoint([_http_error(503)])
    backup = _Endpoint([_http_error(429)])
    rt = AgentRuntime(reg, _cfg("primary", primary),
                      fallbacks=[_cfg("backup", backup)])
    stats, events = await _run(rt, reg)
    assert stats.status == "failed"
    assert stats.error == "HTTPStatusError: HTTP 429"
    assert stats.fallbacks == ["backup"]
    error = events[-1]
    assert error["type"] == "error" and error["code"] == 429
    assert "429" in error["message"]


@pytest.mark.parametrize("failure", [
    _http_error(404), _http_error(408), _http_error(429), _http_error(500),
    _http_error(502), _http_error(503), _http_error(504), _http_error(529),
    httpx.ConnectError("down"), httpx.ReadTimeout("late"), httpx.PoolTimeout("busy"),
])
async def test_what_falls_back(failure):
    reg = _registry()
    primary = _Endpoint([failure])
    backup = _Endpoint()
    rt = AgentRuntime(reg, _cfg("primary", primary), fallbacks=[_cfg("backup", backup)])
    stats, _events = await _run(rt, reg)
    assert stats.status == "done" and stats.final_text == "answered by backup"


@pytest.mark.parametrize("failure", [
    _http_error(400), _http_error(401), _http_error(403), _http_error(422),
    ValueError("a hook's own error"),
])
async def test_what_stays_put(failure):
    reg = _registry()
    primary = _Endpoint([failure])
    backup = _Endpoint()
    rt = AgentRuntime(reg, _cfg("primary", primary), fallbacks=[_cfg("backup", backup)])
    stats, events = await _run(rt, reg)
    assert stats.status == "failed" and stats.fallbacks == []
    assert backup.calls == []
    assert [e["type"] for e in events if e["type"] == "model_fallback"] == []


async def test_fallback_on_adds_statuses():
    reg = _registry()
    primary = _Endpoint([_http_error(401)])
    backup = _Endpoint()
    rt = AgentRuntime(reg, _cfg("primary", primary), fallbacks=[_cfg("backup", backup)],
                      fallback_on={401, 403})
    stats, events = await _run(rt, reg)
    assert stats.status == "done" and stats.fallbacks == ["backup"]
    assert _moves(events)[0][2] == "backup"


async def test_a_context_rejection_is_trimmed_not_routed_around():
    reg = _registry()
    primary = _Endpoint([_http_error(
        400, "prompt is too long: 213456 tokens > 200000 maximum")])
    backup = _Endpoint()
    rt = AgentRuntime(reg, _cfg("primary", primary), fallbacks=[_cfg("backup", backup)])
    stats, events = await _run(rt, reg)
    assert stats.status == "done" and stats.final_text == "answered by primary"
    assert stats.fallbacks == [] and backup.calls == []
    trimmed = [e for e in events if e["type"] == "context_trimmed"]
    assert len(trimmed) == 1 and trimmed[0]["reason"] == "overflow"
    assert (trimmed[0]["sent_tokens"], trimmed[0]["limit_tokens"]) == (213456, 200000)
    assert len(primary.calls) == 2


async def test_each_endpoint_is_priced_and_spoken_to_by_its_own_config():
    reg = _registry()
    primary = _Endpoint([httpx.ConnectError("down")])
    backup = _Endpoint(results=[{
        "content": "ok", "usage": {"prompt_tokens": 1_000_000,
                                   "completion_tokens": 1_000_000,
                                   "total_tokens": 2_000_000}}])
    # prices are per million tokens
    rt = AgentRuntime(reg, _cfg("primary", primary, pricing={"prompt": 9e6}),
                      fallbacks=[_cfg("backup", backup, pricing={
                          "prompt": 1.0, "completion": 1.0},
                          context_window=1000, extra_body={"vendor": "x"})])
    stats, _events = await _run(rt, reg)
    assert stats.total_cost == pytest.approx(2.0), "priced by the endpoint that answered"
    assert stats.context_window == 1000
    sent = backup.calls[0]
    assert sent["model"] == "backup"
    assert sent["base_url"] == "https://backup/v1"
    assert sent["extra_body"] == {"vendor": "x"}


def test_construction_refuses_what_cannot_serve():
    reg = _registry()
    cfg = _cfg("primary", _Endpoint())
    with pytest.raises(TypeError, match="LLMConfig"):
        AgentRuntime(reg, cfg, fallbacks=["backup"])
    with pytest.raises(ValueError, match="unknown transport"):
        AgentRuntime(reg, cfg, fallbacks=[
            LLMConfig(model="b", base_url="x", api_key="k", transport="nope")])


async def test_a_new_run_starts_at_the_primary_again():
    reg = _registry()
    primary = _Endpoint([_http_error(503)])
    backup = _Endpoint()
    rt = AgentRuntime(reg, _cfg("primary", primary), fallbacks=[_cfg("backup", backup)])
    first, _ = await _run(rt, reg, run_id="r1")
    second, events = await _run(rt, reg, run_id="r2")
    assert first.fallbacks == ["backup"]
    assert second.fallbacks == [] and second.final_text == "answered by primary"
    assert [e["type"] for e in events if e["type"] == "model_fallback"] == []
    assert len(primary.calls) == 2 and len(backup.calls) == 1


async def test_the_owned_client_takes_the_fallbacks_timeout():
    reg = _registry()
    primary = _Endpoint([_http_error(503)])
    backup = _Endpoint()
    rt = AgentRuntime(reg, _cfg("primary", primary, timeout=11),
                      fallbacks=[_cfg("backup", backup, timeout=22)])
    stats, _events = await _run(rt, reg)
    assert stats.status == "done"
    # one client for the run; it took the endpoint now in use
    assert backup.clients[0] is primary.clients[0]
    assert backup.clients[0].timeout == httpx.Timeout(22)


async def test_a_hosts_client_keeps_the_timeout_its_host_set():
    reg = _registry()
    primary = _Endpoint([_http_error(503)])
    backup = _Endpoint()
    async with httpx.AsyncClient(timeout=33) as client:
        rt = AgentRuntime(reg, _cfg("primary", primary, timeout=11),
                          fallbacks=[_cfg("backup", backup, timeout=22)],
                          http_client=client)
        stats, _events = await _run(rt, reg)
        assert stats.status == "done"
        assert backup.clients[0] is client and client.timeout == httpx.Timeout(33)


async def test_the_host_forwards_the_chain_and_reports_the_moves(tmp_path):
    reg = _registry()
    primary = _Endpoint([_http_error(503)])
    backup = _Endpoint()
    store = JsonlRunStore(tmp_path / "runs")
    host = AgentHost(reg, _cfg("primary", primary), store,
                     fallbacks=[_cfg("backup", backup)], max_steps=5)
    stats: dict = {}
    events = [e async for e in host.run(AgentContext(run_id="r1", user_id="u"),
                                        "hi", stats=stats)]
    done = events[-1]
    assert done["type"] == "done" and done["status"] == "done"
    assert done["fallbacks"] == ["backup"] and stats["fallbacks"] == ["backup"]
    assert store.get_run("r1", "u").status == "done"
    # a run that never moves reports nothing of the kind
    primary = _Endpoint()
    backup = _Endpoint()
    host = AgentHost(reg, _cfg("primary", primary), JsonlRunStore(tmp_path / "b"),
                     fallbacks=[_cfg("backup", backup)])
    events = [e async for e in host.run(AgentContext(run_id="r2", user_id="u"), "hi")]
    assert "fallbacks" not in events[-1]
