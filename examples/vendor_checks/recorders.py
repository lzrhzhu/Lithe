"""The sample packs the offline conformance suite replays: one recorder per
vendor, each reading its replies with that vendor's own fact readers."""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date

from .common import (
    ASK, TEXT_ASK, TOOL_RESULT, _sid, _brief, _frames, _tool, _user, _body, OPENCODE_GO,
    OC_PATHS, OC_VERSION, Endpoint, _message,
)
from .opencode_go import OC_RECORD_MODELS
from .deepseek import DS_PATH, _ds_turn, _ds_result, _ds_stream_facts, _ds_called
from .dashscope_beijing import (
    DASH_PATH, DASH_RULE_MODELS, _dash_ask, _dash_turn, _dash_result, _dash_called,
    _dash_plain_calls, _dash_stream_facts,
)
from .moonshot_cn import (
    MS_PATH, _MsEndpoint, _ms_turn, _ms_result, _ms_called, _ms_plain_calls, _ms_stream_facts,
)

__all__ = [
    "_SPLICED", "_dash_record_route", "_dash_record_turn", "_dash_with_chain",
    "_ds_plain_facts", "_ds_record_route", "_ds_record_turn", "_ds_with_chain",
    "_ms_record_turn", "_record_requests", "_record_route", "_record_second", "_splice_sse",
    "_with_reasoning", "ms_record_route", "record_dashscope_beijing_pack",
    "record_deepseek_pack", "record_moonshot_cn_pack", "record_pack",
]


# -- the sample pack ------------------------------------------------------------------

_SPLICED = (
    "responses.step1_with_reasoning and responses.step1_with_reasoning_sse are the two "
    "samples that are not a single recorded reply: the model emitted no reasoning item "
    "before a tool call in any turn recorded, so each is the recorded reasoning item of "
    "responses.text followed by the recorded function_call of responses.step1. They exist "
    "so that the offline conformance run has a reasoning item to hand back on the "
    "Responses path, plain and streamed -- which the live endpoint was checked to accept. "
    "In the stream the reasoning item's two events (out of text_sse) come ahead of the "
    "function call's events (out of step1_sse), with output indexes and sequence numbers "
    "renumbered and the terminal event's output list carrying both items; usage is step1's "
    "as recorded. Events were re-serialized by Python, so a cost may be spelled 1.46e-05 "
    "where the gateway wrote 0.0000146 -- the same number."
)


def _record_requests(api: str, model: str) -> dict:
    """A route's ``text`` and ``step1`` requests, in the shape the kernel sends."""
    limits = {"chat": (400, 800), "messages": (600, 2048), "responses": (1024, 2048)}
    out = {}
    for kind, ask, limit in (("text", TEXT_ASK, limits[api][0]), ("step1", ASK, limits[api][1])):
        limit_key = "max_output_tokens" if api == "responses" else "max_tokens"
        body = _body(api, model, ask, **{limit_key: limit})
        if kind == "step1":
            body["tools"] = _tool(api)
            body["tool_choice"] = {"type": "auto"} if api == "messages" else "auto"
        if api == "responses":
            body["include"] = ["reasoning.encrypted_content"]
        out[kind] = body
    return out


def _record_second(api: str, model: str, first: dict) -> dict:
    """The ``step2`` request: the assistant's tool call and the tool's answer,
    in the shape the kernel sends them."""
    if api == "chat":
        turn = {k: v for k, v in _message(first).items() if k != "reasoning_content"}
        turn["role"] = "assistant"
        body = {"model": model, "max_tokens": 800, "messages": [
            _user("chat", ASK), turn,
            {"role": "tool", "tool_call_id": turn["tool_calls"][0]["id"], "content": TOOL_RESULT}]}
    elif api == "messages":
        blocks = [dict(b) for b in first["content"]]
        body = {"model": model, "max_tokens": 2048, "messages": [
            _user("messages", ASK), {"role": "assistant", "content": blocks},
            {"role": "user", "content": [
                {"type": "tool_result", "content": TOOL_RESULT,
                 "tool_use_id": next(b["id"] for b in blocks if b["type"] == "tool_use")}]}]}
    else:
        call = next(item for item in first["output"] if item["type"] == "function_call")
        body = {"model": model, "max_output_tokens": 2048, "include": ["reasoning.encrypted_content"],
                "input": [_user("responses", ASK), *[dict(item) for item in first["output"]],
                          {"type": "function_call_output", "call_id": call["call_id"],
                           "output": TOOL_RESULT}]}
    body["tools"] = _tool(api)
    body["tool_choice"] = {"type": "auto"} if api == "messages" else "auto"
    return body


async def _record_route(e: Endpoint, api: str) -> dict:
    """One route's six replies: three turns, each plain and as SSE."""
    model, path = OC_RECORD_MODELS[api], OC_PATHS[api]
    session, out, first = _sid(), {}, None
    headers = OC_VERSION if api == "messages" else None

    async def send(body: dict, *, stream: bool) -> tuple[int, str]:
        if stream:
            streamed = {**body, "stream": True}
            if api == "chat":
                streamed["stream_options"] = {"include_usage": True}
            return await e.stream(path, streamed, session=session, extra=headers)
        status, _, text = await e.post(path, body, session=session, extra=headers)
        return status, text

    plan = [(kind, stream, body) for kind, body in _record_requests(api, model).items()
            for stream in (False, True)]
    for kind, stream, body in plan:
        status, text = await send(body, stream=stream)
        if status != 200:
            raise SystemExit(f"recording {api} {kind} ({'stream' if stream else 'plain'}): "
                             f"HTTP {status} {_brief(text, 160)}")
        out[f"{kind}_sse" if stream else kind] = text if stream else json.loads(text)
        if kind == "step1" and not stream:
            first = json.loads(text)
    for stream in (False, True):
        status, text = await send(_record_second(api, model, first), stream=stream)
        if status != 200:
            raise SystemExit(f"recording {api} step2 ({'stream' if stream else 'plain'}): "
                             f"HTTP {status} {_brief(text, 160)}")
        out["step2_sse" if stream else "step2"] = text if stream else json.loads(text)
    return out


def _splice_sse(text_sse: str, step1_sse: str) -> str:
    """One stream out of two: the reasoning item's events, out of the plain
    answer's, ahead of the function call's, out of the tool-call turn's —
    output indexes and sequence numbers renumbered, the terminal event's
    output list carrying both items."""
    def parse(frame: str) -> tuple[str, dict]:
        event = next(line[6:].strip() for line in frame.splitlines() if line.startswith("event:"))
        data = "\n".join(line[5:].strip() for line in frame.splitlines() if line.startswith("data:"))
        return event, json.loads(data)

    def build(event: str, payload: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(payload, separators=(',', ':'), ensure_ascii=False)}\n\n"

    text, call = [parse(f) for f in _frames(text_sse)], [parse(f) for f in _frames(step1_sse)]
    reasoning = [(event, payload) for event, payload in text
                 if (payload.get("item") or {}).get("type") == "reasoning"]
    if not reasoning or [event for event, _ in call[:2]] != ["response.created", "response.in_progress"]:
        raise SystemExit("the recorded streams do not splice: " + (
            "the streamed plain answer carries no reasoning item (record again: "
            "the model does not give one every time)" if not reasoning else
            "the tool-call stream does not open with response.created / response.in_progress"))
    item = reasoning[-1][1]["item"]  # as the stream's own output_item.done event gave it
    out, seq = [], 0
    for event, payload in call[:2]:
        out.append(build(event, {**payload, "sequence_number": seq}))
        seq += 1
    for event, payload in reasoning:
        out.append(build(event, {**payload, "sequence_number": seq, "output_index": 0}))
        seq += 1
    for event, payload in call[2:-1]:  # the function call's events, now at index 1
        out.append(build(event, {**payload, "sequence_number": seq, "output_index": 1}))
        seq += 1
    event, payload = call[-1]
    response = payload.get("response") or {}
    payload = {**payload, "sequence_number": seq,
               "response": {**response, "output": [item, *response.get("output", [])]}}
    out.append(build(event, payload))
    return "".join(out)


def _with_reasoning(route: dict) -> None:
    """Give the Responses route a tool-call turn that carries a reasoning item."""
    reasoning = [item for item in route["text"]["output"] if item.get("type") == "reasoning"]
    already = any(item.get("type") == "reasoning" for item in route["step1"]["output"])
    if already or not reasoning:
        raise SystemExit("the recorded replies do not splice: " + (
            "the tool-call turn already carries a reasoning item (drop the spliced pair from"
            " tests/_conformance.py and use step1 as it is)" if already else
            "the plain answer carries no reasoning item (record again: the model does not"
            " give one every time)"))
    route["step1_with_reasoning"] = {**route["step1"],
                                     "output": [reasoning[-1], *route["step1"]["output"]]}
    route["step1_with_reasoning_sse"] = _splice_sse(route["text_sse"], route["step1_sse"])


async def record_pack(root: str, key: str) -> dict:
    """The conformance suite's sample pack, from the endpoint."""
    e = Endpoint(root, key)
    try:
        routes = {api: await _record_route(e, api) for api in OC_PATHS}
    finally:
        await e.close()
    _with_reasoning(routes["responses"])
    plan = "Go" if e.root == OPENCODE_GO else "pay-as-you-go"
    return {
        "_about": f"Real responses of the OpenCode gateway, recorded on {date.today().isoformat()} "
                  f"from the {plan} root ({e.root}) with examples/verify_vendors.py's probe set. "
                  "Response bodies only: no request header, no credential and no account identifier "
                  "is in this file. Non-streamed replies are stored as parsed JSON; streamed replies "
                  "as the raw SSE text the gateway sent. Each route has three replies -- a plain "
                  "answer (text), a turn that calls a tool (step1) and the answer after the tool's "
                  "result (step2) -- each plain and as SSE (*_sse).",
        "_spliced": _SPLICED,
        "models": dict(OC_RECORD_MODELS),
        "recorded": date.today().isoformat(),
        "root": e.root,
        **routes,
    }


# -- the DeepSeek sample pack --------------------------------------------------------


async def _ds_record_turn(e: Endpoint, body: dict, ok: Callable[[dict, dict], bool], what: str) -> dict:
    """One turn's two replies, plain and as SSE: the first pair, of at most
    three asked, of which both satisfy ``ok``."""
    for _ in range(3):
        status, _, text = await e.post(DS_PATH, body)
        if status != 200:
            raise SystemExit(f"recording {what}: HTTP {status} {_brief(text, 160)}")
        status, sse = await e.stream(DS_PATH, {**body, "stream_options": {"include_usage": True}})
        if status != 200:
            raise SystemExit(f"recording {what} (stream): HTTP {status} {_brief(sse, 160)}")
        plain = json.loads(text)
        if ok(plain, _ds_stream_facts(sse)):
            return {what: plain, f"{what}_sse": sse}
    raise SystemExit(f"recording {what}: three generations, none with a chain on both the "
                     "plain and the streamed reply (record again)")


def _ds_plain_facts(plain: dict) -> dict:
    """A plain reply, in the shape :func:`_ds_stream_facts` gives a streamed one."""
    message = _message(plain)
    return {"chain": message.get("reasoning_content") or "", "calls": [
        {"name": tc["function"]["name"], "arguments": tc["function"]["arguments"]}
        for tc in message.get("tool_calls") or []]}


def _ds_with_chain(plain: dict, facts: dict) -> bool:
    return bool(_message(plain).get("reasoning_content")) and bool(facts["chain"])


async def _ds_record_route(e: Endpoint, model: str) -> dict:
    """The route's six replies: three turns, each plain and as SSE. The plain
    answer is asked at the endpoint's default effort and the tool loop at
    effort ``low``, where the model puts a chain on its tool-call turn."""
    limits = {"text": 1000, "step1": 2000, "step2": 2000}
    asks = {"text": TEXT_ASK, "step1": ASK}
    efforts = {"text": {}, "step1": {"reasoning_effort": "low"}}
    out: dict = {}
    for kind in ("text", "step1"):
        body = _body("chat", model, asks[kind], max_tokens=limits[kind], **efforts[kind])
        if kind == "step1":
            body.update(tools=_tool("chat"), tool_choice="auto")

        def ok(plain: dict, facts: dict, kind: str = kind) -> bool:
            if not _ds_with_chain(plain, facts):
                return False
            if kind == "text":
                return True
            return _ds_called(_ds_plain_facts(plain)) and _ds_called(facts)
        out.update(await _ds_record_turn(e, body, ok, kind))
    # step 2: the assistant's tool call with its chain, and the tool's
    # answer — the shape the frontend sends them in
    message = _message(out["step1"])
    turn = _ds_turn(message, message["reasoning_content"])
    body = {"model": model, "max_tokens": limits["step2"], **efforts["step1"],
            "messages": [_user("chat", ASK), turn, _ds_result(turn)],
            "tools": _tool("chat"), "tool_choice": "auto"}
    # the answer after the tool's result is taken as it comes: the suite
    # reads a chain off the first two replies, not off this one
    out.update(await _ds_record_turn(e, body, lambda plain, facts: True, "step2"))
    return out


async def record_deepseek_pack(root: str, key: str, model: str) -> dict:
    """The conformance suite's sample pack, from the endpoint."""
    e = Endpoint(root, key)
    try:
        route = await _ds_record_route(e, model)
    finally:
        await e.close()
    return {
        "_about": f"Real replies of DeepSeek's official endpoint, recorded on {date.today().isoformat()} "
                  f"from {e.root} (chat-completions) with examples/verify_vendors.py's probe set, from "
                  f"{model}: the plain answer at the endpoint's default effort, the tool loop "
                  "(step1, step2) at reasoning_effort low, where the model puts a chain on its "
                  "tool-call turn. Response bodies only: no request header, no "
                  "credential and no account identifier is in this file. Non-streamed replies are stored as "
                  "parsed JSON; streamed replies as the raw SSE text the endpoint sent. The route has three "
                  "replies -- a plain answer (text), a turn that calls the tool (step1) and the answer after "
                  "the tool's result (step2) -- each plain and as SSE (*_sse); the text and step1 pairs "
                  "were the first of at most three asked in which both replies carried a reasoning "
                  "chain (and step1 made the probe's tool call), and step2 was asked once. "
                  "The step2 requests carried step1's reasoning_content back, the way "
                  "the frontend sends it. A streamed reply is another generation than the plain one beside it.",
        "models": {"chat": model},
        "recorded": date.today().isoformat(),
        "root": e.root,
        "chat": route,
    }


# -- the DashScope sample pack -------------------------------------------------------


async def _dash_record_turn(e: Endpoint, body: dict, what: str,
                            ok: Callable[[dict, dict], bool]) -> dict:
    """One turn's two replies, plain and as SSE: the first pair, of at most
    three asked, of which both satisfy ``ok``."""
    for _ in range(3):
        status, _, text = await e.post(DASH_PATH, body)
        if status != 200:
            raise SystemExit(f"recording {what}: HTTP {status} {_brief(text, 160)}")
        status, sse = await e.stream(DASH_PATH, {**body, "stream_options": {"include_usage": True}})
        if status != 200:
            raise SystemExit(f"recording {what} (stream): HTTP {status} {_brief(sse, 160)}")
        plain = json.loads(text)
        if ok(plain, _dash_stream_facts(sse)):
            return {what: plain, f"{what}_sse": sse}
    raise SystemExit(f"recording {what}: three generations, none with the shape the offline "
                     "suite drives (record again)")


def _dash_with_chain(plain: dict, facts: dict) -> bool:
    return bool(_message(plain).get("reasoning_content")) and bool(facts["chain"])


async def _dash_record_route(e: Endpoint, model: str, *, replays: bool) -> dict:
    """The route's six replies: three turns, each plain and as SSE, asked of
    the model with nothing set. Each pair is the first, of at most three
    asked, with the shape the offline suite drives: the plain answer and
    the tool-call turn carry a chain (so that a rule which drops it has
    something to drop), the tool-call turn makes the probe's one call, and
    the last turn answers without a call. ``replays``: the step 2 requests
    carry step 1's chain back, the way the frontend sends it for a model
    that replays."""
    def call(plain: dict, facts: dict) -> bool:
        return _dash_called(_dash_plain_calls(_message(plain))) and _dash_called(facts["calls"])

    def with_chain(ok: Callable[[dict, dict], bool]) -> Callable[[dict, dict], bool]:
        return lambda plain, facts: _dash_with_chain(plain, facts) and ok(plain, facts)

    def answered(plain: dict, facts: dict) -> bool:
        return not _message(plain).get("tool_calls") and not facts["calls"] \
            and bool((_message(plain).get("content") or "").strip()) and bool(facts["content"].strip())

    out: dict = {}
    out.update(await _dash_record_turn(
        e, _dash_ask(model, TEXT_ASK, max_tokens=400), "text",
        with_chain(lambda plain, facts: not _message(plain).get("tool_calls") and not facts["calls"])))
    out.update(await _dash_record_turn(
        e, _dash_ask(model, ASK, max_tokens=800, tools=_tool("chat"), tool_choice="auto"),
        "step1", with_chain(call)))
    message = _message(out["step1"])
    turn = _dash_turn(message, message.get("reasoning_content") if replays else None)
    out.update(await _dash_record_turn(e, {
        "model": model, "max_tokens": 800,
        "messages": [_user("chat", ASK), turn, _dash_result(message)],
        "tools": _tool("chat"), "tool_choice": "auto"}, "step2", answered))
    return out


async def record_dashscope_beijing_pack(root: str, key: str) -> dict:
    """The conformance suite's sample pack, from the endpoint."""
    e = Endpoint(root, key)
    try:
        routes = {rule: await _dash_record_route(e, model, replays=(rule == "replay"))
                  for rule, model in DASH_RULE_MODELS.items()}
    finally:
        await e.close()
    return {
        "_about": f"Real replies of DashScope's Beijing-region endpoint, recorded on "
                  f"{date.today().isoformat()} from {e.root} (the OpenAI-compatible chat "
                  "endpoint) with examples/verify_vendors.py's probe set, with nothing set on "
                  "the requests: each model answered at its own defaults, thinking on. One "
                  "route per rule of the frontend's model table -- strip (a Qwen model: no "
                  "chain goes back) and replay (Kimi K3: the chain goes back) -- each with "
                  "three replies: a plain answer (text), a turn that calls the tool (step1) "
                  "and the answer after the tool's result (step2), each plain and as SSE "
                  "(*_sse). Response bodies only: no request header, no credential and no "
                  "account identifier is in this file. Non-streamed replies are stored as "
                  "parsed JSON; streamed replies as the raw SSE text the endpoint sent. Each "
                  "pair was the first of at most three asked in which both replies had the "
                  "shape the offline suite drives: text and step1 carry a chain; step1 makes "
                  "the probe's one tool call; step2 answers without a call. The replay "
                  "route's step2 requests carried step1's reasoning_content back, the way "
                  "the frontend sends it; the strip route's carried none. A streamed reply "
                  "is another generation than the plain one beside it.",
        "models": dict(DASH_RULE_MODELS),
        "recorded": date.today().isoformat(),
        "root": e.root,
        **routes,
    }


# -- the Moonshot sample pack --------------------------------------------------------


async def _ms_record_turn(e: _MsEndpoint, body: dict, what: str,
                          ok: Callable[[dict, dict], bool]) -> dict:
    """One turn's two replies, plain and as SSE: the first pair, of at most
    three asked, of which both satisfy ``ok``."""
    for _ in range(3):
        status, _, text = await e.post(MS_PATH, body)
        if status != 200:
            raise SystemExit(f"recording {what}: HTTP {status} {_brief(text, 160)}")
        status, sse = await e.stream(MS_PATH, {**body, "stream_options": {"include_usage": True}})
        if status != 200:
            raise SystemExit(f"recording {what} (stream): HTTP {status} {_brief(sse, 160)}")
        plain = json.loads(text)
        if ok(plain, _ms_stream_facts(sse)):
            return {what: plain, f"{what}_sse": sse}
    raise SystemExit(f"recording {what}: three generations, none with the shape the offline "
                     "suite drives (record again)")


async def ms_record_route(e: _MsEndpoint, model: str) -> dict:
    """The route's six replies: three turns, each plain and as SSE, asked with
    nothing set — the model answers at its default effort, thinking on. Each
    pair is the first, of at most three asked, with the shape the offline
    suite drives: the plain answer and the tool-call turn carry a chain, the
    tool-call turn makes the probe's one call, and the last turn answers
    without a call. The step 2 requests carry step 1's chain back, the way the
    frontend sends it."""
    def call(plain: dict, facts: dict) -> bool:
        return _ms_called(_ms_plain_calls(_message(plain))) and _ms_called(facts["calls"])

    def with_chain(ok: Callable[[dict, dict], bool]) -> Callable[[dict, dict], bool]:
        return lambda plain, facts: bool(_message(plain).get("reasoning_content")) \
            and bool(facts["chain"]) and ok(plain, facts)

    def answered(plain: dict, facts: dict) -> bool:
        return not _message(plain).get("tool_calls") and not facts["calls"] \
            and bool((_message(plain).get("content") or "").strip()) and bool(facts["content"].strip())

    out: dict = {}
    out.update(await _ms_record_turn(
        e, {"model": model, "max_tokens": 4000, "messages": [_user("chat", TEXT_ASK)]}, "text",
        with_chain(lambda plain, facts: not _message(plain).get("tool_calls") and not facts["calls"])))
    out.update(await _ms_record_turn(
        e, {"model": model, "max_tokens": 4000, "messages": [_user("chat", ASK)],
            "tools": _tool("chat"), "tool_choice": "auto"},
        "step1", with_chain(call)))
    message = _message(out["step1"])
    turn = _ms_turn(message, message["reasoning_content"])
    out.update(await _ms_record_turn(e, {
        "model": model, "max_tokens": 4000,
        "messages": [_user("chat", ASK), turn, _ms_result(message)],
        "tools": _tool("chat"), "tool_choice": "auto"}, "step2", answered))
    return out


async def record_moonshot_cn_pack(root: str, key: str, model: str) -> dict:
    """The conformance suite's sample pack, from the endpoint."""
    e = _MsEndpoint(root, key)
    try:
        route = await ms_record_route(e, model)
    finally:
        await e.close()
    return {
        "_about": f"Real replies of Moonshot's Kimi open platform on its mainland-China root, "
                  f"recorded on {date.today().isoformat()} from {e.root} (chat-completions) with "
                  f"examples/verify_vendors.py's probe set, from {model} with nothing set on the "
                  "requests: the model answered at its default effort, thinking on. Response "
                  "bodies only: no request header, no credential and no account identifier is in "
                  "this file. Non-streamed replies are stored as parsed JSON; streamed replies as "
                  "the raw SSE text the endpoint sent. The route has three replies -- a plain "
                  "answer (text), a turn that calls the tool (step1) and the answer after the "
                  "tool's result (step2) -- each plain and as SSE (*_sse); the text and step1 "
                  "pairs were the first of at most three asked in which both replies carried a "
                  "reasoning chain (and step1 made the probe's tool call), and step2 was the "
                  "first that answered without a call. The step2 requests carried step1's "
                  "reasoning_content back, the way the frontend sends it. A streamed reply is "
                  "another generation than the plain one beside it.",
        "models": {"chat": model},
        "recorded": date.today().isoformat(),
        "root": e.root,
        "chat": route,
    }
