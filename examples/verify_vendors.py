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
    export DEEPSEEK_API_KEY=sk-...                         # the DeepSeek platform key
    python examples/verify_vendors.py deepseek              # every DeepSeek check
    python examples/verify_vendors.py deepseek --model deepseek-flash --skip cache
    python examples/verify_vendors.py deepseek --only presets   # the model entries, 4 runs
    python examples/verify_vendors.py deepseek --record tests/samples_deepseek.json
    export DASHSCOPE_API_KEY=sk-...                       # a key of the Beijing region
    python examples/verify_vendors.py dashscope_beijing    # every DashScope Beijing check
    python examples/verify_vendors.py dashscope_beijing --skip cache
    python examples/verify_vendors.py dashscope_beijing --record tests/samples_dashscope_beijing.json
    export MOONSHOT_API_KEY=sk-...                       # a key of the mainland-China platform
    python examples/verify_vendors.py moonshot_cn        # every Moonshot CN check, paced
    python examples/verify_vendors.py moonshot_cn --model kimi-k3 --skip cache
    python examples/verify_vendors.py moonshot_cn --only presets  # the entries, paced
    python examples/verify_vendors.py moonshot_cn --record tests/samples_moonshot_cn.json
    export TINYTIPS_API_KEY=...                              # the maintainer's relay
    python examples/verify_vendors.py tinytips_relay        # its preset, on its /responses entry

Three kinds of check, per vendor:

- **facts** — the behavior the frontend's module states: the session header,
  auth on each path, the paths and their shapes, the reasoning controls,
  reasoning replay, the model catalog its routing table rests on (OpenCode
  Go); the thinking switch, the chain a tool loop has to carry back and
  what a missing one meets, tool_choice, streaming, address and auth, the
  catalog, the request fields, the context cache (DeepSeek); the region a
  key belongs to, the thinking switch and the ``reasoning_effort``
  vocabulary, tool_choice under thinking, which models read a replayed
  chain, the token-limit spelling, the request fields, usage, the implicit
  prompt cache (DashScope, Beijing); the platform a key belongs to, the two
  fields that switch thinking, tool_choice under thinking, that a chain sent
  back is read and required by none — on every model the catalog lists —,
  the token-limit spelling, the fixed sampling parameters, the request
   fields, usage, the prefix-keyed prompt cache (Moonshot, mainland China).

  For OpenCode Go, on 2026-12-10, the same was asked of every model the
  catalog lists and the account could call, and written into the preset's
  model entries (``lithe.bundles.providers``); the checks hold each entry
  and each tier of its effort table to it:

  - every entry is a runnable configuration — asked through the runtime,
    the model answers on the path its entry names, with the catalog's
    output limit as the request's limit;
  - every tier a host may ask for (``effort_levels``) is answered in the
    model's own spelling, and an ``off`` tier leaves no reasoning in the
    reply;
  - the release gate on each entry that sends a model down a path the
    frontend's own table would not (the catalog's native path);
  - a document and an image through the perception bundles on each path,
    and that the gateway has no files upload;
  - the contributor and free tiers the gateway refused: reported, since a
    refusal depends on the account.

  The same two entry checks serve any preset that carries a ``models``
  table, and run for DashScope's Beijing endpoint too, whose entries were
  asked of it on 2026-12-10 for every model of an account's catalog that
  answered chat (its catalog lists ids and nothing else, so the output
  limit is read from the range the endpoint names when it refuses one).
  They run for DeepSeek's official endpoint and for Moonshot's
  mainland-China one as well, whose entries are the two and the five models
  their catalogs listed on 2026-12-09: the catalog's limits per model
  (Moonshot states no output limit, so none is written) beside the ``off``
  row. Those entries' input modalities were read of each platform's
  documentation, no image having been sent to a model of either; each
  catalog states them too (``input_modalities`` there,
   ``supports_image_in`` / ``supports_video_in`` here), so each section's
   catalog check holds the entries to it, where the catalog states them —
   and both do: both sections' checks were run against the live endpoints
   on 2026-12-10, every entry answered through the runtime (DeepSeek's with
   the catalog's output limit on the wire), and an ``off`` row is judged
   against what the endpoint counts for an empty chain
   (``check_preset_rows``).
   There every check reads the catalog first and holds the table to it, and
   on Moonshot every run is one request, paced as the rest of that section
   is.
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
import base64
import json
import logging
import os
import re
import sys
import tempfile
import time
import uuid
import zlib
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import date
from hashlib import sha1
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lithe import (  # noqa: E402
    AgentContext, AgentRuntime, EventType, LLMConfig, RunStats, ToolCategory, ToolRegistry,
    ToolResult, ToolSpec, __version__,
)
from lithe.bundles.documents import register_document_tools  # noqa: E402
from lithe.bundles.images import register_image_tools  # noqa: E402
from lithe.bundles.providers import (  # noqa: E402
    PRESETS, apply_preset, effort_levels, get_preset,
)
from lithe.bundles.workspace import Workspace  # noqa: E402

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
    "zai": ("ZAI_API_KEY", "V9 do the GLM thinking models require reasoning replay"),
    "openrouter": ("OPENROUTER_API_KEY", "V10 must reasoning_details be replayed as sent"),
}

# A frontend that is registered though no endpoint was asked of: read of its
# documentation, because the subscription it is served under is for
# interactive use and rules out the scripted calls a check is. Its check is
# a tool loop by hand, with a key set to the named variable; what the
# endpoint answers goes back into the frontend's file.
UNASKED = {
    "kimi_code_cn": "KIMI_CODE_API_KEY",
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

    async def get(self, path: str, *, root: str | None = None,
                  auth: str | None = None) -> tuple[int, Any]:
        headers = {"User-Agent": f"lithe-verify/{__version__}"}
        if auth == "bearer":
            headers["Authorization"] = self.bearer()
        async with self.slots:
            response = await self._client.get(
                (root or self.root) + path, headers=headers)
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
# What an entry is asked: small, so every entry and every row of it can be
# asked of every model for what one long request costs.
PRESET_ASK = "What is 17*23? Answer with the number only."


class _UsageTap(_Tap):
    """``_Tap``, and each plain reply read as well: the reasoning tokens a
    reply says it spent — the gateway's own count where it sends one
    (OpenCode Go: ``usage.opencode.tokens.reasoning``), else the protocol's
    field —, the chain as it came back in the body, and what the request
    took from the allowance. As ``_Tap``, it keeps no header value but the
    session's, and keeps no body."""

    def __init__(self) -> None:
        super().__init__()
        self.reasoning: list[int | None] = []
        self.chains: list[int] = []
        self.allowance = 0.0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await super().handle_async_request(request)
        if self.requests[-1]["stream"]:
            return response
        await response.aread()
        try:
            data = response.json()
        except ValueError:
            data = None
        usage: dict = {}
        chain = 0
        said: int | None = None
        path = request.url.path
        if isinstance(data, dict):
            usage = data.get("usage") or {}
            output = usage.get("output_tokens_details") or {}
            if path.endswith("/messages"):
                chain = sum(1 for b in data.get("content") or []
                            if isinstance(b, dict)
                            and b.get("type") in ("thinking", "redacted_thinking"))
                said = output.get("thinking_tokens")
            elif path.endswith("/responses"):
                chain = sum(1 for i in data.get("output") or []
                            if isinstance(i, dict) and i.get("type") == "reasoning")
                said = output.get("reasoning_tokens")
            else:
                chain = len(_message(data).get("reasoning_content") or "")
                said = ((usage.get("completion_tokens_details") or {})
                        .get("reasoning_tokens"))
        own = (usage.get("opencode") or {}) if isinstance(usage, dict) else {}
        gateway_count = (own.get("tokens") or {}).get("reasoning")
        self.reasoning.append(gateway_count if gateway_count is not None else said)
        self.chains.append(chain)
        self.allowance += float(own.get("allowance") or 0)
        return httpx.Response(
            response.status_code,
            headers={k: v for k, v in response.headers.items()
                     if k.lower() not in ("content-encoding", "content-length")},
            content=response.content)


def _preset_path(provider: str, entry: dict) -> str:
    """The path an entry's requests take under the vendor's root: its
    protocol's where the entry names one (a gateway that serves several);
    the ``responses`` endpoint for a preset on that transport; else the
    chat endpoint's."""
    if "protocol" in entry:
        return OC_PATHS[entry["protocol"]]
    return "/responses" if get_preset(provider)["transport"] == "responses" else "/chat/completions"


def _preset_config(e: Endpoint, provider: str, model: str, **more: Any) -> LLMConfig:
    """What a host gets from a provider preset for *model*, asked of the
    endpoint at *e*: a preset on the ``responses`` transport carries the
    full endpoint address, so the root asked stands in for it."""
    if "base_url" not in more and get_preset(provider)["transport"] == "responses":
        more["base_url"] = e.root + "/responses"
    return LLMConfig(**apply_preset(
        provider, model=model, api_key=e.key, timeout=TIMEOUT, attempts=2,
        sleep_429=5.0, sleep_err=1.0, **more))


async def _preset_run(e: Endpoint, provider: str, model: str,
                      **more: Any) -> tuple[RunStats, _UsageTap]:
    """One plain run through the runtime on the preset's configuration for
    *model*: the entry's fields as the preset says them, the run's id in
    the session header where the frontend sends one. The run's stats, and
    the tap that read its requests and its reply."""
    tap = _UsageTap()
    stats = RunStats()
    async with e.slots:
        async with httpx.AsyncClient(transport=tap) as client:
            runtime = AgentRuntime(ToolRegistry(), _preset_config(e, provider, model, **more),
                                   http_client=client)
            context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
            async for _ in runtime.run(context, [_user("chat", PRESET_ASK)], [], stats=stats):
                pass
    return stats, tap


def _preset_facts(provider: str, entry: dict) -> str:
    """What an entry has the run send, for a check's evidence line."""
    said = [f"via {entry['protocol']}"] if "protocol" in entry else []
    if entry.get("max_tokens"):
        said.append(f"max_tokens {entry['max_tokens']}")
    return ", ".join(said) or "the platform's fields alone"


def _preset_against_catalog(rep: Report, provider: str, listed: list[str]) -> None:
    """A preset's table and its endpoint's catalog name the same models: a
    listed model no entry names is one the table has not been asked of yet,
    and an entry naming a model the catalog no longer lists is stale."""
    entered = set(PRESETS[provider]["models"])
    nameless, stale = sorted(set(listed) - entered), sorted(entered - set(listed))
    (rep.fail if nameless or stale else rep.ok)(
        f"preset table against the catalog: {provider}",
        f"{len(listed)} listed, {len(entered)} entered"
        + (f"; listed with no entry: {nameless}" if nameless else "")
        + (f"; entered, no longer listed: {stale}" if stale else ""))


async def check_preset_entries(e: Endpoint, rep: Report, provider: str = "opencode_go", *,
                               run: Callable[..., Awaitable[tuple[RunStats, _UsageTap]]] | None = None,
                               models: Any = None) -> None:
    """Every entry of a vendor preset is a runnable configuration: asked
    through the runtime, the model answers on the path its entry takes —
    with the output limit as the request's limit where the entry names one
    — and, on a gateway that refuses a request without one, with the run's
    id in the session header.

    *run* is how one run is asked: :func:`_preset_run`, or a vendor
    section's own where the endpoint limits each model on its own (the
    Moonshot section's holds the model and paces the run's requests).
    *models*, where given, narrows the entries asked to those ids."""
    ask = run or _preset_run
    under = httpx.URL(e.root).path.rstrip("/")  # the root's own path, ahead of the protocol's
    spent = 0.0

    async def one(model: str, entry: dict) -> None:
        nonlocal spent
        stats, tap = await ask(e, provider, model)
        spent += tap.allowance
        paths = [r["path"] for r in tap.requests]
        sessions = {r["session"] for r in tap.requests}
        problems = []
        if stats.status != "done":
            problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
        if paths != [under + _preset_path(provider, entry)]:
            problems.append(f"requests went to {paths}")
        if provider == "opencode_go" and (len(sessions) != 1 or None in sessions):
            problems.append(f"session headers {sessions}")
        (rep.fail if problems else rep.ok)(
            f"preset entry: {model}", "; ".join(problems) or (
                f"done, {_preset_facts(provider, entry)}, "
                f"{tap.reasoning} reasoning tokens by the endpoint's count, "
                f"{tap.chains} chain as it came back, answer: {_brief(stats.final_text, 40)}"))

    wanted = PRESETS[provider]["models"]
    if models is not None:
        wanted = {model: entry for model, entry in wanted.items() if model in models}
    await asyncio.gather(*(one(model, entry) for model, entry in sorted(wanted.items())))
    if spent:
        rep.info("preset entries: the allowance they took", f"{spent:.4f} by the gateway's count")


async def check_preset_rows(e: Endpoint, rep: Report, provider: str = "opencode_go", *,
                            run: Callable[..., Awaitable[tuple[RunStats, _UsageTap]]] | None = None,
                            models: Any = None, empty: int = 0) -> None:
    """Every tier a host may ask for, of every entry of a vendor preset
    (:func:`effort_levels` names them): asked through the runtime in the
    model's own spelling, the tier is answered — and an ``off`` tier leaves
    no reasoning in the reply: none by the endpoint's count, and no chain
    in the body (the count is blind to some models' thinking, so both are
    looked at). An ``off`` the table marks ``OFF_NEVER`` is not asked: the
    endpoint has already refused every spelling. *empty* is what the
    endpoint counts for a chain that came back empty — none where it sends
    no count with one; Moonshot's mainland-China endpoint counts one on
    ``kimi-k2.6``, whichever field switches the thinking off
    (``MS_EMPTY_CHAIN``). *run* and *models* as in :func:`check_preset_entries`."""
    ask = run or _preset_run
    spent = 0.0

    async def one(model: str, entry: dict) -> None:
        nonlocal spent
        for level in effort_levels(provider, model):
            stats, tap = await ask(e, provider, model, reasoning_effort=level)
            spent += tap.allowance
            problems = []
            if stats.status != "done":
                problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
            counted = any((n or 0) > empty for n in tap.reasoning)
            if level == "off" and (counted or any(tap.chains)):
                problems.append(f"reasoning still came back: {tap.reasoning}, chains {tap.chains}")
            priced = f"; an empty chain counts {empty} on this endpoint" if (
                level == "off" and empty and not counted
                and any(n == empty for n in tap.reasoning)) else ""
            (rep.fail if problems else rep.ok)(
                f"preset row: {model} {level}", "; ".join(problems) or (
                    f"done, {tap.reasoning} reasoning tokens by the endpoint's count, "
                    f"{tap.chains} chain as it came back, answer: {_brief(stats.final_text, 30)}"
                    f"{priced}"))

    wanted = PRESETS[provider]["models"]
    if models is not None:
        wanted = {model: entry for model, entry in wanted.items() if model in models}
    await asyncio.gather(*(one(model, entry) for model, entry in sorted(wanted.items())))
    if spent:
        rep.info("preset rows: the allowance they took", f"{spent:.4f} by the gateway's count")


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


# -- DashScope, Beijing -------------------------------------------------------------
#
# The OpenAI-compatible chat endpoint of Alibaba Cloud Model Studio, in its
# Beijing region. The frontend has one rule, and it is per model — whether a
# reasoning chain goes back on an assistant turn — so one model stands for
# each rule of its table (``DASH_RULE_MODELS``), and every other fact is
# asked of the model it belongs to.


DASHSCOPE_ENV = "DASHSCOPE_API_KEY"
DASHSCOPE_BEIJING = "https://dashscope.aliyuncs.com/compatible-mode/v1"
# The Singapore region's root: the same service elsewhere, keys of its own.
DASHSCOPE_INTL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
DASH_PATH = "/chat/completions"
# rule of the frontend's model table → the model asked about it
DASH_RULE_MODELS = {"strip": "qwen3.8-flash", "replay": "kimi-k3"}
# The models that read a chain sent back: Kimi K3 as Model Studio hosts it,
# and the others — Qwen of several generations, and the DeepSeek models —
# which read it too and never need it. ``qwen-plus`` discards it.
DASH_REPLAY_MODELS = ("kimi-k3", "kimi-k3.1-pro")
DASH_COUNTED_MODELS = ("qwen3.8-flash", "qwen4-max", "qwen3.5-27b",
                       "deepseek-v4.1-flash", "deepseek-v4-pro")
# Thinking off unless asked for; an open-source model, served its own way.
DASH_DEFAULT_OFF = "qwen-plus"
DASH_OPEN_SOURCE = "qwen3.5-27b"
# Models that read a top-level ``reasoning_effort``: each value they name is
# taken, ``none`` switches thinking off on those that have it, and ``low``
# comes with a chain.
DASH_EFFORT_MODELS = ("qwen3.8-flash", "qwen3.5-27b", "kimi-k3", "deepseek-v4.1-flash")
# What each model names in the 400 an unknown ``reasoning_effort`` earns:
# the vocabulary is the model's. The two that read none of it answer 200 to
# anything.
DASH_EFFORT_VOCABULARY = {
    "qwen4-max": ("none", "off", "minimal", "low", "medium", "high", "xhigh", "max"),
    "qwen3.8-max": ("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    "qwen3.8-flash": ("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    "qwen3.7-plus": ("none", "minimal", "low", "medium", "high", "xhigh"),
    "qwen3.6-plus": ("none", "minimal", "low", "medium", "high", "xhigh"),
    "qwen3.5-27b": ("none", "minimal", "low", "medium", "high", "xhigh"),
    "kimi-k3.1-pro": ("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    "kimi-k3": ("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    "deepseek-v4.1-flash": ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"),
    "deepseek-v4-pro": ("low", "medium", "high", "xhigh", "max"),
    "glm-5.3": ("low", "high", "max"),
}
DASH_EFFORT_INERT = ("qwen-plus", "qwen-flash")
# Moonshot's deployment through the same console: not in the frontend's
# table. For the account this frontend was checked with, it is not activated.
DASH_UNACTIVATED = "kimi/kimi-k3"
# How many times the cache check's note is repeated: 30 is about 660 tokens
# to the endpoint, the size the check was established at.
DASH_CACHE_REPEATS = 30
# The replay check's other turns.
DASH_FOLLOW_UP = "What is 17*23? Think it through briefly, then answer."
DASH_LATER = "And in Rome? Use the tool."
DASH_WEATHER2 = "What's the weather in Paris and in London right now? Call the tool once for each city."
DASH_FAKE = "Fake chain: the user wants the weather in Paris."


def _dash_ask(model: str, text: str = TEXT_ASK, **more: Any) -> dict:
    """One question to a model, with room for a chain and an answer."""
    return {"model": model, "max_tokens": 600, "messages": [_user("chat", text)], **more}


def _dash_chain(data: Any) -> str:
    """The chain a reply's message carries (empty when it carries none)."""
    chain = _message(data).get("reasoning_content")
    return chain if isinstance(chain, str) else ""


def _dash_prompt(data: Any) -> int | None:
    usage = data.get("usage") if isinstance(data, dict) else None
    return usage.get("prompt_tokens") if isinstance(usage, dict) else None


def _dash_reasoning_tokens(data: Any) -> int | None:
    details = ((data.get("usage") or {}).get("completion_tokens_details")
               if isinstance(data, dict) else None)
    return details.get("reasoning_tokens") if isinstance(details, dict) else None


def _dash_turn(message: dict, chain: str | None = None) -> dict:
    """A reply's assistant message as it goes back, with the chain on it
    (``None``: none on the turn; ``""``: an empty one)."""
    turn = {k: v for k, v in message.items() if k != "reasoning_content"}
    turn["role"] = "assistant"
    if chain is not None:
        turn["reasoning_content"] = chain
    return turn


def _dash_result(message: dict) -> dict:
    return {"role": "tool", "tool_call_id": message["tool_calls"][0]["id"],
            "content": TOOL_RESULT}


def _dash_called(calls: list) -> bool:
    """Whether a reply made the probe's one tool call."""
    return len(calls) == 1 and calls[0]["name"] == "get_weather" \
        and json.loads(calls[0]["arguments"]) == {"city": "Paris"}


def _dash_plain_calls(message: dict) -> list:
    return [{"name": tc["function"]["name"], "arguments": tc["function"]["arguments"]}
            for tc in message.get("tool_calls") or []]


def _dash_stream_facts(text: str) -> dict:
    """A chat stream, folded: the chain, the answer, the tool calls
    (fragments joined)."""
    chain: list[str] = []
    content: list[str] = []
    slots: dict[int, dict] = {}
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
            delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}) \
                if isinstance(chunk, dict) else {}
            if delta.get("reasoning_content"):
                chain.append(delta["reasoning_content"])
            if delta.get("content"):
                content.append(delta["content"])
            for frag in delta.get("tool_calls") or []:
                slot = slots.setdefault(frag.get("index") or 0, {"name": "", "arguments": ""})
                fn = frag.get("function") or {}
                slot["name"] = fn.get("name") or slot["name"]
                slot["arguments"] += fn.get("arguments") or ""
    return {"chain": "".join(chain), "content": "".join(content),
            "calls": [slots[i] for i in sorted(slots)]}


async def _dash_call_turn(e: Endpoint, model: str, rep: Report) -> dict | None:
    """A reply that calls the probe's tool and carries a chain — a turn with
    something to replay — asked for up to three times."""
    last: tuple[int, Any, str] = (0, None, "")
    for _ in range(3):
        status, data, text = await e.post(DASH_PATH, _dash_ask(
            model, ASK, tools=_tool("chat"), tool_choice="auto"))
        last = (status, data, text)
        message = _message(data)
        if status == 200 and message.get("tool_calls") and message.get("reasoning_content"):
            return message
    rep.fail(f"replay, {model}",
             f"no tool-call turn carrying a chain in three tries: HTTP {last[0]} {_brief(last[2], 140)}")
    return None


async def dash_check_region(e: Endpoint, rep: Report) -> None:
    """A key belongs to its region: the one this frontend was checked with
    is refused on the Singapore root. That is why the name says Beijing."""
    status, _, text = await e.post(DASH_PATH, _body("chat", DASH_RULE_MODELS["strip"], HI),
                                   root=DASHSCOPE_INTL)
    (rep.ok if status == 401 and "invalid_api_key" in text else rep.fail)(
        "region: this key on the Singapore root", f"HTTP {status} {_brief(text, 130)}")


async def dash_check_auth(e: Endpoint, rep: Report) -> None:
    """Bearer, and nothing else: ``x-api-key`` reads as no key at all, and a
    wrong key is refused by name."""
    body = _body("chat", DASH_RULE_MODELS["strip"], HI)
    status, _, text = await e.post(DASH_PATH, body)
    rep.expect("auth: Bearer", status, 200, _brief(text, 60))
    for label, kw in (("none at all", {"auth": None}),
                      ("x-api-key instead of the Bearer", {"auth": "x-api-key"})):
        status, _, text = await e.post(DASH_PATH, body, **kw)
        (rep.ok if status == 401 and "provide an API key" in text else rep.fail)(
            f"auth: {label}", f"HTTP {status} {_brief(text, 130)}")
    # A wrong key has to look like one: anything else reads as no key at all.
    wrong = Endpoint(e.root, "sk-" + "0" * 32)
    try:
        status, _, text = await wrong.post(DASH_PATH, body)
    finally:
        await wrong.close()
    (rep.ok if status == 401 and "invalid_api_key" in text else rep.fail)(
        "auth: a wrong key", f"HTTP {status} {_brief(text, 130)}")


async def dash_check_shape(e: Endpoint, rep: Report) -> None:
    """Each rule's model answers in the chat-completions shape, plain and
    streamed, with the usage on a chunk when it is asked for."""
    for rule, model in DASH_RULE_MODELS.items():
        status, data, text = await e.post(DASH_PATH, _body("chat", model, HI))
        shape = _plain_shape("chat", data) if status == 200 else f"HTTP {status} {_brief(text, 80)}"
        s_status, s_text = await e.stream(DASH_PATH, {
            **_body("chat", model, HI), "stream_options": {"include_usage": True}})
        s_shape = (_stream_shape("chat", s_text, usage=True) if s_status == 200
                   else f"HTTP {s_status} {_brief(s_text, 80)}")
        (rep.ok if not shape and not s_shape else rep.fail)(
            f"shape, {model} ({rule})",
            f"plain: {shape or 'the protocol shape'}; stream: "
            f"{s_shape or f'{len(_frames(s_text))} frames, the protocol events'}")
    # the usage chunk comes whether it is asked for or not
    status, text = await e.stream(DASH_PATH, _body("chat", DASH_RULE_MODELS["strip"], HI))
    usage = _stream_shape("chat", text, usage=True) if status == 200 \
        else f"HTTP {status} {_brief(text, 80)}"
    (rep.ok if not usage else rep.fail)(
        f"shape, {DASH_RULE_MODELS['strip']}: a stream with no stream_options",
        usage or "a usage chunk and [DONE] unasked")


async def dash_check_thinking(e: Endpoint, rep: Report) -> None:
    """``enable_thinking`` is the switch, and nothing else turns thinking
    on: asked of four models, a chain came unasked and none came under
    ``enable_thinking: false``; ``qwen-plus`` answers the other way round,
    and a ``thinking`` object turns nothing on there. A ``thinking_budget``
    of 50 caps the chain where the model takes one and is refused by name
    where it does not. Asked as: does the reply's message carry a chain."""
    on_by_default = (*DASH_RULE_MODELS.values(), DASH_OPEN_SOURCE, "deepseek-v4.1-flash")
    off = DASH_DEFAULT_OFF

    async def mode(label: str, want: bool, body: dict) -> None:
        status, data, text = await e.post(DASH_PATH, body)
        got = bool(_dash_chain(data))
        (rep.ok if status == 200 and got == want else rep.fail)(
            f"thinking: {label}",
            f"HTTP {status}, {'a chain' if got else 'no chain'}"
            + ("" if status == 200 else f" {_brief(text, 120)}"))

    await asyncio.gather(
        *(mode(f"nothing set, {model}", True, _dash_ask(model)) for model in on_by_default),
        *(mode(f"enable_thinking=false, {model}", False, _dash_ask(model, enable_thinking=False))
          for model in on_by_default),
        mode(f"nothing set, {off}", False, _dash_ask(off)),
        mode(f"enable_thinking=true, {off}", True, _dash_ask(off, enable_thinking=True)),
        mode(f"thinking.type=enabled, {off}", False,
             _dash_ask(off, thinking={"type": "enabled"})),
    )
    capped = {"enable_thinking": True, "thinking_budget": 50}
    status, data, text = await e.post(DASH_PATH, _dash_ask(DASH_OPEN_SOURCE, **capped))
    spent = _dash_reasoning_tokens(data)
    (rep.ok if status == 200 and spent is not None and spent <= 50 else rep.fail)(
        f"thinking_budget, {DASH_OPEN_SOURCE}",
        f"HTTP {status}, {spent} reasoning tokens under a budget of 50 (unasked: hundreds)")
    status, _, text = await e.post(DASH_PATH, _dash_ask(DASH_RULE_MODELS["replay"], **capped))
    (rep.ok if status == 400 and "thinking_budget" in text else rep.fail)(
        f"thinking_budget, {DASH_RULE_MODELS['replay']}", f"HTTP {status} {_brief(text, 150)}")
    status, data, text = await e.post(DASH_PATH, _dash_ask(off, **capped))
    spent = _dash_reasoning_tokens(data)
    (rep.ok if status == 200 and spent == 50 else rep.fail)(
        f"thinking_budget, {off}", f"HTTP {status}, {spent} reasoning tokens under a budget of 50")


async def dash_check_effort(e: Endpoint, rep: Report) -> None:
    """``reasoning_effort`` goes as given, and the vocabulary is the
    model's: an unknown value is refused by naming exactly the values
    ``DASH_EFFORT_VOCABULARY`` has for that model; each of those is taken
    (asked of four models), ``none`` switches thinking off where it is one,
    and ``low`` comes with a chain. ``qwen-plus`` and ``qwen-flash`` read
    none of it: an invented value is a 200 there."""
    async def takes(model: str, level: str) -> None:
        status, data, text = await e.post(DASH_PATH, _dash_ask(model, reasoning_effort=level))
        got = bool(_dash_chain(data))
        wanted = (False if level == "none" else True if level == "low" else got)
        (rep.ok if status == 200 and got == wanted else rep.fail)(
            f"reasoning_effort={level}, {model}",
            f"HTTP {status}, {'a chain' if got else 'no chain'}"
            + ("" if status == 200 else f" {_brief(text, 120)}"))

    async def names(model: str, vocabulary: tuple | None) -> None:
        status, data, text = await e.post(DASH_PATH, _dash_ask(model, reasoning_effort="bogus_value"))
        if vocabulary is None:
            got = bool(_dash_chain(data))
            (rep.ok if status == 200 and not got else rep.fail)(
                f"an unknown reasoning_effort, {model} (the field is not read there)",
                f"HTTP {status}, {'a chain' if got else 'no chain'}"
                + ("" if status == 200 else f" {_brief(text, 120)}"))
            return
        got = re.findall(r"'([a-z]+)'", text.split("must be one of:")[-1]) \
            if "must be one of:" in text else []
        (rep.ok if status == 400 and tuple(got) == vocabulary else rep.fail)(
            f"an unknown reasoning_effort, {model}",
            f"HTTP {status}, names {got}" + ("" if status == 400 else f" {_brief(text, 120)}"))

    await asyncio.gather(
        *(takes(model, level) for model in DASH_EFFORT_MODELS
          for level in DASH_EFFORT_VOCABULARY[model]),
        *(names(model, vocabulary) for model, vocabulary in DASH_EFFORT_VOCABULARY.items()),
        *(names(model, None) for model in DASH_EFFORT_INERT),
    )


async def dash_check_tool_choice(e: Endpoint, rep: Report) -> None:
    """The kernel sends ``auto`` and ``none``, and both are taken. Under
    thinking on, ``required`` and a named function are refused by name on
    ``qwen-plus``, ``required`` on the open-source model, and ``required``
    is taken on the others (V5)."""
    def ask(model: str, choice: Any, **more: Any) -> dict:
        return _dash_ask(model, ASK, tools=_tool("chat"), tool_choice=choice, **more)

    async def took(label: str, model: str, choice: Any, called: bool, **more: Any) -> None:
        status, data, text = await e.post(DASH_PATH, ask(model, choice, **more))
        got = bool(_message(data).get("tool_calls"))
        (rep.ok if status == 200 and got == called else rep.fail)(
            label, f"HTTP {status}, tool call: {got}" + ("" if status == 200 else f" {_brief(text, 120)}"))

    async def refused(label: str, model: str, choice: Any, **more: Any) -> None:
        status, _, text = await e.post(DASH_PATH, ask(model, choice, **more))
        (rep.ok if status == 400 and "tool_choice" in text else rep.fail)(
            label, f"HTTP {status} {_brief(text, 150)}")

    named = {"type": "function", "function": {"name": "get_weather"}}
    strip, replay, off = DASH_RULE_MODELS["strip"], DASH_RULE_MODELS["replay"], DASH_DEFAULT_OFF
    thinking_on = (("on the Qwen model", strip, {}), ("on Kimi K3", replay, {}),
                   ("on qwen-plus, thinking off", off, {}),
                   ("on qwen-plus, thinking on", off, {"enable_thinking": True}))
    await asyncio.gather(
        *(took(f"tool_choice auto {where}", model, "auto", True, **more)
          for where, model, more in thinking_on),
        *(took(f"tool_choice none {where}", model, "none", False, **more)
          for where, model, more in thinking_on),
        refused("tool_choice required under thinking, qwen-plus", off, "required",
                enable_thinking=True),
        refused("a named function under thinking, qwen-plus", off, named,
                enable_thinking=True),
        refused(f"tool_choice required under thinking, {DASH_OPEN_SOURCE}", DASH_OPEN_SOURCE,
                "required"),
        took("tool_choice required under thinking, on the Qwen model", strip, "required", True),
        took("tool_choice required under thinking, on qwen4-max", "qwen4-max", "required", True),
        took("tool_choice required under thinking, on Kimi K3", replay, "required", True),
        took("tool_choice required under thinking, on deepseek-v4.1-flash", "deepseek-v4.1-flash",
             "required", True),
    )


async def dash_check_replay(e: Endpoint, rep: Report) -> None:
    """No model checked needs a chain back or refuses one (V4). Which of
    them read it is the model's own: a chain sent is counted as input on
    Kimi K3 and on the newer Qwen and the DeepSeek models, and costs nothing
    on ``qwen-plus``; ``preserve_thinking`` changes no count. Kimi K3 is
    asked first on the turn after a tool call, the way a run sends it, then
    in the other shapes a run produces."""
    tools = {"tools": _tool("chat"), "tool_choice": "auto"}

    async def post(model: str, messages: list, **more: Any) -> tuple[int, Any, str]:
        status, data, text = await e.post(
            DASH_PATH, {"model": model, "max_tokens": 800, "messages": messages, **more})
        return status, data, text

    def costs(label: str, without: tuple[int, Any], sent: tuple[int, Any]) -> None:
        """The chain sent reached the model: it was counted as input."""
        got = (without[0], _dash_prompt(without[1])), (sent[0], _dash_prompt(sent[1]))
        settled = (got[0][0] == got[1][0] == 200 and None not in (got[0][1], got[1][1])
                   and got[1][1] > got[0][1])
        (rep.ok if settled else rep.fail)(
            label, f"prompt {got[0][1]} tokens without the chain, {got[1][1]} with it "
            f"(HTTP {got[0][0]}/{got[1][0]})")

    async def kimi(model: str) -> None:
        """Kimi K3: the chain is read — it costs — and nothing refuses it."""
        message = await _dash_call_turn(e, model, rep)
        if message is None:
            return
        chain = message["reasoning_content"]
        bare, result = _dash_turn(message), _dash_result(message)
        rep.info(f"replay, {model}",
                 f"the tool-call turn carries {len(chain)} chars of reasoning_content")
        first = await post(model, [_user("chat", ASK), bare, result], **tools)
        rep.expect(f"replay, {model}: not replayed", first[0], 200, _brief(first[2], 60))
        counted: dict[str, tuple[int, Any]] = {}
        for label, turn, more in (
            ("the chain replayed", {**bare, "reasoning_content": chain}, {}),
            ("replayed as an empty string", {**bare, "reasoning_content": ""}, {}),
            ("a fabricated chain", {**bare, "reasoning_content": DASH_FAKE}, {}),
            ("the chain replayed, preserve_thinking", {**bare, "reasoning_content": chain},
             {"preserve_thinking": True}),
            ("the chain replayed, thinking off", {**bare, "reasoning_content": chain},
             {"enable_thinking": False}),
        ):
            reply = await post(model, [_user("chat", ASK), turn, result], **tools, **more)
            rep.expect(f"replay, {model}: {label}", reply[0], 200, _brief(reply[2], 60))
            counted[label] = (reply[0], reply[1])
        costs(f"replay, {model}: the chain replayed is read", first, counted["the chain replayed"])
        same = counted["the chain replayed, preserve_thinking"][1]
        settled = _dash_prompt(same) == _dash_prompt(counted["the chain replayed"][1])
        (rep.ok if settled else rep.fail)(
            f"replay, {model}: preserve_thinking changes no count",
            f"prompt {_dash_prompt(counted['the chain replayed'][1])} tokens without it, "
            f"{_dash_prompt(same)} with it")

        # the other shapes a run produces
        later = _user("chat", DASH_LATER)
        costs(f"replay, {model}: ahead of a newer user turn",
              await post(model, [_user("chat", ASK), bare, result, later], **tools),
              await post(model, [_user("chat", ASK),
                                 {**bare, "reasoning_content": chain}, result, later], **tools))
        asked = await e.post(DASH_PATH, _dash_ask(model, DASH_FOLLOW_UP))
        plain = _message(asked[1])
        if asked[0] == 200 and plain.get("reasoning_content"):
            first_user, again = _user("chat", DASH_FOLLOW_UP), _user("chat", "Now multiply that by 2.")
            costs(f"replay, {model}: a follow-up turn, no tools",
                  await post(model, [first_user, _dash_turn(plain), again]),
                  await post(model, [first_user,
                                     _dash_turn(plain, plain["reasoning_content"]), again]))
            off = await post(model, [first_user, _dash_turn(plain, plain["reasoning_content"]), again],
                             enable_thinking=False)
            rep.expect(f"replay, {model}: a follow-up turn, thinking off", off[0], 200,
                       _brief(off[2], 60))
        else:
            rep.info(f"replay, {model}: a follow-up turn, no tools",
                     f"the first reply carried no chain (HTTP {asked[0]}): not asked")
        two = None
        for _ in range(3):
            reply = await e.post(DASH_PATH, _dash_ask(model, DASH_WEATHER2, **tools))
            message = _message(reply[1])
            if reply[0] == 200 and len(message.get("tool_calls") or []) >= 2 \
                    and message.get("reasoning_content"):
                two = message
                break
        if two is None:
            rep.info(f"replay, {model}: after two calls in one turn",
                     "the model made no two-call turn carrying a chain in three tries: not asked")
        else:
            bare2 = _dash_turn(two)
            results = [{"role": "tool", "tool_call_id": call["id"], "content": TOOL_RESULT}
                       for call in two["tool_calls"]]
            costs(f"replay, {model}: after two calls in one turn",
                  await post(model, [_user("chat", DASH_WEATHER2), bare2, *results], **tools),
                  await post(model, [_user("chat", DASH_WEATHER2),
                                     {**bare2, "reasoning_content": two["reasoning_content"]},
                                     *results], **tools))

    # a tool-call turn the endpoint never generated: it has no chain of its own
    made = _dash_turn({"content": "", "tool_calls": [{
        "id": "call_0_" + "0" * 24, "type": "function",
        "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'}}]})
    result = _dash_result(made)

    async def counted(model: str) -> None:
        """A Qwen or DeepSeek model: nothing is needed and nothing is refused
        — the turn after a tool call is taken without a chain, and with one
        the endpoint never generated — and a chain sent is read: it costs."""
        bare = await post(model, [_user("chat", ASK), made, result], **tools)
        sent = await post(model, [_user("chat", ASK),
                                  {**made, "reasoning_content": DASH_FAKE}, result], **tools)
        costs(f"replay, {model}: not needed, not refused; a chain sent is counted", bare, sent)

    async def discarded() -> None:
        """``qwen-plus``: a chain sent costs nothing — it is not read."""
        model = DASH_DEFAULT_OFF
        bare = await post(model, [_user("chat", ASK), made, result], **tools)
        sent = await post(model, [_user("chat", ASK),
                                  {**made, "reasoning_content": DASH_FAKE}, result], **tools)
        settled = (bare[0] == sent[0] == 200
                   and _dash_prompt(bare[1]) == _dash_prompt(sent[1]))
        (rep.ok if settled else rep.fail)(
            f"replay, {model}: a chain sent is discarded",
            f"HTTP {bare[0]}/{sent[0]}, prompt {_dash_prompt(bare[1])} tokens without a chain, "
            f"{_dash_prompt(sent[1])} with one")

    await asyncio.gather(
        *(kimi(model) for model in DASH_REPLAY_MODELS),
        *(counted(model) for model in DASH_COUNTED_MODELS),
        discarded(),
    )


async def dash_check_token_limit(e: Endpoint, rep: Report) -> None:
    """``max_tokens`` is the spelling sent. ``max_completion_tokens`` is
    taken too — a 200, which a 400-triggered replay could never notice — and
    what it does to an open-source model's answer is recorded, not judged."""
    model = DASH_OPEN_SOURCE
    base = {"model": model, "messages": [_user("chat", TEXT_ASK)]}
    for label, limit in (("max_tokens=800", {"max_tokens": 800}),
                         ("no limit at all", {}),
                         ("max_completion_tokens=800", {"max_completion_tokens": 800})):
        status, data, text = await e.post(DASH_PATH, {**base, **limit})
        chain = _dash_chain(data)
        answer = _message(data).get("content") or ""
        note = (f"HTTP {status}, a chain of {len(chain)} chars in reasoning_content, "
                f"answer: {_brief(answer, 40)!r}")
        if label.startswith("max_completion"):
            rep.info(f"token limit: {label}, {model}", note)
        else:
            (rep.ok if status == 200 and chain and "391" in answer else rep.fail)(
                f"token limit: {label}, {model}", note)


async def dash_check_request(e: Endpoint, rep: Report) -> None:
    """What the endpoint does with what the kernel does not send, asked of
    the Qwen model: ``stream_options`` beside ``stream: false`` is a 400;
    an unknown field is ignored, at the top level and inside a message, and
    so is ``is_error`` on a tool result; the audit header is taken; a model
    that does not exist is a 404 by name."""
    body = _body("chat", DASH_RULE_MODELS["strip"], HI)
    status, _, text = await e.post(DASH_PATH, {**body, "stream_options": {"include_usage": True}})
    (rep.ok if status == 400 and "stream_options" in text else rep.fail)(
        "request: stream_options beside stream=false", f"HTTP {status} {_brief(text, 130)}")
    status, _, text = await e.post(DASH_PATH, {**body, "lithe_probe_unknown": 1})
    rep.expect("request: an unknown top-level field", status, 200, _brief(text, 60))
    status, _, text = await e.post(DASH_PATH, {**body, "messages": [
        {"role": "user", "content": HI, "lithe_probe_unknown": 1}]})
    rep.expect("request: an unknown field inside a message", status, 200, _brief(text, 60))
    status, _, text = await e.post(
        DASH_PATH, body, extra={"X-DashScope-Custom-Data": "lithe-verify-1"})
    rep.expect("request: the audit header X-DashScope-Custom-Data", status, 200, _brief(text, 60))
    made = {"role": "assistant", "content": "", "tool_calls": [{
        "id": "call_0_" + "0" * 24, "type": "function",
        "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'}}]}
    status, _, text = await e.post(DASH_PATH, {
        "model": DASH_RULE_MODELS["strip"], "max_tokens": 64, "tools": _tool("chat"),
        "messages": [_user("chat", ASK), made,
                     {"role": "tool", "tool_call_id": made["tool_calls"][0]["id"],
                      "content": "weather service unavailable", "is_error": True}]})
    rep.expect("request: a tool result flagged is_error", status, 200, _brief(text, 60))
    status, _, text = await e.post(DASH_PATH, {**body, "model": "qwen-no-such-model-9"})
    (rep.ok if status == 404 and "model_not_found" in text else rep.fail)(
        "request: a model that does not exist", f"HTTP {status} {_brief(text, 130)}")
    status, _, text = await e.post(DASH_PATH, {**body, "model": DASH_UNACTIVATED})
    rep.info(f"request: {DASH_UNACTIVATED} (not in the frontend's table)",
             f"HTTP {status} {_brief(text, 140)}")


async def dash_check_usage(e: Endpoint, rep: Report) -> None:
    """``usage`` carries the protocol's three counts, the implicit cache's
    hits under ``prompt_tokens_details.cached_tokens`` and the chain's share
    under ``completion_tokens_details.reasoning_tokens``."""
    status, data, text = await e.post(DASH_PATH, _dash_ask(DASH_RULE_MODELS["strip"]))
    usage = data.get("usage") if isinstance(data, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    details = usage.get("prompt_tokens_details") or {}
    settled = (status == 200
               and all(isinstance(usage.get(k), int) and usage[k] > 0
                       for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
               and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
               and isinstance(details.get("cached_tokens"), int)
               and (_dash_reasoning_tokens(data) or 0) > 0)
    (rep.ok if settled else rep.fail)(
        "usage fields",
        f"HTTP {status} {_brief(json.dumps(usage), 220) if usage else _brief(text, 160)}")


async def dash_check_cache(e: Endpoint, rep: Report) -> None:
    """The prompt cache is implicit: hits come and go on a repeated prefix,
    and are reported as cached tokens. Recorded, not judged — nothing a
    request could set was found to key it, and the frontend sends no session."""
    sentence = ("The quarterly ledger reconciliation note records that every voucher was "
                "matched against its bank entry and reviewed by a second clerk. ")
    notes = "You are a terse assistant. Background notes, for context only: " + sentence * DASH_CACHE_REPEATS
    body = {"model": DASH_RULE_MODELS["strip"], "max_tokens": 16, "enable_thinking": False,
            "messages": [{"role": "system", "content": notes},
                         _user("chat", "Reply with exactly: ok")]}
    seen = []
    for _ in range(3):
        status, data, _ = await e.post(DASH_PATH, body)
        usage = data.get("usage") if status == 200 and isinstance(data, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        seen.append((usage.get("prompt_tokens"),
                     (usage.get("prompt_tokens_details") or {}).get("cached_tokens")))
        await asyncio.sleep(8)
    rep.info("prompt cache (implicit)", f"(prompt tokens, cached tokens) per call: {seen}")


def dash_check_frontend(rep: Report) -> None:
    """The frontend's address and model table are the ones checked here."""
    from lithe.transports.vendors.dashscope_beijing import BASE_URL, replays

    (rep.ok if BASE_URL == DASHSCOPE_BEIJING else rep.fail)("frontend address", BASE_URL)
    for rule, model in DASH_RULE_MODELS.items():
        (rep.ok if replays(model) == (rule == "replay") else rep.fail)(
            f"frontend table: {model}", f"replays its chain: {replays(model)}")
    (rep.ok if not replays(DASH_UNACTIVATED) else rep.fail)(
        f"frontend table: {DASH_UNACTIVATED}", f"replays its chain: {replays(DASH_UNACTIVATED)}")


# -- DashScope's release gate: a real tool loop through the runtime ------------------


def _dash_digest(text: Any) -> str | None:
    from hashlib import sha1  # this section's own, like everything else in it

    return sha1(text.encode("utf-8")).hexdigest()[:12] if isinstance(text, str) else None


class _RuleTap(httpx.AsyncBaseTransport):
    """The network, with every request's path, auth and stream flag written
    down — never a header value, never a body: only, as a digest, the chain
    each assistant turn carried (``None`` on a turn that carried none)."""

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
            "chains": [_dash_digest(m.get("reasoning_content"))
                       for m in body.get("messages", []) if m.get("role") == "assistant"],
        })
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


async def _dash_runtime_loop(e: Endpoint, model: str, *, stream: bool):
    """The probe set's tool loop through :class:`AgentRuntime`, the vendor
    frontend chosen by name, with nothing set: the stats, the event types,
    the requests the tap wrote down, and the chain the first reply gave."""
    tap, registry = _RuleTap(), _registry()
    config = LLMConfig(model=model, base_url=e.root, api_key=e.key,
                       transport="dashscope_beijing", stream=stream,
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


async def dash_gate_on(e: Endpoint, model: str, *, stream: bool, rep: Report) -> None:
    """A real multi-turn tool loop, through the kernel, on this model — and
    the frontend's rule on the wire: the second request carried the chain
    the first reply gave (compared by digest) where the model replays, and
    carried none where it does not. A reply that gave no chain exercises
    neither, so that one is asked a second time."""
    label = f"runtime tool loop: {model}, {'stream' if stream else 'plain'}"
    rule = "replayed" if model == DASH_RULE_MODELS["replay"] else "not replayed"
    endpoint = httpx.URL(e.root).path + DASH_PATH  # the root's own path, then the endpoint's
    no_chain = "the reply gave no chain: the rule was not exercised"
    problems = [no_chain]
    for attempt in (1, 2):
        stats, types, requests, chain = await _dash_runtime_loop(e, model, stream=stream)
        problems = []
        if stats.status != "done":
            problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
        if types.count("tool_call") != 1:
            problems.append(f"{types.count('tool_call')} tool calls")
        if not stats.final_text:
            problems.append("no final text")
        if [r["path"] for r in requests] != [endpoint] * 2:
            problems.append(f"requests went to {[r['path'] for r in requests]}")
        if not all(r["bearer"] for r in requests):
            problems.append("a request without the Bearer")
        if requests and any(r["stream"] != stream for r in requests):
            problems.append("the stream flag off")
        if len(requests) == 2:
            carried = requests[1]["chains"]
            want = [_dash_digest(chain)] if rule == "replayed" else [None]
            if not chain:
                problems.append(no_chain)
            elif carried != want:
                problems.append(f"step 2 carried {carried}; wanted {want}")
        if problems != [no_chain] or attempt == 2:
            break
    (rep.fail if problems else rep.ok)(
        label,
        "; ".join(problems) or (
            f"status=done, 1 tool call, 2 requests to {endpoint}, Bearer; the reply's chain "
            f"({len(chain)} chars) {rule} on step 2; answer: {_brief(stats.final_text, 70)}"))


async def dash_check_gate(e: Endpoint, rep: Report) -> None:
    """The release gate: a real multi-turn tool loop through the kernel, on
    one model per rule, streaming and plain."""
    await asyncio.gather(*(dash_gate_on(e, model, stream=stream, rep=rep)
                           for model in DASH_RULE_MODELS.values() for stream in (False, True)))


DASH_CHECKS: dict[str, Callable[[Endpoint, Report], Awaitable[None]]] = {
    "region": dash_check_region,
    "auth": dash_check_auth,
    "shape": dash_check_shape,
    "thinking": dash_check_thinking,
    "effort": dash_check_effort,
    "tool-choice": dash_check_tool_choice,
    "replay": dash_check_replay,
    "token-limit": dash_check_token_limit,
    "request": dash_check_request,
    "usage": dash_check_usage,
    "cache": dash_check_cache,
    "gate": dash_check_gate,
    "presets": lambda e, rep: asyncio.gather(
        check_preset_entries(e, rep, provider="dashscope_beijing"),
        check_preset_rows(e, rep, provider="dashscope_beijing")),
}

DASH_CHECK_NAMES = ("frontend", *DASH_CHECKS)


async def verify_dashscope_beijing(root: str, key: str, *, skip: frozenset[str],
                                   only: frozenset[str], rep: Report) -> int:
    e = Endpoint(root, key)
    try:
        if "frontend" not in skip and (not only or "frontend" in only):
            dash_check_frontend(rep)

        async def guarded(name: str, check: Awaitable) -> None:
            try:
                await check
            except Exception as exc:  # noqa: BLE001 — one check's crash must not hide the rest
                rep.fail(name, f"{type(exc).__name__}: {e.red(str(exc))[:200]}")

        names = [name for name in DASH_CHECKS if name not in skip and (not only or name in only)]
        await asyncio.gather(*(guarded(name, DASH_CHECKS[name](e, rep)) for name in names))
    finally:
        await e.close()
    print(f"\n{rep.passed} passed, {rep.failed} failed; root {e.root}", flush=True)
    return 1 if rep.failed else 0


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


# -- Moonshot's Kimi open platform, mainland China ---------------------------------
#
# The chat-completions endpoint of Kimi's open platform on its mainland-China
# root. The frontend has one rule, and it is the endpoint's rather than a
# model's — a reasoning chain sent back on an assistant turn is read (counted
# as input), required by no model and refused by none — so everything about
# thinking, tool calls and the chain is asked of both models the K3 series has
# on that account (``ms_check_<name>(e, model, rep)``). What is the endpoint's
# alone is split between them, so that neither is the long pole of a run: auth,
# the catalog, the cache and the fallback contrast of the first; the request
# fields, the token-limit spellings and usage of the last. The K2 models the
# catalog still lists are asked what the rule says of them, on their own —
# and what the preset's entries say of them (``presets``: every entered model
# the catalog still lists, each through the runtime on its entry's fields).
#
# The account this was checked on is allowed three requests a minute and one
# request in flight at a time, per model (its 429s say so): every request is
# paced per model and holds the model until its reply is in, and a 429 that
# names the rate limit — or an overloaded engine — is waited out and sent
# again. MOONSHOT_RPM raises the pace for an account allowed more. A full run
# is about 180 requests: half an hour at that pace.


MS_ENV = "MOONSHOT_API_KEY"
MS_ROOT = "https://api.moonshot.cn/v1"
# The international platform's root: the same models under another console,
# which issues keys of its own.
MS_INTL_ROOT = "https://api.moonshot.ai/v1"
MS_PATH = "/chat/completions"
MS_MODELS = ("kimi-k3", "kimi-k3.1-pro")
MS_RECORD_MODELS = {"chat": "kimi-k3"}
# The K2 models, which the documentation retires at the end of 2026: asked only
# what the frontend's rule says of them, and only while the catalog lists them.
MS_K2_MODELS = ("kimi-k2.6", "kimi-k2.7-code", "kimi-k2.7-code-highspeed")
# The efforts the catalog names for the K3 series, and values it does not name.
MS_EFFORTS = ("low", "high", "max")
MS_UNNAMED_EFFORTS = ("minimal", "medium", "bogus")
# Requests a minute per model that the account is allowed. The account this was
# written on is allowed three (its 429 says so), and one request in flight at
# a time per model (its other 429 says so); a bigger allowance is named in the
# environment and only makes a run shorter.
MS_RPM = float(os.environ.get("MOONSHOT_RPM") or 3)
# How long a 429 naming the rate limit is waited out: longer than the
# ``Retry-After`` the endpoint sent (26 to 29 seconds).
MS_WAIT = 30.0
# The replay check's other turns.
MS_FOLLOW_UP = "What is 17*23? Think it through briefly, then answer."
MS_AGAIN = "Now multiply that by 2."
MS_LATER = "And in Rome? Use the tool."
MS_WEATHER2 = ("What's the weather in Paris and in London right now? "
               "Call the tool once for each city.")
MS_FAKE = "Fake chain: the user wants the weather in Paris, so call get_weather."
MS_FINAL = {"role": "assistant", "content": "It is 11C and cloudy in Paris."}
# How many times the cache check's sentence is repeated: 40 is about 935 tokens
# to the endpoint, the size the check was established at, of which the first
# three 256-token blocks are what gets written and read.
MS_CACHE_REPEATS = 40
# What the endpoint counts of a chain that came back empty with the thinking
# switched off on kimi-k2.6: one reasoning token, by either field that
# switches it off there — reasoning_effort none, asked four times on
# 2026-12-10, thinking disabled three, one every time and the chain empty
# every time. The K3 models send no chain and no count at all when switched
# off. An off row is judged against what the endpoint counts for an empty
# chain, so one is none here.
MS_EMPTY_CHAIN = 1


class _MsRedacted(logging.Filter):
    """On the kernel's own loggers for a run: the endpoint names the
    organization, the project and the key in a 429's body, and the kernel
    logs a failed call's body verbatim — outside anything :meth:`_MsEndpoint.red`
    reads. Installed once, on the two loggers the runtime and the chat client
    warn through."""
    red: Callable[[str], str] = staticmethod(lambda text: text)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = self.red(message)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


class _MsEndpoint(Endpoint):
    """The endpoint, asked no faster than the account is allowed: one request
    in flight at a time per model (its concurrency limit is one), one request
    per model every ``60 / MOONSHOT_RPM`` seconds, and a 429 that names the
    rate limit — or an overloaded engine — waited out and sent again. That
    429's body names the organization, the project and the key; all three are
    struck out of everything read here, the kernel's own log lines included."""

    def __init__(self, root: str, key: str) -> None:
        super().__init__(root, key, concurrency=8)
        self._gap = 60.0 / MS_RPM + 0.5
        self._next: dict[str, float] = {}
        self._gaps: dict[str, asyncio.Lock] = {}
        self._flights: dict[str, asyncio.Lock] = {}
        self.waits = 0.0
        _MsRedacted.red = staticmethod(self.red)
        for name in ("llm", "lithe.runtime"):
            logger = logging.getLogger(name)
            if not any(isinstance(step, _MsRedacted) for step in logger.filters):
                logger.addFilter(_MsRedacted())

    def red(self, text: str) -> str:
        # the key's name arrives as "\\u003cak-...\\u003e" in the raw body
        return re.sub(r"(?:\\u003c|(?<![A-Za-z0-9]))(org|proj|ak)-[0-9a-z]{16,}",
                      r"<\1>", super().red(text))

    def flight(self, model: str) -> asyncio.Lock:
        """Held for as long as one request is in flight."""
        return self._flights.setdefault(model, asyncio.Lock())

    async def reserve(self, model: str) -> None:
        """Wait until this model's next request may go out."""
        async with self._gaps.setdefault(model, asyncio.Lock()):
            loop = asyncio.get_running_loop()
            now = loop.time()
            start = max(now, self._next.get(model, 0.0))
            self._next[model] = start + self._gap
        if start > now:
            self.waits += start - now
            await asyncio.sleep(start - now)

    @staticmethod
    def _limited(status: int, text: str) -> bool:
        return status == 429 and ('"rate_limit_reached_error"' in text
                                  or '"engine_overloaded_error"' in text)

    async def post(self, path: str, body: dict, **kw: Any) -> tuple[int, Any, str]:
        for _ in range(6):
            async with self.flight(str(body.get("model", ""))):
                await self.reserve(str(body.get("model", "")))
                status, data, text = await super().post(path, body, **kw)
            if not self._limited(status, text):
                break
            await asyncio.sleep(MS_WAIT)
        return status, data, text

    async def stream(self, path: str, body: dict, **kw: Any) -> tuple[int, str]:
        for _ in range(6):
            async with self.flight(str(body.get("model", ""))):
                await self.reserve(str(body.get("model", "")))
                status, text = await super().stream(path, body, **kw)
            if not self._limited(status, text):
                break
            await asyncio.sleep(MS_WAIT)
        return status, text


def _ms_chain(data: Any) -> str:
    """The chain a reply's message carries (empty when it carries none)."""
    chain = _message(data).get("reasoning_content")
    return chain if isinstance(chain, str) else ""


def _ms_prompt(data: Any) -> int | None:
    usage = data.get("usage") if isinstance(data, dict) else None
    return usage.get("prompt_tokens") if isinstance(usage, dict) else None


def _ms_reasoning_tokens(data: Any) -> int | None:
    details = ((data.get("usage") or {}).get("completion_tokens_details")
               if isinstance(data, dict) else None)
    return details.get("reasoning_tokens") if isinstance(details, dict) else None


def _ms_cache_details(data: Any) -> dict:
    details = ((data.get("usage") or {}).get("prompt_tokens_details")
               if isinstance(data, dict) else None)
    return details if isinstance(details, dict) else {}


def _ms_finish(data: Any) -> Any:
    return (data.get("choices") or [{}])[0].get("finish_reason") if isinstance(data, dict) else None


def _ms_turn(message: dict, chain: str | None = None) -> dict:
    """A reply's assistant message as it goes back, with the chain on it
    (``None``: none on the turn; ``""``: an empty one)."""
    turn = {k: v for k, v in message.items() if k != "reasoning_content"}
    turn["role"] = "assistant"
    if chain is not None:
        turn["reasoning_content"] = chain
    return turn


def _ms_result(message: dict) -> dict:
    return {"role": "tool", "tool_call_id": message["tool_calls"][0]["id"],
            "content": TOOL_RESULT}


def _ms_fabricated() -> dict:
    """A tool-call turn the endpoint never generated: it has no chain of its own."""
    return {"role": "assistant", "content": "", "tool_calls": [{
        "id": "call_0_" + "0" * 24, "type": "function",
        "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'}}]}


def _ms_called(calls: list) -> bool:
    """Whether a reply made the probe's one tool call."""
    return len(calls) == 1 and calls[0]["name"] == "get_weather" \
        and json.loads(calls[0]["arguments"]) == {"city": "Paris"}


def _ms_plain_calls(message: dict) -> list:
    return [{"name": tc["function"]["name"], "arguments": tc["function"]["arguments"]}
            for tc in message.get("tool_calls") or []]


def _ms_stream_facts(text: str) -> dict:
    """A chat stream, folded: the chain, the answer, the tool calls (fragments
    joined), how many chunks carried a usage of their own, whether the chain
    came before the answer, the finish reason, and whether ``[DONE]`` ended it."""
    chain: list[str] = []
    content: list[str] = []
    order: list[str] = []
    slots: dict[int, dict] = {}
    usage_chunks = 0
    finish = None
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
            if not isinstance(chunk, dict):
                continue
            if chunk.get("usage"):
                usage_chunks += 1
            choices = chunk.get("choices") or []
            if not choices:
                continue
            finish = choices[0].get("finish_reason") or finish
            delta = choices[0].get("delta") or {}
            if delta.get("reasoning_content"):
                chain.append(delta["reasoning_content"])
                order.append("chain")
            if delta.get("content"):
                content.append(delta["content"])
                order.append("content")
            for frag in delta.get("tool_calls") or []:
                slot = slots.setdefault(frag.get("index") or 0, {"name": "", "arguments": ""})
                fn = frag.get("function") or {}
                slot["name"] = fn.get("name") or slot["name"]
                slot["arguments"] += fn.get("arguments") or ""
    first_chain = order.index("chain") if "chain" in order else None
    first_content = order.index("content") if "content" in order else None
    return {"chain": "".join(chain), "content": "".join(content),
            "calls": [slots[i] for i in sorted(slots)], "usage_chunks": usage_chunks,
            "chain_first": first_chain is not None
            and (first_content is None or first_chain < first_content),
            "finish": finish, "done": "data: [DONE]" in text}


async def _ms_listed(e: _MsEndpoint) -> list[str]:
    """The model ids the catalog lists (nothing, should it not answer)."""
    status, data = await e.get("/models", auth="bearer")
    items = data.get("data") if status == 200 and isinstance(data, dict) else None
    return sorted(m.get("id") for m in items if isinstance(m, dict)) \
        if isinstance(items, list) else []


async def _ms_call_turn(e: _MsEndpoint, model: str, rep: Report, **more: Any) -> dict | None:
    """A reply that calls the probe's tool and carries a chain — a turn with
    something to send back — asked for up to three times."""
    last: tuple[int, Any, str] = (0, None, "")
    for _ in range(3):
        status, data, text = await e.post(MS_PATH, {
            "model": model, "max_tokens": 2000, "messages": [_user("chat", ASK)],
            "tools": _tool("chat"), "tool_choice": "auto", **more})
        last = (status, data, text)
        message = _message(data)
        if status == 200 and _ms_called(_ms_plain_calls(message)) and _ms_chain(data):
            return message
    rep.fail(f"replay, {model}",
             f"no tool-call turn carrying the probe's call and a chain in three tries: "
             f"HTTP {last[0]} {_brief(last[2], 140)}")
    return None


def _ms_costs(rep: Report, label: str, without: tuple, sent: tuple) -> None:
    """The chain sent reached the model: it was counted as input."""
    got = (without[0], _ms_prompt(without[1])), (sent[0], _ms_prompt(sent[1]))
    settled = (got[0][0] == got[1][0] == 200 and None not in (got[0][1], got[1][1])
               and got[1][1] > got[0][1])
    (rep.ok if settled else rep.fail)(
        label, f"prompt {got[0][1]} tokens without the chain, {got[1][1]} with it "
        f"(HTTP {got[0][0]}/{got[1][0]})")


def _ms_same_count(rep: Report, label: str, bare: tuple, sent: tuple) -> None:
    """The chain sent counted nothing: the prompt is as long without it."""
    got = (bare[0], _ms_prompt(bare[1])), (sent[0], _ms_prompt(sent[1]))
    settled = (got[0][0] == got[1][0] == 200 and None not in (got[0][1], got[1][1])
               and got[0][1] == got[1][1])
    (rep.ok if settled else rep.fail)(
        label, f"prompt {got[0][1]} tokens without the chain, {got[1][1]} with it "
        f"(HTTP {got[0][0]}/{got[1][0]})")


async def ms_check_auth(e: _MsEndpoint, rep: Report) -> None:
    """Bearer, as the protocol sends it; ``x-api-key`` is taken too; no key and
    a wrong one are 401, each in its own words; the path without the ``/v1`` is
    a 404. And a key belongs to its platform: this one is refused by name on
    the international platform's root, which is why the name says ``cn``."""
    body = _body("chat", MS_MODELS[0], HI, max_tokens=600)
    status, _, text = await e.post(MS_PATH, body)
    rep.expect("auth: Bearer", status, 200, _brief(text, 60))
    status, _, text = await e.post(MS_PATH, body, auth="x-api-key")
    rep.expect("auth: x-api-key", status, 200, _brief(text, 60))
    status, _, text = await e.post(MS_PATH, body, auth=None)
    (rep.ok if status == 401 and "Incorrect API key provided" in text else rep.fail)(
        "auth: none at all", f"HTTP {status} {_brief(text, 120)}")
    async with e.flight(MS_MODELS[0]):
        await e.reserve(MS_MODELS[0])
        wrong = _MsEndpoint(e.root, "sk-" + "0" * 32)
        try:
            status, _, text = await wrong.post(MS_PATH, body)
        finally:
            await wrong.close()
    (rep.ok if status == 401 and "Invalid Authentication" in text else rep.fail)(
        "auth: a wrong key", f"HTTP {status} {_brief(text, 120)}")
    status, _, text = await e.post(MS_PATH, body, root="https://api.moonshot.cn")
    (rep.ok if status == 404 else rep.fail)(
        "address: /chat/completions without the /v1", f"HTTP {status} {_brief(text, 120)}")
    status, _, text = await e.post(MS_PATH, body, root=MS_INTL_ROOT)
    (rep.ok if status == 401 and "invalid_authentication_error" in text else rep.fail)(
        "platform: this key on the international platform's root",
        f"HTTP {status} {_brief(text, 130)}")


async def ms_check_catalog(e: _MsEndpoint, rep: Report) -> None:
    """The catalog needs the key and says of each K3 model what the frontend
    states: a 1M context, the efforts ``low`` / ``high`` / ``max`` with ``max``
    the default. The preset's entries carry each listed model's context
    length and input modalities as it states them (the modalities were read
    of the documentation, so the catalog's flags are what hold them). Which
    other models it lists is recorded, not judged."""
    status, data = await e.get("/models", auth="bearer")
    items = data.get("data") if isinstance(data, dict) else None
    listed = sorted(m.get("id") for m in items) if isinstance(items, list) else []
    k3 = [m for m in items if isinstance(m, dict) and m.get("id") in MS_MODELS] \
        if isinstance(items, list) else []
    settled = (status == 200 and {m["id"] for m in k3} == set(MS_MODELS) and all(
        m.get("context_length") == 1048576
        and (m.get("reasoning_efforts") or {}).get("valid_efforts") == list(MS_EFFORTS)
        and (m.get("reasoning_efforts") or {}).get("default_effort") == "max"
        for m in k3))
    (rep.ok if settled else rep.fail)(
        "catalog", f"HTTP {status}, {len(listed)} models: {', '.join(listed)}"
        + ("" if settled else f" {_brief(json.dumps(data), 240)}"))
    entries = PRESETS["moonshot_cn"]["models"]
    entered = [m for m in items or [] if isinstance(m, dict) and m.get("id") in entries]
    wrong = sorted(
        f"{m['id']}: the entry says {entries[m['id']].get('context_window')}, "
        f"the catalog {m.get('context_length')}"
        for m in entered
        if entries[m["id"]].get("context_window") != m.get("context_length"))
    (rep.ok if status == 200 and not wrong else rep.fail)(
        "catalog: the preset's entries carry each listed model's context length",
        "as the catalog states it" if not wrong else "; ".join(wrong))

    def says(model: dict) -> tuple[str, ...] | None:
        """The modalities the catalog states of a model, where it states any."""
        if not (isinstance(model.get("supports_image_in"), bool)
                and isinstance(model.get("supports_video_in"), bool)):
            return None
        return ("text",) + (("image",) if model["supports_image_in"] else ()) \
            + (("video",) if model["supports_video_in"] else ())

    # the modalities, for every entered model the catalog states them of
    stated = [m for m in entered if says(m) is not None]
    moved = sorted(
        f"{m['id']}: the entry says {entries[m['id']].get('input')}, the catalog {says(m)}"
        for m in stated if tuple(entries[m["id"]].get("input") or ()) != says(m))
    if stated:
        (rep.ok if status == 200 and not moved else rep.fail)(
            "catalog: the preset's entries carry each listed model's input modalities",
            f"as the catalog's flags state them, for {len(stated)} of {len(entered)} entered models"
            if not moved else "; ".join(moved))
    else:
        rep.info("catalog: the preset's entries carry each listed model's input modalities",
                 "the catalog states them for no entered model: not asked")
    rep.info("catalog: beyond the K3 series",
             ", ".join(m for m in listed if m not in MS_MODELS) or "none")
    status, _ = await e.get("/models")
    rep.expect("catalog: without the key", status, 401)


async def ms_check_shape(e: _MsEndpoint, model: str, rep: Report) -> None:
    """Each model answers in the chat-completions shape, plain and streamed,
    with a chain on the plain reply and the usage on a chunk when it is asked
    for."""
    status, data, text = await e.post(MS_PATH, _body("chat", model, HI, max_tokens=2000))
    shape = _plain_shape("chat", data) if status == 200 else f"HTTP {status} {_brief(text, 80)}"
    if status == 200 and not _ms_chain(data):
        shape = "no reasoning_content on a thinking model"
    s_status, s_text = await e.stream(MS_PATH, {
        **_body("chat", model, HI, max_tokens=2000), "stream_options": {"include_usage": True}})
    s_shape = (_stream_shape("chat", s_text, usage=True) if s_status == 200
               else f"HTTP {s_status} {_brief(s_text, 80)}")
    (rep.ok if not shape and not s_shape else rep.fail)(
        f"shape, {model}",
        f"plain: {shape or 'the protocol shape, a chain on it'}; stream: "
        f"{s_shape or f'{len(_frames(s_text))} frames, the protocol events'}")


async def ms_check_thinking(e: _MsEndpoint, model: str, rep: Report) -> None:
    """Thinking is on by default, and two fields turn it off:
    ``reasoning_effort: none`` and ``thinking.type: disabled``. ``low``,
    ``high`` and ``max`` are the efforts the catalog names; a value it does not
    name is a 200 with thinking still on — a misspelt effort surfaces nowhere.
    Given ``thinking.type: disabled`` beside an effort, thinking is off. Asked
    as: does the reply's message carry a chain."""
    def body(**more: Any) -> dict:
        return {"model": model, "max_tokens": 4000,
                "messages": [_user("chat", TEXT_ASK)], **more}

    async def mode(label: str, on: bool, **more: Any) -> None:
        status, data, text = await e.post(MS_PATH, body(**more))
        got = bool(_ms_chain(data))
        (rep.ok if status == 200 and got == on else rep.fail)(
            f"thinking, {model}: {label}",
            f"HTTP {status}, {'a chain' if got else 'no chain'}"
            + ("" if status == 200 else f" {_brief(text, 120)}"))

    await asyncio.gather(
        mode("nothing set", True),
        *(mode(f"reasoning_effort={level}", True, reasoning_effort=level)
          for level in MS_EFFORTS),
        mode("reasoning_effort=none", False, reasoning_effort="none"),
        *(mode(f"reasoning_effort={level} (one the catalog does not name)", True,
               reasoning_effort=level) for level in MS_UNNAMED_EFFORTS),
        mode("thinking.type=disabled", False, thinking={"type": "disabled"}),
        mode("thinking.type=enabled", True, thinking={"type": "enabled"}),
        mode('thinking.type=enabled, keep="all"', True,
             thinking={"type": "enabled", "keep": "all"}),
        mode("thinking.type=disabled beside reasoning_effort=low", False,
             thinking={"type": "disabled"}, reasoning_effort="low"),
    )
    # the other way round: recorded, not judged — one request in six thought off
    status, data, text = await e.post(MS_PATH, body(
        thinking={"type": "enabled"}, reasoning_effort="none"))
    rep.info(f"thinking, {model}: thinking.type=enabled beside reasoning_effort=none",
             f"HTTP {status}, {'a chain' if _ms_chain(data) else 'no chain'}")


async def ms_check_tool_choice(e: _MsEndpoint, model: str, rep: Report) -> None:
    """The kernel sends ``auto`` and ``none``, and both are taken; ``required``
    is taken too, and a named function is refused by name under thinking."""
    def ask(choice: Any) -> dict:
        return {"model": model, "max_tokens": 3000, "reasoning_effort": "low",
                "messages": [_user("chat", ASK)], "tool_choice": choice}

    async def took(label: str, choice: Any, called: bool, **more: Any) -> None:
        status, data, text = await e.post(MS_PATH, {**ask(choice), **more})
        got = bool(_message(data).get("tool_calls"))
        (rep.ok if status == 200 and got == called else rep.fail)(
            f"tool_choice {label}, {model}", f"HTTP {status}, tool call: {got}"
            + ("" if status == 200 else f" {_brief(text, 120)}"))

    named = {"type": "function", "function": {"name": "get_weather"}}
    status, _, text = await e.post(MS_PATH, ask(named) | {"tools": _tool("chat")})
    (rep.ok if status == 400 and "incompatible with thinking enabled" in text else rep.fail)(
        f"tool_choice a named function under thinking, {model}", f"HTTP {status} {_brief(text, 150)}")
    await asyncio.gather(
        took("auto", "auto", True, tools=_tool("chat")),
        took("required", "required", True, tools=_tool("chat")),
        took("none", "none", False, tools=_tool("chat")),
        took("auto with no tools declared", "auto", False),
    )


async def ms_check_replay(e: _MsEndpoint, model: str, rep: Report) -> None:
    """No model requires a chain back and none refuses one: the turn after a
    tool call is taken without the chain, with it, with an empty string, with
    ``null``, and with a chain the endpoint never wrote — on a turn it
    generated and on one it never generated. A chain sent is read: it is
    counted as input, where an empty string and ``null`` count nothing. The
    same without tools, on a follow-up turn and after two calls; and with
    thinking off a chain sent is left out of the context. Only a chain that is
    not a string is refused."""
    tools = {"tools": _tool("chat"), "tool_choice": "auto"}

    async def post(messages: list, **more: Any) -> tuple[int, Any, str]:
        status, data, text = await e.post(MS_PATH, {
            "model": model, "max_tokens": 3000, "reasoning_effort": "low",
            "messages": messages, **more})
        return status, data, text

    def taken(label: str, reply: tuple) -> None:
        rep.expect(f"replay, {model}: {label}", reply[0], 200, _brief(reply[2], 60))

    async def after_the_call(first: tuple, bare: dict, result: dict, chain: str) -> None:
        asked = [_user("chat", ASK)]
        replayed = await post([*asked, {**bare, "reasoning_content": chain}, result], **tools)
        taken("the chain replayed", replayed)
        _ms_costs(rep, f"replay, {model}: the chain replayed is read", first, replayed)
        empty = await post([*asked, {**bare, "reasoning_content": ""}, result], **tools)
        taken("replayed as an empty string", empty)
        _ms_same_count(rep, f"replay, {model}: an empty string counts nothing", first, empty)
        fake = await post([*asked, {**bare, "reasoning_content": MS_FAKE}, result], **tools)
        taken("a fabricated chain", fake)
        _ms_costs(rep, f"replay, {model}: a fabricated chain is read too", first, fake)
        nothing = await post([*asked, {**bare, "reasoning_content": None}, result], **tools)
        taken("replayed as null", nothing)
        _ms_same_count(rep, f"replay, {model}: null counts nothing", first, nothing)
        listed = await post([*asked, {**bare, "reasoning_content": [chain]}, result], **tools)
        (rep.ok if listed[0] == 400 else rep.fail)(
            f"replay, {model}: replayed as a list, not a string",
            f"HTTP {listed[0]} {_brief(listed[2], 130)}")

    async def never_generated(result: dict) -> None:
        made, made_result = _ms_fabricated(), _ms_result(_ms_fabricated())
        asked = [_user("chat", ASK)]
        for label, turn in (("without a chain", made),
                            ("with an empty string", {**made, "reasoning_content": ""}),
                            ("with a chain it was given", {**made, "reasoning_content": MS_FAKE})):
            taken(f"a turn the endpoint never generated, {label}",
                  await post([*asked, turn, made_result], **tools))

    async def other_shapes(chain: str, replayed: dict) -> None:
        asked = [_user("chat", ASK)]
        made, made_result = _ms_fabricated(), _ms_result(_ms_fabricated())
        taken("a final answer of the loop without a chain",
              await post([*asked, replayed, _ms_result(replayed), MS_FINAL], **tools))
        taken("a closed loop before a newer user turn, no chain anywhere",
              await post([*asked, made, made_result, MS_FINAL, _user("chat", MS_LATER)], **tools))
        taken("a closed loop without chains, then the live loop with its chain",
              await post([*asked, made, made_result, MS_FINAL, _user("chat", MS_LATER),
                          replayed, _ms_result(replayed)], **tools))

    async def no_tools(bare: dict, result: dict, chain: str) -> None:
        asked = [_user("chat", ASK)]
        first = await post([*asked, bare, result])
        taken("no tools, not replayed", first)
        sent = await post([*asked, {**bare, "reasoning_content": chain}, result])
        taken("no tools, the chain replayed", sent)
        _ms_costs(rep, f"replay, {model}: no tools, the chain replayed is read", first, sent)

    async def thinking_off(bare: dict, result: dict, chain: str) -> None:
        off = {"tools": _tool("chat"), "tool_choice": "auto", "reasoning_effort": "none"}
        asked = [_user("chat", ASK)]
        first = await post([*asked, bare, result], **off)
        sent = await post([*asked, {**bare, "reasoning_content": chain}, result], **off)
        taken("thinking off, the chain replayed", sent)
        _ms_same_count(rep, f"replay, {model}: thinking off, a chain sent is left out", first, sent)

    async def follow_up() -> None:
        asked = await post([_user("chat", MS_FOLLOW_UP)])
        plain = _message(asked[1])
        if asked[0] != 200 or not _ms_chain(asked[1]):
            rep.info(f"replay, {model}: a follow-up turn, no tools",
                     f"the first reply carried no chain (HTTP {asked[0]}): not asked")
            return
        first_user, again = _user("chat", MS_FOLLOW_UP), _user("chat", MS_AGAIN)
        without = await post([first_user, _ms_turn(plain), again])
        sent = await post([first_user, _ms_turn(plain, plain["reasoning_content"]), again])
        taken("a follow-up turn, no tools, the chain replayed", sent)
        _ms_costs(rep, f"replay, {model}: a follow-up turn, the chain replayed is read",
                  without, sent)

    async def two_calls() -> None:
        both = None
        for _ in range(3):
            reply = await post([_user("chat", MS_WEATHER2)], **tools)
            message = _message(reply[1])
            if reply[0] == 200 and len(message.get("tool_calls") or []) >= 2 \
                    and _ms_chain(reply[1]):
                both = message
                break
        if both is None:
            rep.info(f"replay, {model}: after two calls in one turn",
                     "no two-call turn carrying a chain in three tries: not asked")
            return
        bare = _ms_turn(both)
        results = [{"role": "tool", "tool_call_id": call["id"], "content": TOOL_RESULT}
                   for call in both["tool_calls"]]
        asked = [_user("chat", MS_WEATHER2)]
        _ms_costs(rep, f"replay, {model}: after two calls in one turn, the chain is read",
                  await post([*asked, bare, *results], **tools),
                  await post([*asked, {**bare, "reasoning_content": both["reasoning_content"]},
                              *results], **tools))

    message = await _ms_call_turn(e, model, rep, reasoning_effort="low")
    if message is None:
        return
    chain = message["reasoning_content"]
    bare, result = _ms_turn(message), _ms_result(message)
    replayed = {**bare, "reasoning_content": chain}
    rep.info(f"replay, {model}", f"the tool-call turn carries {len(chain)} chars of reasoning_content")
    first = await post([_user("chat", ASK), bare, result], **tools)
    taken("not replayed", first)
    await asyncio.gather(
        after_the_call(first, bare, result, chain),
        never_generated(result),
        other_shapes(chain, replayed),
        no_tools(bare, result, chain),
        thinking_off(bare, result, chain),
        follow_up(),
        two_calls(),
    )


async def _ms_k2(e: _MsEndpoint, model: str, rep: Report) -> None:
    """One K2 model: the rule holds — a chain sent is counted — and the
    switches differ from the K3 series'. ``kimi-k2.6`` takes
    ``thinking.type: disabled`` and ``reasoning_effort: none``, and fixes
    ``temperature`` at 0.6 with thinking off; the ``kimi-k2.7-code`` pair takes
    neither switch. ``required`` and a named function are refused on all of
    them."""
    k26 = model.endswith("k2.6")
    ask = {"model": model, "max_tokens": 2000, "messages": [_user("chat", TEXT_ASK)]}
    status, data, text = await e.post(MS_PATH, dict(ask))
    (rep.ok if status == 200 and _ms_chain(data) else rep.fail)(
        f"thinking, {model}: nothing set", f"HTTP {status}, {'a chain' if _ms_chain(data) else 'no chain'}")
    for label, more in (("thinking.type=disabled", {"thinking": {"type": "disabled"}}),
                        ("reasoning_effort=none", {"reasoning_effort": "none"})):
        status, data, text = await e.post(MS_PATH, {**ask, **more})
        if k26:
            (rep.ok if status == 200 and not _ms_chain(data) else rep.fail)(
                f"thinking, {model}: {label}",
                f"HTTP {status}, {'a chain' if _ms_chain(data) else 'no chain'}")
        else:
            (rep.ok if status == 400 and "only type=enabled" in text else rep.fail)(
                f"thinking, {model}: {label}", f"HTTP {status} {_brief(text, 130)}")
    named = {"type": "function", "function": {"name": "get_weather"}}
    for label, choice in (("required", "required"), ("a named function", named)):
        status, _, text = await e.post(MS_PATH, {
            **ask, "messages": [_user("chat", ASK)], "tools": _tool("chat"), "tool_choice": choice})
        (rep.ok if status == 400 and "incompatible with thinking enabled" in text else rep.fail)(
            f"tool_choice {label} under thinking, {model}", f"HTTP {status} {_brief(text, 130)}")
    if k26:
        off = {"thinking": {"type": "disabled"}}
        status, _, text = await e.post(MS_PATH, {**ask, "temperature": 0.6, **off})
        rep.expect(f"temperature=0.6, thinking off, {model}", status, 200, _brief(text, 60))
        for label, more, allowed in (("thinking off", {**off, "temperature": 0.5}, "0.6"),
                                     ("thinking on", {"temperature": 0.5}, "1")):
            status, _, text = await e.post(MS_PATH, {**ask, **more})
            (rep.ok if status == 400 and f"only {allowed} is allowed" in text else rep.fail)(
                f"temperature=0.5, {label}, {model}", f"HTTP {status} {_brief(text, 130)}")
    message = await _ms_call_turn(e, model, rep)
    if message is None:
        return
    bare, result = _ms_turn(message), _ms_result(message)
    asked = [_user("chat", ASK)]
    tools = {"tools": _tool("chat"), "tool_choice": "auto"}
    without = await e.post(MS_PATH, {"model": model, "max_tokens": 3000,
                                     "messages": [*asked, bare, result], **tools})
    sent = await e.post(MS_PATH, {
        "model": model, "max_tokens": 3000,
        "messages": [*asked, {**bare, "reasoning_content": message["reasoning_content"]}, result],
        **tools})
    rep.expect(f"replay, {model}: the chain replayed", sent[0], 200, _brief(sent[2], 60))
    _ms_costs(rep, f"replay, {model}: the chain replayed is read", without, sent)
    if k26:
        # the documentation: kimi-k2.6 keeps a chain only under thinking.keep "all"
        keep = {"thinking": {"keep": "all"}}
        kept = await e.post(MS_PATH, {
            "model": model, "max_tokens": 3000,
            "messages": [*asked, {**bare, "reasoning_content": message["reasoning_content"]},
                         result], **tools, **keep})
        _ms_same_count(rep, f"replay, {model}: thinking.keep changes no count", sent, kept)


async def ms_check_k2(e: _MsEndpoint, rep: Report) -> None:
    """The K2 models the catalog still lists answer the frontend's rule the
    same way, each on its own (the rate limit is per model)."""
    listed = await _ms_listed(e)
    models = [model for model in MS_K2_MODELS if model in listed]
    if not models:
        rep.info("the K2 models", "the catalog lists none of them: not asked")
        return
    await asyncio.gather(*(_ms_k2(e, model, rep) for model in models))


async def ms_check_token_limit(e: _MsEndpoint, model: str, rep: Report) -> None:
    """The output limit goes out as ``max_completion_tokens``, the spelling
    the endpoint documents — the protocol's ``max_tokens`` is deprecated
    there, and still taken. It is honored: one token ends the reply with
    ``finish_reason: length`` and an empty ``content``, the chain having taken
    it. It counts the chain: at the default effort a limit of 8 ends the reply
    before its tool call. ``max_tokens: 0`` is taken as no limit."""
    plain = {"model": model, "messages": [_user("chat", HI)], "reasoning_effort": "low"}
    for label, more in (("max_tokens (deprecated, still taken)", {"max_tokens": 600}),
                        ("max_completion_tokens", {"max_completion_tokens": 600})):
        status, _, text = await e.post(MS_PATH, {**plain, **more})
        rep.expect(f"token limit, {model}: {label}", status, 200, _brief(text, 60))
    status, data, text = await e.post(MS_PATH, {**plain, "max_completion_tokens": 1})
    (rep.ok if status == 200 and _ms_finish(data) == "length"
            and not (_message(data).get("content") or "") else rep.fail)(
        f"token limit, {model}: one token goes to the chain",
        f"HTTP {status}, finish_reason {_ms_finish(data)!r}, "
        f"content {(_message(data).get('content') or '')!r}")
    status, data, text = await e.post(MS_PATH, {**plain, "max_tokens": 0})
    (rep.ok if status == 200 and (_message(data).get("content") or "") else rep.fail)(
        f"token limit, {model}: max_tokens: 0 is no limit",
        f"HTTP {status}, content {(_message(data).get('content') or '')!r}")
    status, data, text = await e.post(MS_PATH, {
        "model": model, "max_completion_tokens": 8, "messages": [_user("chat", ASK)],
        "tools": _tool("chat"), "tool_choice": "auto"})
    (rep.ok if status == 200 and _ms_finish(data) == "length"
            and not _message(data).get("tool_calls")
            and not (_message(data).get("content") or "") else rep.fail)(
        f"token limit, {model}: 8 at the default effort ends the reply before its tool call",
        f"HTTP {status}, finish_reason {_ms_finish(data)!r}, "
        f"tool call: {bool(_message(data).get('tool_calls'))}")


async def ms_check_request(e: _MsEndpoint, model: str, rep: Report) -> None:
    """The sampling parameters are fixed — ``temperature`` at 1.0, ``top_p`` at
    0.95, ``n`` at 1, both penalties at 0 — and another value is a 400 naming
    the parameter and the one value. What the kernel does not send is ignored
    or refused as here: unknown fields, ``stream_options`` beside
    ``stream: false``, an empty ``messages``, a model that does not exist, and
    an inline document block."""
    body = _body("chat", model, HI, max_tokens=600, reasoning_effort="low")
    for name, other, fixed in (("temperature", 0.5, 1), ("temperature", 0, 1),
                               ("top_p", 0.5, 0.95), ("n", 2, 1),
                               ("presence_penalty", 0.5, 0), ("frequency_penalty", 0.5, 0)):
        status, _, text = await e.post(MS_PATH, {**body, name: other})
        (rep.ok if status == 400 and f"invalid {name}: only {fixed} is allowed" in text
                else rep.fail)(
            f"request: {name}={other}, {model}", f"HTTP {status} {_brief(text, 130)}")
    for name, fixed in (("temperature", 1.0), ("top_p", 0.95)):
        status, _, text = await e.post(MS_PATH, {**body, name: fixed})
        rep.expect(f"request: {name}={fixed}, the fixed value", status, 200, _brief(text, 60))
    status, _, text = await e.post(MS_PATH, {**body, "lithe_probe_unknown": 1})
    rep.expect("request: an unknown top-level field", status, 200, _brief(text, 60))
    status, _, text = await e.post(MS_PATH, {**body, "messages": [
        {"role": "user", "content": HI, "lithe_probe_unknown": 1}]})
    rep.expect("request: an unknown field inside a message", status, 200, _brief(text, 60))
    status, _, text = await e.post(MS_PATH, {**body, "stream_options": {"include_usage": True}})
    rep.expect("request: stream_options beside stream=false (ignored here)", status, 200,
               _brief(text, 60))
    status, _, text = await e.post(MS_PATH, {**body, "messages": []})
    (rep.ok if status == 400 and "must not be empty" in text else rep.fail)(
        "request: an empty messages", f"HTTP {status} {_brief(text, 130)}")
    status, _, text = await e.post(MS_PATH, {**body, "model": "kimi-no-such-model-9"})
    (rep.ok if status == 404 and "resource_not_found_error" in text else rep.fail)(
        "request: a model that does not exist", f"HTTP {status} {_brief(text, 130)}")
    block = {"type": "file", "filename": "note.txt",
             "file_data": "data:text/plain;base64," + base64.b64encode(b"note").decode()}
    status, _, text = await e.post(MS_PATH, {**body, "messages": [
        {"role": "user", "content": [block, {"type": "text", "text": HI}]}]})
    (rep.ok if status == 400 and "invalid part type: file" in text else rep.fail)(
        "request: an inline document block", f"HTTP {status} {_brief(text, 130)}")


async def ms_check_stream(e: _MsEndpoint, model: str, rep: Report) -> None:
    """A stream carries the chain before the answer and ends with ``[DONE]``;
    with ``stream_options.include_usage`` asked for, the usage comes on a chunk
    of its own, and without it the reply is the same otherwise. A tool call
    arrives as the protocol's fragments, which the codec joins."""
    body = _body("chat", model, TEXT_ASK, max_tokens=2000)
    for label, more in (("with stream_options.include_usage",
                         {"stream_options": {"include_usage": True}}),
                        ("without stream_options", {})):
        status, text = await e.stream(MS_PATH, {**body, **more})
        facts = _ms_stream_facts(text)
        settled = (status == 200 and facts["done"] and facts["chain"] and facts["content"]
                   and facts["chain_first"] and (not more or facts["usage_chunks"] >= 1))
        (rep.ok if settled else rep.fail)(
            f"stream, {model}, {label}",
            f"HTTP {status}, {len(_frames(text))} frames, the chain ({len(facts['chain'])} chars)"
            f" then {len(facts['content'])} chars of answer, chunks carrying a usage: "
            f"{facts['usage_chunks']}, [DONE]: {facts['done']}")
    status, text = await e.stream(MS_PATH, {
        "model": model, "max_tokens": 3000, "reasoning_effort": "low",
        "messages": [_user("chat", ASK)], "tools": _tool("chat"), "tool_choice": "required",
        "stream_options": {"include_usage": True}})
    facts = _ms_stream_facts(text)
    (rep.ok if status == 200 and _ms_called(facts["calls"]) and facts["done"] else rep.fail)(
        f"stream, {model}, a tool call",
        f"HTTP {status}, calls {facts['calls']}, finish_reason {facts['finish']!r}")


async def ms_check_usage(e: _MsEndpoint, model: str, rep: Report) -> None:
    """``usage`` carries the protocol's three counts, the chain's share under
    ``completion_tokens_details.reasoning_tokens`` and the cache's under
    ``prompt_tokens_details``."""
    status, data, text = await e.post(MS_PATH, {
        "model": model, "max_tokens": 2000, "messages": [_user("chat", TEXT_ASK)]})
    usage = data.get("usage") if isinstance(data, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    settled = (status == 200
               and all(isinstance(usage.get(k), int) and usage[k] > 0
                       for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
               and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
               and isinstance(usage.get("prompt_tokens_details"), dict)
               and (_ms_reasoning_tokens(data) or 0) > 0)
    (rep.ok if settled else rep.fail)(
        "usage fields",
        f"HTTP {status} {_brief(json.dumps(usage), 220) if usage else _brief(text, 160)}")


async def ms_check_cache(e: _MsEndpoint, model: str, rep: Report) -> None:
    """The prompt cache is implicit and keyed by the prefix, in 256-token
    blocks — and its hits come and go, as on other gateways: a written prefix
    read back a minute later hit, twenty and forty seconds after the write it
    missed. So the reads are recorded, not judged. The TTL's contract is
    judged: ``5m`` or ``1h``, and anything else a 400."""
    sentence = ("The quarterly ledger reconciliation note records that every voucher was "
                "matched against its bank entry and reviewed by a second clerk. ")

    def prefix(nonce: str) -> list[dict]:
        # the nonce first, so that no earlier run's cache holds this prefix
        return [{"role": "system", "content": "You are a terse assistant. Background notes, "
                 f"for context only: batch {nonce}. " + sentence * MS_CACHE_REPEATS},
                _user("chat", "Reply with exactly: ok")]

    async def call(nonce: str, **more: Any) -> tuple:
        status, data, text = await e.post(MS_PATH, {
            "model": model, "max_tokens": 32, "reasoning_effort": "none",
            "messages": prefix(nonce), **more})
        return status, data, text

    def read(reply: tuple) -> int:
        return _ms_cache_details(reply[1]).get("cached_tokens") or 0 \
            if reply[0] == 200 else -1

    def wrote(reply: tuple) -> int:
        return _ms_cache_details(reply[1]).get("cache_write_tokens") or 0 \
            if reply[0] == 200 else -1

    a, b = uuid.uuid4().hex[:12], uuid.uuid4().hex[:12]
    first = await call(a)
    await e.reserve(model)  # a slot left empty: the write takes time to be read
    again = await call(a)
    rep.info(f"prompt cache, {model}",
             f"a {_ms_prompt(first[1])}-token prompt: {wrote(first)} tokens written; "
             f"a repeat 40 seconds later read {read(again)}")
    reads = []
    for label, key in (("prompt_cache_key A", "A"), ("prompt_cache_key B", "B")):
        reply = await call(a, prompt_cache_key=key)
        reads.append(f"{label}: {read(reply)} read")
    under_a = await call(b, prompt_cache_key="A")
    for label, more in (("prompt_cache_key B", {"prompt_cache_key": "B"}), ("no key", {})):
        reply = await call(b, **more)
        reads.append(f"{label}: {read(reply)} read")
    rep.info(f"prompt cache, {model}: a prefix written under one key, read under others "
             "and under none", f"{wrote(under_a)} tokens written under A; " + "; ".join(reads))
    status, _, text = await e.post(MS_PATH, {
        "model": model, "max_tokens": 32, "reasoning_effort": "none",
        "messages": prefix(uuid.uuid4().hex[:12]),
        "prompt_cache_options": {"mode": "implicit", "ttl": "1h"}})
    rep.expect("prompt cache: prompt_cache_options.ttl=1h", status, 200, _brief(text, 60))
    status, _, text = await e.post(MS_PATH, {
        "model": model, "max_tokens": 32, "reasoning_effort": "none",
        "messages": prefix(uuid.uuid4().hex[:12]),
        "prompt_cache_options": {"mode": "implicit", "ttl": "9h"}})
    (rep.ok if status == 400 and "must be 5m or 1h" in text else rep.fail)(
        "prompt cache: a ttl that is neither", f"HTTP {status} {_brief(text, 130)}")


def ms_check_frontend(rep: Report) -> None:
    """The frontend's address is the one checked here."""
    from lithe.transports.vendors.moonshot_cn import BASE_URL

    (rep.ok if BASE_URL == MS_ROOT else rep.fail)("frontend address", BASE_URL)


# -- Moonshot's release gate: a real tool loop through the runtime ------------------


def _ms_digest(text: Any) -> str | None:
    return sha1(text.encode("utf-8")).hexdigest()[:12] if isinstance(text, str) else None


class _MsTap(httpx.AsyncBaseTransport):
    """The network, with every request's path, auth and stream flag written
    down — never a header value, never a body: only, as a digest, the chain
    each assistant turn carried (``None`` on a turn that carried none)."""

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
            "chains": [_ms_digest(m.get("reasoning_content"))
                       for m in body.get("messages", []) if m.get("role") == "assistant"],
        })
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


async def _ms_runtime_loop(e: _MsEndpoint, model: str, *, stream: bool,
                           transport: str = "moonshot_cn"):
    """The probe set's tool loop through :class:`AgentRuntime`, a frontend
    chosen by name, with nothing set: the stats, the event types, the requests
    the tap wrote down, and the chain the first reply gave. The loop's own
    requests go out under the model's flight lock, like every other."""
    tap, registry = _MsTap(), _registry()
    config = LLMConfig(model=model, base_url=e.root, api_key=e.key,
                       transport=transport, stream=stream,
                       timeout=TIMEOUT, attempts=3, sleep_429=10.0, sleep_err=2.0)
    stats, types, chains = RunStats(), [], []
    async with e.flight(model):
        # three slots, not two: the loop sends a second request of its own as
        # soon as the tool has answered, and an overloaded engine's 429 (no
        # ``Retry-After`` to honour) is sent again after ``sleep_429``
        await e.reserve(model)
        await e.reserve(model)
        await e.reserve(model)
        async with httpx.AsyncClient(transport=tap) as client:
            runtime = AgentRuntime(registry, config, http_client=client)
            context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
            async for event in runtime.run(context, [_user("chat", ASK)],
                                           registry.specs_for_mode(), stats=stats):
                types.append(event["type"])
                if event["type"] == EventType.REASONING and "tool_call" not in types:
                    chains.append(event["text"])
    return stats, types, tap.requests, "".join(chains)


async def ms_gate_on(e: _MsEndpoint, model: str, *, stream: bool, rep: Report) -> None:
    """A real multi-turn tool loop, through the kernel, on this model — and
    the frontend's rule on the wire: the request after the tool call carried
    the chain the first reply gave (compared by digest). The model decides
    whether to think before a tool call, and the engine sometimes answers 429
    ``engine_overloaded_error``: either proves nothing about the rule, so that
    run is asked again, once."""
    label = f"runtime tool loop: {model}, {'stream' if stream else 'plain'}"
    endpoint = httpx.URL(e.root).path + MS_PATH  # the root's own path, then the endpoint's
    no_chain = "the reply gave no chain: the rule was not exercised"
    problems = [no_chain]
    for attempt in (1, 2, 3, 4):
        stats, types, requests, chain = await _ms_runtime_loop(e, model, stream=stream)
        problems = []
        if stats.status != "done":
            problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
        if types.count("tool_call") != 1:
            problems.append(f"{types.count('tool_call')} tool calls")
        if not stats.final_text:
            problems.append("no final text")
        # a 429 the kernel sent again is one more request: what matters is
        # that every one went to the endpoint, and the last carried the chain
        if not requests or any(r["path"] != endpoint for r in requests):
            problems.append(f"requests went to {[r['path'] for r in requests]}")
        if not all(r["bearer"] for r in requests):
            problems.append("a request without the Bearer")
        if requests and any(r["stream"] != stream for r in requests):
            problems.append("the stream flag off")
        if len(requests) >= 2:
            carried = requests[-1]["chains"]
            if not chain:
                problems.append(no_chain)
            elif carried != [_ms_digest(chain)]:
                problems.append(f"the last request carried {carried}; the reply gave {_ms_digest(chain)}")
        retry = (stats.status == "failed" and "429" in str(stats.error))
        if (problems and problems != [no_chain] and not retry) or attempt == 4:
            break
        # the engine's own overload comes and goes: ask again, later
        await asyncio.sleep(45 if retry else 0)
    (rep.fail if problems else rep.ok)(
        label,
        "; ".join(problems) or (
            f"status=done, 1 tool call, {len(requests)} requests to {endpoint}, Bearer; the "
            f"last carried the reply's chain ({len(chain)} chars); answer: "
            f"{_brief(stats.final_text, 70)}"))


async def ms_check_gate(e: _MsEndpoint, models, rep: Report) -> None:
    """The release gate: a real multi-turn tool loop through the kernel, on
    each model, streaming and plain."""
    await asyncio.gather(*(ms_gate_on(e, model, stream=stream, rep=rep)
                           for model in models for stream in (False, True)))


async def ms_check_fallback(e: _MsEndpoint, model: str, rep: Report) -> None:
    """For contrast, the same loop through the generic fallback, which never
    sends a chain back: it completes on this endpoint too, because nothing
    here requires a chain. The difference between the two frontends is what
    the model gets to read, not whether the loop runs."""
    stats, _, requests, _ = await _ms_runtime_loop(e, model, stream=False, transport="chat")
    carried = requests[1]["chains"] if len(requests) == 2 else None
    done = stats.status == "done" and carried == [None]
    (rep.ok if done else rep.fail)(
        "the generic fallback's tool loop, for contrast",
        f"status={stats.status}, {len(requests)} requests; step 2's assistant turns "
        f"carried {carried} (no chain) — nothing here asks for one"
        if done else f"status={stats.status}: {e.red(str(stats.error))[:160]}")


async def _ms_preset_run(e: _MsEndpoint, provider: str, model: str,
                         **more: Any) -> tuple[RunStats, _UsageTap]:
    """One plain run on the preset's configuration for *model*, asked one
    request at a time: under the model's flight lock, in the model's next
    slot, and with no retry of its own — so a run is one request, whatever
    it meets, and the kernel's own client (which goes by none of this
    endpoint's pacing) sends no faster than the account is allowed. A run
    that failed on a 429 (an overloaded engine, mostly) is asked again
    later, as the gate is."""
    for attempt in (1, 2, 3, 4):
        tap = _UsageTap()
        stats = RunStats()
        config = LLMConfig(**apply_preset(
            provider, model=model, api_key=e.key, timeout=TIMEOUT, attempts=1, **more))
        async with e.flight(model):
            await e.reserve(model)
            async with httpx.AsyncClient(transport=tap) as client:
                runtime = AgentRuntime(ToolRegistry(), config, http_client=client)
                context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
                async for _ in runtime.run(context, [_user("chat", PRESET_ASK)], [], stats=stats):
                    pass
        retry = stats.status == "failed" and "429" in str(stats.error)
        if not retry or attempt == 4:
            break
        await asyncio.sleep(45)
    return stats, tap


async def ms_check_presets(e: _MsEndpoint, models, rep: Report) -> None:
    """The preset's entries — the five models the catalog listed on
    2026-12-09 — each asked through the runtime on the entry's own fields,
    and each row in the model's own spelling, an ``off`` row leaving no
    reasoning in the reply, at the account's pace; the catalog is read first
    and held against the table. A model the catalog no longer lists is
    reported and not asked (the K2 models are documented to retire at the
    end of 2026); ``--model``, which names K3 models, narrows the rest."""
    listed = await _ms_listed(e)
    _preset_against_catalog(rep, "moonshot_cn", listed)
    listed_set = set(listed)
    entered = PRESETS["moonshot_cn"]["models"]
    for model in sorted(entered):
        if model not in listed_set:
            rep.info(f"preset entry: {model}", "the catalog no longer lists it: not asked")
    # ``--model`` names K3 models only: given, the entries asked are theirs
    narrow = set(models) if set(models) != set(MS_MODELS) else None
    wanted = [model for model in sorted(entered)
              if model in listed_set and (narrow is None or model in narrow)]
    await asyncio.gather(
        check_preset_entries(e, rep, provider="moonshot_cn", run=_ms_preset_run, models=wanted),
        check_preset_rows(e, rep, provider="moonshot_cn", run=_ms_preset_run, models=wanted,
                          empty=MS_EMPTY_CHAIN))


MS_CHECKS: dict[str, Callable[[_MsEndpoint, Any, Report], Awaitable[None]]] = {
    "auth": lambda e, models, rep: ms_check_auth(e, rep),
    "catalog": lambda e, models, rep: ms_check_catalog(e, rep),
    "shape": lambda e, models, rep: asyncio.gather(
        *(ms_check_shape(e, model, rep) for model in models)),
    "thinking": lambda e, models, rep: asyncio.gather(
        *(ms_check_thinking(e, model, rep) for model in models)),
    "tool-choice": lambda e, models, rep: asyncio.gather(
        *(ms_check_tool_choice(e, model, rep) for model in models)),
    "replay": lambda e, models, rep: asyncio.gather(
        *(ms_check_replay(e, model, rep) for model in models)),
    "k2": lambda e, models, rep: ms_check_k2(e, rep),
    "token-limit": lambda e, models, rep: ms_check_token_limit(e, models[-1], rep),
    "request": lambda e, models, rep: ms_check_request(e, models[-1], rep),
    "stream": lambda e, models, rep: asyncio.gather(
        *(ms_check_stream(e, model, rep) for model in models)),
    "usage": lambda e, models, rep: ms_check_usage(e, models[-1], rep),
    "cache": lambda e, models, rep: ms_check_cache(e, models[0], rep),
    "presets": ms_check_presets,
    "gate": ms_check_gate,
    "fallback": lambda e, models, rep: ms_check_fallback(e, models[0], rep),
}

MS_CHECK_NAMES = ("frontend", *MS_CHECKS)


async def verify_moonshot_cn(root: str, key: str, models, *, skip: frozenset[str],
                             only: frozenset[str], rep: Report) -> int:
    e = _MsEndpoint(root, key)
    started = time.monotonic()
    try:
        if "frontend" not in skip and (not only or "frontend" in only):
            ms_check_frontend(rep)

        async def guarded(name: str, check: Awaitable) -> None:
            try:
                await check
            except Exception as exc:  # noqa: BLE001 — one check's crash must not hide the rest
                rep.fail(name, f"{type(exc).__name__}: {e.red(str(exc))[:200]}")

        names = [name for name in MS_CHECKS if name not in skip and (not only or name in only)]
        await asyncio.gather(*(guarded(name, MS_CHECKS[name](e, models, rep)) for name in names))
    finally:
        await e.close()
    print(f"\n{rep.passed} passed, {rep.failed} failed; root {e.root}; "
          f"{time.monotonic() - started:.0f}s wall clock, the pacing waits summed to {e.waits:.0f}s",
          flush=True)
    return 1 if rep.failed else 0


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


def _write_pack(pack: dict, path: str) -> None:
    # written by Python: a shell's redirection may re-encode it
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(pack, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


# -- the maintainer's relay: its preset on the one entry that takes a thinking control


# One address and one key in front of DashScope, OpenCode Go and
# CommandCode, three entries behind them. The preset is the relay's
# ``/responses`` entry alone — the only one that carries a thinking control
# through to an upstream — so what is checked is what that entry answers, on
# every model its table names.
TINYTIPS_ENV = "TINYTIPS_API_KEY"
TINYTIPS_RELAY = "https://models.tinytips.me/api/v1"
RELAY_PROVIDER = "tinytips_relay"
# What the relay said on 2026-12-15, refusing two of its models on
# ``/responses``: they belong to another entry, and to no table yet.
RELAY_REFUSED = {
    "Claude Haiku 5.5 (CC)": "must be called via /provider/v1/messages",
    "Qwen 3.8 Flash(CC)": "Call it on /provider/v1/chat/completions instead",
}
RELAY_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
RELAY_CHECK_NAMES = ("catalog", "entries", "rows", "gate", "vocabulary")


async def relay_check_catalog(e: Endpoint, rep: Report) -> None:
    """The relay's catalog names every entered model and lists each modality
    its entry declares (a document is none of its modalities: that was read
    through the entry); the two the entry refuses are still listed; a listed
    model no entry and no refusal names is one to ask of it."""
    _, data = await e.get("/models", auth="bearer")
    listed = ({m.get("id"): m for m in (data.get("data") or []) if isinstance(m, dict)}
              if isinstance(data, dict) else {})
    (rep.ok if listed else rep.fail)(
        "relay catalog", f"{len(listed)} models listed" if listed else "no catalog")
    for model, entry in sorted(PRESETS[RELAY_PROVIDER]["models"].items()):
        line = listed.get(model)
        if line is None:
            rep.fail(f"relay catalog: {model}", "no longer listed by the relay")
            continue
        said = tuple(sorted((line.get("features") or {}).get("input_modalities") or []))
        declared = tuple(sorted(entry.get("input") or []))
        within = set(declared) - {"pdf"} <= set(said)
        (rep.ok if within else rep.fail)(
            f"relay catalog: {model}",
            f"owned_by {line.get('owned_by')}, lists {said}, entry declares {declared}")
    for model in RELAY_REFUSED:
        (rep.info if model in listed else rep.fail)(
            f"relay catalog: {model}",
            "listed, no entry: refused on /responses" if model in listed else "no longer listed")
    unasked = sorted(set(listed) - set(PRESETS[RELAY_PROVIDER]["models"]) - set(RELAY_REFUSED))
    (rep.fail if unasked else rep.ok)(
        "relay catalog: entered",
        f"listed with no entry: {unasked}" if unasked
        else "every listed model is entered or known to be refused")


async def relay_check_vocabulary(e: Endpoint, rep: Report) -> None:
    """An invented ``reasoning.effort`` is refused with the seven named, on
    every model its table gives an effort table; the two the entry refuses
    are refused in the relay's own words; an id nobody knows is a 404."""

    async def named(model: str) -> None:
        status, _, text = await e.post("/responses", {
            "model": model, "input": PRESET_ASK, "max_output_tokens": 64,
            "reasoning": {"effort": "bogus"}})
        got = status == 400 and all(level in text for level in RELAY_EFFORTS)
        (rep.ok if got else rep.fail)(f"relay vocabulary: {model}", f"HTTP {status} {_brief(text, 170)}")

    await asyncio.gather(*(named(model) for model, entry in sorted(PRESETS[RELAY_PROVIDER]["models"].items())
                           if "effort" in entry))
    for model, words in RELAY_REFUSED.items():
        status, _, text = await e.post("/responses", {
            "model": model, "input": PRESET_ASK, "max_output_tokens": 64})
        (rep.ok if status == 400 and words in text else rep.fail)(
            f"relay refuses on /responses: {model}", f"HTTP {status} {_brief(text, 170)}")
    status, _, text = await e.post("/responses", {
        "model": "lithe-verify-no-such-model", "input": PRESET_ASK, "max_output_tokens": 16})
    rep.expect("relay: an id nobody knows", status, 404, _brief(text, 90))


async def _relay_loop(e: Endpoint, model: str, *, stream: bool) -> tuple[RunStats, list[dict], list[str]]:
    """The probe set's tool loop through :class:`AgentRuntime`, on the
    preset's configuration for *model*: the stats, the requests, the event
    types."""
    tap, stats, types, registry = _Tap(), RunStats(), [], _registry()
    config = _preset_config(e, RELAY_PROVIDER, model, stream=stream)
    async with httpx.AsyncClient(transport=tap) as client:
        runtime = AgentRuntime(registry, config, http_client=client)
        context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
        async for event in runtime.run(context, [_user("chat", ASK)], registry.specs_for_mode(),
                                       stats=stats):
            types.append(event["type"])
    return stats, tap.requests, types


async def relay_check_gate(e: Endpoint, rep: Report) -> None:
    """A real tool loop through the runtime on the preset's configuration,
    plain and streamed, on every model its table gives an effort table: two
    requests to the ``/responses`` entry, each with the Bearer and without a
    session header (the relay puts its own on an OpenCode Go model's
    request)."""

    async def one(model: str, stream: bool) -> None:
        stats, requests, types = await _relay_loop(e, model, stream=stream)
        under = httpx.URL(e.root).path.rstrip("/")
        problems = []
        if stats.status != "done":
            problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
        if types.count("tool_call") != 1:
            problems.append(f"{types.count('tool_call')} tool calls")
        if not stats.final_text:
            problems.append("no final text")
        if [r["path"] for r in requests] != [under + "/responses"] * 2:
            problems.append(f"requests went to {[r['path'] for r in requests]}")
        if not all(r["bearer"] for r in requests):
            problems.append("a request without the Bearer")
        if requests and any(r["stream"] != stream for r in requests):
            problems.append("the stream flag off")
        if any(r["session"] is not None for r in requests):
            problems.append("a session header sent")
        (rep.fail if problems else rep.ok)(
            f"relay gate: {model}, {'stream' if stream else 'plain'}",
            "; ".join(problems) or (
                f"status=done, 1 tool call, 2 requests to /responses, "
                f"answer: {_brief(stats.final_text, 60)}"))

    live = [model for model, entry in sorted(PRESETS[RELAY_PROVIDER]["models"].items())
            if "effort" in entry]
    await asyncio.gather(*(one(model, stream) for model in live for stream in (False, True)))


async def verify_tinytips_relay(root: str, key: str, models: list[str], *, skip: frozenset[str],
                                only: frozenset[str], rep: Report) -> int:
    """The relay's checks: its catalog against the table, and the preset's
    entries, tiers and tool loops on its ``/responses`` entry."""
    e = Endpoint(root, key)
    provider = RELAY_PROVIDER

    async def entries(_: Endpoint) -> None:
        await check_preset_entries(e, rep, provider=provider, models=models)

    async def rows(_: Endpoint) -> None:
        await check_preset_rows(e, rep, provider=provider, models=models)

    checks: dict[str, Callable[[Endpoint], Awaitable[None]]] = {
        "catalog": lambda e: relay_check_catalog(e, rep),
        "entries": entries,
        "rows": rows,
        "gate": lambda e: relay_check_gate(e, rep),
        "vocabulary": lambda e: relay_check_vocabulary(e, rep),
    }
    try:
        async def guarded(name: str, check: Awaitable) -> None:
            try:
                await check
            except Exception as exc:  # noqa: BLE001 — one check's crash must not hide the rest
                rep.fail(name, f"{type(exc).__name__}: {e.red(str(exc))[:200]}")

        names = [name for name in RELAY_CHECK_NAMES
                 if name not in skip and (not only or name in only)]
        await asyncio.gather(*(guarded(name, checks[name](e)) for name in names))
    finally:
        await e.close()
    print(f"\n{rep.passed} passed, {rep.failed} failed; root {e.root}", flush=True)
    return 1 if rep.failed else 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(
        description="Online verification for vendor frontends (spends real tokens).")
    parser.add_argument("vendor", nargs="?",
                        choices=["opencode_go", "deepseek", "dashscope_beijing", "moonshot_cn",
                                 "tinytips_relay", *PENDING, *UNASKED])
    parser.add_argument("--skip", action="append", default=[], metavar="CHECK",
                        help=f"leave a check out (OpenCode Go: {', '.join(CHECK_NAMES)}; "
                             f"deepseek: {', '.join(DS_CHECK_NAMES)}; "
                             f"dashscope_beijing: {', '.join(DASH_CHECK_NAMES)}; "
                             f"moonshot_cn: {', '.join(MS_CHECK_NAMES)}; "
                             f"tinytips_relay: {', '.join(RELAY_CHECK_NAMES)}); a cache check "
                             "sends a long prefix more than once")
    parser.add_argument("--only", action="append", default=[], metavar="CHECK",
                        help="run just these checks")
    parser.add_argument("--record", metavar="PATH",
                        help="record the conformance sample pack to PATH instead of checking")
    parser.add_argument("--model", action="append", default=[], metavar="MODEL",
                        help="deepseek, moonshot_cn, tinytips_relay: ask of these models "
                             "(default: the ones each lists)")
    args = parser.parse_args()

    if args.vendor is None:
        oc_key, ds_key = os.environ.get(OPENCODE_ENV), os.environ.get(DS_ENV)
        print(f"usage: {Path(sys.argv[0]).name} <vendor> [--skip CHECK] [--only CHECK] [--record PATH]")
        print(f"  opencode_go {'OPENCODE_API_KEY is set' if oc_key else 'set OPENCODE_API_KEY to check it'}"
              f" (root: {os.environ.get('OPENCODE_ROOT') or OPENCODE_GO})")
        print(f"  deepseek   {'DEEPSEEK_API_KEY is set' if ds_key else 'set DEEPSEEK_API_KEY to check it'}"
              f" (root: {os.environ.get('DEEPSEEK_ROOT') or DS_ROOT})")
        dash_key = os.environ.get(DASHSCOPE_ENV)
        print(f"  dashscope_beijing {'DASHSCOPE_API_KEY is set' if dash_key else 'set DASHSCOPE_API_KEY to check it'}"
              f" (root: {os.environ.get('DASHSCOPE_ROOT') or DASHSCOPE_BEIJING})")
        ms_key = os.environ.get(MS_ENV)
        print(f"  moonshot_cn {'MOONSHOT_API_KEY is set' if ms_key else 'set MOONSHOT_API_KEY to check it'}"
              f" (root: {os.environ.get('MOONSHOT_ROOT') or MS_ROOT})")
        relay_key = os.environ.get(TINYTIPS_ENV)
        print(f"  tinytips_relay {'TINYTIPS_API_KEY is set' if relay_key else 'set TINYTIPS_API_KEY to check it'}"
              f" (root: {os.environ.get('TINYTIPS_ROOT') or TINYTIPS_RELAY})")
        for name, (env, _) in PENDING.items():
            print(f"  {name:10}  no frontend yet; its checks wait for {env}")
        for name, env in UNASKED.items():
            print(f"  {name:10}  a frontend read of its documentation, asked of no endpoint;"
                  f" no check is scripted (it takes a tool loop by hand, with {env})")
        return 0 if oc_key or ds_key or dash_key or ms_key or relay_key else 2
    if args.vendor in PENDING:
        env, items = PENDING[args.vendor]
        sys.exit(f"{args.vendor}: no checks are written yet — nothing about this endpoint has been "
                 f"verified, so it has no frontend. Set {env} and check, against the endpoint: {items}")
    if args.vendor in UNASKED:
        sys.exit(
            f"{args.vendor}: no check is scripted. Its frontend was read of the endpoint's "
            f"documentation and asked of no endpoint, and the subscription it is served under "
            f"is for interactive use, which rules out scripted calls. Check it by hand: set "
            f"{UNASKED[args.vendor]} and run one tool loop through it — a tool call answered, "
            f"then the reply to the tool's result, which is the request that must carry the "
            f"chain — and put what the endpoint answered into the frontend's file.")

    if args.vendor == RELAY_PROVIDER:
        unknown = sorted((set(args.skip) | set(args.only)) - set(RELAY_CHECK_NAMES))
        if unknown:
            parser.error(f"no {RELAY_PROVIDER} check named {unknown}; the checks are {list(RELAY_CHECK_NAMES)}")
        key = os.environ.get(TINYTIPS_ENV)
        if not key:
            sys.exit(f"set {TINYTIPS_ENV} (the key is read from the environment and never written anywhere)")
        root = os.environ.get("TINYTIPS_ROOT") or TINYTIPS_RELAY
        entered = list(PRESETS[RELAY_PROVIDER]["models"])
        models = args.model or entered
        unknown = sorted(set(models) - set(entered))
        if unknown:
            parser.error(f"no model named {unknown}; the preset enters {entered}")
        print(f"== the maintainer's relay: root {root}")
        print(f"   its catalog against the table; the preset's entries and every tier a host may "
              f"ask for asked of {models}; a tool loop, plain and streamed, on each that has an "
              f"effort table; the effort vocabulary, the two models the /responses entry refuses, "
              f"and an unknown id")
        return asyncio.run(verify_tinytips_relay(root, key, models, skip=frozenset(args.skip),
                                                 only=frozenset(args.only), rep=Report()))

    if args.vendor == "moonshot_cn":
        unknown = sorted((set(args.skip) | set(args.only)) - set(MS_CHECK_NAMES))
        if unknown:
            parser.error(f"no moonshot_cn check named {unknown}; the checks are {list(MS_CHECK_NAMES)}")
        key = os.environ.get(MS_ENV)
        if not key:
            sys.exit(f"set {MS_ENV} (the key is read from the environment and never written anywhere)")
        root = os.environ.get("MOONSHOT_ROOT") or MS_ROOT
        models = args.model or list(MS_MODELS)
        unknown = sorted(set(models) - set(MS_MODELS))
        if unknown:
            parser.error(f"no model named {unknown}; the K3 series is {list(MS_MODELS)}")
        if args.record:
            pack = asyncio.run(record_moonshot_cn_pack(root, key, MS_RECORD_MODELS["chat"]))
            _write_pack(pack, args.record)
            print(f"recorded the chat route's replies from {root} into {args.record}")
            return 0
        print(f"== Moonshot's Kimi open platform, mainland China: root {root}")
        print(f"   thinking, tool_choice, replay, the stream and the gate asked of {models}; "
              f"the preset's entries of every entered model the catalog lists; "
              f"auth, the catalog, the cache and the fallback contrast of {models[0]}; "
              f"the request fields, the token limit and usage of {models[-1]}")
        print(f"   paced at {MS_RPM:g} requests a minute per model (MOONSHOT_RPM)")
        return asyncio.run(verify_moonshot_cn(root, key, models, skip=frozenset(args.skip),
                                              only=frozenset(args.only), rep=Report()))

    if args.vendor == "dashscope_beijing":
        unknown = sorted((set(args.skip) | set(args.only)) - set(DASH_CHECK_NAMES))
        if unknown:
            parser.error(f"no dashscope_beijing check named {unknown}; the checks are {list(DASH_CHECK_NAMES)}")
        key = os.environ.get(DASHSCOPE_ENV)
        if not key:
            sys.exit(f"set {DASHSCOPE_ENV} (the key is read from the environment and never written anywhere)")
        root = os.environ.get("DASHSCOPE_ROOT") or DASHSCOPE_BEIJING
        if args.record:
            pack = asyncio.run(record_dashscope_beijing_pack(root, key))
            _write_pack(pack, args.record)
            print(f"recorded two routes' replies from {root} into {args.record}")
            return 0
        print(f"== DashScope, Beijing: root {root}")
        print(f"   one model per rule of the frontend's table: {DASH_RULE_MODELS}; the thinking switch "
              f"asked of those and {DASH_OPEN_SOURCE}; the rest of {DASH_RULE_MODELS['strip']}")
        return asyncio.run(verify_dashscope_beijing(root, key, skip=frozenset(args.skip),
                                                    only=frozenset(args.only), rep=Report()))

    if args.vendor == "deepseek":
        unknown = sorted((set(args.skip) | set(args.only)) - set(DS_CHECK_NAMES))
        if unknown:
            parser.error(f"no deepseek check named {unknown}; the checks are {list(DS_CHECK_NAMES)}")
        key = os.environ.get(DS_ENV)
        if not key:
            sys.exit(f"set {DS_ENV} (the key is read from the environment and never written anywhere)")
        root = os.environ.get("DEEPSEEK_ROOT") or DS_ROOT
        models = args.model or list(DS_FACT_MODELS)
        unknown = sorted(set(models) - set(DS_FACT_MODELS))
        if unknown:
            parser.error(f"no model named {unknown}; the catalog lists {list(DS_FACT_MODELS)}")
        if args.record:
            pack = asyncio.run(record_deepseek_pack(root, key, DS_RECORD_MODELS["chat"]))
            _write_pack(pack, args.record)
            print(f"recorded the chat route's replies from {root} into {args.record}")
            return 0
        print(f"== DeepSeek: root {root}")
        print(f"   thinking, replay, tool_choice, the gate and the preset's entries asked of {models}; "
              f"the rest of {models[0]}")
        return asyncio.run(verify_deepseek(root, key, models, skip=frozenset(args.skip),
                                           only=frozenset(args.only), rep=Report()))

    unknown = sorted((set(args.skip) | set(args.only)) - set(CHECK_NAMES))
    if unknown:
        parser.error(f"no OpenCode check named {unknown}; the checks are {list(CHECK_NAMES)}")
    key = os.environ.get(OPENCODE_ENV)
    if not key:
        sys.exit(f"set {OPENCODE_ENV} (the key is read from the environment and never written anywhere)")
    root = os.environ.get("OPENCODE_ROOT") or OPENCODE_GO
    if args.record:
        pack = asyncio.run(record_pack(root, key))
        _write_pack(pack, args.record)
        print(f"recorded three routes' replies from {root} into {args.record}")
        return 0
    print(f"== OpenCode Go: root {root}")
    print(f"   facts asked of {OC_FACT_MODELS}; the gate runs {OC_GATE_MODELS}")
    return asyncio.run(verify_opencode_go(root, key, skip=frozenset(args.skip),
                                          only=frozenset(args.only), rep=Report()))


if __name__ == "__main__":
    raise SystemExit(main())
