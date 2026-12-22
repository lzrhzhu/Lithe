"""ask_structured: one answer of a given JSON shape, outside the tool loop.
The schema travels in the prompt (no wire field), the answer is read out of
whatever the model wrote and checked with the tool-argument check, asked
again when it fails, and every call's usage is counted; the hooks see each
call under its own purpose."""
from __future__ import annotations

import pytest

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolRegistry,
)
from lithe.bundles import AgentHost, JsonlRunStore
from lithe.runtime.loop import _check_schema, _parse_json_value

from _fakes import KwTransport, Sink

SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}, "days": {"type": "integer"},
                   "plan": {"type": "array", "items": {"type": "string"}}},
    "required": ["city", "days"],
}
GOOD = '{"city": "Paris", "days": 3, "plan": ["louvre", "seine"]}'
USAGE = {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50}


def _runtime(results, *, hooks=None, sinks=(), **cfg):
    transport = KwTransport(results)
    rt = AgentRuntime(
        ToolRegistry(),
        LLMConfig(model="m", base_url="https://x/v1", api_key="k",
                  transport=transport, **cfg),
        sinks=list(sinks),
        before_model_call=getattr(hooks, "on_before", None) if hooks else None,
        after_model_call=getattr(hooks, "on_after", None) if hooks else None)
    return rt, transport


async def _ask(rt, task="Plan a trip.", schema=SCHEMA, **kw):
    return await rt.ask_structured(AgentContext(run_id="r", user_id="u"),
                                   task, schema, **kw)


async def test_a_valid_answer_is_read_and_checked():
    rt, transport = _runtime([{"content": GOOD, "usage": USAGE}])
    answer = await _ask(rt)
    assert answer.ok and answer.error is None and answer.repairs == 0
    assert answer.data == {"city": "Paris", "days": 3, "plan": ["louvre", "seine"]}
    assert answer.raw == GOOD
    (call,) = transport.calls
    assert call["model"] == "m" and call["base_url"] == "https://x/v1"
    assert "tools" not in call, "nothing only a loop needs is sent"
    system, user = call["messages"]
    assert user == {"role": "user", "content": "Plan a trip."}
    assert "JSON Schema" in system["content"]
    assert '"required"' in system["content"] and '"days"' in system["content"]


async def test_the_hosts_sentence_goes_first_and_the_session_id_is_sent():
    rt, transport = _runtime([{"content": GOOD}], session_id="s-1")
    await _ask(rt, system="You plan frugal trips.")
    system = transport.calls[0]["messages"][0]["content"]
    assert system.startswith("You plan frugal trips.\n\n")
    assert transport.calls[0]["session_id"] == "s-1"


@pytest.mark.parametrize("text", [
    'Sure! {"city": "Paris", "days": 3}',
    '```json\n{"city": "Paris", "days": 3}\n```',
    '{"city": "Paris", "days": 3} — hope that helps.',
])
async def test_prose_and_fences_around_the_value_are_tolerated(text):
    rt, _transport = _runtime([{"content": text}])
    answer = await _ask(rt)
    assert answer.ok and answer.data == {"city": "Paris", "days": 3}


async def test_a_wrong_answer_is_asked_again_with_what_was_wrong():
    rt, transport = _runtime([{"content": '{"city": "Paris", "days": "three"}'},
                              {"content": GOOD}])
    answer = await _ask(rt)
    assert answer.ok and answer.repairs == 1
    assert answer.data["days"] == 3
    first, second = (c["messages"] for c in transport.calls)
    assert second[:2] == first
    assert second[2] == {"role": "assistant",
                         "content": '{"city": "Paris", "days": "three"}'}
    repair = second[3]["content"]
    assert repair.startswith("That answer could not be used: ")
    assert "days" in repair and "integer" in repair


async def test_the_last_wrong_answer_is_reported_not_repaired_forever():
    rt, transport = _runtime([{"content": '{"days": 3}'},
                              {"content": "nope"}])
    answer = await _ask(rt, repairs=1)
    assert not answer.ok and answer.repairs == 1 and answer.data is None
    assert answer.raw == "nope"
    assert answer.error == "no JSON value in the answer"
    assert len(transport.calls) == 2


async def test_zero_repairs_makes_one_call():
    rt, transport = _runtime([{"content": '{"days": 3}'}, {"content": GOOD}])
    answer = await _ask(rt, repairs=0)
    assert not answer.ok and answer.repairs == 0
    assert "city" in answer.error, "the problem names the missing key"
    assert len(transport.calls) == 1


@pytest.mark.parametrize("text", ["", "   ", "I cannot help with that.", "{broken"])
async def test_when_nothing_can_be_read(text):
    answer_, problem = _parse_json_value(text)
    assert answer_ is None and problem
    rt, _transport = _runtime([{"content": text}])
    answer = await _ask(rt, repairs=0)
    assert not answer.ok and answer.error


async def test_an_array_or_a_scalar_is_checked_the_same_way():
    rt, _transport = _runtime([{"content": "[1, 2, 3]"}, {"content": "42"},
                              {"content": '["a"]'}])
    numbers = {"type": "array", "items": {"type": "integer"}}
    assert (await _ask(rt, schema=numbers)).data == [1, 2, 3]
    assert (await _ask(rt, schema={"type": "integer"})).data == 42
    answer = await _ask(rt, schema=numbers, repairs=0)
    assert not answer.ok and "integer" in answer.error


def test_the_check_names_the_spot_and_treats_a_bare_schema_as_nothing():
    nested = {"type": "object", "properties": {
        "stay": {"type": "object",
                 "properties": {"city": {"type": "string"}},
                 "required": ["city"]}}}
    assert _check_schema({"stay": {"city": "Paris"}}, nested) is None
    assert _check_schema({"stay": {}}, nested) == "缺少必填参数 stay.city"
    assert _check_schema({"stay": {"city": 4}}, nested) == "参数 stay.city 应为 string，得到 int"
    assert _check_schema({"city": "Rome"}, SCHEMA) == "缺少必填参数 days"
    assert _check_schema(["Paris"], SCHEMA) == "应为 object，得到 list"
    # a schema that is not an object checks nothing, as it does for a tool
    assert _check_schema(object(), "string") is None
    assert _check_schema(None, True) is None


async def test_every_call_is_counted_and_announced():
    sink = Sink()
    rt, _transport = _runtime([{"content": '{"days": "x"}', "usage": USAGE},
                               {"content": GOOD, "usage": USAGE}], sinks=[sink])
    stats = RunStats()
    answer = await _ask(rt, stats=stats)
    assert answer.ok and answer.repairs == 1
    assert stats.total_tokens == 100 and stats.prompt_tokens == 80
    announced = [e for e in sink.events if e["type"] == "usage"]
    assert [(e["source"], e["total_tokens"]) for e in announced] == [
        ("structured", 50), ("structured", 50)]
    assert all("tool" not in e and e["step"] == 0 for e in announced)


async def test_a_stats_of_its_own_when_the_host_passes_none():
    rt, _transport = _runtime([{"content": GOOD, "usage": USAGE}])
    answer = await _ask(rt)
    assert answer.ok
    assert rt._seqs == {}, "a counter made for the call goes with it"


async def test_the_hooks_see_each_call_under_its_own_purpose():
    seen: list[tuple[str, str]] = []

    class Hooks:
        async def on_before(self, ctx, call):
            seen.append(("before", call["purpose"]))
            assert call["tools"] is None and call["step"] == 0
            return {"max_tokens": 500}

        async def on_after(self, ctx, call, result):
            seen.append(("after", call["purpose"]))
            return None

    rt, transport = _runtime([{"content": GOOD}], hooks=Hooks())
    answer = await _ask(rt)
    assert answer.ok
    assert seen == [("before", "structured"), ("after", "structured")]
    assert transport.calls[0]["max_tokens"] == 500


async def test_a_raising_hook_raises_here():
    class Hooks:
        async def on_before(self, ctx, call):
            raise PermissionError("prompt blocked")

    rt, transport = _runtime([{"content": GOOD}], hooks=Hooks())
    with pytest.raises(PermissionError):
        await _ask(rt)
    assert transport.calls == []


async def test_the_host_asks_with_its_session_id_and_stores_nothing(tmp_path):
    transport = KwTransport([{"content": GOOD, "usage": USAGE}])
    store = JsonlRunStore(tmp_path / "runs")
    host = AgentHost(ToolRegistry(),
                     LLMConfig(model="m", base_url="https://x/v1", api_key="k",
                               transport=transport), store)
    ctx = AgentContext(run_id="r", user_id="u", extra={"session_id": "conv-7"})
    stats = RunStats()
    answer = await host.ask_structured(ctx, "Plan.", SCHEMA, stats=stats)
    assert answer.ok and stats.total_tokens == 50
    assert transport.calls[0]["session_id"] == "conv-7"
    assert store.list_runs("u") == [] and store.messages_for_run("r", "u") == []
