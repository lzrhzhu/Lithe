"""OpenAI's reasoning models and the ``openai`` preset."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import _EFFORT_NEVER


# OpenAI's reasoning models, read of the documentation on 2026-12-16
# (developers.openai.com: the models catalog, each model's page and the
# reasoning guide) and asked of no endpoint. An entry carries its effort
# table alone: no limit is written, the kernel's spelling of an output
# limit for a reasoning model not having been asked of this endpoint.
# - gpt-6.1-terra, gpt-6-luna, gpt-5.6-sol, gpt-5.6 (an alias routing to
#   gpt-5.6-sol), gpt-5.6-luna: none, low, medium (the default), high,
#   xhigh, max. No current page lists ``minimal``.
# - gpt-5.5 and gpt-5.4-mini (which defaults to none): no max.
# - gpt-6.3-astra and gpt-6.2-sol: low to max and no none among their
#   values — 6.2's page says a request setting it is rejected.
# - gpt-6-astra, gpt-6.2-astra and gpt-6.1-sol (minimal too on the last):
#   documented for rejecting none, and for no level; low / medium / high
#   are the kernel's words, sent as given.
# The models the catalog labels deprecated or shut down have no entry.
_OPENAI_NONE_XHIGH = {"knob": "reasoning_effort", "off": "none", "low": "low",
                      "medium": "medium", "high": "high", "xhigh": "xhigh"}
_OPENAI_NONE_MAX = {**_OPENAI_NONE_XHIGH, "max": "max"}
_OPENAI_EFFORT: dict[str, dict[str, Any]] = {
    "gpt-6.3-astra": {"effort": {**_EFFORT_NEVER, "xhigh": "xhigh", "max": "max"}},
    "gpt-6.2-sol": {"effort": {**_EFFORT_NEVER, "xhigh": "xhigh", "max": "max"}},
    "gpt-6.2-astra": {"effort": _EFFORT_NEVER},
    "gpt-6.1-terra": {"effort": _OPENAI_NONE_MAX},
    "gpt-6-luna": {"effort": _OPENAI_NONE_MAX},
    "gpt-6-astra": {"effort": _EFFORT_NEVER},
    "gpt-6.1-sol": {"effort": _EFFORT_NEVER},
    "gpt-5.6-sol": {"effort": _OPENAI_NONE_MAX},
    "gpt-5.6": {"effort": _OPENAI_NONE_MAX},
    "gpt-5.6-luna": {"effort": _OPENAI_NONE_MAX},
    "gpt-5.5": {"effort": _OPENAI_NONE_XHIGH},
    "gpt-5.4-mini": {"effort": _OPENAI_NONE_XHIGH},
}


OPENAI = {
    "base_url": "https://api.openai.com/v1",
    "transport": "chat",
    "document_format": "files-api",
    "models": _OPENAI_EFFORT,
    "notes": "官方端点对未知参数严格：extra_body 里只放确定支持的字段"
             "（top_p/seed/response_format 等）。推理模型可改用 responses "
             "transport（base_url 需为完整 /responses 端点 URL）。文档输入走"
             "files-api 两步上传（先 POST /files 拿 file_id 再引用块）。"
             "推理档位：条目读自 2026-12-16 的官方文档，没有向端点问过，"
             "只带档位表。gpt-6.1-terra、gpt-6-luna、gpt-5.6-sol、gpt-5.6"
             "（gpt-5.6-sol 的别名）、gpt-5.6-luna 取 none/low/medium/high/"
             "xhigh/max，默认 medium；gpt-5.5 与 gpt-5.4-mini 没有 max；"
             "gpt-6.3-astra、gpt-6.2-sol 取 low/medium/high/xhigh/max、"
             "没有 none；gpt-6-astra、gpt-6.2-astra、gpt-6.1-sol 拒绝 none，"
             "off 写 never（这三个的页面没有列档位，low/medium/high 是内核"
             "的词原样发）。目录里标成弃用或已停的模型没有条目。文档说"
             "gpt-6-luna 在 chat-completions 上只有 reasoning_effort 为 none "
             "时才能调用工具，gpt-6.1-terra 的工具调用只支持 Responses API："
             "带工具用 responses transport。",
    }
