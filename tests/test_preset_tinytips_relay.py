"""The relay preset (``tinytips_relay``): what its catalog said of each model
and what was asked of it on 2026-12-15, held as data — and what reaches the
wire through the runtime on a scripted relay of its shape. No network here."""
from __future__ import annotations

import json

import httpx
import pytest

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory, ToolRegistry,
    ToolResult, ToolSpec,
)
from lithe.bundles.providers import (
    PRESETS, _DASHSCOPE_BEIJING_CATALOG, _GO_CATALOG, apply_preset, effort_levels,
    get_preset,
)
from lithe.transports import ResponsesTransport, make_transport

from _conformance import ASK, synthetic
from _fakes import mock_client

ROOT = "https://models.tinytips.me"
ENTRY = ROOT + "/api/v1/responses"
ASKED = ("Qwen3.8 Flash", "qwen3.8-flash(OC)")
REFUSED = {
    "Claude Haiku 5.5 (CC)": "must be called via /provider/v1/messages",
    "Qwen 3.8 Flash(CC)": "Call it on /provider/v1/chat/completions instead",
}


def test_the_preset_is_the_responses_entry_alone():
    """只有 /responses 把思考开关翻译到各上游，所以预设只走它：responses 预设带的是
    完整的端点地址。没有条目的模型只拿到平台的字段，由中转自己去回答。"""
    preset = get_preset("tinytips_relay")
    assert preset["base_url"] == ENTRY
    assert preset["transport"] == "responses" and preset["document_format"] == "none"
    assert isinstance(make_transport(preset["transport"]), ResponsesTransport)
    assert "models" not in preset and "notes" not in preset
    bare = apply_preset("tinytips_relay", model="no-such-model", api_key="k")
    assert {k: v for k, v in bare.items() if k not in ("model", "api_key")} == {
        "base_url": ENTRY, "transport": "responses", "document_format": "none"}


def test_the_entries_are_what_the_relay_answers_on_responses():
    """两个有额度的模型各一条：模态取中转的目录（图像和一页 PDF 都经这个入口实读出过），
    上下文和输出上限是上游平台自己的那一行，没有向中转眼证。GPT-6 Luna latest(CC) 只有
    目录里的模态：它的上游当天额度不足。中转在 /responses 上拒绝的两个模型没有条目。"""
    models = PRESETS["tinytips_relay"]["models"]
    assert set(models) == {*ASKED, "GPT-6 Luna latest(CC)"}
    window, output, _ = _DASHSCOPE_BEIJING_CATALOG["qwen3.8-flash"]
    assert (models["Qwen3.8 Flash"]["context_window"], models["Qwen3.8 Flash"]["max_tokens"]) == (window, output)
    _, window, output, _ = _GO_CATALOG["qwen3.8-flash"]
    assert (models["qwen3.8-flash(OC)"]["context_window"], models["qwen3.8-flash(OC)"]["max_tokens"]) == (window, output)
    for model in ASKED:
        entry = models[model]
        assert set(entry) == {"context_window", "max_tokens", "document_format", "input", "effort"}
        assert entry["input"] == ("text", "image", "pdf") and entry["document_format"] == "inline-file"
        cfg = LLMConfig(**apply_preset("tinytips_relay", model=model, api_key="k"))
        assert (cfg.context_window, cfg.max_tokens, cfg.document_format) == (1000000, 131072, "inline-file")
    assert models["GPT-6 Luna latest(CC)"] == {"input": ("text", "image")}
    assert effort_levels("tinytips_relay", "GPT-6 Luna latest(CC)") == ()
    for model in REFUSED:
        assert model not in models


@pytest.mark.parametrize("tier, word", [
    ("off", "none"), ("minimal", "minimal"), ("low", "low"), ("medium", "medium"),
    ("high", "high"), ("xhigh", "xhigh"), ("max", "max"),
])
def test_every_tier_is_asked_for_in_the_relay_s_one_spelling(tier, word):
    """七个值在两个有额度的模型上逐个问过，none 关掉思考；表里每个档位就是中转的这个词，
    Responses 前端把它写成 reasoning.effort。"""
    for model in ASKED:
        kwargs = apply_preset("tinytips_relay", model=model, api_key="k", reasoning_effort=tier)
        assert kwargs["reasoning_effort"] == word and "extra_body" not in kwargs, (model, tier)
        assert effort_levels("tinytips_relay", model) == (
            "high", "low", "max", "medium", "minimal", "off", "xhigh")
    payload = ResponsesTransport()._payload(
        [{"role": "user", "content": "hi"}], None, None, None, None,
        stream=False, include_reasoning=False, reasoning_scope="loop", reasoning_effort=word)
    assert payload["reasoning"] == {"effort": word}


def test_the_models_the_entry_refuses_are_left_to_the_relay():
    """中转在 /responses 上拒绝的两个模型：没有条目，宿主要档位时原样发出，由中转自己的
    400 来解释——预设不替它猜另一个入口的写法（那是另一张表）。"""
    for model in REFUSED:
        assert effort_levels("tinytips_relay", model) == ()
        asked = apply_preset("tinytips_relay", model=model, api_key="k", reasoning_effort="high")
        assert not {"context_window", "max_tokens", "extra_body"} & set(asked)
        assert asked["reasoning_effort"] == "high" and asked["transport"] == "responses"


def test_another_install_of_the_relay_is_the_same_table_under_another_address():
    kwargs = apply_preset("tinytips_relay", model="Qwen3.8 Flash", api_key="k",
                          base_url="https://relay.internal/api/v1/responses")
    assert kwargs["base_url"] == "https://relay.internal/api/v1/responses"
    assert kwargs["max_tokens"] == 131072 and kwargs["document_format"] == "inline-file"
    assert apply_preset("tinytips_relay", model="Qwen3.8 Flash", api_key="k",
                        max_tokens=8000)["max_tokens"] == 8000


def test_the_notes_say_what_was_asked_and_what_was_not():
    notes = PRESETS["tinytips_relay"]["notes"]
    for said in ("只走 /responses", *REFUSED.values(), "额度不足", "没有向中转眼证",
                 "流式回复不带", "x-opencode-session"):
        assert said in notes, said


def _registry() -> ToolRegistry:
    reg = ToolRegistry()

    async def get_weather(ctx, args):
        return ToolResult(True, "weather", '{"temp_c": 11, "sky": "cloudy"}')

    reg.register(ToolSpec("get_weather", "Get the current weather for a city.",
                          {"type": "object", "properties": {"city": {"type": "string"}},
                           "required": ["city"]}, ToolCategory.READ), get_weather)
    return reg


@pytest.mark.parametrize("stream", [False, True], ids=["plain", "stream"])
async def test_through_the_runtime_the_preset_reaches_the_responses_entry(stream):
    """条目经预设到达线路：两次请求都发到中转的 /api/v1/responses，带 Bearer、不带会话头
    （中转自己补）；档位是 reasoning.effort，输出上限是条目的 131072；工具循环的第二个
    请求带回推理项。"""
    replies = synthetic("responses")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        step = "step1" if len(seen) == 1 else "step2"
        if stream:
            return httpx.Response(200, text=replies[f"{step}_sse"],
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=replies[step])

    reg = _registry()
    kwargs = apply_preset("tinytips_relay", model="qwen3.8-flash(OC)", api_key="k-relay",
                          stream=stream, reasoning_effort="off")
    stats = RunStats()
    async with mock_client(handler) as client:
        runtime = AgentRuntime(reg, LLMConfig(**kwargs), http_client=client)
        async for _ in runtime.run(AgentContext(run_id="run-1", user_id="u"),
                                   [{"role": "user", "content": ASK}], reg.specs_for_mode(),
                                   stats=stats):
            pass
    assert stats.status == "done" and stats.final_text == "完成", stats.error
    assert [str(r.url) for r in seen] == [ENTRY, ENTRY]
    first, second = (json.loads(r.content) for r in seen)
    for body in (first, second):
        assert body["model"] == "qwen3.8-flash(OC)" and body["reasoning"] == {"effort": "none"}
        # a plain request says nothing of streaming, as the protocol has it
        assert body["max_output_tokens"] == 131072 and body.get("stream", False) is stream

    def kinds(body):
        return [item.get("type") or item.get("role") for item in body["input"]]

    assert kinds(first) == ["user"]
    assert kinds(second) == ["user", "reasoning", "function_call", "function_call_output"]
    assert seen[0].headers["authorization"] == "Bearer k-relay"
    assert "x-opencode-session" not in seen[0].headers
