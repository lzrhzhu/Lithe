"""Model Studio's Beijing endpoint: the facts, the release gate and the
preset's entries."""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Callable, Awaitable
from typing import Any

import httpx

from lithe import LLMConfig, AgentContext, EventType, RunStats, AgentRuntime

from .common import (
    TIMEOUT, ASK, TEXT_ASK, TOOL_RESULT, HI, _brief, _frames, _tool, _user, _body, Report,
    Endpoint, _message, _plain_shape, _stream_shape, _registry, check_preset_entries,
    check_preset_rows,
)

__all__ = [
    "DASHSCOPE_BEIJING", "DASHSCOPE_ENV", "DASHSCOPE_INTL", "DASH_CACHE_REPEATS",
    "DASH_CHECKS", "DASH_CHECK_NAMES", "DASH_COUNTED_MODELS", "DASH_DEFAULT_OFF",
    "DASH_EFFORT_INERT", "DASH_EFFORT_MODELS", "DASH_EFFORT_VOCABULARY", "DASH_FAKE",
    "DASH_FOLLOW_UP", "DASH_LATER", "DASH_OPEN_SOURCE", "DASH_PATH", "DASH_REPLAY_MODELS",
    "DASH_RULE_MODELS", "DASH_UNACTIVATED", "DASH_WEATHER2", "_RuleTap", "_dash_ask",
    "_dash_call_turn", "_dash_called", "_dash_chain", "_dash_digest", "_dash_plain_calls",
    "_dash_prompt", "_dash_reasoning_tokens", "_dash_result", "_dash_runtime_loop",
    "_dash_stream_facts", "_dash_turn", "dash_check_auth", "dash_check_cache",
    "dash_check_effort", "dash_check_frontend", "dash_check_gate", "dash_check_region",
    "dash_check_replay", "dash_check_request", "dash_check_shape", "dash_check_thinking",
    "dash_check_token_limit", "dash_check_tool_choice", "dash_check_usage", "dash_gate_on",
    "verify_dashscope_beijing",
]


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
