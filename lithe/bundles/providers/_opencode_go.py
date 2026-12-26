"""OpenCode Go's catalog and what was asked of the gateway, and the
``opencode_go`` preset."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import (
    _EFFORT_NONE, _EFFORT_DEFAULT_OFF, _EFFORT_NEVER, _THINKING_OFF, _ADAPTIVE,
)
from lithe.bundles.providers._tables import _entries


# What OpenCode Go's catalog (``GET {root}/v1/models``, no auth) said on
# 2026-12-10 of each text model an account could call there, as
# ``(protocol it is native to, context window, output limit, input
# modalities)``. Every line was asked of the endpoint that day; a line is
# what the platform says of the model, not what its maker says of it
# elsewhere. The models left out are the ones the gateway did not answer
# at all: contributor and free tiers refused to this account (HTTP 403 by
# region, 400 for a privacy setting), and the embeddings and decision
# models, which are not chat.
_GO_CATALOG: dict[str, tuple[str, int, int, tuple[str, ...]]] = {
    "claude-haiku-5-5": ("messages", 1000000, 128000, ("text", "image", "pdf")),
    "minimax-m3": ("messages", 1000000, 131072, ("text", "image", "video")),
    "qwen3.8-max": ("messages", 1000000, 131072, ("text", "image", "video")),
    "qwen3.8-flash": ("messages", 1000000, 131072, ("text", "image", "video")),
    "qwen3.7-plus": ("messages", 1000000, 65536, ("text", "image", "video")),
    "qwen4-max": ("messages", 1000000, 262144, ("text", "image", "video")),
    "grok-4.7": ("responses", 500000, 500000, ("text", "image")),
    "gpt-5.6-luna": ("responses", 1050000, 128000, ("text", "image", "pdf")),
    "gpt-6-luna": ("responses", 1050000, 128000, ("text", "image", "pdf")),
    "subq-savant-1.4-free": ("responses", 4194304, 4194304, ("text", "image", "pdf")),
    "deepseek-v4.1-flash": ("chat", 1000000, 384000, ("text", "image")),
    "deepseek-v4-pro": ("chat", 1000000, 384000, ("text",)),
    "glm-5.3": ("chat", 1000000, 131072, ("text",)),
    "glm-5.3-flash": ("chat", 1000000, 131072, ("text", "image", "video")),
    "kimi-k3": ("chat", 1048576, 1048576, ("text", "image", "video")),
    "kimi-k3.1-pro": ("chat", 1048576, 1048576, ("text", "image", "video")),
    "mimo-v2.6-flash": ("chat", 1048576, 131072, ("text", "image", "audio", "video")),
    "mimo-v2.6-pro": ("chat", 1048576, 131072, ("text", "image", "audio", "video")),
    "minimax-m3.1-flash": ("chat", 1000000, 524288, ("text", "image", "video")),
    "minimax-m4": ("chat", 1000000, 262144, ("text", "image")),
    "hy4": ("chat", 1048576, 65536, ("text", "image")),
    "hy4-flash": ("chat", 1048576, 65536, ("text", "image")),
    "glm-5.4": ("chat", 1000000, 131072, ("text", "image", "pdf")),
    "step-5": ("chat", 1000000, 65536, ("text", "image", "video")),
    "longcat-2.5": ("chat", 1000000, 262144, ("text",)),
    "gemini-4-argon": ("chat", 1048576, 65536, ("text", "image", "pdf", "audio", "video")),
}

# What was asked of the Go endpoint on 2026-12-10 beyond the catalog: each
# model's effort table, and the document dialect a one-page PDF was read
# through. Asked of every model that thinks by default was ``off``, and a
# level beside it only on the paths the fact checks name (``low`` in
# adaptive mode on Messages; ``low`` / ``medium`` / ``max`` on the chat path
# of deepseek-v4.1-flash): every other level is the kernel's own word, sent
# as given. The ``off`` cell is a value where a spelling that switches the
# thinking off was found; ``None`` where the model does not think unless
# asked (mimo-v2.6-flash, minimax-m3); and :data:`OFF_NEVER` where none was
# found (glm-5.4 says so in its upstream's own 400; minimax-m3.1-flash,
# minimax-m4, grok-4.7 and subq-savant-1.4-free thought through every
# spelling tried).
_GO_CHECKED: dict[str, dict[str, Any]] = {
    "claude-haiku-5-5": {"document_format": "inline-file", "effort": _ADAPTIVE},
    "minimax-m3": {"effort": {**_ADAPTIVE, "off": None}},
    "qwen3.8-max": {"effort": _ADAPTIVE},
    "qwen3.8-flash": {"effort": _ADAPTIVE},
    "qwen3.7-plus": {"effort": _ADAPTIVE},
    "qwen4-max": {"effort": _ADAPTIVE},
    "gpt-5.6-luna": {"document_format": "inline-file", "effort": _EFFORT_NONE},
    "gpt-6-luna": {"document_format": "inline-file", "effort": _EFFORT_NONE},
    "deepseek-v4.1-flash": {"effort": _THINKING_OFF},
    "deepseek-v4-pro": {"effort": _EFFORT_NONE},
    "glm-5.3": {"effort": _EFFORT_NONE},
    "glm-5.3-flash": {"effort": _EFFORT_NONE},
    "glm-5.4": {"effort": _EFFORT_NEVER},
    "kimi-k3": {"effort": _EFFORT_NONE},
    "kimi-k3.1-pro": {"effort": _EFFORT_NONE},
    "mimo-v2.6-flash": {"effort": _EFFORT_DEFAULT_OFF},
    "mimo-v2.6-pro": {"effort": _EFFORT_NONE},
    "minimax-m3.1-flash": {"effort": _EFFORT_NEVER},
    "minimax-m4": {"effort": _EFFORT_NEVER},
    "hy4": {"effort": _EFFORT_NONE},
    "hy4-flash": {"effort": _EFFORT_NONE},
    "step-5": {"effort": _EFFORT_NONE},
    "longcat-2.5": {"effort": _THINKING_OFF},
    "gemini-4-argon": {"document_format": "inline-file", "effort": _EFFORT_NONE},
    "grok-4.7": {"effort": _EFFORT_NEVER},
    "subq-savant-1.4-free": {"effort": _EFFORT_NEVER},
}


OPENCODE_GO = {
    "base_url": "https://opencode.ai/inference/go",
    "transport": "opencode_go",
    "document_format": "none",
    "models": _entries(_GO_CATALOG, _GO_CHECKED),
    "notes": "OpenCode Go 订阅的网关根地址（只核对过 Go：按量付费的根地址"
             " https://opencode.ai/inference 用 Go 密钥是 402，其余行为没有验证）。"
             "一个 key 走三种协议：条目按 Go 自己的目录给每个模型写原生路径"
             "（2026-12-10 逐个实测，能调用的文本模型都有条目：claude-* 走 Messages，"
             "gpt-* 走 Responses，qwen 系列和 minimax-m3 也是 Messages，grok 走 "
             "Responses，其余走 chat），没有条目的模型由前端按前缀选（claude-* → "
             "Messages，gpt-* → Responses，其余 chat）。认证统一为 Bearer。"
             "条目的 max_tokens 是目录的输出上限，逐个当作上限发过、都被接受；"
              "grok-4.7 和 qwen3.7-plus 不理会它。多数模型默认思考：条目的 effort 表"
              " off/low/medium/high 四档写全，off 一档是实测能关的写法（多数是 "
              "reasoning_effort: none；Messages 路径上是 thinking.type: disabled，"
              "chat 路径上 deepseek-v4.1-flash 和 longcat-2.5 也是）；glm-5.4、"
              "minimax-m3.1-flash、minimax-m4、grok-4.7、subq-savant-1.4-free 关不了，"
              "off 写 never，宿主要 off 时 apply_preset 报错；mimo-v2.6-flash、"
              "minimax-m3 默认不思考，off 什么都不发。low/medium/high 多数是内核的词"
              "原样发（逐个模型问过的只有 off）。Messages 路径上的模型按 adaptive 模式"
              "要档位，等级经 output_config.effort 传，另有 max、xhigh 两档。"
              "文档：读过 PDF 的条目写 document_format=inline-file（内联 base64，"
             "三种协议各译成自己的文档块）；Go 没有 /files 上传（404），file_id 引用"
             "被拒，files-api 用不了，kimi-k3 不收文档块。图像：目录说收图像的模型"
             "都读出过一张纯色图，只有 longcat-2.5 认不出内容，条目里没有替它声明"
             "图像。目录里的 contributor 和 free 系列（muse-spark、muse-ember、beam、"
             "iceman）这个账号调不了：403 地区限制，或 400 要先在隐私设置里允许。"
             "每个请求带 x-opencode-session，值为 "
             "LLMConfig.session_id（未设置时用 run_id）：Go 必需，也是 chat 路径"
             "提示缓存命中的键——换一个会话标识，同样的前缀要重新全价计费；"
             "要跨运行命中就把它放进 AgentContext.extra[\"session_id\"]。"
             "usage.cost 是网关报告的实际费用（Go 额度内为 0），内核直接采用。",
    }
