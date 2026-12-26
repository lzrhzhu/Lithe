"""Moonshot's Kimi open platform, its mainland-China root, and the two
presets that reach it: ``moonshot_cn``, on the vendor frontend, and
``moonshot``, on the generic chat frontend."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import _EFFORT_NEVER, _LOW_HIGH_MAX, _OFF_ALONE
from lithe.bundles.providers._tables import _entries


# What Moonshot's mainland-China catalog (``GET /v1/models``, with the key)
# said on 2026-12-09 of each model it lists, as ``(context window, output
# limit, input modalities)``; the endpoint serves chat-completions only, so
# no protocol is named. The output limit is ``None``: the endpoint states
# none — its default is 131072, it refused no value up to two million, and
# the limit counts the chain, so a small one is spent before the answer.
# (The documentation says the K3 series takes ``max_completion_tokens`` up
# to 1048576; that was not asked of the endpoint, and is not sent.) The
# modalities are the documentation's, read on 2026-12-10: every model
# listed takes text, image and video — the vision guide names the K3
# series, the overview the K2 models too — an image as a base64
# ``image_url``, a video as ``ms://<file-id>``; asked the same day, the
# catalog's own ``supports_image_in`` / ``supports_video_in`` were true of
# all five models. No image was sent to a model. A document
# is no modality there: the platform's way is to upload one for extraction
# and put the text in the prompt, and an inline file block is a 400. The
# documentation retires the K2 models at the end of 2026, and lists
# ``kimi-k3.1-pro-highspeed``, which this account's catalog did not: no
# entry for it.
_MOONSHOT_CN_CATALOG: dict[str, tuple[int | None, int | None, tuple[str, ...]]] = {
    "kimi-k3": (1048576, None, ("text", "image", "video")),
    "kimi-k3.1-pro": (1048576, None, ("text", "image", "video")),
    "kimi-k2.6": (262144, None, ("text", "image", "video")),
    "kimi-k2.7-code": (262144, None, ("text", "image", "video")),
    "kimi-k2.7-code-highspeed": (262144, None, ("text", "image", "video")),
}

# What was asked of the endpoint for a model, 2026-12-09: each model's
# effort table. Every model thinks by default. ``reasoning_effort: "none"``
# switches it off on the K3 series and on ``kimi-k2.6`` (``thinking:
# {"type": "disabled"}`` does it too); the ``kimi-k2.7-code`` pair takes
# neither (400 ``invalid thinking: only type=enabled is allowed for this
# model``), so its ``off`` is :data:`OFF_NEVER`. The catalog names
# ``low`` / ``high`` / ``max`` for the K3 series (``max`` the default) and
# no ``medium``: a value it does not name is a 200 with thinking still on,
# so the tier between asks for the model's ``high``. ``kimi-k2.6`` takes
# the field for its ``none`` alone (the documentation says it does not
# support ``reasoning_effort``): every level sends nothing. Each ``off``
# was asked through the runtime on 2026-12-10: switched off, no chain comes
# back — the K3 models send no reasoning count with it, ``kimi-k2.6``
# counts one reasoning token for the chain that came back empty, by either
# field that switches its thinking off.
_MOONSHOT_CN_CHECKED: dict[str, dict[str, Any]] = {
    "kimi-k3": {"effort": _LOW_HIGH_MAX},
    "kimi-k3.1-pro": {"effort": _LOW_HIGH_MAX},
    "kimi-k2.6": {"effort": _OFF_ALONE},
    "kimi-k2.7-code": {"effort": _EFFORT_NEVER},
    "kimi-k2.7-code-highspeed": {"effort": _EFFORT_NEVER},
}


MOONSHOT_CN = {
    "base_url": "https://api.moonshot.cn/v1",
    "transport": "moonshot_cn",
    "document_format": "none",
    "models": _entries(_MOONSHOT_CN_CATALOG, _MOONSHOT_CN_CHECKED),
    "notes": "Moonshot 的 Kimi 开放平台，中国大陆地域的根地址（只核对过这一地域：密钥按平台"
             "发放，这里的密钥在国际平台 api.moonshot.ai 上是 401）。K3 系列（kimi-k3、"
             "kimi-k3.1-pro）默认始终思考，回传的推理链计入输入 token：前端按 "
             "LLMConfig.reasoning_replay / reasoning_scope 回传（默认只回传当前工具循环；"
             "官方要求多轮对话也原样回传，对应 reasoning_scope=\"conversation\"），"
             "没有链的轮不补字段，端点不要求也不拒绝。推理强度 reasoning_effort 取 "
             "low/high/max（默认 max），其余取值不报错、照常思考；关闭思考用 "
             "reasoning_effort: \"none\" 或经 extra_body 设 "
             "{\"thinking\": {\"type\": \"disabled\"}}。temperature/top_p/n/penalty 固定为 "
             "1.0/0.95/1/0，传其他值是 400（如 invalid temperature: only 1 is allowed "
             "for this model），不要设置。max_tokens（前端写作 max_completion_tokens）"
             "包含推理 token：设小了会被思考用完（finish_reason=length、正文为空），"
             "建议不设（端点默认 131072）。开启思考时指定工具的 tool_choice 是 400；"
             "内核只发 auto/none。提示缓存自动生效、按前缀命中，不需要会话标识。"
             "这个端点在过载时回 429 `engine_overloaded_error`（不带 Retry-After），"
             "按账号档位还有很紧的限速；把 LLMConfig.sleep_429 设成几十秒，内核的重试"
              "才有地方等。chat content 不收文档块（内联 file 块是 400）。"
               "条目（2026-12-09 核对，12-10 经内核逐条在线核对）：目录的五个"
               "模型各一条，上下文长度取目录"
               "（K3 系列 1048576，K2 系列 262144）；输出上限不写——端点自己不说"
               "上限、默认 131072，设小了会被思考用完（文档说 K3 系列最大可设"
                " 1048576，输入加输出超过窗口时 API 会自动调低）。effort 表四档"
                "写全。off 一档："
                "kimi-k3、kimi-k3.1-pro、kimi-k2.6 是模型自己的 reasoning_effort: "
                "none（文档说 K3 不支持 thinking、kimi-k2.6 不支持 "
                "reasoning_effort，关 kimi-k2.6 用 thinking.type: disabled——两种"
                "写法 12-09 都实测关得掉；12-10 实测关掉后 K3 两个不带回推理链、"
                "也不计推理 token，kimi-k2.6 带回空链、计 1 个推理 token，两种"
                "写法一样）；kimi-k2.7-code 两个关不掉（400 invalid thinking: only "
                "type=enabled is allowed for this model），off 写 never，宿主要 off "
                "时 apply_preset 报错。K3 两个目录给 low/high/max、没有 medium，"
                "表里 low→low、medium→high、high→high、max→max；"
                "kimi-k2.6 除 off 外各档什么都不发。"
               "输入模态取文档（2026-12-10 读，同日在线核对：目录的 "
               "supports_image_in / supports_video_in 对五个模型都是真；没有给"
               "模型发过图像）：五个模型都收"
               "文本、图像和视频，图像是 image_url 里放 base64 data URL（不支持"
               "公网网址），视频是 ms://<file-id>。文档问答的办法是把文件上传"
               "（purpose=file-extract）抽取成文本再放进提示词，对话里没有文档块"
               "（内联 file 块是 400）。K2 三个文档说 2026 年 12 月底全面下线；"
               "文档还列了 kimi-k3.1-pro-highspeed，12-09 这个账号的目录里没有，"
               "12-10 目录还是这五个，没有条目。",
    }


MOONSHOT = {
    "base_url": "https://api.moonshot.cn/v1",
    "transport": "chat",
    "document_format": "none",
    "models": _entries(_MOONSHOT_CN_CATALOG, _MOONSHOT_CN_CHECKED),
    "notes": "Kimi 开放平台中国大陆地域的根地址——与 moonshot_cn 是同一个"
             "端点，这里用的是通用 chat 前端，所以条目是同一份平台事实"
             "（问过端点的档位表、目录的上下文长度）。要前端按规则回传"
             "推理链、把上限写成 max_completion_tokens，用 moonshot_cn。"
             "chat content 不收文档块。",
    }
