"""Online verification for vendor frontends: what an endpoint does, checked
against the endpoint itself.

A vendor frontend states what its endpoint does — it does not probe — so
each statement is checked here, against the live endpoint, before the module
that makes it is released (the ``V`` list of the vendor-frontend plan). Run
by hand, never in CI: it spends real tokens. Secrets come from the
environment, are never printed and never written anywhere, and a vendor
whose key is not set is reported as not checked rather than passed over:

    export OPENCODE_API_KEY=oc_...                         # the Console key
    export OPENCODE_ROOT=https://opencode.ai/inference/go  # default: the Go root
    python examples/verify_vendors.py                      # what can be checked
    python examples/verify_vendors.py opencode_go        # every OpenCode Go check
    python examples/verify_vendors.py opencode --skip cache
    python examples/verify_vendors.py opencode --record tests/samples_opencode_go.json

Three kinds of check, per vendor:

- **facts** — the behavior the frontend's module states: the session header,
  auth on each path, the paths and their shapes, the reasoning controls,
  reasoning replay, the model catalog its routing table rests on;
- **the release gate** — a real multi-turn tool loop through
  :class:`~lithe.AgentRuntime` with ``transport="<vendor>"``, on every path,
  streaming and plain;
- ``--record`` — the offline conformance suite's sample pack, recorded from
  the endpoint with the probe set this file carries (``tests/_conformance.py``
  drives the same three requests offline, and a test holds the two copies
  equal).

The offline suite (``tests/test_frontends_*.py``) replays what was recorded
and checked here; nothing in CI runs this file.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lithe import (  # noqa: E402
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory, ToolRegistry,
    ToolResult, ToolSpec, __version__,
)

TIMEOUT = 180.0

# The probe set: the three requests a sample pack and the release gate are
# made of. tests/_conformance.py drives the same three offline.
ASK = "What's the weather in Paris right now? Use the tool."
TEXT_ASK = "What is 17*23? Answer with the number only."
TOOL_RESULT = '{"temp_c": 11, "sky": "cloudy"}'
WEATHER = {
    "description": "Get the current weather for a city",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                   "required": ["city"]},
}

HI = "Reply with exactly: hi"
THINK = "What is 17*23? Think it through briefly, then answer."


def _sid() -> str:
    """A session id the way the kernel sends one: any string, so a bare UUID."""
    return uuid.uuid4().hex


def _brief(text: str, size: int = 160) -> str:
    return " ".join(text.split())[:size]


def _frames(text: str) -> list[str]:
    return [frame for frame in text.split("\n\n") if frame.strip()]


def _tool(api: str) -> list[dict]:
    """``get_weather`` in each protocol's spelling."""
    if api == "chat":
        return [{"type": "function", "function": {"name": "get_weather", **WEATHER}}]
    if api == "responses":
        return [{"type": "function", "name": "get_weather", **WEATHER, "strict": False}]
    return [{"name": "get_weather", "description": WEATHER["description"],
             "input_schema": WEATHER["parameters"]}]


def _user(api: str, text: str) -> dict:
    """One user turn in each protocol's spelling."""
    if api == "responses":
        return {"role": "user", "content": [{"type": "input_text", "text": text}]}
    return {"role": "user", "content": text}


def _body(api: str, model: str, text: str = HI, **more: Any) -> dict:
    """The smallest request each path takes: one user turn."""
    if api == "chat":
        return {"model": model, "max_tokens": 64, "messages": [_user(api, text)], **more}
    if api == "responses":
        return {"model": model, "max_output_tokens": 256, "input": [_user(api, text)], **more}
    return {"model": model, "max_tokens": 64, "messages": [_user(api, text)], **more}


# -- OpenCode Go -------------------------------------------------------------------

OPENCODE_ENV = "OPENCODE_API_KEY"
OPENCODE_PAYG = "https://opencode.ai/inference"
OPENCODE_GO = OPENCODE_PAYG + "/go"

# The gateway's endpoint table: a protocol's path under either root.
OC_PATHS = {
    "chat": "/openai/v1/chat/completions",
    "responses": "/openai/v1/responses",
    "messages": "/anthropic/v1/messages",
}
OC_TEXT_APIS = {"chat-completions", "responses", "messages"}
OC_SESSION_HEADER = "x-opencode-session"
OC_VERSION = {"anthropic-version": "2023-06-01"}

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

# Vendors with no frontend yet: what has to be checked before one is written,
# and the key it takes. Nothing about them is asserted until then.
PENDING = {
    "deepseek": ("DEEPSEEK_API_KEY",
                 "V1 must reasoning_content be replayed when the request has tools; "
                 "V2 does a tool-call turn without reasoning need an empty one; "
                 "V3 is thinking switched on by thinking.type plus a top-level reasoning_effort"),
    "dashscope": ("DASHSCOPE_API_KEY",
                  "V4 which models replay reasoning (Qwen, Kimi); V5 enable_thinking against tool_choice"),
    "zai": ("ZAI_API_KEY", "V9 do the GLM thinking models require reasoning replay"),
    "openrouter": ("OPENROUTER_API_KEY", "V10 must reasoning_details be replayed as sent"),
}


class Report:
    """One line per check: what was observed. The key is never in it."""

    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    @staticmethod
    def _line(verdict: str, name: str, evidence: str) -> None:
        print(f"[{verdict}] {name}: {evidence}", flush=True)

    def ok(self, name: str, evidence: str = "") -> None:
        self.passed += 1
        self._line("  ok", name, evidence)

    def fail(self, name: str, evidence: str) -> None:
        self.failed += 1
        self._line("FAIL", name, evidence)

    def info(self, name: str, evidence: str) -> None:
        self._line("info", name, evidence)

    def expect(self, name: str, status: int, want: int, evidence: str = "") -> None:
        """One request whose status is the whole fact."""
        if status == want:
            self.ok(name, f"HTTP {status} {evidence}".rstrip())
        else:
            self.fail(name, f"expected HTTP {want}, got HTTP {status} {evidence}".rstrip())


class Endpoint:
    """One root and one key: every request goes out through here, a few at a
    time, and whatever comes back is read with the key struck out of it."""

    def __init__(self, root: str, key: str, *, concurrency: int = 4) -> None:
        self.root = root.rstrip("/")
        self.key = key
        self.slots = asyncio.Semaphore(concurrency)
        self._client = httpx.AsyncClient(timeout=TIMEOUT)

    def url(self, path: str) -> str:
        return self.root + path

    def bearer(self, wrong: bool = False) -> str:
        return f"Bearer {'oc_sk_invalid' if wrong else self.key}"

    def headers(self, *, session: str | None = None, auth: str | None = "bearer",
                extra: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json",
                   "User-Agent": f"lithe-verify/{__version__}"}
        if auth == "bearer":
            headers["Authorization"] = self.bearer()
        elif auth == "x-api-key":
            headers["x-api-key"] = self.key
        if session is not None:
            headers[OC_SESSION_HEADER] = session
        if extra:
            headers.update(extra)
        return headers

    def red(self, text: str) -> str:
        """The key, and an account's id should the gateway name one, struck out."""
        text = text.replace(self.key, "<KEY>") if self.key else text
        return re.sub(r"wrk_[A-Za-z0-9]+", "<workspace>", text)

    async def post(self, path: str, body: dict, *, root: str | None = None,
                   **kw: Any) -> tuple[int, Any, str]:
        """``(status, the JSON body or None, the body as text)``."""
        async with self.slots:
            response = await self._client.post((root or self.root) + path, json=body,
                                               headers=self.headers(**kw))
        try:
            data: Any = response.json()
        except ValueError:
            data = None
        return response.status_code, data, self.red(response.text)

    async def stream(self, path: str, body: dict, **kw: Any) -> tuple[int, str]:
        """``(status, the SSE text)`` of the same request with ``stream: true``."""
        async with self.slots:
            async with self._client.stream(
                "POST", self.url(path), json={**body, "stream": True},
                headers=self.headers(**kw),
            ) as response:
                text = (await response.aread()).decode("utf-8", "replace")
        return response.status_code, self.red(text)

    async def get(self, path: str, *, root: str | None = None) -> tuple[int, Any]:
        async with self.slots:
            response = await self._client.get(
                (root or self.root) + path,
                headers={"User-Agent": f"lithe-verify/{__version__}"})
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, None

    async def close(self) -> None:
        await self._client.aclose()


# -- facts: paths, the session header, auth -----------------------------------------


def _fact_request(api: str) -> tuple[dict, dict]:
    """``(body, headers)`` of the smallest request a path takes."""
    if api == "messages":
        return _body(api, OC_FACT_MODELS[api], thinking={"type": "disabled"}), dict(OC_VERSION)
    return _body(api, OC_FACT_MODELS[api]), {}


def _message(data: Any) -> dict:
    """A chat reply's assistant message, or nothing."""
    choices = (data.get("choices") if isinstance(data, dict) else None) or [{}]
    message = choices[0].get("message")
    return message if isinstance(message, dict) else {}


def _plain_shape(api: str, data: Any) -> str | None:
    """What a plain reply lacks of its protocol's shape, or nothing."""
    if not isinstance(data, dict):
        return "not a JSON object"
    if api == "chat":
        choices = data.get("choices")
        if not (isinstance(choices, list) and choices
                and isinstance(choices[0].get("message"), dict)):
            return "no choices[0].message"
    elif api == "responses":
        if not isinstance(data.get("output"), list):
            return "no output list"
    else:
        if not isinstance(data.get("content"), list):
            return "no content list"
        if "stop_reason" not in data:
            return "no stop_reason"
    return None if isinstance(data.get("usage"), dict) else "no usage"


def _stream_shape(api: str, text: str, *, usage: bool) -> str | None:
    """What a streamed reply lacks of its protocol's events, or nothing."""
    frames = _frames(text)
    if not frames:
        return "no SSE frames"
    if api == "responses":
        return None if any("event: response.completed" in f for f in frames) else "no response.completed"
    if api == "messages":
        settled = all(f"event: {name}" in text for name in ("message_start", "message_stop"))
        return None if settled else "no message_start/message_stop"
    chunks = [f for f in frames if f.startswith("data:") and '"choices"' in f]
    if len(chunks) < 2:
        return f"{len(chunks)} chunk frames"
    if usage and not any('"usage"' in f for f in frames):
        return "no usage in any frame (stream_options.include_usage was sent)"
    return None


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
    too — plain and with a tool call: the frontend's default route."""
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


# -- the release gate: a real tool loop through the runtime -------------------------


class _Tap(httpx.AsyncBaseTransport):
    """The network, with every request's path, session and auth written down
    — never a header value but the session's, never a body."""

    def __init__(self) -> None:
        self._inner = httpx.AsyncHTTPTransport()
        self.requests: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        headers = request.headers
        self.requests.append({
            "path": request.url.path,
            "session": headers.get(OC_SESSION_HEADER),
            "bearer": headers.get("authorization", "").startswith("Bearer "),
            "stream": bool(json.loads(request.content).get("stream")) if request.content else False,
        })
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def _registry() -> ToolRegistry:
    registry = ToolRegistry()

    async def get_weather(ctx, args):
        return ToolResult(True, "weather", TOOL_RESULT)

    registry.register(ToolSpec("get_weather", WEATHER["description"],
                               WEATHER["parameters"], ToolCategory.READ), get_weather)
    return registry


async def _runtime_loop(e: Endpoint, api: str, *, stream: bool) -> tuple[RunStats, list[dict], list[str]]:
    """The probe set's tool loop through :class:`AgentRuntime`, the vendor
    frontend chosen by name; the stats, the requests, the event types."""
    tap, registry = _Tap(), _registry()
    config = LLMConfig(model=OC_GATE_MODELS[api], base_url=e.root, api_key=e.key,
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


async def _gate_on(e: Endpoint, api: str, *, stream: bool, rep: Report) -> None:
    """A real multi-turn tool loop, on one path, through the kernel."""
    stats, requests, types = await _runtime_loop(e, api, stream=stream)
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
    (rep.fail if problems else rep.ok)(
        f"runtime tool loop: {api}, {'stream' if stream else 'plain'}",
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


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(
        description="Online verification for vendor frontends (spends real tokens).")
    parser.add_argument("vendor", nargs="?", choices=["opencode_go", *PENDING])
    parser.add_argument("--skip", action="append", default=[], metavar="CHECK",
                        help=f"leave a check out ({', '.join(CHECK_NAMES)}); "
                             "cache sends a ~34k-token prefix three times")
    parser.add_argument("--only", action="append", default=[], metavar="CHECK",
                        help="run just these checks")
    parser.add_argument("--record", metavar="PATH",
                        help="record the conformance sample pack to PATH instead of checking")
    args = parser.parse_args()

    if args.vendor is None:
        key = os.environ.get(OPENCODE_ENV)
        print(f"usage: {Path(sys.argv[0]).name} <vendor> [--skip CHECK] [--only CHECK] [--record PATH]")
        print(f"  opencode_go {'OPENCODE_API_KEY is set' if key else 'set OPENCODE_API_KEY to check it'}"
              f" (root: {os.environ.get('OPENCODE_ROOT') or OPENCODE_GO})")
        for name, (env, _) in PENDING.items():
            print(f"  {name:10}  no frontend yet; its checks wait for {env}")
        return 0 if key else 2
    if args.vendor in PENDING:
        env, items = PENDING[args.vendor]
        sys.exit(f"{args.vendor}: no checks are written yet — nothing about this endpoint has been "
                 f"verified, so it has no frontend. Set {env} and check, against the endpoint: {items}")
    unknown = sorted((set(args.skip) | set(args.only)) - set(CHECK_NAMES))
    if unknown:
        parser.error(f"no check named {unknown}; the checks are {list(CHECK_NAMES)}")
    key = os.environ.get(OPENCODE_ENV)
    if not key:
        sys.exit(f"set {OPENCODE_ENV} (the key is read from the environment and never written anywhere)")
    root = os.environ.get("OPENCODE_ROOT") or OPENCODE_GO
    if args.record:
        pack = asyncio.run(record_pack(root, key))
        with open(args.record, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(pack, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print(f"recorded three routes' replies from {root} into {args.record}")
        return 0
    print(f"== OpenCode Go: root {root}")
    print(f"   facts asked of {OC_FACT_MODELS}; the gate runs {OC_GATE_MODELS}")
    return asyncio.run(verify_opencode_go(root, key, skip=frozenset(args.skip),
                                          only=frozenset(args.only), rep=Report()))


if __name__ == "__main__":
    raise SystemExit(main())
