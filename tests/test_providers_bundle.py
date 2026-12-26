"""lithe.bundles.providers: preset lookup and preset-under-overrides merge.
Pure data + pure logic; no I/O anywhere."""
from __future__ import annotations

import copy

import pytest

from lithe.bundles.providers import (
    EFFORT_KNOBS, EFFORT_TIERS, OFF_NEVER, PRESETS, _effort_fields, _effort_problems,
    _table_problems, apply_preset, effort_levels, get_preset, known_providers,
)


def test_known_providers_cover_documented_set():
    names = known_providers()
    for expected in ("openai", "anthropic", "zai", "deepseek", "openrouter",
                     "qwen", "moonshot", "kimi_code_cn", "nanogpt"):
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
    """只走 adaptive 模式的模型：宿主经 reasoning_effort 要档位时，预设在 extra_body
    里指明模式（传输层读取）。手动预算的老模型不指明，档位词由传输层译成预算；
    4.6–4.8 默认不思考，off 什么都不发。档位表按模型族给，读自 2026-12-16 的文档。"""
    def extra(model, effort):
        return apply_preset("anthropic", model=model, api_key="k",
                            reasoning_effort=effort).get("extra_body")

    for model in ("claude-sonnet-5-20260115", "claude-opus-4-8",
                  "claude-opus-4-6-20260224", "claude-sonnet-4-6", "claude-fable-5",
                  "claude-opus-5", "claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5"):
        assert extra(model, "high") == {"thinking": {"type": "adaptive"}}, model
    # a manual-budget model: the kernel's word, which the transport maps onto a budget
    assert extra("claude-sonnet-4-5-20250929", "high") is None
    for model in ("claude-opus-4-5-20251101", "claude-haiku-4-5", "claude-opus-4-1-20250805",
                  "us.anthropic.claude-3-5-haiku-20241022-v1:0"):
        low = apply_preset("anthropic", model=model, api_key="k", reasoning_effort="low")
        assert low["reasoning_effort"] == "low" and "extra_body" not in low, model
        assert effort_levels("anthropic", model) == ("high", "low", "medium", "off"), model
    assert extra("claude-sonnet-5", None) is None                # nothing asked for
    assert extra("claude-sonnet-5", "minimal") is None           # no tier of this table
    # off where thinking is off until asked: nothing is sent, and nothing is asked
    for model in ("claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-sonnet-4-6",
                  "claude-sonnet-4-5-20250929"):
        off = apply_preset("anthropic", model=model, api_key="k", reasoning_effort="off")
        assert off.get("extra_body") is None and "reasoning_effort" not in off, model
    # off on a Claude 5 model that thinks by default and takes ``disabled``
    for model in ("claude-opus-5", "claude-sonnet-5", "claude-haiku-5-5"):
        off = apply_preset("anthropic", model=model, api_key="k", reasoning_effort="off")
        assert off["extra_body"] == {"thinking": {"type": "disabled"}}, model
        assert "reasoning_effort" not in off, model
    # off on a Claude 5 model that cannot be turned off: refused, the model named
    for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2",
                  "claude-mythos-5", "claude-mythos-preview"):
        with pytest.raises(ValueError, match=model):
            apply_preset("anthropic", model=model, api_key="k", reasoning_effort="off")
        assert "off" not in effort_levels("anthropic", model), model
    # a model outside every family keeps nothing
    assert extra("claude-3-opus-20240229", "high") is None
    assert effort_levels("anthropic", "claude-3-opus-20240229") == ()
    # the host's own thinking keys sit under the mode the preset named
    merged = apply_preset("anthropic", model="claude-sonnet-5", api_key="k",
                          reasoning_effort="low",
                          extra_body={"thinking": {"display": "summarized"}})
    assert merged["extra_body"] == {"thinking": {"type": "adaptive",
                                                 "display": "summarized"}}
    assert not {"effort_by_family", "effort", "models"} & set(get_preset("anthropic"))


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


# --- the platform's table of its models -----------------------------------------


@pytest.fixture
def demo():
    """One preset with one model entry: a platform whose one model differs
    from it in protocol, limits, dialect and the shape of its thinking
    switch. Gone again whatever the test does."""
    PRESETS["demo"] = {
        "base_url": "https://demo.example/v1",
        "transport": "chat",
        "document_format": "none",
        "extra_body": {"session": "platform",
                       "thinking": {"type": "enabled", "budget_tokens": 1024}},
        "models": {
            "m-fixed": {
                "protocol": "messages",
                "context_window": 200000,
                "max_tokens": 8000,
                "document_format": "inline-file",
                "reasoning_replay": False,
                "extra_body": {"session": "model", "top_p": 0.9},
                "input": ("text", "image"),
                "effort": {"knob": "thinking", "off": "disabled",
                           "low": "low", "medium": "high", "high": "max"},
            },
        },
    }
    try:
        yield "demo"
    finally:
        del PRESETS["demo"]


def test_the_model_entry_lays_its_fields_over_the_platform_for_its_model_alone(demo):
    """条目按模型 id 整体匹配，它的字段盖在平台字段之上；表外模型只拿到平台字段。"""
    mine = apply_preset(demo, model="m-fixed", api_key="k")
    assert mine["protocol"] == "messages" and mine["context_window"] == 200000
    assert mine["max_tokens"] == 8000 and mine["document_format"] == "inline-file"
    assert mine["reasoning_replay"] is False
    # a dict over a dict, key by key: the model's ``session`` wins and the
    # platform's ``thinking`` object stays
    assert mine["extra_body"] == {"session": "model", "top_p": 0.9,
                                  "thinking": {"type": "enabled", "budget_tokens": 1024}}
    # the platform's own fields stand underneath
    assert mine["transport"] == "chat" and mine["base_url"] == "https://demo.example/v1"
    for model in ("m-other", "m-fixed-pro", "M-FIXED"):
        other = apply_preset(demo, model=model, api_key="k")
        assert not {"protocol", "context_window", "max_tokens",
                    "reasoning_replay"} & set(other), model
        assert other["document_format"] == "none"
        assert other["extra_body"] == {"session": "platform",
                                       "thinking": {"type": "enabled", "budget_tokens": 1024}}


def test_an_effort_cell_asks_for_the_tier_in_the_model_s_own_spelling(demo):
    """宿主给的是内核的档位；条目的 effort 表把它换成这个模型在这一平台上的值，经条目的
    knob 写成 LLMConfig 现有的字段。折叠也是数据：这个模型没有 medium，要的是它自己的
    high。表里没有的档位原样透传。"""
    off = apply_preset(demo, model="m-fixed", api_key="k", reasoning_effort="off")
    assert "reasoning_effort" not in off
    assert off["extra_body"]["thinking"]["type"] == "disabled"

    medium = apply_preset(demo, model="m-fixed", api_key="k", reasoning_effort="medium")
    assert medium["reasoning_effort"] == "high"
    # a level sends the word alone: the platform's thinking object stands as it was
    assert medium["extra_body"]["thinking"] == {"type": "enabled", "budget_tokens": 1024}
    assert apply_preset(demo, model="m-fixed", api_key="k",
                        reasoning_effort="high")["reasoning_effort"] == "max"

    unknown = apply_preset(demo, model="m-fixed", api_key="k", reasoning_effort="xhigh")
    assert unknown["reasoning_effort"] == "xhigh"
    assert unknown["extra_body"]["thinking"] == {"type": "enabled", "budget_tokens": 1024}


def test_the_host_wins_over_the_model_entry_and_its_effort_cell(demo):
    kwargs = apply_preset(demo, model="m-fixed", api_key="k", protocol="chat",
                          context_window=1000, max_tokens=None,
                          reasoning_effort="medium",
                          extra_body={"thinking": {"type": "adaptive"}})
    assert kwargs["protocol"] == "chat" and kwargs["context_window"] == 1000
    assert kwargs["max_tokens"] == 8000          # None is "not set"
    assert kwargs["extra_body"]["thinking"] == {"type": "adaptive", "budget_tokens": 1024}
    # the cell's word stands over the tier the host asked for
    assert kwargs["reasoning_effort"] == "high"
    host = apply_preset(demo, model="m-fixed", api_key="k", reasoning_effort="off",
                        extra_body={"thinking": {"type": "enabled"}})
    assert host["extra_body"]["thinking"]["type"] == "enabled"
    assert "reasoning_effort" not in host        # the off cell keeps the field off


def test_applying_a_preset_writes_into_no_table_and_into_no_argument(demo):
    """结果里的字典不与预设共用任何一个：宿主改了自己那份，预设和下次的结果
    都不变；宿主传进来的字典也不会被结果引用。"""
    before = copy.deepcopy(PRESETS[demo])
    given = {"a": {"b": 1}}
    kwargs = apply_preset(demo, model="m-fixed", api_key="k", reasoning_effort="off",
                          extra_body=given)
    kwargs["extra_body"]["thinking"]["type"] = "disabled"
    kwargs["extra_body"]["session"] = "mutated"
    kwargs["extra_body"]["a"]["b"] = 2
    kwargs.pop("protocol")
    assert PRESETS[demo] == before and given == {"a": {"b": 1}}
    again = apply_preset(demo, model="m-fixed", api_key="k", reasoning_effort="off")
    assert again["protocol"] == "messages"
    assert again["extra_body"]["session"] == "model"
    assert again["extra_body"]["thinking"] == {"type": "disabled", "budget_tokens": 1024}


def test_nothing_that_is_not_a_config_field_reaches_the_result():
    for provider in known_providers():
        assert "models" not in get_preset(provider), provider
    kwargs = apply_preset("opencode_go", model="deepseek-v4.1-flash", api_key="k",
                          reasoning_effort="off")
    assert not {"models", "input", "effort", "knob", "notes"} & set(kwargs)


def test_a_misspelt_key_in_the_table_is_named():
    """表里的键只能是这个模块读的那些：拼错的键在导入时就被点名，而不是让
    某个模型悄悄少了一个默认值。effort 表同样被核对：knob 要是这个模块认识的，档位
    只能是那几个，四档必须写全，每一格得是它的 knob 发得出的值。"""
    whole = {"knob": "reasoning_effort", "off": "none",
             "low": "low", "medium": "medium", "high": "high"}
    assert _table_problems(PRESETS) == []
    assert _table_problems({"good": {"base_url": "u", "models": {
        "m": {"protocol": "chat", "input": ["text", "pdf"], "effort": whole}}}}) == []
    bad = {"p": {"base_url": "u", "transportt": "chat", "models": {
        "m": {"protcol": "chat", "protocol": "grpc", "input": ["telepathy"],
              "thinkng": {},
              "effort": {"knob": "reasonig_effort", "off": False, "low": "never",
                         "mediun": "high", "high": "high"}}}}}
    joined = " ".join(_table_problems(bad))
    for named in ("transportt", "protcol", "protocol='grpc'", "input=['telepathy']",
                  "thinkng", "effort.knob='reasonig_effort'", "effort: ['mediun']",
                  "effort lacks ['medium']", "only 'off' may be 'never'",
                  "effort['off']: expected a word, got False"):
        assert named in joined, named
    switch = {"knob": "enable_thinking", "off": None, "low": True, "medium": 1, "high": True}
    assert _effort_problems(switch) == ["effort['medium']: expected true / false, got 1"]
    for broken in ("rows", 7, ["off"]):
        assert _effort_problems(broken) == ["effort"]
    assert _effort_problems(None) == []


def test_the_protocol_reaches_llmconfig_and_a_wrong_one_is_refused():
    """条目的 protocol 成为 LLMConfig.protocol：多协议网关上这个模型走的那条
    路径。拼错的值在构造时就报错。"""
    from lithe import LLMConfig

    cfg = LLMConfig(**apply_preset("opencode_go", model="gpt-6-luna", api_key="k"))
    assert cfg.protocol == "responses" and cfg.context_window == 1050000
    assert LLMConfig(model="m", base_url="u", api_key="k").protocol is None
    with pytest.raises(ValueError, match="protocol"):
        LLMConfig(model="m", base_url="u", api_key="k", protocol="grpc")


def test_the_opencode_go_rows_are_the_shapes_the_gateway_answered():
    """Go 的写法行只写 2026-12-10 实测被应答的形状：chat 路径上多数模型关闭思考
    就是 reasoning_effort: none（off 说成 none）；deepseek-v4.1-flash 和 longcat-2.5
    不认这个值，关的是 thinking.type；Messages 路径上关也是 thinking.type，要档位
    是 adaptive 模式，等级照常经 output_config.effort 传。"""
    off = apply_preset("opencode_go", model="deepseek-v4.1-flash", api_key="k",
                       reasoning_effort="off")
    assert off["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in off
    said = apply_preset("opencode_go", model="kimi-k3", api_key="k",
                        reasoning_effort="off")
    assert said["reasoning_effort"] == "none" and "extra_body" not in said
    low = apply_preset("opencode_go", model="claude-haiku-5-5", api_key="k",
                       reasoning_effort="low")
    assert low["extra_body"] == {"thinking": {"type": "adaptive"}}
    assert low["reasoning_effort"] == "low"
    # a level no row names is the host's word, passed as given
    assert "extra_body" not in apply_preset(
        "opencode_go", model="claude-haiku-5-5", api_key="k", reasoning_effort="minimal")


def test_every_opencode_go_entry_is_the_catalog_s_line_plus_what_was_asked():
    """Go 的条目是两张表读在一起：目录的一行（原生路径、上下文、输出上限、输入
    模态）就是条目的这四个字段，逐个模型对得上；核对过的行只多出写法表和文档
    方言，不多出别的。"""
    from lithe import LLMConfig
    from lithe.bundles.providers import _GO_CATALOG, _GO_CHECKED

    models = PRESETS["opencode_go"]["models"]
    assert sorted(models) == sorted(_GO_CATALOG)
    assert set(_GO_CHECKED) <= set(_GO_CATALOG)
    for model, (protocol, window, output, modalities) in _GO_CATALOG.items():
        entry = models[model]
        assert {k: entry[k] for k in ("protocol", "context_window", "max_tokens", "input")} == {
            "protocol": protocol, "context_window": window, "max_tokens": output,
            "input": modalities}, model
        assert not set(entry) - {"protocol", "context_window", "max_tokens", "input",
                                 "effort", "document_format"}, model
        assert not (set(entry) & {"effort", "document_format"}) - set(
            _GO_CHECKED.get(model) or {}), model
        # every entry is a runnable configuration
        cfg = LLMConfig(**apply_preset("opencode_go", model=model, api_key="k"))
        assert (cfg.protocol, cfg.context_window, cfg.max_tokens) == (protocol, window, output)
    assert len(models) >= 20


def test_the_output_limit_is_the_default_and_the_host_s_still_wins():
    """条目的 max_tokens 是目录的输出上限：宿主没设时发它，设了以宿主为准。"""
    for model in PRESETS["opencode_go"]["models"]:
        assert apply_preset("opencode_go", model=model, api_key="k")["max_tokens"], model
        assert apply_preset("opencode_go", model=model, api_key="k",
                            max_tokens=512)["max_tokens"] == 512, model


def test_the_off_cell_says_what_each_model_can_do():
    """off 一格三种状态，Go 的 26 个条目各占其一：实测关掉了的模型是一个值，按路径是两种
    写法；默认不思考的模型什么都不发；关不了的写 never，宿主要 off 时在配置期报错并点名
    模型——不再把宿主的词发给端点、由它的 400 来解释。"""
    models = PRESETS["opencode_go"]["models"]
    switched_off = {
        "claude-haiku-5-5", "qwen3.8-flash", "qwen3.8-max", "qwen3.7-plus", "qwen4-max",
        "gpt-5.6-luna", "gpt-6-luna", "deepseek-v4.1-flash", "deepseek-v4-pro",
        "glm-5.3", "glm-5.3-flash", "kimi-k3", "kimi-k3.1-pro", "mimo-v2.6-pro",
        "hy4", "hy4-flash", "step-5", "longcat-2.5", "gemini-4-argon",
    }
    thinks_only = {"glm-5.4", "minimax-m3.1-flash", "minimax-m4", "grok-4.7",
                   "subq-savant-1.4-free"}
    off_by_default = {"mimo-v2.6-flash", "minimax-m3"}

    def off_cell(model):
        return models[model]["effort"]["off"]

    assert {m for m in models if off_cell(m) not in (None, OFF_NEVER)} == switched_off
    assert {m for m in models if off_cell(m) == OFF_NEVER} == thinks_only
    assert {m for m in models if off_cell(m) is None} == off_by_default
    for model in switched_off:
        row = apply_preset("opencode_go", model=model, api_key="k", reasoning_effort="off")
        if models[model]["protocol"] == "messages" or model in (
                "deepseek-v4.1-flash", "longcat-2.5"):
            assert row["extra_body"]["thinking"] == {"type": "disabled"}, model
            assert "reasoning_effort" not in row, model
        else:
            assert row["reasoning_effort"] == "none", model
            assert "thinking" not in row.get("extra_body", {}), model
        assert "off" in effort_levels("opencode_go", model), model
    for model in off_by_default:
        quiet = apply_preset("opencode_go", model=model, api_key="k", reasoning_effort="off")
        assert not {"reasoning_effort", "extra_body"} & set(quiet), model
        assert "off" in effort_levels("opencode_go", model), model
    for model in thinks_only:
        with pytest.raises(ValueError, match=model):
            apply_preset("opencode_go", model=model, api_key="k", reasoning_effort="off")
        assert "off" not in effort_levels("opencode_go", model), model
    # every entry carries a table, so the three groups are the whole catalog
    assert switched_off | thinks_only | off_by_default == set(models)


def test_a_pdf_is_named_only_where_one_was_read():
    """文档方言只写在实测读过一页 PDF 的条目上；平台默认仍是 none——不是每个
    模型都收文档块（kimi-k3 是 400），Go 也没有 /files 上传。"""
    models = PRESETS["opencode_go"]["models"]
    assert {m for m in models if models[m].get("document_format")} == {
        "claude-haiku-5-5", "gpt-5.6-luna", "gpt-6-luna", "gemini-4-argon"}
    for model in models:
        assert apply_preset("opencode_go", model=model, api_key="k")[
            "document_format"] == models[model].get("document_format", "none"), model
    assert get_preset("opencode_go")["document_format"] == "none"


def test_an_input_the_endpoint_did_not_read_is_not_declared():
    """longcat-2.5：目录说收图像，四张纯色图都认错，条目里不替它声明图像。其余
    条目的模态照目录。"""
    models = PRESETS["opencode_go"]["models"]
    assert "image" not in models["longcat-2.5"]["input"]
    assert all("text" in entry["input"] for entry in models.values())


def test_the_catalog_reader_makes_the_table_s_lines():
    """`examples/opencode_catalog.py` 把目录条目读成表里的一行：原生路径、上下文、
    输出上限、输入模态（同类的 MIME 类型合成一个）；不是对话的、原生接口不在这三种
    协议上的不读。"""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "examples" / "opencode_catalog.py"
    spec = importlib.util.spec_from_file_location("opencode_catalog", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    item = {"id": "m", "type": "chat", "recommended_api": "chat-completions",
            "limit": {"context": 1000, "output": 50},
            "modalities": {"input": ["text", "image/png", "image/jpeg", "application/pdf",
                                     "audio/wav", "video/mp4"]}}
    line = ("chat", 1000, 50, ("text", "image", "pdf", "audio", "video"))
    assert module.catalog_line(item) == ("m", line)
    assert module.spelled(line) == '("chat", 1000, 50, ("text", "image", "pdf", "audio", "video"))'
    assert module.catalog_line({**item, "type": "embedding"}) is None
    assert module.catalog_line({**item, "recommended_api": "interactions"}) is None


def test_the_dashscope_entries_are_what_the_endpoint_was_asked():
    """百炼的条目是两张表读在一起：能应答 chat 的 88 个模型各一行（输出上限是端点自己
    说的，上下文有来源才写，图像只在读出来过时声明），核对过的是每个模型的 effort 表。端点
    只有 chat 一条路径，条目不写协议；只能思考的模型 off 写 never。"""
    from lithe.bundles.providers import _DASHSCOPE_BEIJING_CATALOG, _DASHSCOPE_BEIJING_CHECKED

    models = PRESETS["dashscope_beijing"]["models"]
    assert sorted(models) == sorted(_DASHSCOPE_BEIJING_CATALOG)
    assert set(_DASHSCOPE_BEIJING_CHECKED) <= set(models)
    assert len(models) >= 80
    for model, (window, output, modalities) in _DASHSCOPE_BEIJING_CATALOG.items():
        entry = models[model]
        assert "protocol" not in entry, model
        assert entry["input"] == modalities and "text" in modalities, model
        assert entry.get("context_window") == window, model
        assert entry.get("max_tokens") == output, model
    # off in the model's own word where it has it
    for model in ("qwen3.8-flash", "kimi-k3", "deepseek-v4.1-flash", "qwen4-max", "glm-5.2"):
        off = apply_preset("dashscope_beijing", model=model, api_key="k",
                           reasoning_effort="off")
        assert off["reasoning_effort"] == "none", model
        assert off["transport"] == "dashscope_beijing"
        assert off["max_tokens"] == _DASHSCOPE_BEIJING_CATALOG[model][1], model
    # off as the thinking object where the model has no ``none``
    off = apply_preset("dashscope_beijing", model="deepseek-v4-pro", api_key="k",
                       reasoning_effort="off")
    assert "reasoning_effort" not in off
    assert off["extra_body"] == {"thinking": {"type": "disabled"}}
    # thinking-only models: off is never — refused here, the model named
    for model in ("glm-5.3", "glm-5.4", "kimi-k2.7-code", "qwen3.8-2.4t-a95b",
                  "qwen3.7-max-preview", "qwen3.7-max-2026-05-17"):
        assert models[model]["effort"]["off"] == OFF_NEVER, model
        with pytest.raises(ValueError, match=model):
            apply_preset("dashscope_beijing", model=model, api_key="k",
                         reasoning_effort="off")
        assert "off" not in effort_levels("dashscope_beijing", model), model
    # glm-5.3 names low / high / max in its 400 and no medium
    said = apply_preset("dashscope_beijing", model="glm-5.3", api_key="k",
                        reasoning_effort="medium")
    assert said["reasoning_effort"] == "high"
    # qwen-plus thinks only when asked and reads no effort field
    for level in ("minimal", "low", "medium", "high", "xhigh", "max"):
        asked_for = apply_preset("dashscope_beijing", model="qwen-plus", api_key="k",
                                 reasoning_effort=level)
        assert "reasoning_effort" not in asked_for, level
        assert asked_for["extra_body"] == {"enable_thinking": True}, level
    plain = apply_preset("dashscope_beijing", model="qwen-plus", api_key="k")
    assert "extra_body" not in plain and plain["document_format"] == "none"
    assert effort_levels("dashscope_beijing", "qwen3.8-flash") == (
        "high", "low", "max", "medium", "minimal", "off", "xhigh")
    assert effort_levels("dashscope_beijing", "qwen3.5-27b") == (
        "high", "low", "medium", "minimal", "off", "xhigh")
    assert effort_levels("dashscope_beijing", "qwen-plus") == (
        "high", "low", "max", "medium", "minimal", "off", "xhigh")


def test_the_deepseek_entries_are_the_catalog_s_line_plus_what_was_asked():
    """DeepSeek 官方的条目是两张表读在一起：目录的两个模型各一行，上下文和输出上限都是
    目录说的（端点拒绝超限的 max_tokens 时说的也是这个数），输入模态取目录的
    input_modalities——文档里印着的样子（deepseek-flash 收图像，deepseek-v4-pro 不收），
    与 12-10 在线核对的目录一致，没有给模型发过图像；核对过的只有 off 一档，是模型
    自己的 reasoning_effort: none。
    端点只有 chat 一条路径，条目不写协议，也不声明文档方言（文档走 Files API 加
    file_id，内核没有对应的方言）。"""
    from lithe import LLMConfig
    from lithe.bundles.providers import _DEEPSEEK_CATALOG, _DEEPSEEK_CHECKED

    models = PRESETS["deepseek"]["models"]
    assert sorted(models) == sorted(_DEEPSEEK_CATALOG) == ["deepseek-flash", "deepseek-v4-pro"]
    assert set(_DEEPSEEK_CHECKED) == set(models)
    assert {model: modalities for model, (_, _, modalities) in _DEEPSEEK_CATALOG.items()} == {
        "deepseek-flash": ("text", "image"), "deepseek-v4-pro": ("text",)}
    for model, (window, output, modalities) in _DEEPSEEK_CATALOG.items():
        entry = models[model]
        assert not set(entry) - {"context_window", "max_tokens", "input", "effort"}, model
        assert entry["input"] == modalities and "text" in modalities, model
        assert "protocol" not in entry and "document_format" not in entry, model
        cfg = LLMConfig(**apply_preset("deepseek", model=model, api_key="k"))
        assert (cfg.context_window, cfg.max_tokens) == (window, output), model
        assert cfg.document_format == "none", model
        # the output limit is inside the range the endpoint takes: [1, 393216]
        assert 0 < output <= 393216, model
        # the entry's limit is a default: the host's own still wins
        assert apply_preset("deepseek", model=model, api_key="k",
                            max_tokens=512)["max_tokens"] == 512, model
    for model in models:
        off = apply_preset("deepseek", model=model, api_key="k", reasoning_effort="off")
        assert off["reasoning_effort"] == "none" and "extra_body" not in off, model
        assert off["max_tokens"] == 393216, model
        assert effort_levels("deepseek", model) == ("high", "low", "max", "medium", "off"), model
    # the documentation's four values: the tier between asks for the model's high
    said = apply_preset("deepseek", model="deepseek-flash", api_key="k", reasoning_effort="medium")
    assert said["reasoning_effort"] == "high"
    # a level the table does not name is the host's word, passed as given
    assert apply_preset("deepseek", model="deepseek-flash", api_key="k",
                        reasoning_effort="xhigh")["reasoning_effort"] == "xhigh"
    # the preset still names the fallback frontend: pointing it at its own
    # frontend is another decision
    assert get_preset("deepseek")["transport"] == "chat"
    # an id the endpoint answers with deepseek-flash has no entry: the host's
    # word goes as given, and the endpoint's own 422 names what it takes
    alias = apply_preset("deepseek", model="deepseek-chat", api_key="k", reasoning_effort="off")
    assert not {"context_window", "max_tokens"} & set(alias)
    assert alias["reasoning_effort"] == "off"
    notes = PRESETS["deepseek"]["notes"]
    assert "393216" in notes and "input_modalities" in notes and "没有给模型发过图像" in notes


def test_the_moonshot_cn_entries_are_the_catalog_s_line_plus_what_was_asked():
    """Kimi 开放平台（中国大陆）的条目是两张表读在一起：目录的五个模型各一行，上下文长度
    取目录；输出上限不写（端点自己不说上限：默认 131072、不校验，设小了会被思考用完）；
    输入模态取文档——五个模型都收文本、图像、视频，与 12-10 在线核对的目录旗标
    （supports_image_in / supports_video_in）一致，没有给模型发过图像。
    effort 表四档写全：off 一格只写在关得掉的三个模型上，是模型自己的 reasoning_effort: none；
    K3 两个目录给 low/high/max、没有 medium，medium 要的是 high；kimi-k2.7-code 两个关不掉，
    off 写 never。"""
    from lithe import LLMConfig
    from lithe.bundles.providers import _MOONSHOT_CN_CATALOG, _MOONSHOT_CN_CHECKED

    models = PRESETS["moonshot_cn"]["models"]
    assert sorted(models) == sorted(_MOONSHOT_CN_CATALOG)
    assert set(_MOONSHOT_CN_CHECKED) <= set(models)
    assert {model: (window, output) for model, (window, output, _) in _MOONSHOT_CN_CATALOG.items()} == {
        "kimi-k3": (1048576, None), "kimi-k3.1-pro": (1048576, None),
        "kimi-k2.6": (262144, None), "kimi-k2.7-code": (262144, None),
        "kimi-k2.7-code-highspeed": (262144, None)}
    for model, (window, output, modalities) in _MOONSHOT_CN_CATALOG.items():
        entry = models[model]
        assert not set(entry) - {"context_window", "input", "effort"}, model
        assert entry["input"] == modalities == ("text", "image", "video"), model
        assert "protocol" not in entry and "document_format" not in entry, model
        cfg = LLMConfig(**apply_preset("moonshot_cn", model=model, api_key="k"))
        assert (cfg.context_window, cfg.max_tokens) == (window, output), model
        assert cfg.max_tokens is None and cfg.transport == "moonshot_cn", model
        assert cfg.document_format == "none", model
    switched_off = {"kimi-k3", "kimi-k3.1-pro", "kimi-k2.6"}
    assert {m for m in models if models[m]["effort"]["off"] == "none"} == switched_off
    for model in switched_off:
        off = apply_preset("moonshot_cn", model=model, api_key="k", reasoning_effort="off")
        assert off["reasoning_effort"] == "none" and "extra_body" not in off, model
        assert "max_tokens" not in off, model
    # the K3 pair names low / high / max and no medium: the tier between asks for high
    assert effort_levels("moonshot_cn", "kimi-k3") == ("high", "low", "max", "medium", "off")
    assert effort_levels("moonshot_cn", "kimi-k3.1-pro") == ("high", "low", "max", "medium", "off")
    # kimi-k2.6 takes the field for its none alone: every level sends nothing
    assert effort_levels("moonshot_cn", "kimi-k2.6") == ("off",)
    for model in ("kimi-k2.7-code", "kimi-k2.7-code-highspeed"):
        assert models[model]["effort"]["off"] == OFF_NEVER, model
        with pytest.raises(ValueError, match=model):
            apply_preset("moonshot_cn", model=model, api_key="k", reasoning_effort="off")
    # the older preset is the same endpoint under the generic chat frontend:
    # the platform's table is true of it too, and it carries the same one
    assert sorted(PRESETS["moonshot"]["models"]) == sorted(_MOONSHOT_CN_CATALOG)
    assert PRESETS["moonshot"]["transport"] == "chat"
    assert "262144" in PRESETS["moonshot_cn"]["notes"]
    # the modalities say where they come from: no model was sent an image
    assert "没有给模型发过图像" in PRESETS["moonshot_cn"]["notes"]


def test_the_shared_rows_are_never_written_through():
    """写法表的行是几张表共用的对象：宿主的覆盖改不到它，预设表读前读后一个样。"""
    before = copy.deepcopy(PRESETS)
    kwargs = apply_preset("opencode_go", model="qwen3.8-flash", api_key="k",
                          reasoning_effort="low",
                          extra_body={"thinking": {"type": "enabled"}})
    assert kwargs["extra_body"]["thinking"] == {"type": "enabled"}
    kwargs["extra_body"]["thinking"]["budget_tokens"] = 1
    again = apply_preset("opencode_go", model="qwen3.8-flash", api_key="k",
                         reasoning_effort="low")
    assert again["extra_body"] == {"thinking": {"type": "adaptive"}}
    assert PRESETS == before


def test_effort_levels_names_what_a_host_may_ask_for(demo):
    """宿主问"这个模型能要哪几档"：effort 表里有东西可发的档位。四档写全之后，选择器
    照它列出的不再只剩 off。关不掉的模型没有 off；除 off 外各档什么都不发的模型也只有
    off。没有条目也没有族规则的模型是空的，它接受什么由端点自己说。"""
    assert effort_levels(demo, "m-fixed") == ("high", "low", "medium", "off")
    assert effort_levels("opencode_go", "deepseek-v4.1-flash") == ("high", "low", "medium", "off")
    assert effort_levels("opencode_go", "claude-haiku-5-5") == (
        "high", "low", "max", "medium", "off", "xhigh")
    # thinks only when asked: every level, and off by sending nothing
    assert effort_levels("opencode_go", "minimax-m3") == (
        "high", "low", "max", "medium", "off", "xhigh")
    # levels taken as the kernel spells them, and no way found to switch off
    assert effort_levels("opencode_go", "glm-5.4") == ("high", "low", "medium")
    assert effort_levels("opencode_go", "a-model-no-entry-names") == ()
    # switched off by the thinking object alone, and no level to ask for
    assert effort_levels("zai", "glm-4.6") == ("off",)
    # a family the preset gives an adaptive-only table, thinking off until asked
    assert effort_levels("anthropic", "claude-sonnet-5-20260115") == (
        "high", "low", "max", "medium", "off", "xhigh")
    # a manual-budget model: the kernel's words, and off by sending nothing
    assert effort_levels("anthropic", "claude-3-5-haiku-20241022") == ("high", "low", "medium", "off")
    with pytest.raises(ValueError, match="openai"):
        effort_levels("nonexistent", "m")


def test_every_effort_table_is_one_layer_and_names_all_four_tiers():
    """单层表：每个条目一个 knob 加四档各一格，off/low/medium/high 必须写全，多出来的档位
    只能是平台带的那几个；一格是一个值——词、开关，或 None（不发明文）。"""
    assert EFFORT_TIERS == ("off", "low", "medium", "high")
    assert EFFORT_KNOBS == ("reasoning_effort", "reasoning", "adaptive", "thinking",
                            "enable_thinking")
    tables = [entry["effort"] for preset in PRESETS.values()
              for entry in (preset.get("models") or {}).values() if "effort" in entry]
    assert len(tables) >= 90
    for table in tables:
        assert table["knob"] in EFFORT_KNOBS
        assert set(EFFORT_TIERS) <= set(table) <= {"knob", *EFFORT_TIERS, "minimal", "xhigh", "max"}
        assert all(cell is None or isinstance(cell, (str, bool))
                   for tier, cell in table.items() if tier != "knob")
    # no entry still carries the field dicts the rows used to be
    assert not any("thinking" in entry for preset in PRESETS.values()
                   for entry in (preset.get("models") or {}).values())


def test_each_knob_writes_its_cells_as_llmconfig_fields():
    """五种 knob 各是一种实测过的写法：apply_preset 把格子里的值经它写成 LLMConfig 现有的
    字段，传输层不用知道条目。None 一律是不发明文。"""
    word = {"reasoning_effort": "x"}
    assert _effort_fields("reasoning_effort", "high", "x") == word
    assert _effort_fields("reasoning", "high", "x") == {
        "reasoning_effort": None, "extra_body": {"reasoning": {"effort": "x"}}}
    assert _effort_fields("reasoning", "off", "none") == {
        "reasoning_effort": None, "extra_body": {"reasoning": {"effort": "none"}}}
    assert _effort_fields("adaptive", "high", "x") == {
        "reasoning_effort": "x", "extra_body": {"thinking": {"type": "adaptive"}}}
    off = {"reasoning_effort": None, "extra_body": {"thinking": {"type": "disabled"}}}
    assert _effort_fields("adaptive", "off", "disabled") == off
    assert _effort_fields("thinking", "off", "disabled") == off
    assert _effort_fields("thinking", "high", "x") == word
    assert _effort_fields("enable_thinking", "high", True) == {
        "reasoning_effort": None, "extra_body": {"enable_thinking": True}}
    assert _effort_fields("enable_thinking", "off", False) == {
        "reasoning_effort": None, "extra_body": {"enable_thinking": False}}
    for knob in EFFORT_KNOBS:
        assert _effort_fields(knob, "off", None) == _effort_fields(knob, "low", None) == {
            "reasoning_effort": None}


def test_a_host_s_own_preset_is_one_flat_table_per_model():
    """宿主自己写的预设（比如一个中转）同样只用平表：knob 选 reasoning，档位是要的词，
    off 是模型自己的词；换一条路由就是表里的另一个条目。"""
    PRESETS["relay"] = {
        "base_url": "https://relay.example/api/v1", "transport": "chat",
        "models": {"m-relay": {"effort": {"knob": "reasoning", "off": "none",
                                          "low": "low", "medium": "medium", "high": "high"}}},
    }
    try:
        for tier, said in (("off", "none"), ("low", "low"), ("medium", "medium"),
                           ("high", "high")):
            kwargs = apply_preset("relay", model="m-relay", api_key="k", reasoning_effort=tier)
            assert kwargs["extra_body"] == {"reasoning": {"effort": said}}, tier
            assert "reasoning_effort" not in kwargs, tier
        assert effort_levels("relay", "m-relay") == ("high", "low", "medium", "off")
    finally:
        del PRESETS["relay"]


def test_every_model_has_a_table_but_the_six_no_source_describes():
    """补齐之后：每个预设的每个模型都有档位表，没有条目的预设也有一张族表或平台表。
    唯独百炼的六个模型没有——文档对它们的思考模式一字未说（OCR、文档、意图、
    对话分析），没有来源就不写；这张清单把它们钉住，新条目不能悄悄没有表。"""
    unnamed = {"qwen-doc-turbo", "qwen-vl-ocr", "qwen-vl-ocr-2025-11-20", "qwen3.5-ocr",
               "tongyi-intent-detect-v3", "tongyi-xiaomi-analysis-flash"}
    for name, preset in PRESETS.items():
        models = preset.get("models") or {}
        lacking = {model for model, entry in models.items() if "effort" not in entry}
        assert lacking == (unnamed if name in ("dashscope_beijing", "qwen") else set()), name
        if not models:
            # a platform with no model table gives one by family or as a whole
            assert "effort_by_family" in preset or "effort" in preset, name
    # the older presets are the same endpoints as their vendor frontends' presets
    assert PRESETS["qwen"]["models"] == PRESETS["dashscope_beijing"]["models"]
    assert PRESETS["moonshot"]["models"] == PRESETS["moonshot_cn"]["models"]
    assert _table_problems(PRESETS) == []


def test_the_tables_read_of_documentations_say_what_they_say():
    """2026-12-16 读文档补的表（没有向端点问过）。智谱：5.4 与 5.3 系只认 low/high/max、
    关不掉；glm-5.2 的 low 和 medium 都要 high；更早的只靠 thinking 对象关。OpenAI：
    luna 与 sol 一系 none 到 max；astra 一系没有 none、拒绝的写 never。OpenRouter：一张
    平台表，没有条目的模型也按它说话。"""
    # Zhipu
    for model in ("glm-5.4", "glm-5.3", "glm-5.3-flash", "glm-5.3-flashx"):
        assert effort_levels("zai", model) == ("high", "low", "max", "medium"), model
        medium = apply_preset("zai", model=model, api_key="k", reasoning_effort="medium")
        assert medium["reasoning_effort"] == "high" and "extra_body" not in medium, model
        with pytest.raises(ValueError, match=model):
            apply_preset("zai", model=model, api_key="k", reasoning_effort="off")
    for tier, said in (("off", "none"), ("low", "high"), ("medium", "high"), ("high", "high"),
                       ("xhigh", "max"), ("max", "max"), ("minimal", "minimal")):
        asked = apply_preset("zai", model="glm-5.2", api_key="k", reasoning_effort=tier)
        assert asked["reasoning_effort"] == said and "extra_body" not in asked, tier
    for model in ("glm-5.1", "glm-5", "glm-4.7", "glm-4.6", "glm-4.6v", "glm-4.5", "glm-4.5-flash"):
        off = apply_preset("zai", model=model, api_key="k", reasoning_effort="off")
        assert off["extra_body"] == {"thinking": {"type": "disabled"}} and (
            "reasoning_effort" not in off), model
        for tier in ("low", "medium", "high"):
            quiet = apply_preset("zai", model=model, api_key="k", reasoning_effort=tier)
            assert not {"reasoning_effort", "extra_body"} & set(quiet), (model, tier)
    # OpenAI
    for model in ("gpt-6.1-terra", "gpt-6-luna", "gpt-5.6-sol", "gpt-5.6", "gpt-5.6-luna"):
        assert effort_levels("openai", model) == ("high", "low", "max", "medium", "off", "xhigh"), model
        assert apply_preset("openai", model=model, api_key="k",
                            reasoning_effort="off")["reasoning_effort"] == "none", model
    for model in ("gpt-5.5", "gpt-5.4-mini"):
        assert effort_levels("openai", model) == ("high", "low", "medium", "off", "xhigh"), model
    for model in ("gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6-astra", "gpt-6.1-sol"):
        with pytest.raises(ValueError, match=model):
            apply_preset("openai", model=model, api_key="k", reasoning_effort="off")
    assert "max" in effort_levels("openai", "gpt-6.2-sol")
    assert effort_levels("openai", "gpt-6.2-astra") == ("high", "low", "medium")
    # no limit was written for an OpenAI or Zhipu model, and an unknown one keeps nothing
    for provider, model in (("openai", "gpt-6-luna"), ("openai", "gpt-5.1"),
                            ("zai", "glm-4-flash-250414")):
        plain = apply_preset(provider, model=model, api_key="k")
        assert not {"context_window", "max_tokens", "extra_body"} & set(plain), model
    assert effort_levels("openai", "gpt-5.1") == ()
    # OpenRouter: one vocabulary for every model, entry or none
    for model in ("anthropic/claude-haiku-5.5", "openai/gpt-6-luna", "a-model-no-entry-names"):
        assert effort_levels("openrouter", model) == (
            "high", "low", "max", "medium", "minimal", "off", "xhigh"), model
        for tier, said in (("off", "none"), ("low", "low"), ("max", "max")):
            asked = apply_preset("openrouter", model=model, api_key="k", reasoning_effort=tier)
            assert asked["extra_body"] == {"reasoning": {"effort": said}}, (model, tier)
            assert "reasoning_effort" not in asked, (model, tier)
    assert "extra_body" not in apply_preset("openrouter", model="openai/gpt-6-luna", api_key="k")


def test_the_dashscope_tables_read_of_the_documentation():
    """百炼 2026-12-16 补的 25 个条目：读 reasoning_effort 的三个默认不思考；混合思考的
    四个各档都要 enable_thinking；不思考的十七个各档什么都不发；蒸馏的 r1 只能思考。
    问过端点的十个补上了 minimal/xhigh/max。"""
    for model in ("kimi-k2.5", "kimi-k2.6", "qwen3-vl-plus"):
        assert effort_levels("dashscope_beijing", model) == (
            "high", "low", "max", "medium", "minimal", "off", "xhigh"), model
        off = apply_preset("dashscope_beijing", model=model, api_key="k", reasoning_effort="off")
        assert not {"reasoning_effort", "extra_body"} & set(off), model
        high = apply_preset("dashscope_beijing", model=model, api_key="k", reasoning_effort="high")
        assert high["reasoning_effort"] == "high" and "extra_body" not in high, model
    for model in ("qwen3-omni-flash", "gui-plus-2026-02-26", "qwen3-coder-flash",
                  "qwen3-coder-flash-2025-07-28"):
        off = apply_preset("dashscope_beijing", model=model, api_key="k", reasoning_effort="off")
        assert not {"reasoning_effort", "extra_body"} & set(off), model
        for tier in ("low", "medium", "high", "max"):
            asked = apply_preset("dashscope_beijing", model=model, api_key="k", reasoning_effort=tier)
            assert asked["extra_body"] == {"enable_thinking": True}, (model, tier)
            assert "reasoning_effort" not in asked, (model, tier)
    no_thinking = {"gui-plus", "qwen-long", "qwen-max", "qwen-max-longcontext", "qwen-mt-flash",
                   "qwen-mt-lite", "qwen-mt-plus", "qwen-plus-2025-01-25", "qwen-plus-2025-04-28",
                   "qwen-plus-2025-11-05", "qwen-plus-character", "qwen-flash-character",
                   "qwen-flash-character-2026-02-26", "qwen3.5-omni-flash",
                   "qwen3.5-omni-flash-2026-03-15", "qwen3.5-omni-plus",
                   "qwen3.5-omni-plus-2026-03-15"}
    for model in no_thinking:
        assert effort_levels("dashscope_beijing", model) == ("off",), model
        for tier in ("off", "low", "medium", "high"):
            quiet = apply_preset("dashscope_beijing", model=model, api_key="k", reasoning_effort=tier)
            assert not {"reasoning_effort", "extra_body"} & set(quiet), (model, tier)
    assert effort_levels("dashscope_beijing", "deepseek-r1-distill-qwen-1.5b") == ()
    with pytest.raises(ValueError, match="deepseek-r1"):
        apply_preset("dashscope_beijing", model="deepseek-r1-distill-qwen-1.5b", api_key="k",
                     reasoning_effort="off")
    # the catalog's limits ride along as for any entry
    assert apply_preset("dashscope_beijing", model="qwen-max", api_key="k")["max_tokens"] == 8192


def test_the_nanogpt_entries_are_the_catalog_s_line_plus_its_efforts():
    """nanogpt：条目读自 2026-12-26 的公开目录，同日经内核在线核对（20 个条目都应答，Luna、
    Helium 逐档问过）；没有厂商前端，走通用 chat 前端。只收 GPT-6 系 15 个和 Gemini 4 系
    5 个，ID 照目录带厂商前缀；上下文长度和输入模态是目录的，输出上限不写（只单独问过
    两次，理由在预设的 notes）。档位是目录的 supported_efforts：off 只在列了 none 的 GPT-6
    Luna、Sol、6.1 Terra 上是 none，其余写 never；目录没列的档位不写。"""
    assert get_preset("nanogpt") == {
        "base_url": "https://api.nano-gpt.com/api/v1", "transport": "chat",
        "document_format": "none"}
    models = PRESETS["nanogpt"]["models"]
    switchable = {"openai/gpt-6-luna", "openai/gpt-6-sol", "openai/gpt-6.1-terra"}
    gpt6 = {"openai/gpt-6-astra", "openai/gpt-6-astra-pro", "openai/gpt-6-luna",
            "openai/gpt-6-luna-pro", "openai/gpt-6-sol", "openai/gpt-6-sol-pro",
            "openai/gpt-6.1-terra", "openai/gpt-6.1-terra-pro", "openai/gpt-6.1-sol",
            "openai/gpt-6.1-sol-pro", "openai/gpt-6.2-astra", "openai/gpt-6.2-astra-pro",
            "openai/gpt-6.2-sol", "openai/gpt-6.2-sol-pro", "openai/gpt-6.3-astra"}
    gemini = {"google/gemini-4-argon", "google/gemini-4-carbon", "google/gemini-4-helium",
              "google/gemini-4-hydrogen", "google/gemini-4-neon"}
    assert set(models) == gpt6 | gemini
    narrow = {"openai/gpt-6.2-astra", "openai/gpt-6.2-astra-pro", "openai/gpt-6.2-sol",
              "openai/gpt-6.2-sol-pro", "openai/gpt-6.3-astra"}
    for model, entry in models.items():
        window = (922000 if model in narrow else 983040 if model == "google/gemini-4-neon"
                  else 1048576 if model in gemini else 1050000)
        assert entry["context_window"] == window, model
        assert entry["input"] == (("text", "image") if model in gpt6
                                  or model == "google/gemini-4-neon"
                                  else ("text", "image", "video", "audio")), model
        assert not {"max_tokens", "protocol", "document_format", "extra_body"} & set(entry), model
    # the efforts are the catalog's: none to max where the model can be switched off
    for model in switchable:
        assert effort_levels("nanogpt", model) == ("high", "low", "max", "medium", "off", "xhigh"), model
        off = apply_preset("nanogpt", model=model, api_key="k", reasoning_effort="off")
        assert off["reasoning_effort"] == "none" and "extra_body" not in off, model
        assert "minimal" not in models[model]["effort"], model
    for model in gpt6 - switchable:
        assert effort_levels("nanogpt", model) == ("high", "low", "max", "medium", "xhigh"), model
        with pytest.raises(ValueError, match=model):
            apply_preset("nanogpt", model=model, api_key="k", reasoning_effort="off")
    for model, levels in (("google/gemini-4-argon", ("high", "low", "medium")),
                          ("google/gemini-4-carbon", ("high", "low", "medium")),
                          ("google/gemini-4-helium", ("high", "low", "medium", "minimal", "xhigh")),
                          ("google/gemini-4-hydrogen", ("high", "low", "medium", "xhigh")),
                          ("google/gemini-4-neon", ("high", "low", "medium", "xhigh"))):
        assert effort_levels("nanogpt", model) == levels, model
        with pytest.raises(ValueError, match=model):
            apply_preset("nanogpt", model=model, api_key="k", reasoning_effort="off")
        high = apply_preset("nanogpt", model=model, api_key="k", reasoning_effort="high")
        assert high["reasoning_effort"] == "high" and "extra_body" not in high, model
    # an id the catalog does not list keeps nothing, and the host's word still wins
    assert effort_levels("nanogpt", "gpt-6-luna") == ()
    bare = apply_preset("nanogpt", model="gpt-6-luna", api_key="k")
    assert not {"context_window", "max_tokens", "reasoning_effort", "extra_body"} & set(bare)
    capped = apply_preset("nanogpt", model="openai/gpt-6-luna", api_key="k", max_tokens=32768)
    assert capped["max_tokens"] == 32768 and capped["context_window"] == 1050000


def test_a_platform_or_family_table_is_held_to_what_a_table_must_be():
    """平台表和族表在注册时就按别的档位表核对：四档写全、knob 是认识的、族是
    (family, table) 对。"""
    base = {"base_url": "https://relay.example/v1", "transport": "chat"}
    whole = {"knob": "reasoning_effort", "off": None, "low": "low",
             "medium": "medium", "high": "high"}
    assert _table_problems({"p": {**base, "effort": {"knob": "reasoning", "off": "none"}}})
    assert _table_problems({"p": {**base, "effort": "low"}})
    assert _table_problems({"p": {**base, "effort": {
        "knob": "reasoning", "off": "none", "low": "low", "medium": "medium", "high": "high"}}}) == []
    assert _table_problems({"p": {**base, "effort_by_family": ("claude", whole)}})
    assert _table_problems({"p": {**base, "effort_by_family": {"claude": whole}}})
    assert _table_problems({"p": {**base, "effort_by_family": (("", whole),)}})
    assert _table_problems({"p": {**base, "effort_by_family": (("claude", {"knob": "adaptive"}),)}})
    assert _table_problems({"p": {**base, "effort_by_family": (("claude", whole),)}}) == []
