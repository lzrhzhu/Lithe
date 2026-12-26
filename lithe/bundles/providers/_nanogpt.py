"""NanoGPT's catalog, its effort tables, and the ``nanogpt`` preset."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import _EFFORT_NONE, _EFFORT_NEVER
from lithe.bundles.providers._tables import _entries


# What NanoGPT's public catalog said on 2026-12-26 of each GPT-6 and
# Gemini 4 model it lists — ``GET https://api.nano-gpt.com/api/v1/models?
# detailed=true``, no key, 596 entries — as ``(context window, output
# limit, input modalities)``; the platform serves chat-completions beside
# two other protocols, so none is named. The ids are the catalog's own,
# vendor-prefixed: the documentation makes ``GET /api/v1/models`` "the
# authoritative source of callable IDs", and it lists none unprefixed —
# though the endpoint answered ``gpt-6-luna`` asked without one, on
# 2026-12-26; the entries keep the catalog's spelling. The context window
# is the catalog's ``context_length`` ("total context window shared by
# input and generated output"), the modalities its
# ``architecture.input_modalities``.
# Each entry was then asked of the endpoint on 2026-12-26, through the
# kernel: a plain run on the generic chat frontend, all twenty answered.
# The output limit is ``None`` though the catalog states one — 128000 on
# every GPT-6 model, 65536 on four of the Gemini 4 and 32768 on Carbon —
# and none is sent with an entry: ``max_tokens`` is in no GPT-6 entry's
# ``supported_parameters``, and Helium's and Neon's declare a ``max_tokens``
# maximum of 32768 and of 8192 under the ``max_output_tokens`` beside it.
# Asked once the same day: Luna took ``max_tokens: 128000``, and Helium
# 32768 and 65536 alike, each a 200 — whether a route trims a value past
# its declared maximum was not measured. A host that wants the limit sets
# ``max_tokens`` itself. A document is no modality here: the catalog's
# ``pdf_upload`` is true of all but the 6.2 models, but the documentation
# gives no shape for a file block on chat-completions.
_NANOGPT_CATALOG: dict[str, tuple[int | None, int | None, tuple[str, ...]]] = {
    "openai/gpt-6-astra": (1050000, None, ("text", "image")),
    "openai/gpt-6-astra-pro": (1050000, None, ("text", "image")),
    "openai/gpt-6-luna": (1050000, None, ("text", "image")),
    "openai/gpt-6-luna-pro": (1050000, None, ("text", "image")),
    "openai/gpt-6-sol": (1050000, None, ("text", "image")),
    "openai/gpt-6-sol-pro": (1050000, None, ("text", "image")),
    "openai/gpt-6.1-terra": (1050000, None, ("text", "image")),
    "openai/gpt-6.1-terra-pro": (1050000, None, ("text", "image")),
    "openai/gpt-6.1-sol": (1050000, None, ("text", "image")),
    "openai/gpt-6.1-sol-pro": (1050000, None, ("text", "image")),
    "openai/gpt-6.2-astra": (922000, None, ("text", "image")),
    "openai/gpt-6.2-astra-pro": (922000, None, ("text", "image")),
    "openai/gpt-6.2-sol": (922000, None, ("text", "image")),
    "openai/gpt-6.2-sol-pro": (922000, None, ("text", "image")),
    "openai/gpt-6.3-astra": (922000, None, ("text", "image")),
    "google/gemini-4-argon": (1048576, None, ("text", "image", "video", "audio")),
    "google/gemini-4-carbon": (1048576, None, ("text", "image", "video", "audio")),
    "google/gemini-4-helium": (1048576, None, ("text", "image", "video", "audio")),
    "google/gemini-4-hydrogen": (1048576, None, ("text", "image", "video", "audio")),
    "google/gemini-4-neon": (983040, None, ("text", "image")),
}

# Each model's effort table, read of the same catalog's ``supported_efforts``
# on 2026-12-26. Every level is the kernel's word, sent as given in the
# top-level ``reasoning_effort`` — "authoritative for Chat Completions
# request shaping", says the documentation, over the ``reasoning.effort``
# object. ``off`` is the model's own ``none`` where ``none`` is among its
# efforts and the catalog's ``toggleable`` is true: GPT-6 Luna, Sol and
# 6.1 Terra. It is :data:`OFF_NEVER` everywhere else — the other efforts
# do not name ``none``, and where the catalog says ``toggleable`` at all
# it says false. Asked of the endpoint the same day, through the kernel:
# every tier of Luna and of Helium answered, Luna's ``none`` with no
# reasoning token counted and no chain in the reply; and ``none`` on
# Helium is a 400 naming its efforts — ``Invalid value for
# reasoning_effort on model "google/gemini-4-helium": "none". Supported
# values are: minimal, low, medium, high, xhigh.`` — so no level past the
# catalog's list is written. A level past the four is written where the
# catalog lists it: Argon, Carbon and Neon name no ``minimal``, Helium no
# ``max``.
_NANOGPT_NONE_TO_MAX = {**_EFFORT_NONE, "xhigh": "xhigh", "max": "max"}
_NANOGPT_LOW_TO_MAX = {**_EFFORT_NEVER, "xhigh": "xhigh", "max": "max"}
_NANOGPT_ROWS: dict[str, dict[str, Any]] = {
    "openai/gpt-6-astra": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6-astra-pro": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6-luna": {"effort": _NANOGPT_NONE_TO_MAX},
    "openai/gpt-6-luna-pro": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6-sol": {"effort": _NANOGPT_NONE_TO_MAX},
    "openai/gpt-6-sol-pro": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6.1-terra": {"effort": _NANOGPT_NONE_TO_MAX},
    "openai/gpt-6.1-terra-pro": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6.1-sol": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6.1-sol-pro": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6.2-astra": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6.2-astra-pro": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6.2-sol": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6.2-sol-pro": {"effort": _NANOGPT_LOW_TO_MAX},
    "openai/gpt-6.3-astra": {"effort": _NANOGPT_LOW_TO_MAX},
    "google/gemini-4-argon": {"effort": _EFFORT_NEVER},
    "google/gemini-4-carbon": {"effort": _EFFORT_NEVER},
    "google/gemini-4-helium": {"effort": {**_EFFORT_NEVER, "minimal": "minimal",
                                          "xhigh": "xhigh"}},
    "google/gemini-4-hydrogen": {"effort": {**_EFFORT_NEVER, "xhigh": "xhigh"}},
    "google/gemini-4-neon": {"effort": {**_EFFORT_NEVER, "xhigh": "xhigh"}},
}


NANOGPT = {
    "base_url": "https://api.nano-gpt.com/api/v1",
    "transport": "chat",
    "document_format": "none",
    "models": _entries(_NANOGPT_CATALOG, _NANOGPT_ROWS),
    "notes": "NanoGPT（nano-gpt.com）的 OpenAI 兼容端点，按量计费。根地址是文档"
             "给 OpenAI 兼容客户端的那个（api.nano-gpt.com 只有 IPv4）；网站的 "
             "https://nano-gpt.com/api/v1 仍可用，请求体上限约 4.5 MB（api 主机 "
             "32 MiB），要换改 base_url 即可。认证 Authorization: Bearer，密钥形如 "
             "sk-nano-<uuid>。走通用 chat 前端，没有厂商前端。模型 ID 照目录写、"
             "带厂商前缀（openai/gpt-6-luna、google/gemini-4-argon）：GET /api/v1/models"
             " 是可调用 ID 的权威来源，加 ?detailed=true 带上下文、输出上限、模态和"
             "档位；不带前缀的 ID 端点也应答（12-26 实测 gpt-6-luna 回 200），条目"
             "仍照目录写。目录里另有 :online、:thinking、:reasoning-effort/<档位> "
             "这类冒号后缀，没有核对。-pro 是独立的模型 ID（同一模型的 Pro 推理"
             "模式），不是路由后缀。条目读自 2026-12-26 的公开目录，同日经内核在线"
             "核对：只收 GPT-6 系 15 个和 Gemini 4 系 5 个，20 个条目各发一次 plain "
             "请求都应答；上下文长度和输入模态是目录的。档位表是目录的 "
             "supported_efforts：档位词与内核的相同，原样发顶层 reasoning_effort；"
             "off 在列了 none 的 GPT-6 Luna、Sol、6.1 Terra 上是 reasoning_effort: "
             "none，其余模型的档位里没有 none（目录的 toggleable 为 false 或没"
             "给），off 写 never，宿主要 off 时 apply_preset 报错。端点对档位表外的"
             "值回 400 并列出该模型支持的档位（12-26 实测 Helium 问 none：Invalid "
             "value for reasoning_effort…Supported values are: minimal, low, medium, "
             "high, xhigh），所以表外的档位不要发；Luna 的六档、Helium 的五档逐档"
             "问过都应答，Luna 的 none 回 0 个推理 token、不带链，其余模型的各档"
             "没有逐个问。输出上限不写：目录的 max_output_tokens（GPT-6 系 128000；"
             "Gemini 4 除 Carbon 的 32768 外都是 65536）只问过两次——Luna 上 "
             "max_tokens 128000 被接受，Helium 上它声明的上限 32768 和超出声明的 "
             "65536 都是 200（是否被悄悄调小没有测）；GPT-6 系的 supported_parameters"
             " 里没有 max_tokens，Helium 和 Neon 声明的 max_tokens 上限是 32768 和 "
             "8192。要设由档案里的 max_tokens 设，不设时端点不另加上限。推理内容在 "
             "choices[0].message.reasoning（字符串；12-26 实测 Luna 的 high 档带回 "
             "429 字符，low、medium 档和默认档只有 reasoning_tokens 计数、不带"
             "正文），内核把它用于显示、不回传；工具循环不回传也跑得通（12-26 实测"
             " Luna、Carbon，非流式和流式各一次）。流式：stream: true，以 data: "
             "[DONE] 结束，不需要 Accept: text/event-stream（12-26 实测）；文档个别"
             "示例带这个头并注为流式必需，加在非流式请求上回的仍是 JSON。"
             "stream_options.include_usage 可用。图像走 image_url（https 网址或 "
             "data URL，png/jpeg/jpg/webp）。文档块在 chat-completions 上的形状文档"
             "没给，document_format 为 none（只探测）。提示缓存自动生效，不需要任何"
             "字段或请求头。没有全局的每秒限速，429 带 Retry-After（不保证有）："
             "attempts 大于 1 时内核才重试并认它。在途请求按预计花费预占余额，余额"
             "小时并发会撞 402 Insufficient balance（正文带可用余额和预占金额），"
             "逐个发即可。用量同时带几家的拼法（prompt_tokens 与 input_tokens、"
             "completion_tokens_details.reasoning_tokens 与 reasoning_tokens、"
             "cache_read_input_tokens 等），带 usage.cost 和 usage.currency（这个"
             "账户是 USD；文档说也可能是 XNO）：内核按网关报的数记账、不看币种，"
             "按 XNO 计费的账户，max_cost 等预算要按 XNO 设。文档还列了 Responses"
             "（https://api.nano-gpt.com/api/v1/responses）和 Messages"
             "（https://api.nano-gpt.com/api/v1/messages）两个端点，没有核对，要用"
             "就改 transport 和 base_url；原生 Gemini 端点文档没有提。文档在 "
             "docs.nano-gpt.com；再动条目之前先跑 python examples/verify_vendors.py "
             "nanogpt。",
    }
