"""DeepSeek's official endpoint and the ``deepseek`` preset."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import _LOW_HIGH_MAX
from lithe.bundles.providers._tables import _entries


# What DeepSeek's official catalog (``GET /models``, with the key) said on
# 2026-12-09 of each model it lists, as ``(context window, output limit,
# input modalities)``; the endpoint serves chat-completions only, so no
# protocol is named. Both limits are the endpoint's own: a ``max_tokens``
# outside ``[1, 393216]`` is refused with that range named, and the
# documentation gives the same range (sent none, the endpoint's default is
# 8K, 64K with thinking, 128K at effort ``max``). The modalities are the
# catalog's own line as its documentation prints it — ``input_modalities``:
# ``["text", "image"]`` on ``deepseek-flash``, the one model the vision
# guide names, ``["text"]`` on ``deepseek-v4-pro``, "not supported" there —
# read on 2026-12-10, and what the live catalog states of both models when
# it is asked (``examples/verify_vendors.py deepseek``, the same day). No
# image was sent to either model; the output limit was, as each entry's
# ``max_tokens``, and both models took it. A document is no modality
# there: ``deepseek-flash`` answers
# from one uploaded to the Files API and named by ``file_id``, which none
# of the kernel's dialects writes (the preset's notes say how). The ids the
# endpoint answers with ``deepseek-flash`` are not listed and have no
# entry: ``deepseek-v4-flash`` and ``deepseek-v4-flash-vision-exp``, which
# the documentation still routes there, and ``deepseek-chat`` and
# ``deepseek-reasoner``, which it says stopped on 2026-07-24 and which the
# endpoint still took on 2026-12-09.
_DEEPSEEK_CATALOG: dict[str, tuple[int, int, tuple[str, ...]]] = {
    "deepseek-flash": (1048576, 393216, ("text", "image")),
    "deepseek-v4-pro": (1048576, 393216, ("text",)),
}

# What was asked of the endpoint for a model, 2026-12-09: each model's
# effort table. Both models think by default and are switched off by their
# own ``reasoning_effort: "none"`` (``thinking: {"type": "disabled"}`` does
# it too), asked through the runtime on 2026-12-10: switched off, a reply
# carries no chain and no reasoning count. The levels are the four the
# documentation names (read on 2026-12-16: the API reference's enum is
# ``none`` / ``low`` / ``high`` / ``max``, ``high`` the default; minimal,
# medium, xhigh and ultra are aliases kept for older software, mapping to
# low, high, high and max), so the tier between asks for ``high``. The
# endpoint's 422 names those eight raw values, and a raw ``medium`` is what
# the table sent until that day; ``ultra`` is no tier of the kernel's and
# is left to the host's word.
_DEEPSEEK_CHECKED: dict[str, dict[str, Any]] = {
    "deepseek-flash": {"effort": _LOW_HIGH_MAX},
    "deepseek-v4-pro": {"effort": _LOW_HIGH_MAX},
}


DEEPSEEK = {
    "base_url": "https://api.deepseek.com",
    "transport": "chat",
    "document_format": "none",
    "models": _entries(_DEEPSEEK_CATALOG, _DEEPSEEK_CHECKED),
    "notes": "DeepSeek 官方端点（chat-completions）。思考模式默认开启"
              "（reasoning_effort 默认 high，取值 none/minimal/low/medium/high/"
              "xhigh/ultra/max，none 关闭），也可经 extra_body 设 "
              "{\"thinking\": {\"type\": \"disabled\"}} 关闭，两者都给时以 thinking "
              "为准。带 tools 的请求要求当前工具循环（最后一条用户消息之后）里"
              "每个助手轮都带 reasoning_content，端点补不回时返回 400：厂商前端 "
              "transport=\"deepseek\" 按规则回传推理链（没有链的轮补空串），工具"
              "循环请显式用它；本预设默认的 chat 兜底前端不回传，靠端点对自己"
              "生成过的轮自行补回。max_tokens 取值 1 到 393216。"
              "条目（2026-12-09 核对，12-10 经内核逐条在线核对）：目录的两个模型 "
              "deepseek-flash、"
              "deepseek-v4-pro 各一条，上下文 1048576、输出上限 393216 都是目录"
              "和端点自己说的；有了条目，这两个模型的每个请求都带 "
              "max_tokens: 393216（12-10 实测两个模型都接受；宿主自己设的 "
              "max_tokens 仍然优先；不设时端点"
               "默认 8K，思考模式 64K、effort 为 max 时 128K），上下文长度"
               "也让内核的中途裁剪按 token 校准。档位表是文档列的四个值"
               "（2026-12-16 读 API 参考）：off 一档是模型自己的 "
               "reasoning_effort: none，low/high/max 照发，medium 要的是 high；"
               "minimal、medium、xhigh、ultra 是为兼容旧软件留的别名，端点的 "
               "422 也列这八个原值（此前 medium 是原样发的）。"
              "输入模态取目录的 input_modalities（2026-12-10 读文档，同日在线"
              "核对，目录自己说的与条目一致；没有给模型发过图像）："
              "deepseek-flash 收文本和图像（image_url 里放 base64 "
              "data URL 或 http(s) 网址，JPEG/PNG/GIF/WebP），deepseek-v4-pro "
              "只有文本。文档：deepseek-flash 能回答上传到 Files API 的文件"
              "（PDF、Office 等，上传时 purpose 选 text_recognition 或 "
              "rich_layout_recognition，按页计费），对话里用 "
              "{\"type\": \"file\", \"file_id\": ...} 引用，不支持在请求里直接传"
              "文件内容；内核的 files-api 方言用的 purpose 和块形状都不同，条目"
              "不声明文档方言，文档理解走 run_code 提取文本。"
              "别名 deepseek-v4-flash、deepseek-v4-flash-vision-exp（文档说"
              "仍可调用）和 deepseek-chat、deepseek-reasoner（文档说 "
              "2026-07-24 起停用，12-09 实测仍能调）都由 deepseek-flash 应答，"
              "没有条目。chat content 不收文档块。",
    }
