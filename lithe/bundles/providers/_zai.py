"""Zhipu's GLM models on BigModel and the ``zai`` preset."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import OFF_NEVER, _LOW_HIGH_MAX, _SWITCH_ALONE


# Zhipu's GLM models on BigModel, read of the documentation on 2026-12-16
# (docs.bigmodel.cn: the deep-thinking guide, the thinking-mode page, the
# model overview, the chat-completions reference and the pages of glm-5.4,
# 5.3, 5.3-flash and 5.2) and asked of no endpoint. Every model from
# GLM-4.5 on thinks by default. An entry carries its effort table alone:
# the overview states its limits as 1M / 200K / 128K, which name no count.
# - glm-5.4, glm-5.3, glm-5.3-flash and glm-5.3-flashx think always —
#   ``thinking.type: disabled`` is an error — and take ``reasoning_effort``
#   of low / high / max alone (the default max), every other value an
#   error. The tier between asks for ``high``: the fold is the platform's
#   own, written in the same guide for its Coding Plan.
# - glm-5.2 is switched off by ``reasoning_effort: none`` and takes none /
#   minimal / low / medium / high / xhigh / max (the default max), low and
#   medium mapping to high and xhigh to max, as the guide says.
# - the rest are switched off by ``thinking.type: disabled`` alone and
#   read no level: ``reasoning_effort`` is for GLM-5.2 and later.
# The guide's own example is headed "only GLM-5.2 supports disabling"; its
# parameter text and the thinking-mode page exclude the thinking-only
# models alone, and those are followed here.
_ZAI_EFFORT: dict[str, dict[str, Any]] = {
    "glm-5.4": {"effort": {**_LOW_HIGH_MAX, "off": OFF_NEVER}},
    "glm-5.3": {"effort": {**_LOW_HIGH_MAX, "off": OFF_NEVER}},
    "glm-5.3-flash": {"effort": {**_LOW_HIGH_MAX, "off": OFF_NEVER}},
    "glm-5.3-flashx": {"effort": {**_LOW_HIGH_MAX, "off": OFF_NEVER}},
    "glm-5.2": {"effort": {"knob": "reasoning_effort", "off": "none",
                           "minimal": "minimal", "low": "high", "medium": "high",
                           "high": "high", "xhigh": "max", "max": "max"}},
    "glm-5.1": {"effort": _SWITCH_ALONE},
    "glm-5": {"effort": _SWITCH_ALONE},
    "glm-5-turbo": {"effort": _SWITCH_ALONE},
    "glm-5v-turbo": {"effort": _SWITCH_ALONE},
    "glm-4.7": {"effort": _SWITCH_ALONE},
    "glm-4.7-flash": {"effort": _SWITCH_ALONE},
    "glm-4.7-flashx": {"effort": _SWITCH_ALONE},
    "glm-4.6": {"effort": _SWITCH_ALONE},
    "glm-4.6v": {"effort": _SWITCH_ALONE},
    "glm-4.5": {"effort": _SWITCH_ALONE},
    "glm-4.5-air": {"effort": _SWITCH_ALONE},
    "glm-4.5-flash": {"effort": _SWITCH_ALONE},
}


ZAI = {
    "base_url": "https://open.bigmodel.cn/api/paas/v4",
    "transport": "chat",
    "document_format": "none",
    "models": _ZAI_EFFORT,
    "notes": "智谱开放平台。GLM-4.5 起的模型都支持深度思考、默认开启"
             "（5.4、5.3 系和 4.7 强制思考，其余由模型自动判断）：关掉用 "
             "thinking.type: disabled（经 extra_body），条目的 off 一档写的就是"
             "它；glm-5.4、glm-5.3、glm-5.3-flash、glm-5.3-flashx 关不掉，off "
             "写 never。推理强度 reasoning_effort 只有 glm-5.2 及以上的模型读："
             "5.4 与 5.3 系只认 low/high/max，medium 要的是 high；glm-5.2 认 "
             "none/minimal/low/medium/high/xhigh/max，low 和 medium 都映射为 "
             "high、xhigh 映射为 max。条目读自 2026-12-16 的官方文档，没有向"
             "端点问过，只带档位表（文档的上限只写 1M、200K 这样的约数）。"
             "chat content 不收文档块，文档理解走 run_code 提取文本。",
    }
