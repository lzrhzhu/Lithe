"""lithe.bundles.providers: preset lookup and preset-under-overrides merge.
Pure data + pure logic; no I/O anywhere."""
from __future__ import annotations

import pytest

from lithe.bundles.providers import (
    PRESETS, apply_preset, get_preset, known_providers,
)


def test_known_providers_cover_documented_set():
    names = known_providers()
    for expected in ("openai", "anthropic", "zai", "deepseek", "openrouter",
                     "qwen", "moonshot"):
        assert expected in names
    assert names == sorted(names)


def test_get_preset_returns_config_keys_only():
    preset = get_preset("zai")
    assert preset["base_url"].startswith("https://")
    assert preset["transport"] == "chat"
    assert "notes" not in preset, "notes 是给人看的，不进 LLMConfig"


def test_anthropic_preset_selects_messages_transport():
    """厂商→协议映射只发生在 preset 的 transport 字段：anthropic 厂商
    用 messages 协议，档案里选了它 LLMConfig 就直接可跑。"""
    kwargs = apply_preset("anthropic", model="claude-x", api_key="sk-x")
    assert kwargs["base_url"] == "https://api.anthropic.com/v1"
    assert kwargs["transport"] == "messages"
    from lithe import LLMConfig
    from lithe.transports import MessagesTransport, make_transport
    cfg = LLMConfig(**kwargs)
    assert isinstance(make_transport(cfg.transport), MessagesTransport)


def test_anthropic_preset_fills_max_tokens_per_model_family():
    """协议必填的 max_tokens：传输层的 4096 对所有模型都安全，却会把一次
    300 行的 write_file 从 JSON 中间截断。预设按模型族补上更高的值——族内
    取下限（claude-opus-4 的 32000 对 4/4.1 是上限，对后续 4.x 偏保守），
    最长的族名优先，表外模型保留下限。"""
    def cap(model):
        return apply_preset("anthropic", model=model, api_key="k").get("max_tokens")

    assert cap("claude-sonnet-4-5-20250929") == 32000
    assert cap("claude-opus-4-1-20250805") == 32000
    assert cap("claude-3-7-sonnet-20250219") == 64000
    assert cap("claude-3-5-haiku-20241022") == 8192
    assert cap("claude-sonnet-5") == 128000
    # Bedrock / Vertex ids carry the family name too
    assert cap("us.anthropic.claude-sonnet-4-5-20250929-v1:0") == 32000
    assert cap("claude-3-opus-20240229") is None  # outside the table
    assert cap(None) is None
    # the table is metadata: it never reaches an LLMConfig as-is
    assert "max_tokens_by_model" not in get_preset("anthropic")
    assert "max_tokens" not in apply_preset("zai", model="glm-4.6")


def test_max_tokens_override_beats_the_preset_table():
    from lithe import LLMConfig

    merged = apply_preset("anthropic", model="claude-sonnet-4-5", api_key="k",
                          max_tokens=512)
    assert merged["max_tokens"] == 512
    cfg = LLMConfig(**merged)
    assert cfg.max_tokens == 512


def test_anthropic_preset_fills_context_window_per_model_family():
    """声明了窗口，内核的中途裁剪才从字符估计变成按 token 校准的预算、用量事件
    才有上下文占用比——此前每个 Claude 档案都没有声明。5 系 1M，其余 200k。"""
    def window(model):
        return apply_preset("anthropic", model=model, api_key="k").get("context_window")

    assert window("claude-sonnet-4-5-20250929") == 200000
    assert window("us.anthropic.claude-3-5-haiku-20241022-v1:0") == 200000
    assert window("claude-opus-5") == 1000000
    assert window("glm-4.6") is None  # not a Claude id: nothing to say
    assert window(None) is None
    assert "context_window_by_model" not in get_preset("anthropic")
    assert "context_window" not in apply_preset("zai", model="glm-4.6")
    declared = apply_preset("anthropic", model="claude-opus-5", api_key="k",
                            context_window=128000)
    assert declared["context_window"] == 128000


def test_anthropic_preset_names_adaptive_thinking_for_the_models_that_take_it():
    """只接受 adaptive thinking 的模型：宿主经 reasoning_effort 开启思考时，预设
    在 extra_body 里指明模式（传输层读取）。老模型不指明，仍走手动预算；没开
    思考、或等级是明确的 off（minimal）时什么都不加。"""
    def extra(model, effort):
        return apply_preset("anthropic", model=model, api_key="k",
                            reasoning_effort=effort).get("extra_body")

    for model in ("claude-sonnet-5-20260115", "claude-opus-4-8",
                  "claude-opus-4-6-20260224", "claude-sonnet-4-6", "claude-fable-5"):
        assert extra(model, "high") == {"thinking": {"type": "adaptive"}}, model
    assert extra("claude-sonnet-4-5-20250929", "high") is None  # a manual-budget model
    assert extra("claude-sonnet-5", None) is None                # thinking off
    assert extra("claude-sonnet-5", "minimal") is None           # explicitly off
    # the host's own thinking keys sit under the mode the preset named
    merged = apply_preset("anthropic", model="claude-sonnet-5", api_key="k",
                          reasoning_effort="low",
                          extra_body={"thinking": {"display": "summarized"}})
    assert merged["extra_body"] == {"thinking": {"type": "adaptive",
                                                 "display": "summarized"}}
    assert "adaptive_thinking" not in get_preset("anthropic")


def test_get_preset_unknown_raises_with_known_list():
    with pytest.raises(ValueError, match="openai"):
        get_preset("nonexistent")
    with pytest.raises(ValueError):
        get_preset("")
    # 名字大小写与空白宽容，避免无谓的失败
    assert get_preset(" ZAI ")["transport"] == "chat"


def test_every_preset_s_transport_resolves():
    """预设的 transport 字段是协议名或已注册的前端名，每条都要解析得出来：
    解析不了的预设要到运行时才在 make_transport 里报 ValueError。"""
    from lithe.transports import make_transport

    for name in known_providers():
        assert make_transport(get_preset(name)["transport"]) is not None, name


def test_apply_preset_scalar_override_wins():
    merged = apply_preset("zai", base_url="https://my-proxy.example/v1",
                          model="glm-4.6", api_key="sk-x")
    assert merged["base_url"] == "https://my-proxy.example/v1"
    assert merged["model"] == "glm-4.6" and merged["api_key"] == "sk-x"
    assert "notes" not in merged


def test_apply_preset_dict_fields_merge_per_key():
    # preset 带字典字段的合并语义：覆盖按键合并，不清空其余键
    PRESETS["demo"] = {"base_url": "https://demo.example/v1",
                       "extra_body": {"keep": 1, "over": 1}}
    try:
        merged = apply_preset("demo", extra_body={"over": 2, "added": 3})
        assert merged["extra_body"] == {"keep": 1, "over": 2, "added": 3}
    finally:
        del PRESETS["demo"]


def test_apply_preset_skips_none_overrides():
    merged = apply_preset("openai", model=None, api_key=None,
                          base_url="https://api.openai.com/v1")
    assert "model" not in merged and "api_key" not in merged
    assert merged["base_url"] == "https://api.openai.com/v1"


def test_apply_preset_feeds_llmconfig():
    from lithe import LLMConfig

    kwargs = apply_preset("zai", model="glm-4.6", api_key="sk-x")
    cfg = LLMConfig(**kwargs)
    assert cfg.model == "glm-4.6"
    assert cfg.base_url == "https://open.bigmodel.cn/api/paas/v4"
    assert cfg.transport == "chat"
