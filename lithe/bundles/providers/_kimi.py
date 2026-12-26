"""Kimi Code's models and the ``kimi_code_cn`` preset."""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import OFF_NEVER, _LOW_HIGH_MAX, _OFF_ALONE
from lithe.bundles.providers._tables import _entries


# What Kimi Code's documentation said of each model ID it lists that is
# not retiring, as ``(context window, output limit, input modalities)``:
# the model configuration page under https://www.kimi.com/code/docs/ on
# 2026-12-13, and the same page on 2026-12-24 for ``k3.2-flash``, which
# joined the plan on 2026-12-21; the API serves chat-completions beside
# two other protocols, so none is named. **Asked of no endpoint** either
# day: no Kimi Code key was at hand, and the subscription is for
# interactive use. The context window is the one every plan that can call
# the model has — the documentation gives the K3.1 Pro pair "up to
# 1048576 (for higher-tier members)", a Pro / Allegretto plan and above,
# and refuses the others past 256K (403) — so a higher-tier host raises
# it; K2.8 Preview's and K3.2 Flash's 1048576 is every plan's that has the
# model, the lowest plan that runs them included. No output limit is
# stated, so none is written. The modalities are the page's own. ``k3``
# and ``k3-256k`` have no entry: on 2026-12-13 the page said they retire
# on 2026-12-18, and on 2026-12-24 it still lists them, "retiring soon",
# with no date.
_KIMI_CODE_CN_CATALOG: dict[str, tuple[int | None, int | None, tuple[str, ...]]] = {
    "k3.2-flash": (1048576, None, ("text", "image", "video")),
    "k3.1-pro": (262144, None, ("text", "image", "video")),
    "k3.1-pro-highspeed": (262144, None, ("text", "image", "video")),
    "kimi-for-coding": (1048576, None, ("text", "image", "video")),
    "kimi-for-coding-highspeed": (262144, None, ("text", "image", "video")),
}

# Each model's effort table, read of the same page's mapping table and
# asked of no endpoint: on 2026-12-13 of four models, on 2026-12-24 of
# ``k3.2-flash``, which takes the K3.1 Pro pair's. The endpoint takes
# ``low`` / ``high`` / ``max`` and maps ``medium`` to ``high`` and
# ``xhigh`` / ``ultra`` to ``max`` itself (``minimum`` and ``light`` to
# ``low``, says the page of 2026-12-24); the kernel's ``minimal`` is in
# neither list and is a 400 there, so it is said as the model's own
# ``low``, and the tier between asks for ``high`` in the table rather
# than through the endpoint's mapping. ``off`` is a value where the
# documentation says what it does: on K2.8 Preview and K2.7 Code
# Highspeed a request with thinking switched off is served by K2.8
# Preview without thinking. The K3.1 Pro pair takes none (400 ``K3.1
# Pro does not support disabled thinking mode``), and K3.2 Flash none
# either (400, says the page of 2026-12-24): their ``off`` is
# :data:`OFF_NEVER`. K2.7 Code Highspeed "does not support adjustable
# thinking effort": every level of its own sends nothing.
_KIMI_CODE_LEVELS = {**_LOW_HIGH_MAX, "minimal": "low", "xhigh": "max"}
_KIMI_CODE_CN_ROWS: dict[str, dict[str, Any]] = {
    "k3.2-flash": {"effort": {**_KIMI_CODE_LEVELS, "off": OFF_NEVER}},
    "k3.1-pro": {"effort": {**_KIMI_CODE_LEVELS, "off": OFF_NEVER}},
    "k3.1-pro-highspeed": {"effort": {**_KIMI_CODE_LEVELS, "off": OFF_NEVER}},
    "kimi-for-coding": {"effort": _KIMI_CODE_LEVELS},
    "kimi-for-coding-highspeed": {"effort": _OFF_ALONE},
}


KIMI_CODE_CN = {
    "base_url": "https://api.kimi.com/coding/v1",
    "transport": "kimi_code_cn",
    "document_format": "none",
    "models": _entries(_KIMI_CODE_CN_CATALOG, _KIMI_CODE_CN_ROWS),
    "notes": "Kimi Code（会员订阅的编程 API，即 Coding Plan）在中国大陆的根地址；"
             "海外根地址 https://api.kimi.ai/coding/v1 是同一套 API，把 base_url "
             "改成它即可。密钥在 Kimi Code 控制台（kimi.com/code/console）创建，"
             "和 Kimi 开放平台（api.moonshot.cn，即 moonshot_cn 预设）的密钥、地址"
             "不能混用：拿错是 401 Invalid Authentication。计费是会员额度（所有设备"
             "和密钥共用：滚动 5 小时窗口，加月度总量），不是按量付费；额度用完是 "
             "429，套餐不含某个模型或 1M 上下文是 403，端点在正文里说明。"
             "开启思考时，工具循环里调用过工具的助手轮必须带 reasoning_content，"
             "否则 400（thinking is enabled but reasoning_content is missing in "
             "assistant tool call message）：前端 transport=\"kimi_code_cn\" 按规则"
             "回传推理链（没有链的轮补空串），本预设就用它；通用的 chat 兜底前端"
             "不回传，工具循环会撞上这个 400。思考程度 reasoning_effort 取 "
             "low/high/max（K3.2 Flash、K3.1 Pro 两个默认 high，kimi-for-coding "
             "默认 max）；"
             "minimal 端点不认（400），条目把它说成 low。K3.2 Flash 和 K3.1 Pro "
             "两个只支持思考"
             "模式，关闭是 400，off 一档写 never，宿主要 off 时 apply_preset 报错；"
             "kimi-for-coding 和 "
             "kimi-for-coding-highspeed 的 off（reasoning_effort: none）会让端点"
             "改用无思考的 K2.8 Preview 应答。effort 表四档写全：low→low、"
             "medium→high、high→high、max→max、xhigh→max。kimi-for-coding-highspeed "
             "不支持调整思考程度，除 off 外各档什么都不发。模型 ID 要照写："
             "k3.2-flash、k3.1-pro、"
             "k3.1-pro-highspeed、kimi-for-coding、kimi-for-coding-highspeed；"
             "写错不会报错，而是悄悄兜底到无思考的 K2.8 Preview。k3、k3-256k "
             "即将下线（2026-12-24 的页面还列着，没有给日期），没有条目。"
             "上下文长度：k3.2-flash 和 kimi-for-coding 是 1048576；"
             "K3.1 Pro 两个写 262144（能调用它们的档位都有这么大），Pro 及以上"
             "档位在配置里把 context_window 设成 1048576。一次请求的 messages "
             "总大小上限 2 MB，超出是 400。同一会话里换模型或换思考程度会让"
             "上下文缓存失效。User-Agent 必须是工具的真实标识，篡改客户端标识"
             "违反 Kimi Code 的使用规定：内核发 lithe/<版本>，宿主要用自己的名字"
             "就经 default_headers 设真实的。订阅只供交互式使用，不要拿它跑脚本化"
             "的批量任务。文档在 kimi.com/code/docs。"
             "**本预设和前端读自 2026-12-13 的官方文档（k3.2-flash 一条读自 "
             "2026-12-24），没有向端点问过任何一件事**"
             "（当时没有 Kimi Code 密钥，订阅也不允许脚本调用）；第一次实际跑"
             "工具循环就是核对，结果应记回前端的文件说明。",
    }
