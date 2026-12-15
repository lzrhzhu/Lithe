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
                     "qwen", "moonshot", "kimi_code_cn"):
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
    # ``off`` on the endpoint's own table: nothing is sent, and nothing is asked
    off = apply_preset("anthropic", model="claude-sonnet-5", api_key="k", reasoning_effort="off")
    assert off.get("extra_body") is None and "reasoning_effort" not in off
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
    assert effort_levels("dashscope_beijing", "qwen3.8-flash") == ("high", "low", "medium", "off")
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
        assert effort_levels("deepseek", model) == ("high", "low", "medium", "off"), model
    # a level no row names is the host's word, passed as given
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
    # the older preset is not this platform's table: an entry is never shared
    assert "models" not in PRESETS["moonshot"]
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
    assert effort_levels("zai", "glm-4.6") == ()
    # a family the preset lists as taking the adaptive mode only: that mode's levels
    assert effort_levels("anthropic", "claude-sonnet-5-20260115") == (
        "high", "low", "max", "medium", "off", "xhigh")
    assert effort_levels("anthropic", "claude-3-5-haiku-20241022") == ()  # a manual-budget model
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
