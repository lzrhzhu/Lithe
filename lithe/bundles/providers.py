"""Provider presets: known-good ``LLMConfig`` fields per OpenAI-compatible
vendor, as reusable data.

The kernel deliberately knows nothing about vendors — ``extra_body`` /
``default_headers`` are honest pipes, and deciding *which* fields a gateway
understands is the host's job. This bundle is where that job is done once,
for every host: each preset is a plain dict of ``LLMConfig`` constructor
kwargs (endpoint credentials excluded), maintained as community knowledge
that can expire — presets are **defaults under overrides, never truth**.

What a preset deliberately does and does not carry:

- ``base_url`` — the vendor's usual chat-completions root (the kernel
  appends ``/chat/completions``; ``responses`` presets carry the full
  endpoint URL instead, matching ``ResponsesTransport``).
- ``transport`` — usually ``"chat"``; presets on other protocols
  (``"responses"`` / ``"messages"``) name it, and so does a preset whose
  vendor has a frontend of its own registered by name (``"opencode_go"``,
  see :mod:`lithe.transports.vendors`).
- ``document_format`` — the document-content-block *dialect* the endpoint
  family accepts (see :mod:`lithe.bundles.documents`): ``"inline-file"``
  (OpenRouter family, incl. self-built routers speaking its format behind
  a custom ``base_url``), ``"files-api"`` (strict OpenAI chat-completions,
  two-step upload), or ``"none"`` (the endpoint takes no document blocks).
  Like every preset key it is a default under overrides — a profile's
  ``document_format`` field wins, because what matters is what the
  *gateway* accepts, not what the URL looks like.
- ``extra_body`` / ``default_headers`` — only fields that are safe for
  *every* model behind that endpoint. Model-specific switches (Qwen's
  ``enable_thinking``, GLM's ``thinking`` object, OpenRouter routing) stay
  in ``notes``: hard-coding them would break the other half of the models.
- ``max_tokens_by_model`` / ``context_window_by_model`` — the two knobs
  that are per-model by nature (and ``max_tokens`` is mandatory on one
  protocol). Kept as metadata next to ``notes``; :func:`apply_preset`
  turns each into the plain field for the model actually named, and only
  when the host left that field unset.
- ``pricing`` — omitted: prices vary per model, not per provider; set it
  on the profile that also pins the model.

Usage::

    from lithe.bundles.providers import apply_preset

    kwargs = apply_preset("zai", model="glm-4.6", api_key=KEY,
                          extra_body={"thinking": {"type": "enabled"}})
    cfg = LLMConfig(**kwargs)
"""
from __future__ import annotations

from typing import Any

# Keys that are LLMConfig fields vs. this module's own metadata.
_PRESET_META_KEYS = ("notes", "max_tokens_by_model", "context_window_by_model",
                     "adaptive_thinking")
_PRESET_CONFIG_KEYS = ("base_url", "transport", "document_format",
                       "extra_body", "default_headers", "pricing", "max_tokens",
                       "context_window")

# The per-model fields a preset may carry a ``<field>_by_model`` table for.
_BY_MODEL_FIELDS = ("max_tokens", "context_window")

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

# The Messages protocol's adaptive thinking mode per model family. The
# newest models take ONLY this mode (a manual ``type: "enabled"`` budget is
# a 400 on them); on 4.6 it is the recommended one and the manual budget is
# deprecated; older models do not know it. When the host turns thinking on
# via ``reasoning_effort``, the preset names adaptive for these families in
# ``extra_body["thinking"]["type"]`` (the transport reads it) — a host that
# sets the thinking object itself keeps the last word per key.
_ADAPTIVE_EFFORT_LEVELS = frozenset({"low", "medium", "high", "max", "xhigh"})
_ANTHROPIC_ADAPTIVE_THINKING: tuple[str, ...] = (
    "claude-fable-5", "claude-mythos-5", "claude-mythos-preview",
    "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6",
    "claude-sonnet-5", "claude-sonnet-4-6",
)

PRESETS: dict[str, dict[str, Any]] = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "transport": "chat",
        "document_format": "files-api",
        "notes": "官方端点对未知参数严格：extra_body 里只放确定支持的字段"
                 "（top_p/seed/response_format 等）。推理模型可改用 responses "
                 "transport（base_url 需为完整 /responses 端点 URL）。文档输入走"
                 "files-api 两步上传（先 POST /files 拿 file_id 再引用块）。",
    },
    "anthropic": {
        "base_url": "https://api.anthropic.com/v1",
        "transport": "messages",
        "document_format": "none",
        "notes": "Anthropic 官方端点，messages transport（内核拼接 /messages，"
                 "x-api-key 认证）。max_tokens 协议必填：未设置时按模型族补"
                 "默认值（opus-4/sonnet-4 系 32000，3.7 sonnet 与 4.5 haiku "
                 "64000，5 系 128000，3.5 系 8192），表外模型用传输层下限 4096；"
                 "超出所用模型上限时端点会 400 并说明上限，在档案里设 max_tokens 即可。"
                 "推理强度 reasoning_effort 开启思考：老模型用手动预算（low/medium/high → "
                 "2k/8k/16k，minimal 不开启）；只接受 adaptive thinking 的模型（5 系、"
                 "opus-4.7/4.8、4.6 系）预设自动改用 adaptive 模式，等级经 "
                 "output_config.effort 传；需精确预算经 extra_body 设 thinking 对象"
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
        "adaptive_thinking": _ANTHROPIC_ADAPTIVE_THINKING,
    },
    "zai": {
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "transport": "chat",
        "document_format": "none",
        "notes": "智谱开放平台。GLM 思考模型的 thinking 开关（如 "
                  '{"thinking": {"type": "enabled"}}）经 extra_body 按需开启；'
                  "非思考模型不要带。chat content 不收文档块，文档理解走"
                  "run_code 提取文本。",
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "transport": "chat",
        "document_format": "none",
        "notes": "DeepSeek 官方端点（chat-completions）。思考模式默认开启"
                  "（reasoning_effort 默认 high，取值 none/minimal/low/medium/high/"
                  "xhigh/ultra/max，none 关闭），也可经 extra_body 设 "
                  "{\"thinking\": {\"type\": \"disabled\"}} 关闭，两者都给时以 thinking "
                  "为准。带 tools 的请求要求当前工具循环（最后一条用户消息之后）里"
                  "每个助手轮都带 reasoning_content，端点补不回时返回 400：厂商前端 "
                  "transport=\"deepseek\" 按规则回传推理链（没有链的轮补空串），工具"
                  "循环请显式用它；本预设默认的 chat 兜底前端不回传，靠端点对自己"
                  "生成过的轮自行补回。max_tokens 取值 1 到 393216。chat content "
                  "不收文档块。",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "transport": "chat",
        "document_format": "inline-file",
        "notes": "归因头 HTTP-Referer / X-Title 经 default_headers 自带值设置；"
                  "路由（route/provider 等字段）与用量统计字段按需经 extra_body。"
                  "推理强度经 extra_body 的 reasoning 对象（如 "
                  '{"reasoning": {"effort": "high"}}，预算制模型可用 '
                  "max_tokens）；模型能力见 /models 的 supported_parameters。"
                  "文档输入用内联 file 块（filename + file_data data-URL），"
                  "自建的同格式路由同样适用，只需改 base_url。",
    },
    "qwen": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "transport": "chat",
        "document_format": "none",
        "notes": "阿里云百炼 OpenAI 兼容模式。Qwen3 系列的 enable_thinking 等"
                  "开关因模型而异，经 extra_body 按所用模型设置。chat content "
                  "不收文档块。",
    },
    "moonshot": {
        "base_url": "https://api.moonshot.cn/v1",
        "transport": "chat",
        "document_format": "none",
        "notes": "Kimi 系列模型。chat content 不收文档块。",
    },
    "opencode_go": {
        "base_url": "https://opencode.ai/inference/go",
        "transport": "opencode_go",
        "document_format": "none",
        "notes": "OpenCode Go 订阅的网关根地址（只核对过 Go：按量付费的根地址"
                 " https://opencode.ai/inference 用 Go 密钥是 402，其余行为没有验证）。"
                 "一个 key 走三种协议：前端按模型"
                 "选路径（claude-* 走 Messages，gpt-* 走 Responses，其余走 chat），"
                 "认证统一为 Bearer。每个请求带 x-opencode-session，值为 "
                 "LLMConfig.session_id（未设置时用 run_id）：Go 必需，也是 chat 路径"
                 "提示缓存命中的键——换一个会话标识，同样的前缀要重新全价计费；"
                 "要跨运行命中就把它放进 AgentContext.extra[\"session_id\"]。"
                 "免费模型只对 "
                 "OpenCode 本身开放，其他客户端会被拒。usage.cost 是网关报告的实际"
                 "费用（Go 额度内为 0），内核直接采用。",
    },
    "dashscope_beijing": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "transport": "dashscope_beijing",
        "document_format": "none",
        "notes": "阿里云百炼（DashScope）OpenAI 兼容模式，华北2（北京）地域的共享域名。"
                 "只核对过这一地域：密钥按地域绑定，北京密钥在新加坡地域的根地址上是 401，"
                 "其余地域与北京地域的业务空间专属域名"
                 "（{WorkspaceId}.cn-beijing.maas.aliyuncs.com）都没有验证。"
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
                 "chat content 不收文档块。",
    },
}


def known_providers() -> list[str]:
    """Sorted preset names (for wizards, completion, and error messages)."""
    return sorted(PRESETS)


def _raw_preset(name: str) -> dict:
    """The preset dict for *name*, metadata included. Raises
    :class:`ValueError` for an unknown name — a typo'd provider must fail
    loudly, not silently run without its defaults."""
    preset = PRESETS.get((name or "").strip().lower())
    if preset is None:
        raise ValueError(
            f"未知 provider：{name!r}（可用：{', '.join(known_providers())}）")
    return preset


def get_preset(name: str) -> dict:
    """The preset for *name* (config keys only, ``notes`` stripped)."""
    preset = _raw_preset(name)
    return {k: v for k, v in preset.items() if k in _PRESET_CONFIG_KEYS}


def apply_preset(provider: str, **overrides: Any) -> dict[str, Any]:
    """Merge a provider preset under host overrides → ``LLMConfig`` kwargs.

    Scalar fields (``base_url``, ``transport``, ...): an override wins
    outright. Dict fields (``extra_body``, ``default_headers``): merged
    key-wise with the override winning per key, so a preset can contribute
    a baseline and the host add one field without clobbering the rest.
    ``None`` overrides are skipped (unset), and ``notes`` never leaks into
    the result. Credentials (``model`` / ``api_key``) always come from the
    caller — a preset describes an endpoint, not an account.

    A preset's ``<field>_by_model`` tables (``max_tokens``, ``context_window``)
    resolve against the override's ``model`` only when neither side set the
    field: the longest family name contained in the model id wins, and a
    model no entry names leaves the field to the transport's own default.
    An ``adaptive_thinking`` family list names the Messages protocol's
    adaptive thinking mode (in ``extra_body``) for its models, and only when
    the host turned thinking on through ``reasoning_effort``.
    """
    preset = _raw_preset(provider)
    merged = {k: v for k, v in preset.items() if k in _PRESET_CONFIG_KEYS}
    for key, value in overrides.items():
        if value is None:
            continue
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            combined = dict(merged[key])
            combined.update(value)
            merged[key] = combined
        else:
            merged[key] = value
    model = overrides.get("model")
    if isinstance(model, str):
        for field in _BY_MODEL_FIELDS:
            if field in merged:
                continue
            table = preset.get(f"{field}_by_model") or ()
            for family, value in sorted(table, key=lambda entry: -len(entry[0])):
                if family in model.lower():
                    merged[field] = value
                    break
        # Thinking on, for a model that takes the adaptive mode: name it.
        # The host's own thinking object keeps the last word per key.
        if overrides.get("reasoning_effort") in _ADAPTIVE_EFFORT_LEVELS and any(
                family in model.lower() for family in preset.get("adaptive_thinking") or ()):
            extra = dict(merged.get("extra_body") or {})
            host_thinking = extra.get("thinking")
            extra["thinking"] = {"type": "adaptive", **(
                host_thinking if isinstance(host_thinking, dict) else {})}
            merged["extra_body"] = extra
    return merged


__all__ = ["PRESETS", "apply_preset", "get_preset", "known_providers"]
