"""DeepSeek's official endpoint: the facts, the release gate and the preset's
entries."""
from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable, Awaitable
from hashlib import sha1
from typing import Any

import httpx

from lithe import LLMConfig, AgentRuntime, AgentContext, EventType, RunStats
from lithe.bundles.providers import PRESETS

from .common import (
    TIMEOUT, ASK, TOOL_RESULT, HI, _brief, _frames, _tool, _user, _body, Report, Endpoint,
    _message, _registry, _preset_against_catalog, check_preset_entries, check_preset_rows,
)

__all__ = [
    "DS_CACHE_ITEMS", "DS_CHECKS", "DS_CHECK_NAMES", "DS_EFFORTS", "DS_ENV", "DS_FACT_MODELS",
    "DS_PATH", "DS_RECORD_MODELS", "DS_REFUSAL", "DS_ROOT", "_ReplayTap", "_digest",
    "_ds_called", "_ds_fabricated", "_ds_listed", "_ds_result", "_ds_runtime_loop",
    "_ds_stream_facts", "_ds_tokens", "_ds_turn", "ds_check_auth", "ds_check_cache",
    "ds_check_catalog", "ds_check_fallback", "ds_check_frontend", "ds_check_gate",
    "ds_check_presets", "ds_check_replay", "ds_check_request", "ds_check_stream",
    "ds_check_thinking", "ds_check_tool_choice", "ds_gate_on", "verify_deepseek",
]


# -- DeepSeek -----------------------------------------------------------------------
#
# The official endpoint, chat-completions. Each fact is asked of both models
# the catalog lists (``ds_check_<name>(e, model, rep)``) unless it is the
# endpoint's alone: address, auth, catalog, streaming, request fields, cache.
# The preset's entries are asked of both too (``presets``): each through the
# runtime on the entry's own fields, each row in the model's own spelling.


DS_ENV = "DEEPSEEK_API_KEY"
DS_ROOT = "https://api.deepseek.com"
DS_PATH = "/chat/completions"
DS_FACT_MODELS = ("deepseek-flash", "deepseek-v4-pro")
DS_RECORD_MODELS = {"chat": "deepseek-flash"}
# What the endpoint says when a chain it cannot fill in is missing.
DS_REFUSAL = "must be passed back"
DS_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "ultra", "max")
# How many times the cache check's note is repeated: 60 is about 1150 tokens
# to the endpoint, the size the check was established at.
DS_CACHE_ITEMS = 60


def _ds_turn(message: dict, chain=...) -> dict:
    """A reply's assistant message as the kernel sends it, with the chain as
    given (``...``: none — the kernel's reasoning rides separate items)."""
    out = {k: v for k, v in message.items() if k != "reasoning_content"}
    out["role"] = "assistant"
    if chain is not ...:
        out["reasoning_content"] = chain
    return out


def _ds_fabricated() -> dict:
    """A tool-call turn the endpoint never generated: it has no chain of its own."""
    return {"role": "assistant", "content": "", "tool_calls": [{
        "id": "call_0_" + "0" * 24, "type": "function",
        "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'}}]}


def _ds_result(turn: dict) -> dict:
    return {"role": "tool", "tool_call_id": turn["tool_calls"][0]["id"],
            "content": TOOL_RESULT}


def _ds_tokens(data: Any) -> int | None:
    usage = data.get("usage") if isinstance(data, dict) else None
    return usage.get("prompt_tokens") if isinstance(usage, dict) else None


def _ds_stream_facts(text: str) -> dict:
    """A chat stream, folded: the chain, the tool calls (fragments joined),
    how many chunks carried a usage, whether ``[DONE]`` ended it."""
    chain: list[str] = []
    slots: dict[int, dict] = {}
    usage_chunks = 0
    for frame in _frames(text):
        for line in frame.splitlines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                continue
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if isinstance(chunk, dict) and chunk.get("usage"):
                usage_chunks += 1
            delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}) \
                if isinstance(chunk, dict) else {}
            if delta.get("reasoning_content"):
                chain.append(delta["reasoning_content"])
            for frag in delta.get("tool_calls") or []:
                slot = slots.setdefault(frag.get("index") or 0, {"name": "", "arguments": ""})
                fn = frag.get("function") or {}
                slot["name"] = fn.get("name") or slot["name"]
                slot["arguments"] += fn.get("arguments") or ""
    return {"chain": "".join(chain), "calls": [slots[i] for i in sorted(slots)],
            "usage_chunks": usage_chunks, "done": "data: [DONE]" in text}


def _ds_called(facts: dict) -> bool:
    """Whether a reply made the probe's one tool call."""
    calls = facts["calls"]
    return len(calls) == 1 and calls[0]["name"] == "get_weather" \
        and json.loads(calls[0]["arguments"]) == {"city": "Paris"}


async def ds_check_thinking(e: Endpoint, model: str, rep: Report) -> None:
    """Thinking is on by default and no field turns it on; ``reasoning_effort:
    none`` and ``thinking.type: disabled`` turn it off, the object deciding
    the mode when both are given; each effort value the endpoint names is
    taken with thinking on but ``none``, and any other value is a 422 naming
    them (V3). Asked as: does the reply's message carry ``reasoning_content``."""
    def body(**more: Any) -> dict:
        return {"model": model, "max_tokens": 300, "messages": [_user("chat", HI)], **more}

    async def mode(label: str, on: bool, **more: Any) -> None:
        status, data, text = await e.post(DS_PATH, body(**more))
        has = "reasoning_content" in _message(data)
        (rep.ok if status == 200 and has == on else rep.fail)(
            f"thinking, {model}: {label}",
            f"HTTP {status}, reasoning_content {'present' if has else 'absent'}"
            + ("" if status == 200 else f" {_brief(text, 120)}"))

    await asyncio.gather(
        mode("nothing set", True),
        mode("reasoning_effort=none", False, reasoning_effort="none"),
        mode("thinking.type=disabled", False, thinking={"type": "disabled"}),
        mode("thinking.type=enabled beside reasoning_effort=none", True,
             thinking={"type": "enabled"}, reasoning_effort="none"),
        mode("thinking.type=disabled beside reasoning_effort=high", False,
             thinking={"type": "disabled"}, reasoning_effort="high"),
        *(mode(f"reasoning_effort={level}", True, reasoning_effort=level)
          for level in DS_EFFORTS if level != "none"),
    )
    status, _, text = await e.post(DS_PATH, body(reasoning_effort="bogus"))
    named = all(level in text for level in DS_EFFORTS)
    (rep.ok if status == 422 and named else rep.fail)(
        f"thinking, {model}: an unknown reasoning_effort", f"HTTP {status} {_brief(text, 170)}")


async def ds_check_replay(e: Endpoint, model: str, rep: Report) -> None:
    """A request with ``tools`` must carry ``reasoning_content`` on every
    assistant turn after the last user message (V1); a turn without a chain
    needs an empty string, and the endpoint takes one (V2). Dropped on a turn
    the endpoint generated, the chain is filled back in; dropped on one it
    cannot fill in, the request is refused. Before the last user message,
    without ``tools``, and in non-thinking mode nothing is required."""
    tools = {"tools": _tool("chat"), "tool_choice": "auto"}

    def ask(*turns: dict, **more: Any) -> dict:
        return {"model": model, "max_tokens": 600, "reasoning_effort": "low",
                "messages": [_user("chat", ASK), *turns], **tools, **more}

    # a tool-call turn with a chain of its own, to have something to replay:
    # at effort low the model puts one on this turn nearly every time (at the
    # default effort it gave none on three turns of three), so up to three are
    # asked and the first with a chain is kept
    turn = chain = None
    for _ in range(3):
        status, data, text = await e.post(DS_PATH, ask())
        message = _message(data)
        if status == 200 and message.get("tool_calls") and message.get("reasoning_content"):
            turn, chain = _ds_turn(message), message["reasoning_content"]
            break
    if turn is None:
        rep.fail(f"replay, {model}",
                 f"no tool-call turn carrying a chain in three tries: HTTP {status} {_brief(text, 140)}")
        return
    rep.info(f"replay, {model}", f"the tool-call turn carries {len(chain)} chars of reasoning_content")
    result = _ds_result(turn)
    status, data, text = await e.post(DS_PATH, ask({**turn, "reasoning_content": chain}, result))
    replayed = _ds_tokens(data)
    rep.expect(f"replay, {model}: the chain replayed", status, 200, _brief(text, 60))

    made = _ds_fabricated()
    made_result = _ds_result(made)
    final = {"role": "assistant", "content": "It is 11C and cloudy in Paris."}
    later = _user("chat", "And in Rome? Use the tool.")

    async def filled_back() -> None:
        status, data, text = await e.post(DS_PATH, ask(turn, result))
        tokens = _ds_tokens(data)
        (rep.ok if status == 200 and tokens == replayed else rep.fail)(
            f"replay, {model}: dropped on a turn the endpoint generated",
            f"HTTP {status}, prompt {tokens} tokens with the chain dropped; {replayed} with it replayed")

    async def empty(label: str, body: dict) -> None:
        status, _, text = await e.post(DS_PATH, body)
        rep.expect(label, status, 200, _brief(text, 60))

    async def refused(label: str, body: dict) -> None:
        status, _, text = await e.post(DS_PATH, body)
        (rep.ok if status == 400 and DS_REFUSAL in text else rep.fail)(
            label, f"HTTP {status} {_brief(text, 150)}")

    async def made_without_thinking() -> None:
        """A tool-call turn the endpoint generated in non-thinking mode has
        no chain; sent back in thinking mode it is refused."""
        status, data, text = await e.post(DS_PATH, ask(thinking={"type": "disabled"}))
        plain = _message(data)
        if status != 200 or not plain.get("tool_calls"):
            rep.fail(f"replay, {model}: a non-thinking tool-call turn",
                     f"HTTP {status} {_brief(text, 140)}")
            return
        plain = _ds_turn(plain)
        await refused(f"replay, {model}: a history made in non-thinking mode, sent in thinking mode",
                      ask(plain, _ds_result(plain)))

    async def ignored() -> None:
        """Without ``tools`` a chain sent is left out of the context."""
        def body(turn_: dict) -> dict:
            return {"model": model, "max_tokens": 200, "reasoning_effort": "low",
                    "messages": [_user("chat", ASK), turn_, made_result, _user("chat", "And in Rome?")]}
        s1, d1, _ = await e.post(DS_PATH, body(made))
        s2, d2, _ = await e.post(DS_PATH, body({**made, "reasoning_content": "I will call the weather tool now."}))
        without, with_ = _ds_tokens(d1), _ds_tokens(d2)
        (rep.ok if s1 == s2 == 200 and without == with_ else rep.fail)(
            f"replay, {model}: no tools, a chain sent",
            f"HTTP {s1}/{s2}, prompt {without} tokens without a chain, {with_} with one")

    await asyncio.gather(
        filled_back(),
        empty(f"replay, {model}: replayed as an empty string", ask({**turn, "reasoning_content": ""}, result)),
        refused(f"replay, {model}: a turn the endpoint never generated, without a chain",
                ask(made, made_result)),
        empty(f"replay, {model}: that turn with an empty string",
              ask({**made, "reasoning_content": ""}, made_result)),
        empty(f"replay, {model}: that turn with a chain it was given",
              ask({**made, "reasoning_content": "I will call the weather tool now."}, made_result)),
        refused(f"replay, {model}: a final answer of the loop without a chain",
                ask({**turn, "reasoning_content": chain}, result, final)),
        empty(f"replay, {model}: that final answer with an empty string",
              ask({**turn, "reasoning_content": chain}, result, {**final, "reasoning_content": ""})),
        empty(f"replay, {model}: a turn before the last user message, without a chain",
              ask(made, made_result, later)),
        empty(f"replay, {model}: thinking off, no chain", ask(made, made_result, thinking={"type": "disabled"})),
        empty(f"replay, {model}: reasoning_effort none, no chain",
              ask(made, made_result, reasoning_effort="none")),
        made_without_thinking(),
        ignored(),
    )


async def ds_check_tool_choice(e: Endpoint, model: str, rep: Report) -> None:
    """``required`` and a named tool are documented as refused in thinking
    mode; the endpoint took both, as it took ``none`` (the kernel's loop
    sends ``auto``)."""
    for label, choice, called in (
        ("required", "required", True),
        ("a named tool", {"type": "function", "function": {"name": "get_weather"}}, True),
        ("none", "none", False),
    ):
        status, data, text = await e.post(DS_PATH, {
            "model": model, "max_tokens": 600, "messages": [_user("chat", ASK)],
            "tools": _tool("chat"), "tool_choice": choice})
        has = bool(_message(data).get("tool_calls"))
        (rep.ok if status == 200 and has == called else rep.fail)(
            f"tool_choice {label} under thinking, {model}", f"HTTP {status}, tool call: {has}")


async def ds_check_stream(e: Endpoint, model: str, rep: Report) -> None:
    """A stream ends with ``[DONE]`` and carries the usage on a chunk,
    ``stream_options`` asked for or not; ``stream_options`` without
    ``stream`` is a 400; the missing-chain rule holds on the stream path."""
    body = _body("chat", model, HI, max_tokens=600)
    for label, more in (("with stream_options.include_usage", {"stream_options": {"include_usage": True}}),
                        ("without stream_options", {})):
        status, text = await e.stream(DS_PATH, {**body, **more})
        facts = _ds_stream_facts(text)
        settled = status == 200 and facts["done"] and facts["usage_chunks"] >= 1
        (rep.ok if settled else rep.fail)(
            f"stream, {label}",
            f"HTTP {status}, {len(_frames(text))} frames, [DONE]: {facts['done']}, "
            f"chunks carrying a usage: {facts['usage_chunks']}")
    status, _, text = await e.post(DS_PATH, {**body, "stream_options": {"include_usage": True}})
    (rep.ok if status == 400 and "stream" in text else rep.fail)(
        "stream_options without stream", f"HTTP {status} {_brief(text, 130)}")
    made = _ds_fabricated()
    status, text = await e.stream(DS_PATH, {
        "model": model, "max_tokens": 600, "messages": [_user("chat", ASK), made, _ds_result(made)],
        "tools": _tool("chat"), "tool_choice": "auto"})
    (rep.ok if status == 400 and DS_REFUSAL in text else rep.fail)(
        "a turn without a chain, streamed", f"HTTP {status} {_brief(text, 130)}")


async def ds_check_auth(e: Endpoint, model: str, rep: Report) -> None:
    """Bearer, as the protocol sends it; ``x-api-key`` is taken too; no key
    or a wrong one is 401; ``/v1/chat/completions`` is the same endpoint."""
    body = _body("chat", model, HI)
    status, _, text = await e.post(DS_PATH, body)
    rep.expect("auth: Bearer", status, 200, _brief(text, 60))
    status, _, text = await e.post(DS_PATH, body, auth="x-api-key")
    rep.expect("auth: x-api-key", status, 200, _brief(text, 60))
    status, _, text = await e.post(DS_PATH, body, auth=None)
    rep.expect("auth: none at all", status, 401, _brief(text, 90))
    wrong = Endpoint(DS_ROOT, "sk-" + "0" * 32)
    try:
        status, _, text = await wrong.post(DS_PATH, body)
    finally:
        await wrong.close()
    (rep.ok if status == 401 and "Authentication Fails" in text else rep.fail)(
        "auth: a wrong key", f"HTTP {status} {_brief(text, 120)}")
    status, _, text = await e.post("/v1/chat/completions", body)
    rep.expect("address: /v1/chat/completions", status, 200, _brief(text, 60))


async def ds_check_catalog(e: Endpoint, model: str, rep: Report) -> None:
    """The catalog names two models — a 1M context, a 384K output ceiling,
    effort low/high/max with high the default — and needs the key; the
    preset's entries carry each model's limits and input modalities as it
    states them (the modalities were read of the documentation, so the
    catalog is what holds them)."""
    status, data = await e.get("/models", auth="bearer")
    items = data.get("data") if isinstance(data, dict) else None
    listed = sorted(m.get("id") for m in items) if isinstance(items, list) else []
    settled = (status == 200 and listed == sorted(DS_FACT_MODELS) and all(
        m.get("context_window") == 1048576 and m.get("max_output_tokens") == 393216
        and (m.get("effort") or {}).get("supported_levels") == ["low", "high", "max"]
        and (m.get("effort") or {}).get("default_level") == "high"
        for m in items if isinstance(m, dict)))
    (rep.ok if settled else rep.fail)(
        "catalog", f"HTTP {status}, {len(listed)} models: {', '.join(listed)}"
        + ("" if settled else f" {_brief(json.dumps(data), 220)}"))
    entries = PRESETS["deepseek"]["models"]

    def entry(model: dict) -> dict:
        return entries.get(model.get("id")) or {}

    wrong = sorted(
        f"{m.get('id')}: the entry says {entry(m).get('context_window')} context / "
        f"{entry(m).get('max_tokens')} output, the catalog {m.get('context_window')} / "
        f"{m.get('max_output_tokens')}"
        for m in items or [] if isinstance(m, dict) and (
            entry(m).get("context_window") != m.get("context_window")
            or entry(m).get("max_tokens") != m.get("max_output_tokens")))
    (rep.ok if status == 200 and not wrong else rep.fail)(
        "catalog: the preset's entries carry each model's limits",
        "the context window and the output limit, as the catalog states them"
        if not wrong else "; ".join(wrong))
    # the modalities, for every model the catalog states them of
    stated = [m for m in items or [] if isinstance(m, dict)
              and isinstance(m.get("input_modalities"), list)]
    moved = sorted(
        f"{m.get('id')}: the entry says {entry(m).get('input')}, "
        f"the catalog {m.get('input_modalities')}"
        for m in stated if tuple(entry(m).get("input") or ()) != tuple(m["input_modalities"]))
    if stated:
        (rep.ok if status == 200 and not moved else rep.fail)(
            "catalog: the preset's entries carry each model's input modalities",
            f"as the catalog states them, for {len(stated)} of {len(items)} models"
            if not moved else "; ".join(moved))
    else:
        rep.info("catalog: the preset's entries carry each model's input modalities",
                 "the catalog states them for no model: not asked")
    status, _ = await e.get("/models")
    rep.expect("catalog: without the key", status, 401)


async def ds_check_request(e: Endpoint, model: str, rep: Report) -> None:
    """What the endpoint does with the fields beside the ones this frontend
    sends: ``max_tokens`` is its spelling (``max_completion_tokens`` is
    ignored, not rejected; out of range is a 400 naming the range), an
    unknown field is ignored, ``temperature`` and ``top_p`` are taken under
    thinking."""
    body = _body("chat", model, HI)
    status, _, text = await e.post(DS_PATH, {**body, "max_tokens": 0})
    (rep.ok if status == 400 and "393216" in text else rep.fail)(
        "request: max_tokens out of range", f"HTTP {status} {_brief(text, 130)}")
    status, data, text = await e.post(DS_PATH, {
        "model": model, "thinking": {"type": "disabled"}, "max_completion_tokens": 5,
        "messages": [_user("chat", "Count from 1 to 60, comma-separated.")]})
    answer = _message(data).get("content") or ""
    (rep.ok if status == 200 and len(answer) > 40 else rep.fail)(
        "request: max_completion_tokens", f"HTTP {status}, a {len(answer)}-character answer under max_completion_tokens=5")
    status, _, text = await e.post(DS_PATH, {**body, "foo_bar": 1})
    rep.expect("request: an unknown top-level field", status, 200, _brief(text, 60))
    status, _, text = await e.post(DS_PATH, {**body, "temperature": 0.5, "top_p": 0.5})
    rep.expect("request: temperature and top_p under thinking", status, 200, _brief(text, 60))


async def ds_check_cache(e: Endpoint, model: str, rep: Report) -> None:
    """The context cache needs no session: the same prefix sent twice is read
    from the cache the second time, with nothing on the request but the Bearer."""
    notes = " ".join(
        f"Item {i}: the note was recorded in batch {i * 7 % 97} and reviewed on day {i % 30 + 1}."
        for i in range(DS_CACHE_ITEMS))
    body = {"model": model, "max_tokens": 60, "thinking": {"type": "disabled"},
            "messages": [{"role": "system", "content": notes}, _user("chat", "Reply with exactly: ok")]}
    seen = []
    for _ in range(2):
        status, data, _ = await e.post(DS_PATH, body)
        usage = data.get("usage") if isinstance(data, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        seen.append((status, usage.get("prompt_tokens"), usage.get("prompt_cache_hit_tokens")))
    (rep.ok if [s for s, _, _ in seen] == [200, 200] and (seen[1][2] or 0) > 0 else rep.fail)(
        "context cache", f"prompt {seen[1][1]} tokens; cache hit tokens: {seen[0][2]} then {seen[1][2]}")


# -- DeepSeek's release gate: a real tool loop through the runtime ------------------


class _ReplayTap(httpx.AsyncBaseTransport):
    """The network, with every request's path, auth and stream flag written
    down — never a header value, never a body: only, as a digest, the chain
    each assistant turn carried."""

    def __init__(self) -> None:
        self._inner = httpx.AsyncHTTPTransport()
        self.requests: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        headers = request.headers
        body = json.loads(request.content) if request.content else {}
        self.requests.append({
            "path": request.url.path,
            "bearer": headers.get("authorization", "").startswith("Bearer "),
            "stream": bool(body.get("stream")),
            "chains": [_digest(m.get("reasoning_content"))
                       for m in body.get("messages", []) if m.get("role") == "assistant"],
        })
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def _digest(text: Any) -> str | None:
    return sha1(text.encode("utf-8")).hexdigest()[:12] if isinstance(text, str) else None


async def _ds_runtime_loop(e: Endpoint, model: str, *, stream: bool,
                           transport: str = "deepseek", effort: str | None = "low"):
    """The probe set's tool loop through :class:`AgentRuntime`, a frontend
    chosen by name, at ``effort`` (``None``: the endpoint's default): the
    stats, the event types, the requests the tap wrote down, and the chain
    the first reply gave."""
    tap, registry = _ReplayTap(), _registry()
    config = LLMConfig(model=model, base_url=e.root, api_key=e.key,
                       transport=transport, stream=stream, reasoning_effort=effort,
                       timeout=TIMEOUT, attempts=2, sleep_err=1.0)
    stats, types, chains = RunStats(), [], []
    async with e.slots:
        async with httpx.AsyncClient(transport=tap) as client:
            runtime = AgentRuntime(registry, config, http_client=client)
            context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
            async for event in runtime.run(context, [_user("chat", ASK)],
                                           registry.specs_for_mode(), stats=stats):
                types.append(event["type"])
                if event["type"] == EventType.REASONING and "tool_call" not in types:
                    chains.append(event["text"])
    return stats, types, tap.requests, "".join(chains)


async def ds_gate_on(e: Endpoint, model: str, *, stream: bool, rep: Report) -> None:
    """A real multi-turn tool loop, through the kernel, on this model — and
    the frontend's one rule on the wire: the second request carried the chain
    the first reply gave (compared by digest). The model decides whether to
    think before a tool call; a run whose reply gave no chain proves nothing
    either way, so that one is asked a second time."""
    label = f"runtime tool loop: {model}, {'stream' if stream else 'plain'}"
    no_chain = "the reply gave no chain: an empty string went back, nothing was replayed"
    problems = [no_chain]
    for attempt in (1, 2):
        stats, types, requests, chain = await _ds_runtime_loop(e, model, stream=stream)
        problems = []
        if stats.status != "done":
            problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
        if types.count("tool_call") != 1:
            problems.append(f"{types.count('tool_call')} tool calls")
        if not stats.final_text:
            problems.append("no final text")
        if [r["path"] for r in requests] != [DS_PATH] * 2:
            problems.append(f"requests went to {[r['path'] for r in requests]}")
        if not all(r["bearer"] for r in requests):
            problems.append("a request without the Bearer")
        if requests and any(r["stream"] != stream for r in requests):
            problems.append("the stream flag off")
        if len(requests) == 2:
            carried = requests[1]["chains"]
            if carried != [_digest(chain)]:
                problems.append(f"step 2 carried {carried}; the reply gave {_digest(chain)}")
            elif not chain:
                problems.append(no_chain)
        if problems != [no_chain] or attempt == 2:
            break
    (rep.fail if problems else rep.ok)(
        label,
        "; ".join(problems) or (
            f"status=done, 1 tool call, 2 requests to {DS_PATH}, Bearer; step 2 carried the "
            f"reply's chain ({len(chain)} chars); answer: {_brief(stats.final_text, 70)}"))


async def ds_check_gate(e: Endpoint, models, rep: Report) -> None:
    """The release gate: a real multi-turn tool loop through the kernel, on
    each model, streaming and plain."""
    await asyncio.gather(*(ds_gate_on(e, model, stream=stream, rep=rep)
                           for model in models for stream in (False, True)))


async def ds_check_fallback(e: Endpoint, model: str, rep: Report) -> None:
    """For contrast, the same loop through the generic fallback, which never
    sends a chain back: it completes on this endpoint, because the endpoint
    fills in the chain of a turn it generated itself. A refusal here would
    mean the endpoint had begun to do what its documentation says it does."""
    stats, _, requests, _ = await _ds_runtime_loop(e, model, stream=False,
                                                   transport="chat", effort=None)
    carried = requests[1]["chains"] if len(requests) == 2 else None
    done = stats.status == "done" and carried is not None
    (rep.ok if done else rep.fail)(
        "the generic fallback's tool loop, for contrast",
        f"status={stats.status}, {len(requests)} requests; step 2's assistant turns "
        f"carried {carried} (no chain) — the endpoint filled in its own"
        if done else f"status={stats.status}: {e.red(str(stats.error))[:160]}")


def ds_check_frontend(rep: Report) -> None:
    """The frontend's address is the one checked here."""
    from lithe.transports.vendors.deepseek import BASE_URL

    (rep.ok if BASE_URL == DS_ROOT else rep.fail)("frontend address", BASE_URL)


async def _ds_listed(e: Endpoint) -> list[str]:
    """The model ids the catalog lists (nothing, should it not answer)."""
    status, data = await e.get("/models", auth="bearer")
    items = data.get("data") if status == 200 and isinstance(data, dict) else None
    return sorted(m.get("id") for m in items if isinstance(m, dict)) \
        if isinstance(items, list) else []


async def ds_check_presets(e: Endpoint, models, rep: Report) -> None:
    """The preset's entries — the two models the catalog lists — each asked
    through the runtime on the entry's own fields, the catalog's output
    limit as the request's ``max_tokens``, and each row in the model's own
    spelling, an ``off`` row leaving no reasoning in the reply; the catalog
    is read first and held against the table."""
    _preset_against_catalog(rep, "deepseek", await _ds_listed(e))
    await asyncio.gather(
        check_preset_entries(e, rep, provider="deepseek", models=models),
        check_preset_rows(e, rep, provider="deepseek", models=models))


DS_CHECKS: dict[str, Callable[[Endpoint, Any, Report], Awaitable[None]]] = {
    "thinking": lambda e, models, rep: asyncio.gather(
        *(ds_check_thinking(e, model, rep) for model in models)),
    "replay": lambda e, models, rep: asyncio.gather(
        *(ds_check_replay(e, model, rep) for model in models)),
    "tool-choice": lambda e, models, rep: asyncio.gather(
        *(ds_check_tool_choice(e, model, rep) for model in models)),
    "stream": lambda e, models, rep: ds_check_stream(e, models[0], rep),
    "auth": lambda e, models, rep: ds_check_auth(e, models[0], rep),
    "catalog": lambda e, models, rep: ds_check_catalog(e, models[0], rep),
    "request": lambda e, models, rep: ds_check_request(e, models[0], rep),
    "cache": lambda e, models, rep: ds_check_cache(e, models[0], rep),
    "presets": ds_check_presets,
    "gate": ds_check_gate,
    "fallback": lambda e, models, rep: ds_check_fallback(e, models[0], rep),
}

DS_CHECK_NAMES = ("frontend", *DS_CHECKS)


async def verify_deepseek(root: str, key: str, models, *, skip: frozenset[str],
                          only: frozenset[str], rep: Report) -> int:
    e = Endpoint(root, key)
    try:
        if "frontend" not in skip and (not only or "frontend" in only):
            ds_check_frontend(rep)

        async def guarded(name: str, check: Awaitable) -> None:
            try:
                await check
            except Exception as exc:  # noqa: BLE001 — one check's crash must not hide the rest
                rep.fail(name, f"{type(exc).__name__}: {e.red(str(exc))[:200]}")

        names = [name for name in DS_CHECKS if name not in skip and (not only or name in only)]
        await asyncio.gather(*(guarded(name, DS_CHECKS[name](e, models, rep)) for name in names))
    finally:
        await e.close()
    print(f"\n{rep.passed} passed, {rep.failed} failed; root {e.root}", flush=True)
    return 1 if rep.failed else 0
