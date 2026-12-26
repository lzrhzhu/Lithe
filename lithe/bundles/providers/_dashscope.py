"""Model Studio's Beijing endpoint and the two presets that reach it:
``dashscope_beijing``, on the vendor frontend, and ``qwen``, on the generic
chat frontend."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import (
    OFF_NEVER, _EFFORT_NONE, _EFFORT_NEVER, _THINKING_OFF, _ENABLE_THINKING, _LOW_HIGH_MAX,
    _EFFORT_FULL, _EFFORT_XHIGH, _EFFORT_ASKED_FULL, _NO_THINKING, _THINKING_ONLY,
)
from lithe.bundles.providers._tables import _entries


# What is known of each chat model of Model Studio's Beijing endpoint
# before anything is asked for it — for every model of the account's
# catalog (197 ids on 2026-12-10) that answered chat, 86: the rest are
# embeddings, rerankers, speech, image and video models, ids long gone,
# third-party models the account has not activated, and two that answer
# a chat request with nothing the kernel can read (qwen-deep-research,
# qwen-deep-search-planning). A line is ``(context window, output
# limit, input modalities)``; the endpoint serves chat-completions only,
# so no protocol is named. The output limit is the end of the range the
# endpoint itself names when it refuses a ``max_tokens`` — read from the
# refusal of the value an entry sends, where that differs from the
# refusal of ten million (the character models name a wider range for
# ten million than they then enforce) — else models.dev's reading of the
# platform's documentation (the endpoint validates nothing on those
# models: ten million and zero are both taken). The context window is
# models.dev's where it has the model — it matched the documentation on
# every model both were read for — and ``None`` where it has not, as for
# most dated snapshots. ``image`` is declared only where the model named
# a solid-colour square that was sent to it.
_DASHSCOPE_BEIJING_CATALOG: dict[str, tuple[int | None, int | None, tuple[str, ...]]] = {
    "MiniMax-M2.5": (204800, 32768, ("text",)),
    "deepseek-r1-distill-qwen-1.5b": (None, 16384, ("text",)),
    "deepseek-v4-flash-0731": (1000000, 384000, ("text",)),
    "deepseek-v4-pro": (1000000, 384000, ("text",)),
    "deepseek-v4-pro-0813": (None, 393216, ("text",)),
    "deepseek-v4.1-flash": (1000000, 384000, ("text", "image")),
    "deepseek-v4.1-flash-1017": (None, 393216, ("text", "image")),
    "glm-5": (202752, 16384, ("text",)),
    "glm-5.1": (202745, 131072, ("text",)),
    "glm-5.2": (1000000, 131072, ("text",)),
    "glm-5.2-fast-preview": (None, 131072, ("text",)),
    "glm-5.3": (1000000, 131072, ("text",)),
    "glm-5.3-prime": (1000000, 131072, ("text",)),
    "glm-5.4": (1048576, 131072, ("text",)),
    "gui-plus": (None, 2048, ("text", "image")),
    "gui-plus-2026-02-26": (None, None, ("text", "image")),
    "kimi-k2.5": (262144, 98304, ("text", "image")),
    "kimi-k2.6": (262144, 262144, ("text", "image")),
    "kimi-k2.7-code": (None, 262144, ("text", "image")),
    "kimi-k3": (1048576, 1048576, ("text", "image")),
    "kimi-k3.1-pro": (1048576, 1048576, ("text", "image")),
    "qwen-doc-turbo": (131072, 32768, ("text",)),
    "qwen-flash": (1000000, 32768, ("text",)),
    "qwen-flash-2025-07-28": (None, 32768, ("text",)),
    "qwen-flash-character": (None, 4096, ("text",)),
    "qwen-flash-character-2026-02-26": (None, 32768, ("text",)),
    "qwen-long": (10000000, 32768, ("text",)),
    "qwen-max": (32768, 8192, ("text",)),
    "qwen-max-longcontext": (None, 8192, ("text",)),
    "qwen-mt-flash": (None, 32768, ("text",)),
    "qwen-mt-lite": (None, 32768, ("text",)),
    "qwen-mt-plus": (16384, 32768, ("text",)),
    "qwen-plus": (1000000, 32768, ("text",)),
    "qwen-plus-2025-01-25": (None, 8192, ("text",)),
    "qwen-plus-2025-04-28": (None, 16384, ("text",)),
    "qwen-plus-2025-07-14": (None, 131072, ("text",)),
    "qwen-plus-2025-11-05": (None, 32768, ("text",)),
    "qwen-plus-2025-12-01": (None, 32768, ("text",)),
    "qwen-plus-character": (32768, 32768, ("text",)),
    "qwen-plus-latest": (None, 32768, ("text",)),
    "qwen-vl-ocr": (34096, 8192, ("text", "image")),
    "qwen-vl-ocr-2025-11-20": (None, 8192, ("text", "image")),
    "qwen3-coder-flash": (1000000, 65536, ("text",)),
    "qwen3-coder-flash-2025-07-28": (None, 65536, ("text",)),
    "qwen3-omni-flash": (65536, 16384, ("text", "image")),
    "qwen3-vl-plus": (262144, 32768, ("text", "image")),
    "qwen3.5-122b-a10b": (262144, 65536, ("text", "image")),
    "qwen3.5-27b": (262144, 65536, ("text", "image")),
    "qwen3.5-35b-a3b": (262144, 65536, ("text", "image")),
    "qwen3.5-397b-a17b": (262144, 65536, ("text", "image")),
    "qwen3.5-flash": (1000000, 65536, ("text", "image")),
    "qwen3.5-flash-2026-02-23": (None, 65536, ("text", "image")),
    "qwen3.5-ocr": (None, 16384, ("text", "image")),
    "qwen3.5-omni-flash": (262144, 65536, ("text", "image")),
    "qwen3.5-omni-flash-2026-03-15": (None, 65536, ("text", "image")),
    "qwen3.5-omni-plus": (262144, 65536, ("text", "image")),
    "qwen3.5-omni-plus-2026-03-15": (None, 65536, ("text", "image")),
    "qwen3.5-plus": (1000000, 65536, ("text", "image")),
    "qwen3.5-plus-2026-02-15": (None, 65536, ("text", "image")),
    "qwen3.5-plus-2026-04-20": (None, 65536, ("text", "image")),
    "qwen3.6-27b": (262144, 65536, ("text", "image")),
    "qwen3.6-35b-a3b": (262144, 65536, ("text", "image")),
    "qwen3.6-flash": (1000000, 131072, ("text", "image")),
    "qwen3.6-flash-2026-04-16": (None, 131072, ("text", "image")),
    "qwen3.6-plus": (1000000, 65536, ("text", "image")),
    "qwen3.6-plus-2026-04-02": (None, 65536, ("text", "image")),
    "qwen3.7-flash": (1000000, 131072, ("text", "image")),
    "qwen3.7-flash-2026-07-15": (None, 131072, ("text", "image")),
    "qwen3.7-max": (1000000, 131072, ("text",)),
    "qwen3.7-max-2026-05-17": (None, 65536, ("text",)),
    "qwen3.7-max-2026-05-20": (None, 131072, ("text",)),
    "qwen3.7-max-2026-06-08": (None, 131072, ("text", "image")),
    "qwen3.7-max-preview": (None, 65536, ("text",)),
    "qwen3.7-plus": (1000000, 131072, ("text", "image")),
    "qwen3.7-plus-2026-05-26": (None, 131072, ("text", "image")),
    "qwen3.8-2.4t-a95b": (None, 131072, ("text",)),
    "qwen3.8-27b": (None, 131072, ("text", "image")),
    "qwen3.8-flash": (1000000, 131072, ("text", "image")),
    "qwen3.8-max": (1000000, 131072, ("text", "image")),
    "qwen3.8-max-0902": (None, 131072, ("text", "image")),
    "qwen3.8-omni-flash": (1000000, 131072, ("text", "image")),
    "qwen4-35b-a3b": (1000000, 262144, ("text", "image")),
    "qwen4-max": (1000000, 262144, ("text", "image")),
    "tongyi-intent-detect-v3": (8192, 2000, ("text",)),
    "tongyi-xiaomi-analysis-flash": (None, None, ("text", "image")),
    "tongyi-xiaomi-analysis-pro": (None, None, ("text", "image")),
}

# What was asked of the endpoint for a model, 2026-12-10: each model's
# effort table. The ``off`` cell is a value where the model thinks by
# default and a spelling switched it off, in the first one that did: the
# model's own ``none``, then ``thinking.type: disabled``. It is
# :data:`OFF_NEVER` for the models that thought through every spelling:
# glm-5.3, glm-5.3-prime, glm-5.4, kimi-k2.7-code, qwen3.8-2.4t-a95b,
# qwen3.7-max-preview and its 2026-05-17 snapshot, MiniMax-M2.5 — thinking
# only, as the documentation says of each. A model that thinks only when
# asked and reads no effort field takes every level as
# ``enable_thinking: true`` (qwen-plus and its snapshots that think at
# all, qwen-flash, tongyi-xiaomi-analysis-pro); every other level is the
# kernel's own word, taken as given — each was asked, by name, of
# qwen3.8-flash, qwen3.5-27b, kimi-k3 and deepseek-v4.1-flash. glm-5.3
# names ``low`` / ``high`` / ``max`` in its 400 and no ``medium``, so its
# ``medium`` asks for ``high``. The levels past the four are the endpoint's
# own list too, read of the 400 an unknown value earns
# (``DASH_EFFORT_VOCABULARY`` in ``examples/verify_vendors.py``): sent by
# name on the four models above alone. deepseek-v4.1-flash also names
# ``ultra``, which no table can spell, so that one is left to the host.
_DASHSCOPE_BEIJING_CHECKED: dict[str, dict[str, Any]] = {
    "MiniMax-M2.5": {"effort": _EFFORT_NEVER},
    "deepseek-v4-flash-0731": {"effort": _THINKING_OFF},
    "deepseek-v4-pro": {"effort": {**_THINKING_OFF, "xhigh": "xhigh", "max": "max"}},
    "deepseek-v4-pro-0813": {"effort": _EFFORT_NONE},
    "deepseek-v4.1-flash": {"effort": _EFFORT_FULL},
    "deepseek-v4.1-flash-1017": {"effort": _EFFORT_NONE},
    "glm-5": {"effort": _EFFORT_NONE},
    "glm-5.1": {"effort": _EFFORT_NONE},
    "glm-5.2": {"effort": _EFFORT_NONE},
    "glm-5.2-fast-preview": {"effort": _EFFORT_NONE},
    "glm-5.3": {"effort": {**_LOW_HIGH_MAX, "off": OFF_NEVER}},
    "glm-5.3-prime": {"effort": _EFFORT_NEVER},
    "glm-5.4": {"effort": _EFFORT_NEVER},
    "kimi-k2.7-code": {"effort": _EFFORT_NEVER},
    "kimi-k3": {"effort": _EFFORT_FULL},
    "kimi-k3.1-pro": {"effort": _EFFORT_FULL},
    "qwen-flash": {"effort": _ENABLE_THINKING},
    "qwen-flash-2025-07-28": {"effort": _ENABLE_THINKING},
    "qwen-plus": {"effort": _ENABLE_THINKING},
    "qwen-plus-2025-07-14": {"effort": _ENABLE_THINKING},
    "qwen-plus-2025-12-01": {"effort": _ENABLE_THINKING},
    "qwen-plus-latest": {"effort": _ENABLE_THINKING},
    "qwen3.5-122b-a10b": {"effort": _EFFORT_NONE},
    "qwen3.5-27b": {"effort": _EFFORT_XHIGH},
    "qwen3.5-35b-a3b": {"effort": _EFFORT_NONE},
    "qwen3.5-397b-a17b": {"effort": _EFFORT_NONE},
    "qwen3.5-flash": {"effort": _EFFORT_NONE},
    "qwen3.5-flash-2026-02-23": {"effort": _EFFORT_NONE},
    "qwen3.5-plus": {"effort": _EFFORT_NONE},
    "qwen3.5-plus-2026-02-15": {"effort": _EFFORT_NONE},
    "qwen3.5-plus-2026-04-20": {"effort": _EFFORT_NONE},
    "qwen3.6-27b": {"effort": _EFFORT_NONE},
    "qwen3.6-35b-a3b": {"effort": _EFFORT_NONE},
    "qwen3.6-flash": {"effort": _EFFORT_NONE},
    "qwen3.6-flash-2026-04-16": {"effort": _EFFORT_NONE},
    "qwen3.6-plus": {"effort": _EFFORT_XHIGH},
    "qwen3.6-plus-2026-04-02": {"effort": _EFFORT_NONE},
    "qwen3.7-flash": {"effort": _EFFORT_NONE},
    "qwen3.7-flash-2026-07-15": {"effort": _EFFORT_NONE},
    "qwen3.7-max": {"effort": _EFFORT_NONE},
    "qwen3.7-max-2026-05-17": {"effort": _EFFORT_NEVER},
    "qwen3.7-max-2026-05-20": {"effort": _EFFORT_NONE},
    "qwen3.7-max-2026-06-08": {"effort": _EFFORT_NONE},
    "qwen3.7-max-preview": {"effort": _EFFORT_NEVER},
    "qwen3.7-plus": {"effort": _EFFORT_XHIGH},
    "qwen3.7-plus-2026-05-26": {"effort": _EFFORT_NONE},
    "qwen3.8-2.4t-a95b": {"effort": _EFFORT_NEVER},
    "qwen3.8-27b": {"effort": _EFFORT_NONE},
    "qwen3.8-flash": {"effort": _EFFORT_FULL},
    "qwen3.8-max": {"effort": _EFFORT_FULL},
    "qwen3.8-max-0902": {"effort": _EFFORT_NONE},
    "qwen3.8-omni-flash": {"effort": _EFFORT_NONE},
    "qwen4-35b-a3b": {"effort": _EFFORT_NONE},
    "qwen4-max": {"effort": _EFFORT_FULL},
    "tongyi-xiaomi-analysis-pro": {"effort": _ENABLE_THINKING},
}

# What was read for a model on 2026-12-16 of Model Studio's documentation
# (the deep-thinking guide, the OpenAI-compatible reference, the text
# generation and omni model lists, the Kimi and GUI pages), beside what the
# endpoint had said of it on 2026-12-10 (docs/plan-vendor-frontends.md,
# 0.5), and asked of no endpoint for it. Four shapes:
# - reads ``reasoning_effort``, none to max (the endpoint's own 400 named
#   the values), and thinks only when asked: ``off`` sends nothing;
# - hybrid, off by default and switched by ``enable_thinking`` alone — the
#   endpoint: it reads no ``reasoning_effort`` — so every level asks for it;
# - does not think: the documentation's own list says no thinking mode, and
#   the endpoint saw none even with ``enable_thinking: true`` (the three
#   qwen-plus snapshots, though the guide calls 2025-04-28 and later hybrid;
#   the character models; qwen-mt; qwen-long; qwen-max; Qwen3.5-Omni; and
#   ``gui-plus``, the GUI pages naming its dated snapshot alone as hybrid);
# - thinking only, as the guide says of the distilled r1 models: no level
#   to ask for and no way off.
# Six models the catalog lists have no table, their pages saying nothing of
# a thinking mode: qwen-doc-turbo, qwen-vl-ocr and its 2025-11-20 snapshot,
# qwen3.5-ocr, tongyi-intent-detect-v3, tongyi-xiaomi-analysis-flash.
_DASHSCOPE_BEIJING_READ: dict[str, dict[str, Any]] = {
    "kimi-k2.5": {"effort": _EFFORT_ASKED_FULL},
    "kimi-k2.6": {"effort": _EFFORT_ASKED_FULL},
    "qwen3-vl-plus": {"effort": _EFFORT_ASKED_FULL},
    "qwen3-coder-flash": {"effort": _ENABLE_THINKING},
    "qwen3-coder-flash-2025-07-28": {"effort": _ENABLE_THINKING},
    "qwen3-omni-flash": {"effort": _ENABLE_THINKING},
    "gui-plus-2026-02-26": {"effort": _ENABLE_THINKING},
    "deepseek-r1-distill-qwen-1.5b": {"effort": _THINKING_ONLY},
    "gui-plus": {"effort": _NO_THINKING},
    "qwen-long": {"effort": _NO_THINKING},
    "qwen-max": {"effort": _NO_THINKING},
    "qwen-max-longcontext": {"effort": _NO_THINKING},
    "qwen-mt-flash": {"effort": _NO_THINKING},
    "qwen-mt-lite": {"effort": _NO_THINKING},
    "qwen-mt-plus": {"effort": _NO_THINKING},
    "qwen-plus-2025-01-25": {"effort": _NO_THINKING},
    "qwen-plus-2025-04-28": {"effort": _NO_THINKING},
    "qwen-plus-2025-11-05": {"effort": _NO_THINKING},
    "qwen-plus-character": {"effort": _NO_THINKING},
    "qwen-flash-character": {"effort": _NO_THINKING},
    "qwen-flash-character-2026-02-26": {"effort": _NO_THINKING},
    "qwen3.5-omni-flash": {"effort": _NO_THINKING},
    "qwen3.5-omni-flash-2026-03-15": {"effort": _NO_THINKING},
    "qwen3.5-omni-plus": {"effort": _NO_THINKING},
    "qwen3.5-omni-plus-2026-03-15": {"effort": _NO_THINKING},
}
_DASHSCOPE_BEIJING_ROWS = {**_DASHSCOPE_BEIJING_CHECKED, **_DASHSCOPE_BEIJING_READ}


DASHSCOPE_BEIJING = {
    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "transport": "dashscope_beijing",
    "document_format": "none",
    "models": _entries(_DASHSCOPE_BEIJING_CATALOG, _DASHSCOPE_BEIJING_ROWS),
    "notes": "阿里云百炼（DashScope）OpenAI 兼容模式，华北2（北京）地域的共享域名。"
             "只核对过这一地域：密钥按地域绑定，北京密钥在新加坡根地址上是 401，"
             "其余地域与北京地域的业务空间专属域名"
             "（{WorkspaceId}.cn-beijing.maas.aliyuncs.com）都没有验证。"
             "百炼上既有千问自己的模型，也有第三方的（DeepSeek、Kimi、GLM、MiniMax 等），"
             "同一个模型还常有几个部署，各自的 id 和文档写的上限不同"
             "（deepseek-v4-pro 与 vanchin/deepseek-v4-pro）：条目按百炼自己的模型 id 写，"
             "不与模型官方端点的预设共用。"
             "前端只有一条按模型定的规则：助手轮要不要回传 reasoning_content。"
             "百炼部署的 Kimi K3（kimi-k3、kimi-k3.1-pro）读回传的推理链，前端按 "
             "LLMConfig.reasoning_replay / reasoning_scope 回传（默认只回传当前工具"
             "循环里的轮次；百炼文档建议多轮对话完整回传，对应 reasoning_scope="
             "\"conversation\"）；Qwen 按文档不回传，"
             "其余模型同样不回传。思考开关因模型而异：qwen3.8-flash、qwen4-max、"
             "qwen3.5-27b、kimi-k3、deepseek-v4 默认开启，qwen-plus 默认关闭（均为实测）。"
             "开关思考经 extra_body 设 enable_thinking（如 {\"enable_thinking\": false}），"
             "思考长度经 thinking_budget（kimi-k3 不支持）。reasoning_effort 原样发送："
             "读取它的模型在 400 里列出各自接受的取值（多数含 none，none 关闭思考），"
             "在 qwen-plus / qwen-flash 上被忽略。开启思考时 qwen-plus 与 "
             "qwen3.5 开源版不接受 tool_choice 为 required（400）；内核只发 auto/none。"
             "chat content 不收文档块。"
             "条目（2026-12-10 逐个问过，账号目录里能应答 chat 的 86 个模型都有）："
             "max_tokens 是端点自己说的输出上限（拒绝超限值时给出的范围），端点不校验的"
             "取 models.dev；上下文长度取 models.dev，没有的模型（多为带日期的快照）不写；"
              "图像只在读出过一张纯色图的模型上声明。条目的 effort 表 off/low/medium/high "
              "四档写全。off 一档：Qwen 3.5–3.8 各系列、Qwen4 两个、Kimi K3 系列、"
              "DeepSeek V4.1 Flash 与 V4 Pro 0813、GLM 5–5.2、qwen3-vl-plus 是模型自己的 "
              "reasoning_effort: none；deepseek-v4-pro、deepseek-v4-flash-0731 是 "
              "thinking.type: disabled。关不了的写 never，宿主要 off 时 apply_preset "
              "报错：glm-5.3、glm-5.3-prime、glm-5.4、kimi-k2.7-code、qwen3.8-2.4t-a95b、"
              "qwen3.7-max-preview 及 2026-05-17 快照、MiniMax-M2.5（都是只能思考的"
              "模型）；glm-5.3 只认 low/high/max，medium 要的是 high。qwen-plus（会思考的"
              "快照）、qwen-flash、tongyi-xiaomi-analysis-pro 默认不思考又不读 "
              "reasoning_effort，任何档位都译成 enable_thinking: true（强度经 thinking_budget "
              "调，多数模型遵守；kimi-k3 系列不支持）。其余模型 low/medium/high 是内核的词"
               "原样发（逐个问过的只有 qwen3.8-flash、qwen3.5-27b、kimi-k3、"
               "deepseek-v4.1-flash）。"
               "2026-12-16 读官方文档补上 25 个没有表的条目，没有为它们向端点"
               "问过：kimi-k2.5、kimi-k2.6、qwen3-vl-plus 默认不思考、读 "
               "reasoning_effort（none 到 max，端点 12-10 在 400 里列过），"
               "off 什么都不发；qwen3-omni-flash、gui-plus-2026-02-26、"
               "qwen3-coder-flash 两个是混合思考、默认关闭、只认 enable_thinking，"
               "各档都译成 enable_thinking: true；deepseek-r1-distill-qwen-1.5b "
               "只能思考，off 写 never；qwen-plus 的三个快照（2025-01-25、"
               "04-28、11-05）、两个角色模型、qwen-mt 三个、qwen-long、qwen-max "
               "两个、qwen3.5 的 omni 四个、gui-plus 不思考，各档什么都不发"
               "（qwen-plus-2025-04-28 及之后的快照文档说是混合思考，端点 12-10 "
               "实测连 enable_thinking: true 也不思考，以实测为准）。"
               "qwen-doc-turbo、qwen-vl-ocr 两个、qwen3.5-ocr、"
               "tongyi-intent-detect-v3、tongyi-xiaomi-analysis-flash 文档没说"
               "思考模式，没有档位表。qwen3.8 两个、qwen4-max、kimi-k3 两个、"
               "deepseek-v4.1-flash 的表补上了 minimal/xhigh/max，qwen3.7-plus、"
               "qwen3.6-plus、qwen3.5-27b 补上了 minimal/xhigh，deepseek-v4-pro "
               "补上了 xhigh/max：都是端点 12-10 在 400 里列过的值，"
               "逐个发过的只有前面点名的四个。",
    }


QWEN = {
    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "transport": "chat",
    "document_format": "none",
    "models": _entries(_DASHSCOPE_BEIJING_CATALOG, _DASHSCOPE_BEIJING_ROWS),
    "notes": "阿里云百炼 OpenAI 兼容模式，北京地域的根地址——与 "
             "dashscope_beijing 是同一个端点，这里用的是通用 chat 前端，"
             "所以条目是同一份平台事实：目录的上限和档位表（多数问过端点，"
             "2026-12-16 按文档补的那些没有）。思考开关因模型而异，由条目的"
             "档位表按 reasoning_effort 选出的档位给出。chat content "
             "不收文档块。",
    }
