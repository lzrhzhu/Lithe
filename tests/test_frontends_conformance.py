"""Every frontend through the same exercise.

The behaviors a frontend must have, whoever the vendor is (the plan's
conformance suite), asserted on each pack in ``_conformance.PACKS`` — the
three protocol frontends on synthetic replies, the OpenCode Go frontend's
three routes on replies recorded from its live Go root, the DeepSeek,
DashScope Beijing and Moonshot CN frontends on replies recorded from their
endpoints, and the Kimi Code frontend on the synthetic replies (nothing was
recorded from that endpoint: its frontend was read of its documentation):

1. a call without tools answers, on the right wire;
2. a tool loop sends a well-formed conversation: user → (reasoning) →
   call → result;
3. streamed deltas add up to the final result;
4. usage comes back in the normalized shape;
5. reasoning is lifted off the reply, and goes back on the next request
   only where the frontend's rule says so;
6. a stream cancelled mid-generation is closed, not paid for;
7. every request names the kernel once — ``User-Agent: lithe/<version>``
   (``_assert_wire``; whose word wins is ``tests/test_user_agent.py``).

A failure names the frontend: that is the point — one suite, every
frontend, and a vendor that joins the registry without a pack fails the
last test instead of quietly shipping unchecked.

The recorded packs are tied to the script that records them,
``examples/verify_vendors.py``: the last tests hold each pack to its
recorder — one probe set (and, for OpenCode Go, one splice) — so a pack
re-recorded from its endpoint is a pack this suite runs.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from lithe import __version__

from _conformance import (
    ASK, PACKS, TEXT_ASK, TOOL_CALL_ARGS, TOOL_RESULT, _registry, call_of,
    call_of_stream, content_of, drive, recorded, recorded_deepseek, uncovered_frontends,
    wire_kinds, wire_tool_result,
)

PACK_IDS = [pack.name for pack in PACKS]
BOTH = pytest.mark.parametrize("stream", [False, True], ids=["plain", "stream"])
EVERY = pytest.mark.parametrize("pack", PACKS, ids=PACK_IDS)


def _assert_wire(pack, request: dict) -> None:
    """Method, address, auth, session and the kernel's name: what the
    frontend alone decides."""
    assert request["method"] == "POST" and request["url"] == pack.url
    headers = request["headers"]
    for name, value in pack.auth.items():
        assert headers.get(name) == value, name
    if pack.session_header:
        assert headers.get(pack.session_header) == pack.session_id
    else:
        assert "x-opencode-session" not in headers
    assert request["user_agent"] == [f"lithe/{__version__}"], request["user_agent"]


# 1. a call without tools --------------------------------------------------------


@BOTH
@EVERY
async def test_a_call_without_tools_answers_on_the_right_wire(pack, stream):
    run = await drive(pack, stream=stream, kind="text")
    assert run.status == "done", run.events[-1]
    assert run.final_text == content_of(pack.protocol, pack.samples["text"])
    (request,) = run.requests
    _assert_wire(pack, request)
    # nothing is advertised and nothing is forced on a no-tool call
    assert "tools" not in request["body"] and "tool_choice" not in request["body"]


# 2. a tool loop -----------------------------------------------------------------


@BOTH
@EVERY
async def test_a_tool_loop_sends_a_well_formed_conversation(pack, stream):
    run = await drive(pack, stream=stream)
    assert run.status == "done", run.events[-1]
    step1, step2 = (pack.samples[k] for k in ("step1", "step2"))
    # a recorded stream is another generation of the turn than its plain
    # reply: a streamed run is held to the stream's own call
    call = (call_of(pack.protocol, step1) if not stream
            else call_of_stream(pack.protocol, pack.samples["step1_sse"]))

    # step 1: the call came back in the unified shape and was executed
    (tool_call,) = run.tap.results[0]["tool_calls"]
    assert tool_call["id"] == call["id"]
    assert tool_call["function"]["name"] == call["name"]
    assert json.loads(tool_call["function"]["arguments"]) == TOOL_CALL_ARGS
    assert [e["name"] for e in run.events if e["type"] == "tool_call"] == [call["name"]]

    # step 2: the same wire, carrying user → (reasoning) → call → result
    assert [r["url"] for r in run.requests] == [pack.url] * 2
    _assert_wire(pack, run.requests[1])
    # and each request named the kernel, once
    assert [r["user_agent"] for r in run.requests] == [[f"lithe/{__version__}"]] * 2
    kinds = wire_kinds(pack.protocol, run.requests[1]["body"])
    assert kinds == ["user"] + (["reasoning"] if pack.replays_reasoning else []) + [
        "call", "result"], kinds
    answered, text = wire_tool_result(pack.protocol, run.requests[1]["body"])
    assert answered == call["id"] and text == TOOL_RESULT

    # and the run ended with the model's answer to the tool's result
    assert run.final_text == run.tap.results[1]["content"]
    if not stream:  # a recorded stream is another generation of the same turn
        assert run.final_text == content_of(pack.protocol, step2)


# 3. streamed deltas add up to the result ---------------------------------------


@EVERY
async def test_streamed_deltas_add_up_to_the_final_result(pack):
    run = await drive(pack, stream=True)
    assert run.status == "done", run.events[-1]
    # two streamed calls, each with its own deltas
    assert len(run.tap.deltas) == 2
    for deltas, result in zip(run.tap.deltas, run.tap.results, strict=True):
        assert "".join(deltas) == result["content"]
    # the runtime's own text is the transport's, deltas lost nothing
    assert run.final_text == run.tap.results[1]["content"]
    streamed = [e["text"] for e in run.events if e["type"] == "assistant_delta"]
    assert streamed == run.tap.deltas[0] + run.tap.deltas[1]


# 4. usage -----------------------------------------------------------------------


@BOTH
@EVERY
async def test_usage_comes_back_in_the_normalized_shape(pack, stream):
    run = await drive(pack, stream=stream)
    assert run.status == "done", run.events[-1]
    assert len(run.tap.results) == 2
    for result in run.tap.results:
        usage = result["usage"]
        assert all(isinstance(usage[k], int) for k in
                   ("prompt_tokens", "completion_tokens", "total_tokens")), usage
        assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
        assert usage["prompt_tokens"] > 0 and usage["completion_tokens"] > 0
    # and the run's usage events are the transport's numbers, call for call
    events = [e for e in run.events if e["type"] == "usage"]
    assert [e["total_tokens"] for e in events] == [r["usage"]["total_tokens"] for r in run.tap.results]


# 5. reasoning -------------------------------------------------------------------


@BOTH
@EVERY
async def test_reasoning_is_lifted_and_replayed_by_the_frontend_rule(pack, stream):
    # lifted: a reply that carries reasoning yields reasoning items
    text = await drive(pack, stream=stream, kind="text")
    assert len(text.tap.results[0]["reasoning"]) >= 1

    # replayed — or not — by rule, on the request that follows a tool call
    run = await drive(pack, stream=stream)
    lifted = len(run.tap.results[0]["reasoning"])
    on_the_wire = "reasoning" in wire_kinds(pack.protocol, run.requests[1]["body"])
    if pack.replays_reasoning:
        assert lifted >= 1 and on_the_wire, "a frontend that replays must have something to replay"
    else:
        assert not on_the_wire


# 6. a cancelled stream is closed ------------------------------------------------


@EVERY
async def test_a_stream_cancelled_mid_generation_is_closed(pack):
    run = await drive(pack, stream=True, kind="text", slow=True,
                      cancel_after_first_delta=True)
    assert run.status == "cancelled"
    assert [e["type"] for e in run.events] == ["step", "assistant_delta", "cancelled"]
    # the frontend's stream generator was closed before it finished: the rest
    # of the generation was not read, and nothing was recorded of it
    assert run.tap.stream_closed is True and run.tap.stream_finished is False
    assert not any(e["type"] in ("assistant", "usage") for e in run.events)


# -- the suite covers what is registered ----------------------------------------


def test_every_registered_frontend_has_a_pack():
    assert uncovered_frontends() == []


def test_the_packs_cover_each_protocol_on_a_builtin_and_a_vendor():
    for protocol in ("chat", "responses", "messages"):
        names = [p.name for p in PACKS if p.protocol == protocol]
        # the protocol's own pack first, then at least one vendor's ("<vendor>:<protocol>")
        assert names[0] == protocol, names
        assert any(":" in name for name in names[1:]), names


# -- the pack and the script that records it ----------------------------------------


def _recorder():
    """``examples/verify_vendors.py`` loaded as a module: a script, not a package."""
    path = Path(__file__).resolve().parents[1] / "examples" / "verify_vendors.py"
    spec = importlib.util.spec_from_file_location("verify_vendors", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_pack_is_what_the_recorder_records():
    """The replies replayed here were taken from the endpoint by
    ``examples/verify_vendors.py --record``. One probe set, one splice: the
    script asks the same three requests, and builds the same pair out of the
    same single replies — so a pack re-recorded from the endpoint runs here
    unchanged."""
    recorder = _recorder()
    assert (recorder.ASK, recorder.TEXT_ASK, recorder.TOOL_RESULT) == (ASK, TEXT_ASK, TOOL_RESULT)
    tool = _registry().spec("get_weather")
    assert (recorder.WEATHER["description"], recorder.WEATHER["parameters"]) == (
        tool.description, tool.parameters)
    pack = recorded()
    assert pack["models"] == recorder.OC_RECORD_MODELS
    assert pack["_spliced"] == recorder._SPLICED

    # the pair that is not a single recorded reply: rebuilt from the single
    # ones it was made of, byte for byte
    route = pack["responses"]
    pair = ("step1_with_reasoning", "step1_with_reasoning_sse")
    committed = {key: route[key] for key in pair}
    for key in pair:
        del route[key]
    recorder._with_reasoning(route)
    assert {key: route[key] for key in pair} == committed


def test_the_deepseek_pack_is_what_the_recorder_records():
    """The same tie for DeepSeek's pack: the probe set, the model and the
    root the recorder names, and what the recorder holds each recorded pair
    to — a chain on both replies of ``text`` and ``step1``, and the probe's
    tool call on ``step1``."""
    recorder = _recorder()
    pack = recorded_deepseek()
    assert pack["models"] == recorder.DS_RECORD_MODELS
    assert pack["root"] == recorder.DS_ROOT
    assert sorted(pack["chat"]) == sorted(
        kind + suffix for kind in ("text", "step1", "step2") for suffix in ("", "_sse"))
    for kind in ("text", "step1"):
        assert recorder._ds_with_chain(pack["chat"][kind],
                                       recorder._ds_stream_facts(pack["chat"][kind + "_sse"]))
    assert recorder._ds_called(recorder._ds_plain_facts(pack["chat"]["step1"]))
    assert recorder._ds_called(recorder._ds_stream_facts(pack["chat"]["step1_sse"]))
