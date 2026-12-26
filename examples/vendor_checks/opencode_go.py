"""OpenCode Go: the gateway's facts, the release gate, the preset's entries
and the perception bundles, and every tier of its effort tables."""
from __future__ import annotations

import asyncio
import base64
import json
import tempfile
import uuid
import zlib
from collections import Counter
from collections.abc import Callable, Awaitable
from pathlib import Path

import httpx

from lithe import (
    LLMConfig, __version__, AgentContext, ToolResult, ToolRegistry, RunStats, AgentRuntime,
)
from lithe.bundles.documents import register_document_tools
from lithe.bundles.images import register_image_tools
from lithe.bundles.providers import apply_preset, PRESETS
from lithe.bundles.workspace import Workspace

from .common import (
    TIMEOUT, ASK, TOOL_RESULT, HI, THINK, _sid, _brief, _frames, _tool, _user, _body,
    OPENCODE_PAYG, OPENCODE_GO, OC_PATHS, OC_TEXT_APIS, OC_SESSION_HEADER, OC_VERSION, Report,
    Endpoint, _message, _plain_shape, _stream_shape, _Tap, _registry, _preset_config,
    check_preset_entries, check_preset_rows,
)

__all__ = [
    "CACHE_REPEATS", "CHECK_NAMES", "OC_ADAPTIVE", "OC_CHECKS", "OC_FACT_MODELS",
    "OC_GATE_MODELS", "OC_HAIKU", "OC_QWEN", "OC_RECORD_MODELS", "OC_REFUSED_MODELS",
    "_fact_request", "_gate_on", "_perceived", "_prefix", "_receipt_pdf", "_red_png",
    "_runtime_loop", "check_account", "check_auth", "check_cache_by_session",
    "check_cache_control", "check_catalog", "check_claude_rules", "check_documents",
    "check_frontend_routing", "check_gate", "check_images",
    "check_native_to_messages_via_chat", "check_output_limit", "check_paths",
    "check_preset_gate", "check_reasoning_effort", "check_refused_models", "check_replay_chat",
    "check_replay_messages", "check_replay_responses", "check_session", "check_usage",
    "verify_opencode_go",
]


# Which model stands for each path. A fact about the gateway is asked of the
# cheapest model each path answers on; the release gate runs the models the
# frontend's own table sends down each path; the sample pack is recorded
# from the models tests/_conformance.py names.
OC_FACT_MODELS = {"chat": "deepseek-v4.1-flash", "responses": "gpt-6-luna",
                  "messages": "qwen3.8-flash"}
OC_GATE_MODELS = {"chat": "deepseek-v4.1-flash", "responses": "gpt-6-luna",
                  "messages": "claude-haiku-5-5"}
OC_RECORD_MODELS = dict(OC_FACT_MODELS)
OC_HAIKU = "claude-haiku-5-5"
OC_QWEN = "qwen3.8-flash"
OC_ADAPTIVE = {"thinking": {"type": "adaptive"}, "output_config": {"effort": "low"}}
# How many times the cache check's note words are repeated: 12 is about 33.8k
# tokens to the gateway, the size the check was established at.
CACHE_REPEATS = 12


# -- facts: paths, the session header, auth -----------------------------------------


def _fact_request(api: str) -> tuple[dict, dict]:
    """``(body, headers)`` of the smallest request a path takes."""
    if api == "messages":
        return _body(api, OC_FACT_MODELS[api], thinking={"type": "disabled"}), dict(OC_VERSION)
    return _body(api, OC_FACT_MODELS[api]), {}


async def check_paths(e: Endpoint, rep: Report) -> None:
    """Every path answers in its protocol's own shape, plain and streamed."""
    for api, path in OC_PATHS.items():
        body, headers = _fact_request(api)
        status, data, text = await e.post(path, body, session=_sid(), extra=headers)
        shape = _plain_shape(api, data) if status == 200 else f"HTTP {status} {_brief(text, 80)}"
        if api == "chat":
            body["stream_options"] = {"include_usage": True}
        s_status, s_text = await e.stream(path, body, session=_sid(), extra=headers)
        s_shape = (_stream_shape(api, s_text, usage=api == "chat") if s_status == 200
                   else f"HTTP {s_status} {_brief(s_text, 80)}")
        plain_note = shape or "the protocol's own shape"
        stream_note = s_shape or f"{len(_frames(s_text))} frames, the protocol's own events"
        (rep.ok if not shape and not s_shape else rep.fail)(
            f"{api} path", f"plain: {plain_note}; stream: {stream_note}")


async def check_session(e: Endpoint, rep: Report) -> None:
    """The session header is required on every path — an empty value counts
    as missing — and any non-empty string is taken: no ``ses_`` prefix needed."""
    for api, path in OC_PATHS.items():
        body, headers = _fact_request(api)
        for label, session in (("absent", None), ("empty", "")):
            status, _, text = await e.post(path, body, session=session, extra=headers)
            named = "MissingSessionID" in text
            (rep.ok if status == 400 and named else rep.fail)(
                f"session {api}, {label}", f"HTTP {status} {_brief(text, 150)}")
    body, headers = _fact_request("chat")
    for label, value in (("a bare UUID", _sid()), ("an arbitrary string", "lithe-verify-arbitrary-1")):
        status, _, text = await e.post(OC_PATHS["chat"], body, session=value, extra=headers)
        rep.expect(f"session value: {label}", status, 200, _brief(text, 60))


async def check_auth(e: Endpoint, rep: Report) -> None:
    """Every path takes the Bearer. The Messages path takes it beside the
    protocol's own ``x-api-key``, and it is the Bearer that is checked."""
    path = OC_PATHS["messages"]
    body, headers = _fact_request("messages")
    cases = (
        ("Bearer only, no anthropic-version", dict(extra={}), 200),
        ("x-api-key only", dict(auth="x-api-key", extra=headers), 200),
        ("Bearer and x-api-key together",
         dict(auth="x-api-key", extra={**headers, "Authorization": e.bearer()}), 200),
        ("a wrong Bearer beside a right x-api-key",
         dict(auth="x-api-key", extra={**headers, "Authorization": e.bearer(wrong=True)}), 401),
        ("no auth at all", dict(auth=None, extra=headers), 401),
    )
    for label, kw, want in cases:
        status, _, text = await e.post(path, body, session=_sid(), **kw)
        rep.expect(f"messages auth: {label}", status, want, _brief(text, 90))
    for api in ("chat", "responses"):
        body, headers = _fact_request(api)
        status, _, text = await e.post(OC_PATHS[api], body, session=_sid(), auth=None, extra=headers)
        rep.expect(f"{api} auth: none at all", status, 401, _brief(text, 90))


# -- facts: reasoning controls and reasoning replay ---------------------------------


async def check_reasoning_effort(e: Endpoint, rep: Report) -> None:
    """The chat path takes a top-level ``reasoning_effort`` (V6), and the
    thinking object that switches thinking off."""
    path = OC_PATHS["chat"]
    body, session = _body("chat", OC_FACT_MODELS["chat"], THINK, max_tokens=300), _sid()
    for effort in ("low", "max", "medium"):
        status, _, text = await e.post(path, {**body, "reasoning_effort": effort}, session=session)
        rep.expect(f"chat reasoning_effort={effort}", status, 200, _brief(text, 60))
    status, _, text = await e.post(path, {**body, "thinking": {"type": "disabled"}}, session=session)
    rep.expect("chat thinking disabled", status, 200, _brief(text, 60))


async def check_replay_chat(e: Endpoint, rep: Report) -> None:
    """Chat: the turn after a tool call is taken with its ``reasoning_content``
    replayed, not replayed, and replayed as an empty string — asked of a model
    that puts a chain on its tool-call turn, so something is really replayed."""
    path, session = OC_PATHS["chat"], _sid()
    status, data, text = await e.post(path, {
        "model": OC_QWEN, "max_tokens": 600, "messages": [_user("chat", ASK)],
        "tools": _tool("chat"), "tool_choice": "required"}, session=session)
    message = _message(data)
    if status != 200 or not message.get("tool_calls"):
        rep.fail("chat replay", f"the first turn made no tool call: HTTP {status} {_brief(text, 140)}")
        return
    chain = message.get("reasoning_content")
    if not chain:
        rep.fail("chat replay", "the tool-call turn carried no reasoning_content: nothing to replay")
        return
    rep.info("chat replay", f"the tool-call turn carries {len(chain)} chars of reasoning_content")
    for label, reasoning in (("not replayed", None), ("replayed", chain),
                             ("replayed as an empty string", "")):
        turn = {k: v for k, v in message.items() if k != "reasoning_content"}
        if reasoning is not None:
            turn["reasoning_content"] = reasoning
        turn["role"] = "assistant"
        status, _, text = await e.post(path, {
            "model": OC_QWEN, "max_tokens": 600, "messages": [
                _user("chat", ASK), turn,
                {"role": "tool", "tool_call_id": message["tool_calls"][0]["id"],
                 "content": TOOL_RESULT}],
            "tools": _tool("chat")}, session=session)
        rep.expect(f"chat replay: {label}", status, 200, _brief(text, 60))


async def check_replay_responses(e: Endpoint, rep: Report) -> None:
    """Responses: a reasoning item put back in ``input`` is accepted, and so
    is its absence — on a follow-up, and in a tool loop, where the item the
    model gave on another turn stands in for one it gives before no call."""
    model, path = OC_FACT_MODELS["responses"], OC_PATHS["responses"]
    base = {"model": model, "max_output_tokens": 2048,
            "include": ["reasoning.encrypted_content"], "reasoning": {"effort": "low"}}
    session = _sid()
    first, second = _user("responses", THINK), _user("responses", "Now multiply that by 2.")
    status, data, text = await e.post(path, {**base, "input": [first]}, session=session)
    output = data.get("output") if isinstance(data, dict) else None
    if status != 200 or not output or not any(item.get("type") == "reasoning" for item in output):
        rep.fail("responses replay", f"no reasoning item in the first reply: HTTP {status} {_brief(text, 140)}")
        return
    others = [item for item in output if item.get("type") != "reasoning"]
    for label, items in (
        ("not replayed", [first, *others, second]),
        ("replayed", [first, *output, second]),
        ("replayed without encrypted_content",
         [first, *({k: v for k, v in item.items() if k != "encrypted_content"} for item in output), second]),
    ):
        status, _, text = await e.post(path, {**base, "input": items}, session=session)
        rep.expect(f"responses replay, a follow-up: {label}", status, 200, _brief(text, 60))

    # the tool loop: the kernel hands the item back ahead of the call it made
    status, data, text = await e.post(path, {
        **base, "input": [_user("responses", ASK)], "tools": _tool("responses"),
        "tool_choice": "required"}, session=session)
    call_turn = data.get("output") if isinstance(data, dict) else None
    if status != 200 or not call_turn or not any(item.get("type") == "function_call" for item in call_turn):
        rep.fail("responses replay, a tool loop",
                 f"the first turn made no tool call: HTTP {status} {_brief(text, 140)}")
        return
    call = next(item for item in call_turn if item["type"] == "function_call")
    answer = {"type": "function_call_output", "call_id": call["call_id"], "output": TOOL_RESULT}
    given = [item for item in output if item["type"] == "reasoning"]
    for label, items in (
        ("not replayed", [_user("responses", ASK), *call_turn, answer]),
        ("replayed", [_user("responses", ASK), *given, *call_turn, answer]),
    ):
        status, _, text = await e.post(
            path, {**base, "input": items, "tools": _tool("responses")}, session=session)
        rep.expect(f"responses replay, a tool loop: {label}", status, 200, _brief(text, 60))


async def check_replay_messages(e: Endpoint, rep: Report) -> None:
    """Messages: a thinking block put back is accepted, and so is its
    absence; a ``tool_result`` may say ``is_error``."""
    path, session = OC_PATHS["messages"], _sid()
    thinking = {"thinking": {"type": "enabled", "budget_tokens": 1024}}
    status, data, text = await e.post(path, {
        "model": OC_QWEN, "max_tokens": 2048, **thinking, "messages": [_user("messages", ASK)],
        "tools": _tool("messages"), "tool_choice": {"type": "auto"}},
        session=session, extra=OC_VERSION)
    blocks = data.get("content") if isinstance(data, dict) else None
    if status != 200 or not blocks or not any(b.get("type") == "tool_use" for b in blocks):
        rep.fail("messages replay", f"the first turn made no tool call: HTTP {status} {_brief(text, 140)}")
        return
    if not any(b["type"] == "thinking" for b in blocks):
        rep.fail("messages replay", "the tool-call turn carried no thinking block: nothing to replay")
        return
    for label, replay, is_error in (
        ("not replayed", False, False),
        ("replayed", True, False),
        ("replayed, the tool result an error", True, True),
    ):
        kept = [dict(b) for b in blocks if replay or b["type"] != "thinking"]
        result = {"type": "tool_result",
                  "tool_use_id": next(b["id"] for b in kept if b["type"] == "tool_use"),
                  "content": "weather service unavailable" if is_error else TOOL_RESULT}
        if is_error:
            result["is_error"] = True
        status, _, text = await e.post(path, {
            "model": OC_QWEN, "max_tokens": 2048, **thinking,
            "messages": [_user("messages", ASK), {"role": "assistant", "content": kept},
                         {"role": "user", "content": [result]}],
            "tools": _tool("messages")}, session=session, extra=OC_VERSION)
        rep.expect(f"messages replay: {label}", status, 200, _brief(text, 60))


async def check_cache_control(e: Endpoint, rep: Report) -> None:
    """Messages: the ``cache_control`` breakpoints the kernel sends are
    honored — the second call reads what the first wrote. Whether that cache
    is parted by session, as the chat path's is (V8), is asked of a third
    call under a new session: reported, not assumed."""
    body = {
        "model": OC_HAIKU, "max_tokens": 2048,
        # a fresh block every run, so call 1 really writes
        "system": [{"type": "text",
                    "text": "You are a terse assistant. " + "Keep answers short. " * 260
                             + f" Note {uuid.uuid4().hex[:8]}.",
                    "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "Reply with exactly: ok", "cache_control": {"type": "ephemeral"}}]}],
    }
    first, seen = _sid(), []
    for label, session in (("call 1, session A", first), ("call 2, session A", first),
                           ("call 3, a new session B", _sid())):
        status, data, text = await e.post(OC_PATHS["messages"], body, session=session, extra=OC_VERSION)
        if status != 200:
            rep.fail("messages cache_control", f"{label}: HTTP {status} {_brief(text, 140)}")
            return
        usage = data.get("usage") or {}
        seen.append((usage.get("cache_creation_input_tokens") or 0,
                     usage.get("cache_read_input_tokens") or 0))
    wrote, read, across = seen[0][0], seen[1][1], seen[2][1]
    (rep.ok if wrote > 0 and read > 0 else rep.fail)(
        "messages cache_control",
        f"call 1 wrote {wrote}, call 2 read {read}; a new session read {across} "
        + ("(this cache is not parted by session)" if across else "(parted by session, like the chat path's)"))


async def check_claude_rules(e: Endpoint, rep: Report) -> None:
    """Two refusals the Messages frontend's degradation ladder answers on this
    model: a manual thinking budget, and a temperature under adaptive thinking."""
    path, session = OC_PATHS["messages"], _sid()
    for label, more in (
        ("a manual thinking budget", {"thinking": {"type": "enabled", "budget_tokens": 1024}}),
        ("a temperature under adaptive thinking", {**OC_ADAPTIVE, "temperature": 0.3}),
    ):
        status, _, text = await e.post(path, _body("messages", OC_HAIKU, max_tokens=2048, **more),
                                       session=session, extra=OC_VERSION)
        rep.expect(f"{OC_HAIKU} refuses {label}", status, 400, _brief(text, 150))


async def check_native_to_messages_via_chat(e: Endpoint, rep: Report) -> None:
    """Models the catalog calls native to Messages answer on the chat path
    too — plain and with a tool call: what a host gets that sends them
    there, as the frontend's own table does for a model no entry names."""
    path = OC_PATHS["chat"]
    for model in (OC_QWEN, "minimax-m3"):
        session = _sid()
        status, _, text = await e.post(path, _body("chat", model, max_tokens=200), session=session)
        rep.expect(f"{model} via chat", status, 200, _brief(text, 60))
        status, data, text = await e.post(path, {
            "model": model, "max_tokens": 600, "messages": [_user("chat", ASK)],
            "tools": _tool("chat"), "tool_choice": "required"}, session=session)
        called = bool(_message(data).get("tool_calls"))
        (rep.ok if status == 200 and called else rep.fail)(
            f"{model} via chat with a tool", f"HTTP {status}, tool call: {called}")


# -- facts: usage, the catalog, the account -----------------------------------------


async def check_usage(e: Endpoint, rep: Report) -> None:
    """``usage`` says what the request cost, in the gateway's own fields."""
    body, _ = _fact_request("chat")
    status, data, text = await e.post(OC_PATHS["chat"], body, session=_sid())
    usage = data.get("usage") if isinstance(data, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    own = usage.get("opencode") or {}
    wanted = ("billing_source", "list_cost", "allowance", "tokens")
    settled = (status == 200 and isinstance(usage.get("cost"), int | float)
               and all(name in own for name in wanted))
    (rep.ok if settled else rep.fail)(
        "usage fields", f"HTTP {status} {_brief(json.dumps(usage), 220) if usage else _brief(text, 160)}")


async def check_catalog(e: Endpoint, rep: Report) -> None:
    """The model catalog needs no auth and names each model's native API —
    the ground the frontend's table stands on: ``claude-*`` is native to
    Messages and the text ``gpt-*`` to Responses, on both roots."""
    for root in (OPENCODE_GO, OPENCODE_PAYG):
        status, data = await e.get("/v1/models", root=root)
        items = data.get("data") if isinstance(data, dict) else None
        if status != 200 or not isinstance(items, list):
            rep.fail(f"model catalog, {root}", f"HTTP {status}")
            continue
        claude = [m for m in items if m.get("id", "").startswith("claude-")]
        gpt = [m for m in items if m.get("id", "").startswith("gpt-")
               and m.get("recommended_api") in OC_TEXT_APIS]
        settled = (bool(claude) and all(m.get("recommended_api") == "messages" for m in claude)
                   and bool(gpt) and all(m.get("recommended_api") == "responses" for m in gpt))
        counted = Counter(m.get("recommended_api") for m in items)
        (rep.ok if settled else rep.fail)(
            f"model catalog, {root}",
            f"{len(items)} models, no auth; claude-* -> messages ({len(claude)}), "
            f"text gpt-* -> responses ({len(gpt)}); by native API: {dict(counted)}")


async def check_account(e: Endpoint, rep: Report) -> None:
    """What the gateway says to this key where it is not at home: the other
    plan's root, and a free model (402 and a refusal, for a Go key)."""
    body, _ = _fact_request("chat")
    other = OPENCODE_PAYG if e.root == OPENCODE_GO else OPENCODE_GO
    status, _, text = await e.post(OC_PATHS["chat"], body, session=_sid(), root=other)
    rep.info("the other root with this key",
             f"HTTP {status} {_brief(text, 150)}")
    _, data = await e.get("/v1/models")
    items = (data.get("data") or []) if isinstance(data, dict) else []
    free = next((m["id"] for m in items if isinstance(m, dict)
                 and str(m.get("id", "")).endswith("-free")), None)
    if free is None:
        rep.info("a free model outside OpenCode", "none listed on this root")
        return
    status, _, text = await e.post(OC_PATHS["chat"], {**body, "model": free}, session=_sid())
    # refused is the fact; which refusal depends on the account (a spent free
    # quota, a data-training setting), and it arrives in the gateway's words
    (rep.ok if 400 <= status < 500 else rep.fail)(
        "a free model outside OpenCode", f"{free}: HTTP {status} {_brief(text, 300)}")


# -- V8: the prompt cache is keyed by the session header ----------------------------


def _prefix(repeats: int) -> str:
    """A stable system prompt of background notes, one line per character of
    the note words — 12 repeats of them is about 33.8k tokens to the gateway."""
    notes = ("ledger account note draft plan summary ticket record entry memo file chart "
             "index report log sheet card tag label stamp seal cover page leaf folio") * repeats
    return ("You are a terse assistant. Keep every answer to one word. "
            "Background notes, for context only: "
            + " ".join(f"Item {i}: the {w} was recorded in batch {i * 7 % 97} "
                       f"and reviewed on day {i % 30 + 1}." for i, w in enumerate(notes)))


async def check_cache_by_session(e: Endpoint, rep: Report) -> None:
    """The same prefix under the same session is read from the cache the
    second time; under a new session it is not (V8)."""
    body = {"model": OC_FACT_MODELS["chat"], "max_tokens": 16,
            "messages": [{"role": "system", "content": _prefix(CACHE_REPEATS)},
                         _user("chat", "Reply with exactly: ok")],
            "thinking": {"type": "disabled"}}

    async def call(session: str) -> tuple[int, int, int]:
        status, data, _ = await e.post(OC_PATHS["chat"], body, session=session)
        usage = data.get("usage") if isinstance(data, dict) else None
        return (status, (usage or {}).get("prompt_tokens", 0),
                ((usage or {}).get("prompt_tokens_details") or {}).get("cached_tokens", 0))

    first, fresh = _sid(), _sid()
    await call(first)  # writes the cache
    status, tokens, cached = await call(first)
    s_fresh, _, cold = await call(fresh)
    (rep.ok if status == s_fresh == 200 and cached > 0 and cold == 0 else rep.fail)(
        "prompt cache by session (V8)",
        f"prompt={tokens} tokens; same session again: {cached} cached; "
        f"a new session: {cold} cached (HTTP {status}/{s_fresh})")


async def _runtime_loop(e: Endpoint, api: str, *, stream: bool, model: str | None = None,
                        preset: bool = False) -> tuple[RunStats, list[dict], list[str]]:
    """The probe set's tool loop through :class:`AgentRuntime`, the vendor
    frontend chosen by name; the stats, the requests, the event types.

    Without *model* the gate's own model stands for *api*. With *preset*
    the configuration is the ``opencode_go`` preset's for the model — its
    entry decides the path — instead of the bare one, where the frontend's
    own table does.
    """
    tap, registry = _Tap(), _registry()
    model = model or OC_GATE_MODELS[api]
    if preset:
        config = LLMConfig(**apply_preset(
            "opencode_go", model=model, api_key=e.key, stream=stream,
            timeout=TIMEOUT, attempts=2, sleep_err=1.0))
    else:
        config = LLMConfig(model=model, base_url=e.root, api_key=e.key,
                           transport="opencode_go", stream=stream, timeout=TIMEOUT,
                           attempts=2, sleep_err=1.0)
    stats, types = RunStats(), []
    async with e.slots:
        async with httpx.AsyncClient(transport=tap) as client:
            runtime = AgentRuntime(registry, config, http_client=client)
            context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
            async for event in runtime.run(context, [_user("chat", ASK)],
                                           registry.specs_for_mode(), stats=stats):
                types.append(event["type"])
    return stats, tap.requests, types


async def _gate_on(e: Endpoint, api: str, *, stream: bool, rep: Report,
                   model: str | None = None, preset: bool = False) -> None:
    """A real multi-turn tool loop, on one path, through the kernel."""
    stats, requests, types = await _runtime_loop(e, api, stream=stream, model=model, preset=preset)
    under = httpx.URL(e.root).path  # the root's own path, ahead of the protocol's
    problems = []
    if stats.status != "done":
        problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
    if types.count("tool_call") != 1:
        problems.append(f"{types.count('tool_call')} tool calls")
    if not stats.final_text:
        problems.append("no final text")
    if [r["path"] for r in requests] != [under + OC_PATHS[api]] * 2:
        problems.append(f"requests went to {[r['path'] for r in requests]}")
    sessions = {r["session"] for r in requests}
    if len(sessions) != 1 or None in sessions:
        problems.append(f"session headers {sessions}")
    if not all(r["bearer"] for r in requests):
        problems.append("a request without the Bearer")
    if requests and any(r["stream"] != stream for r in requests):
        problems.append("the stream flag off")
    where = f"{api}, {'stream' if stream else 'plain'}" if model is None else (
        f"{model} via {api}, {'stream' if stream else 'plain'}")
    (rep.fail if problems else rep.ok)(
        f"runtime tool loop: {where}",
        "; ".join(problems) or (
            f"status=done, 1 tool call, 2 requests to {OC_PATHS[api]}, "
            f"session={requests[0]['session']}, answer: {_brief(stats.final_text, 70)}"))


async def check_gate(e: Endpoint, rep: Report) -> None:
    """The release gate: a real multi-turn tool loop through the kernel, on
    every path, streaming and plain."""
    await asyncio.gather(*(_gate_on(e, api, stream=stream, rep=rep)
                           for api in OC_GATE_MODELS for stream in (False, True)))


def check_frontend_routing(rep: Report) -> None:
    """The frontend's own table and the documented paths agree, on both roots."""
    from lithe.transports.vendors.opencode_go import route

    tail = {"chat": "/chat/completions", "messages": "/messages", "responses": ""}
    for root in (OPENCODE_GO, OPENCODE_PAYG):
        for api, model in OC_GATE_MODELS.items():
            frontend, url = route(root, model)
            settled = frontend == api and url + tail[api] == root + OC_PATHS[api]
            (rep.ok if settled else rep.fail)(
                f"frontend routing: {model} on {root.rsplit('/', 1)[-1]}", f"{frontend} {url + tail[api]}")


# -- the preset's entries: what was asked of each model ----------------------------

# The text models the Go catalog lists that no entry names: the gateway
# refused each to the account the entries were asked from. A refusal is the
# account's (its region, a privacy setting), so it is reported, never
# assumed — and no entry is written from one.
OC_REFUSED_MODELS = (
    "muse-spark-1.2-contributor", "muse-spark-1.3-contributor",
    "muse-ember-1.1-free", "beam-contributor", "iceman-contributor-free",
)


async def check_preset_gate(e: Endpoint, rep: Report) -> None:
    """The release gate for the entries that send a model down a path the
    frontend's own table would not — the catalog's native path: a real
    multi-turn tool loop through the kernel on each, on the preset's
    configuration, streaming and plain."""
    from lithe.transports.vendors.opencode_go import native_api

    own = [(model, entry["protocol"]) for model, entry in sorted(
        PRESETS["opencode_go"]["models"].items())
        if native_api(model) != entry["protocol"]]
    if not own:
        rep.info("preset gate", "every entry takes the path the frontend's own table would")
        return
    await asyncio.gather(*(_gate_on(e, api, stream=stream, rep=rep, model=model, preset=True)
                           for model, api in own for stream in (False, True)))


def _receipt_pdf() -> bytes:
    """A valid one-page PDF with one line of text: a receipt to read back."""
    text = b"BT /F1 24 Tf 72 720 Td (Receipt 7315: workshop fee. Total 420 yuan.) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
         b"/Resources << /Font << /F1 5 0 R >> >> >>"),
        b"<< /Length " + str(len(text)).encode() + b" >>\nstream\n" + text + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for index, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    return out + (b"trailer\n<< /Size " + str(len(objects) + 1).encode()
                  + b" /Root 1 0 R >>\nstartxref\n" + str(start).encode() + b"\n%%EOF\n")


def _red_png() -> bytes:
    """A 64x64 solid red PNG."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (len(data).to_bytes(4, "big") + kind + data
                + zlib.crc32(kind + data).to_bytes(4, "big"))

    rows = b"".join(b"\x00" + b"\xff\x00\x00" * 64 for _ in range(64))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", (64).to_bytes(4, "big") * 2 + bytes([8, 2, 0, 0, 0]))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


async def _perceived(e: Endpoint, ws: Workspace, register: Callable[..., None],
                     model: str, name: str, args: dict) -> ToolResult:
    """One perception tool call on the preset's configuration for *model*."""
    registry = ToolRegistry()
    register(registry, lambda ctx: ws, llm_config=_preset_config(e, "opencode_go", model))
    context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
    async with e.slots:
        return await registry.dispatch(name, args, context)


async def check_documents(e: Endpoint, rep: Report) -> None:
    """A one-page PDF through the documents bundle, in the dialect each entry
    names: the kernel's inline-file block, which the Messages path takes as
    a document block and the Responses path as an ``input_file``. The
    gateway has no files upload, refuses an uploaded file's id, and a model
    whose entry names no dialect refuses the block."""
    question = "What is the receipt number and the total amount? One short line."
    with tempfile.TemporaryDirectory() as tmp:
        ws = Workspace(Path(tmp))
        pdf = _receipt_pdf()
        ws.write_bytes("receipt.pdf", pdf)
        for model, entry in sorted(PRESETS["opencode_go"]["models"].items()):
            if entry.get("document_format") != "inline-file":
                continue
            res = await _perceived(e, ws, register_document_tools, model,
                                   "analyze_document",
                                   {"path": "receipt.pdf", "question": question})
            answered = res.ok and "7315" in res.content and "420" in res.content
            (rep.ok if answered else rep.fail)(
                f"document via {entry['protocol']}: {model}", _brief(res.content, 90))

    async with e.slots:
        # the two-step dialect has no first step here (no JSON content-type:
        # the multipart body names its own)
        response = await e._client.post(
            e.url("/openai/v1/files"), data={"purpose": "user_data"},
            files={"file": ("receipt.pdf", pdf, "application/pdf")},
            headers={"User-Agent": f"lithe-verify/{__version__}",
                     "Authorization": e.bearer(), OC_SESSION_HEADER: _sid()})
    rep.expect("a files upload", response.status_code, 404)

    body = {"model": OC_FACT_MODELS["responses"], "max_output_tokens": 256, "input": [{
        "role": "user", "content": [
            {"type": "input_file", "file_id": "file-none"},
            {"type": "input_text", "text": HI}]}]}
    status, _, text = await e.post(OC_PATHS["responses"], body, session=_sid())
    (rep.ok if status == 400 and "uploaded files aren't available" in text else rep.fail)(
        "an uploaded file's id on Responses",
        f"HTTP {status} {_brief(text, 150)}")

    data_url = "data:application/pdf;base64," + base64.b64encode(pdf).decode()
    status, _, text = await e.post(OC_PATHS["chat"], {
        "model": "kimi-k3", "max_tokens": 256, "messages": [{"role": "user", "content": [
            {"type": "file", "file": {"filename": "receipt.pdf", "file_data": data_url}},
            {"type": "text", "text": HI}]}]}, session=_sid())
    (rep.ok if status == 400 and "file content parts are not supported" in text else rep.fail)(
        "kimi-k3 takes no document block", f"HTTP {status} {_brief(text, 150)}")


async def check_images(e: Endpoint, rep: Report) -> None:
    """A solid red square through the images bundle on each of the three
    paths: the model names the colour, the Messages path from the image
    source its codec writes and the Responses path from its ``input_image``."""
    with tempfile.TemporaryDirectory() as tmp:
        ws = Workspace(Path(tmp))
        ws.write_bytes("red.png", _red_png())
        for model, api in ((OC_HAIKU, "messages"), (OC_FACT_MODELS["responses"], "responses"),
                           ("kimi-k3", "chat")):
            res = await _perceived(e, ws, register_image_tools, model, "analyze_image",
                                   {"path": "red.png",
                                    "question": "What color is this image? Answer with one word."})
            answered = res.ok and "red" in res.content.lower()
            (rep.ok if answered else rep.fail)(
                f"image via {api}: {model}", _brief(res.content, 90))


async def check_output_limit(e: Endpoint, rep: Report) -> None:
    """The catalog's output limit is taken as the request's limit on every
    path — the gate models', as the catalog states them. Above it, what
    refuses is the upstream: Claude names 128000 as its maximum; the others
    asked here did not refuse twice their limit."""
    limits = {"chat": 384000, "responses": 128000, "messages": 128000}
    for api, model in OC_GATE_MODELS.items():
        limit = limits[api]
        key = "max_output_tokens" if api == "responses" else "max_tokens"
        headers, session = (dict(OC_VERSION) if api == "messages" else {}), _sid()
        status, _, text = await e.post(
            OC_PATHS[api], _body(api, model, HI, **{key: limit}), session=session, extra=headers)
        rep.expect(f"the catalog's output limit on {api}: {limit}", status, 200, _brief(text, 50))
        status, _, text = await e.post(
            OC_PATHS[api], _body(api, model, HI, **{key: limit * 2 + 7}),
            session=session, extra=headers)
        if api == "messages":
            (rep.ok if status == 400 and "128000" in text else rep.fail)(
                "above the limit, Claude names its maximum", f"HTTP {status} {_brief(text, 150)}")
        else:
            rep.info(f"above the limit on {api}", f"HTTP {status} {_brief(text, 90)}")


async def check_refused_models(e: Endpoint, rep: Report) -> None:
    """The catalog's contributor and free tiers, asked once each: refused to
    the account the entries were checked with — by region, or for a privacy
    setting the console asks for first. Reported, since it is the account's
    to answer; an entry exists only for a model that answered."""
    for model in OC_REFUSED_MODELS:
        status, _, text = await e.post(OC_PATHS["chat"], _body("chat", model), session=_sid())
        has_entry = model in PRESETS["opencode_go"]["models"]
        if status == 200:
            rep.info(f"{model}", "answers here: the preset has no entry for it, "
                     + ("it was never asked" if not has_entry else "it has one"))
        else:
            (rep.ok if not has_entry else rep.fail)(
                f"{model} is refused", f"HTTP {status} {_brief(text, 140)}")


# -- entry ---------------------------------------------------------------------------

OC_CHECKS: dict[str, Callable[[Endpoint, Report], Awaitable[None]]] = {
    "paths": check_paths,
    "session": check_session,
    "auth": check_auth,
    "reasoning-effort": check_reasoning_effort,
    "replay": lambda e, rep: asyncio.gather(
        check_replay_chat(e, rep), check_replay_responses(e, rep), check_replay_messages(e, rep)),
    "claude": lambda e, rep: asyncio.gather(
        check_cache_control(e, rep), check_claude_rules(e, rep)),
    "native-via-chat": check_native_to_messages_via_chat,
    "presets": lambda e, rep: asyncio.gather(
        check_preset_entries(e, rep), check_preset_rows(e, rep)),
    "preset-gate": check_preset_gate,
    "documents": check_documents,
    "images": check_images,
    "output-limit": check_output_limit,
    "refused": check_refused_models,
    "usage": check_usage,
    "catalog": check_catalog,
    "account": check_account,
    "cache": check_cache_by_session,
    "gate": check_gate,
}


async def verify_opencode_go(root: str, key: str, *, skip: frozenset[str],
                             only: frozenset[str], rep: Report) -> int:
    e = Endpoint(root, key)
    try:
        if "frontend-routing" not in skip and (not only or "frontend-routing" in only):
            check_frontend_routing(rep)

        async def guarded(name: str, check: Awaitable) -> None:
            try:
                await check
            except Exception as exc:  # noqa: BLE001 — one check's crash must not hide the rest
                rep.fail(name, f"{type(exc).__name__}: {e.red(str(exc))[:200]}")

        names = [name for name in OC_CHECKS
                 if name not in skip and (not only or name in only)]
        await asyncio.gather(*(guarded(name, OC_CHECKS[name](e, rep)) for name in names))
    finally:
        await e.close()
    print(f"\n{rep.passed} passed, {rep.failed} failed; root {e.root}", flush=True)
    return 1 if rep.failed else 0


CHECK_NAMES = ("frontend-routing", *OC_CHECKS)
