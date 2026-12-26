"""Moonshot's Kimi open platform, mainland China: the facts, the release gate
and the preset's entries, paced as that account is rate-limited."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable, Awaitable
from hashlib import sha1
from typing import Any

import httpx

from lithe import LLMConfig, AgentContext, EventType, ToolRegistry, RunStats, AgentRuntime
from lithe.bundles.providers import apply_preset, PRESETS

from .common import (
    TIMEOUT, ASK, TEXT_ASK, TOOL_RESULT, HI, _brief, _frames, _tool, _user, _body, Report,
    Endpoint, _message, _plain_shape, _stream_shape, _registry, PRESET_ASK, _UsageTap,
    _preset_against_catalog, check_preset_entries, check_preset_rows,
)

__all__ = [
    "MS_AGAIN", "MS_CACHE_REPEATS", "MS_CHECKS", "MS_CHECK_NAMES", "MS_EFFORTS",
    "MS_EMPTY_CHAIN", "MS_ENV", "MS_FAKE", "MS_FINAL", "MS_FOLLOW_UP", "MS_INTL_ROOT",
    "MS_K2_MODELS", "MS_LATER", "MS_MODELS", "MS_PATH", "MS_RECORD_MODELS", "MS_ROOT",
    "MS_RPM", "MS_UNNAMED_EFFORTS", "MS_WAIT", "MS_WEATHER2", "_MsEndpoint", "_MsRedacted",
    "_MsTap", "_ms_cache_details", "_ms_call_turn", "_ms_called", "_ms_chain", "_ms_costs",
    "_ms_digest", "_ms_fabricated", "_ms_finish", "_ms_k2", "_ms_listed", "_ms_plain_calls",
    "_ms_preset_run", "_ms_prompt", "_ms_reasoning_tokens", "_ms_result", "_ms_runtime_loop",
    "_ms_same_count", "_ms_stream_facts", "_ms_turn", "ms_check_auth", "ms_check_cache",
    "ms_check_catalog", "ms_check_fallback", "ms_check_frontend", "ms_check_gate",
    "ms_check_k2", "ms_check_presets", "ms_check_replay", "ms_check_request", "ms_check_shape",
    "ms_check_stream", "ms_check_thinking", "ms_check_token_limit", "ms_check_tool_choice",
    "ms_check_usage", "ms_gate_on", "verify_moonshot_cn",
]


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
