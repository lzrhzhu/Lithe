"""Anthropic's per-family limits and effort tables, and the ``anthropic``
preset."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import OFF_NEVER, _EFFORT_DEFAULT_OFF, _ADAPTIVE


# Anthropic's per-model output ceilings. The Messages transport defaults
# ``max_tokens`` to 4096 — the only value every model the endpoint ever
# served accepts — which cuts a 300-line ``write_file`` off mid-JSON. Each
# entry is the family's documented maximum, or the floor across its
# sub-versions where they differ (``claude-opus-4``: 4 and 4.1 cap at 32k,
# later 4.x higher), so no member can reject it. Matched as a substring of
# the model id (Bedrock / Vertex ids carry the family name too), longest
# family first; a model outside the table keeps the transport floor.
_ANTHROPIC_MAX_TOKENS: tuple[tuple[str, int], ...] = (
    ("claude-fable-5", 128000), ("claude-opus-5", 128000),
    ("claude-sonnet-5", 128000),
    ("claude-haiku-4-5", 64000),
    ("claude-opus-4", 32000), ("claude-sonnet-4", 32000),
    ("claude-3-7-sonnet", 64000),
    ("claude-3-5-sonnet", 8192), ("claude-3-5-haiku", 8192),
)

# Anthropic's context windows, same matching rules. Declaring one is what
# switches the kernel's mid-run trimming from a character guess to the
# token-calibrated budget (window × threshold × measured chars/token) and
# makes context fullness reportable; without a table every Claude profile
# ran with none. A 5-series model behind a gateway that has not enabled the
# 1M window still recovers: the kernel trims and retries on the rejection.
_ANTHROPIC_CONTEXT_WINDOW: tuple[tuple[str, int], ...] = (
    ("claude-fable-5", 1000000), ("claude-opus-5", 1000000),
    ("claude-sonnet-5", 1000000),
    ("claude", 200000),  # every generation since Claude 2.1
)


# Anthropic's effort table per model family, read of the documentation on
# 2026-12-16 and asked of no endpoint: three ways a Claude model thinks.
# - Claude 5 and later, and Mythos Preview: thinking is on by default and
#   adaptive is the only mode (a manual budget is a 400). Fable 5, Mythos 5,
#   Opus 5.5, Sonnet 5.5 and Mythos Preview reject ``thinking.type:
#   disabled`` — thinking cannot be turned off on them; Opus 5, Sonnet 5 and
#   Haiku 5.5 take it (a 400 beside effort ``xhigh`` or ``max``, so ``off``
#   is sent alone). The levels are low / medium / high / xhigh / max.
# - Opus 4.8, 4.7, 4.6 and Sonnet 4.6: adaptive only, and thinking is off
#   until a tier is asked for. (4.6 lists no ``xhigh``; the cell stays as
#   it was, the kernel's word sent as given.)
# - Opus 4.5, Sonnet 4.5, Haiku 4.5 and the earlier models that support
#   thinking at all (4.1, 4, Sonnet 4, 3.7 Sonnet, 3.5): the manual budget
#   is the only mode and thinking is off until asked; the transport maps a
#   level onto a budget, so the cells are the kernel's words and ``off``
#   sends nothing.
# Matched as a substring of the model id, longest family first; a model
# outside the table keeps nothing.
_ANTHROPIC_EFFORT_BY_FAMILY: tuple[tuple[str, dict[str, Any]], ...] = (
    ("claude-opus-5-5", {**_ADAPTIVE, "off": OFF_NEVER}),
    ("claude-sonnet-5-5", {**_ADAPTIVE, "off": OFF_NEVER}),
    ("claude-fable-5", {**_ADAPTIVE, "off": OFF_NEVER}),
    ("claude-mythos-5", {**_ADAPTIVE, "off": OFF_NEVER}),
    ("claude-mythos-preview", {**_ADAPTIVE, "off": OFF_NEVER}),
    ("claude-opus-5", _ADAPTIVE),
    ("claude-sonnet-5", _ADAPTIVE),
    ("claude-haiku-5", _ADAPTIVE),
    ("claude-opus-4-8", {**_ADAPTIVE, "off": None}),
    ("claude-opus-4-7", {**_ADAPTIVE, "off": None}),
    ("claude-opus-4-6", {**_ADAPTIVE, "off": None}),
    ("claude-sonnet-4-6", {**_ADAPTIVE, "off": None}),
    ("claude-opus-4-5", _EFFORT_DEFAULT_OFF),
    ("claude-opus-4-1", _EFFORT_DEFAULT_OFF),
    ("claude-opus-4-2025", _EFFORT_DEFAULT_OFF),
    ("claude-sonnet-4-5", _EFFORT_DEFAULT_OFF),
    ("claude-sonnet-4-2025", _EFFORT_DEFAULT_OFF),
    ("claude-haiku-4-5", _EFFORT_DEFAULT_OFF),
    ("claude-3-7-sonnet", _EFFORT_DEFAULT_OFF),
    ("claude-3-5-sonnet", _EFFORT_DEFAULT_OFF),
    ("claude-3-5-haiku", _EFFORT_DEFAULT_OFF),
)


ANTHROPIC = {
    "base_url": "https://api.anthropic.com/v1",
    "transport": "messages",
    "document_format": "none",
    "notes": "Anthropic 官方端点，messages transport（内核拼接 /messages，"
             "x-api-key 认证）。max_tokens 协议必填：未设置时按模型族补"
             "默认值（opus-4/sonnet-4 系 32000，3.7 sonnet 与 4.5 haiku "
             "64000，5 系 128000，3.5 系 8192），表外模型用传输层下限 4096；"
             "超出所用模型上限时端点会 400 并说明上限，在档案里设 max_tokens 即可。"
             "推理强度 reasoning_effort 选档位，档位表按模型族给（读自 "
             "2026-12-16 的官方文档，没有向端点问过）。opus-4.5、sonnet-4.5、"
             "haiku-4-5 及更早支持思考的模型只有手动预算一种模式、默认不思考，"
             "low/medium/high 由传输层译成 2k/8k/16k 的 budget_tokens（minimal "
             "不开启），off 什么都不发；opus-4.6、sonnet-4.6、opus-4.7/4.8 只走 "
             "adaptive 模式、默认不思考，要档位时预设写 thinking.type: adaptive，"
             "等级经 output_config.effort 传（4.6 的文档没列 xhigh，表里照旧有）；"
             "Claude 5 及之后的模型（opus-5、opus-5-5、sonnet-5、sonnet-5-5、"
             "haiku-5、fable-5 系、mythos-5 系、mythos-preview）默认就在思考、"
             "只走 adaptive 模式，档位 low/medium/high/xhigh/max（opus-5-5 与 "
             "haiku-5-5 默认 medium，其余默认 high）；opus-5、sonnet-5、haiku-5-5 "
             "的 off 是 thinking.type: disabled（带 xhigh/max 时是 400，所以单独"
             "发），fable/mythos 5 系、opus-5-5、sonnet-5-5、mythos-preview 关"
             "不掉，off 写 never；需精确预算经 extra_body 设 thinking 对象"
             "（与 reasoning_effort 二选一）。开启思考时 temperature 自动省略；"
             "Fable/Mythos 5、Opus 4.7/4.8、Sonnet 5 在每个请求上都拒绝非默认 "
             "temperature/top_p/top_k，内核会去掉后重试并记住。"
             "上下文窗口同样按模型族补默认（5 系 1M，其余 200k），"
             "有了它内核的中途裁剪按 token 校准、用量事件带上下文占用比；"
             "档案里显式设 context_window 可覆盖。"
             "Bedrock/Vertex 网关或自建代理改 base_url 即可。图像输入"
             "支持 data:/https: URL。",
    "max_tokens_by_model": _ANTHROPIC_MAX_TOKENS,
    "context_window_by_model": _ANTHROPIC_CONTEXT_WINDOW,
    "effort_by_family": _ANTHROPIC_EFFORT_BY_FAMILY,
    }
