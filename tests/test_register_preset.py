"""A host's own preset (``register_preset``): an endpoint only the host knows,
registered where the built-in ones are read — held to the same checks, read
by every function of the module, and reaching the wire through the runtime.
A fictional relay stands in for the host's; no network anywhere."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from lithe import (
    AgentContext, AgentRuntime, LLMConfig, RunStats, ToolCategory, ToolRegistry,
    ToolResult, ToolSpec,
)
from lithe.bundles import providers
from lithe.bundles.providers import (
    PRESETS, apply_preset, effort_levels, get_preset, known_providers, register_preset,
)

from _conformance import ASK, synthetic
from _fakes import mock_client

NAME = "my_relay"
ROOT = "https://relay.example/v1"
ENTRY = ROOT + "/responses"
EFFORT = {"knob": "reasoning_effort", "off": "none",
          "low": "low", "medium": "medium", "high": "high"}
# Where the built-in table may point: the vendors' own hosts, and no other.
PUBLIC_HOSTS = {
    "api.openai.com", "api.anthropic.com", "open.bigmodel.cn", "api.deepseek.com",
    "openrouter.ai", "dashscope.aliyuncs.com", "api.moonshot.cn", "opencode.ai",
    "api.kimi.com", "api.nano-gpt.com",
}


def relay() -> dict:
    """The preset a host writes for a relay of its own."""
    return {
        "base_url": ENTRY, "transport": "responses", "document_format": "none",
        "models": {
            "m-relay": {"context_window": 200000, "max_tokens": 8192,
                        "document_format": "inline-file", "input": ("text", "image"),
                        "effort": dict(EFFORT)},
            "m-bare": {"input": ("text",)},
        },
        "notes": "a relay of the host's own",
    }


@pytest.fixture
def mine():
    """Registered for one test, gone again whatever the test does."""
    register_preset(NAME, relay())
    try:
        yield NAME
    finally:
        PRESETS.pop(NAME, None)


def test_a_registered_preset_is_read_like_a_built_in_one(mine):
    """注册之后，本模块的每个函数都像读内置预设一样读它；宿主的覆盖照旧优先。"""
    assert NAME in known_providers() and known_providers() == sorted(known_providers())
    assert get_preset(NAME) == {
        "base_url": ENTRY, "transport": "responses", "document_format": "none"}
    cfg = LLMConfig(**apply_preset(mine, model="m-relay", api_key="k"))
    assert (cfg.context_window, cfg.max_tokens, cfg.document_format) == (200000, 8192, "inline-file")
    for tier, word in (("off", "none"), ("low", "low"), ("medium", "medium"), ("high", "high")):
        said = apply_preset(mine, model="m-relay", api_key="k", reasoning_effort=tier)
        assert said["reasoning_effort"] == word, tier
    assert effort_levels(mine, "m-relay") == ("high", "low", "medium", "off")
    assert effort_levels(mine, "m-bare") == () and effort_levels(mine, "m-unentered") == ()
    moved = apply_preset(mine, model="m-relay", api_key="k",
                         base_url="https://relay.internal/v1/responses", max_tokens=512)
    assert moved["base_url"] == "https://relay.internal/v1/responses" and moved["max_tokens"] == 512


def test_registration_holds_the_table_to_what_the_built_in_ones_are():
    """拼错的键、写不全的档位表，注册时就被拒绝——与导入时核对内置表的是同一套检查。"""
    lacking = relay()
    lacking["models"]["m-relay"]["effort"].pop("medium")
    with pytest.raises(ValueError, match="lacks \\['medium'\\]"):
        register_preset(NAME, lacking)
    with pytest.raises(ValueError, match="transportt"):
        register_preset(NAME, {**relay(), "transportt": "responses"})
    assert NAME not in PRESETS


def test_the_registered_preset_is_a_copy_of_the_host_s():
    """注册之后宿主再改自己那份字典，改不到已注册的表。"""
    given = relay()
    register_preset(NAME, given)
    try:
        given["base_url"] = "https://elsewhere.example/v1/responses"
        given["models"]["m-relay"]["effort"]["off"] = "changed"
        asked = apply_preset(NAME, model="m-relay", api_key="k", reasoning_effort="off")
        assert asked["base_url"] == ENTRY and asked["reasoning_effort"] == "none"
    finally:
        PRESETS.pop(NAME, None)


def test_a_built_in_name_is_never_replaced():
    before = dict(PRESETS)
    for name in ("zai", " ZAI ", "OpenCode_Go"):
        with pytest.raises(ValueError, match="内置"):
            register_preset(name, relay())
    assert dict(PRESETS) == before


def test_registering_a_name_of_the_host_s_own_again_replaces_it():
    register_preset(NAME, relay())
    try:
        register_preset(NAME, {**relay(), "base_url": "https://relay.example/v2/responses"})
        assert get_preset(NAME)["base_url"] == "https://relay.example/v2/responses"
    finally:
        PRESETS.pop(NAME, None)


def test_a_preset_needs_a_name():
    for name in ("", "   ", None):
        with pytest.raises(ValueError, match="名字"):
            register_preset(name, relay())  # type: ignore[arg-type]


def test_the_built_in_table_names_public_vendors_alone():
    """内置的表只收录公开的厂商：每个预设的地址都在各厂商自己的域名下。宿主自己的端点——
    自建的中转、代理——由宿主注册，不随内核发布。"""
    assert len(providers._BUILT_IN) >= 12
    for name in providers._BUILT_IN:
        host = urlsplit(PRESETS[name]["base_url"]).hostname
        assert host in PUBLIC_HOSTS, (name, host)


def test_the_verify_script_checks_a_host_preset_without_knowing_its_endpoint(mine):
    """核对脚本的 host_preset 一节只做通用的检查；根地址从预设的地址推出来。"""
    path = Path(__file__).resolve().parents[1] / "examples" / "verify_vendors.py"
    spec = importlib.util.spec_from_file_location("verify_vendors", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.HOST_CHECK_NAMES == ("entries", "rows", "gate")
    assert module.host_root(NAME) == ROOT
    assert module._preset_path(NAME, PRESETS[NAME]["models"]["m-relay"]) == "/responses"
    register_preset("chat-relay", {**relay(), "base_url": ROOT, "transport": "chat"})
    try:
        assert module.host_root("chat-relay") == ROOT
        assert module._preset_path("chat-relay", {}) == "/chat/completions"
    finally:
        PRESETS.pop("chat-relay", None)


def _registry() -> ToolRegistry:
    reg = ToolRegistry()

    async def get_weather(ctx, args):
        return ToolResult(True, "weather", '{"temp_c": 11, "sky": "cloudy"}')

    reg.register(ToolSpec("get_weather", "Get the current weather for a city.",
                          {"type": "object", "properties": {"city": {"type": "string"}},
                           "required": ["city"]}, ToolCategory.READ), get_weather)
    return reg


@pytest.mark.parametrize("stream", [False, True], ids=["plain", "stream"])
async def test_through_the_runtime_a_registered_preset_reaches_its_endpoint(mine, stream):
    """注册的预设经运行时到达线路：两次请求都发到预设的地址，档位是表里的词，输出上限是
    条目的；工具循环的第二个请求带回推理项。"""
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
    kwargs = apply_preset(mine, model="m-relay", api_key="k-relay", stream=stream,
                          reasoning_effort="off")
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
        assert body["model"] == "m-relay" and body["reasoning"] == {"effort": "none"}
        assert body["max_output_tokens"] == 8192 and body.get("stream", False) is stream
        assert seen[0].headers["authorization"] == "Bearer k-relay"

    def kinds(body):
        return [item.get("type") or item.get("role") for item in body["input"]]

    assert kinds(first) == ["user"]
    assert kinds(second) == ["user", "reasoning", "function_call", "function_call_output"]


@pytest.mark.parametrize("stream", [False, True], ids=["plain", "stream"])
async def test_a_builtin_preset_with_no_frontend_goes_out_the_same_way(stream):
    """内置的 nanogpt 预设没有厂商前端，经运行时走通用 chat 前端：两次请求都发到 api 主机的
    /chat/completions，Bearer 认证，模型 ID 带厂商前缀，档位是顶层 reasoning_effort，没有
    max_tokens；工具循环的第二个请求里，助手轮不带推理内容（通用 chat 前端不回传）。放在
    这里，是因为替身端点和上面登记预设的那条用的是同一套。"""
    replies = synthetic("chat")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        step = "step1" if len(seen) == 1 else "step2"
        if stream:
            return httpx.Response(200, text=replies[f"{step}_sse"],
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=replies[step])

    reg = _registry()
    entry = "https://api.nano-gpt.com/api/v1/chat/completions"
    kwargs = apply_preset("nanogpt", model="openai/gpt-6-luna", api_key="k-nano", stream=stream,
                          reasoning_effort="off")
    stats = RunStats()
    async with mock_client(handler) as client:
        runtime = AgentRuntime(reg, LLMConfig(**kwargs), http_client=client)
        async for _ in runtime.run(AgentContext(run_id="run-n", user_id="u"),
                                   [{"role": "user", "content": ASK}], reg.specs_for_mode(),
                                   stats=stats):
            pass
    assert stats.status == "done" and stats.final_text == "完成", stats.error
    assert [str(r.url) for r in seen] == [entry, entry]
    first, second = (json.loads(r.content) for r in seen)
    for body in (first, second):
        assert body["model"] == "openai/gpt-6-luna" and body["reasoning_effort"] == "none"
        assert "max_tokens" not in body and body.get("stream", False) is stream
    assert seen[0].headers["authorization"] == "Bearer k-nano"
    assert [m["role"] for m in second["messages"]] == ["user", "assistant", "tool"]
    assert not {"reasoning", "reasoning_content"} & set(second["messages"][1])
