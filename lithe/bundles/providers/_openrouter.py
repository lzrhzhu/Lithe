"""OpenRouter's one effort vocabulary and the ``openrouter`` preset."""
from __future__ import annotations

from typing import Any


# OpenRouter's platform table, read of the documentation on 2026-12-16
# (openrouter.ai/docs: the reasoning-tokens guide and the chat-completions
# reference) and asked of no endpoint. The gateway normalizes the thinking
# controls of every model behind it into one vocabulary —
# ``reasoning.effort`` of none / minimal / low / medium / high / xhigh /
# max — so the one table serves every model no entry names, the kernel's
# tiers being its words as given. Which of them a model takes is the
# catalog's to say (``supported_parameters`` naming ``reasoning``,
# ``reasoning.supported_efforts``, ``reasoning.mandatory`` — such a model
# rejects none), and a level a model lacks is mapped to the nearest one. A
# top-level ``reasoning_effort`` is the same setting in shorthand.
_OPENROUTER_EFFORT: dict[str, Any] = {"knob": "reasoning", "off": "none",
                                      "minimal": "minimal", "low": "low",
                                      "medium": "medium", "high": "high",
                                      "xhigh": "xhigh", "max": "max"}


OPENROUTER = {
    "base_url": "https://openrouter.ai/api/v1",
    "transport": "chat",
    "document_format": "inline-file",
    "effort": _OPENROUTER_EFFORT,
    "notes": "归因头 HTTP-Referer / X-Title 经 default_headers 自带值设置；"
             "路由（route/provider 等字段）与用量统计字段按需经 extra_body。"
             "推理强度：平台把各家的写法归一成 reasoning.effort 一个词表"
             "（none/minimal/low/medium/high/xhigh/max），预设带一张平台级的"
             "档位表，没有条目的模型也按它把档位译成 reasoning 对象（如 "
             '{"reasoning": {"effort": "high"}}；读自 2026-12-16 的官方文档，'
             "没有向端点问过）；预算制模型可用 reasoning.max_tokens，它与 "
             "effort 不能同时给。哪些模型支持哪几档看 /models 的 "
             "supported_parameters 和 reasoning.supported_efforts："
             "reasoning.mandatory 为真的模型拒绝 none，模型没有的档位由 "
             "OpenRouter 就近映射。文档输入用内联 file 块"
             "（filename + file_data data-URL），"
             "自建的同格式路由同样适用，只需改 base_url。",
    }
