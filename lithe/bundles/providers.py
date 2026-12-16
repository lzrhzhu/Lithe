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
  ``"dashscope_beijing"``, ``"moonshot_cn"``, ``"kimi_code_cn"``, see
  :mod:`lithe.transports.vendors`).
- ``document_format`` — the document-content-block *dialect* the endpoint
  family accepts (see :mod:`lithe.bundles.documents`): ``"inline-file"``
  (OpenRouter family, incl. self-built routers speaking its format behind
  a custom ``base_url``), ``"files-api"`` (strict OpenAI chat-completions,
  two-step upload), or ``"none"`` (the endpoint takes no document blocks).
  Like every preset key it is a default under overrides — a profile's
  ``document_format`` field wins, because what matters is what the
  *gateway* accepts, not what the URL looks like.
- ``extra_body`` / ``default_headers`` — only fields that are safe for
  *every* model behind that endpoint. A switch that is one model's (Qwen's
  ``enable_thinking``, GLM's ``thinking`` object) belongs to that model's
  entry, below; in ``notes`` it is advice for a host, not a default.
- ``models`` — one entry per model id the platform's catalog lists, saying
  what is true of that model *on that platform*. On an aggregator that is
  not what is true of the model elsewhere: the same model takes other
  effort values, is asked to think in another shape and carries another id
  from platform to platform, so nothing is shared between platforms. An
  entry carries:

  - ``protocol`` — which of the gateway's protocols the model is sent
    through (``"chat"`` / ``"responses"`` / ``"messages"``) where the
    gateway serves several; it becomes ``LLMConfig.protocol``.
  - the model's defaults for ``context_window`` / ``max_tokens`` /
    ``document_format`` / ``reasoning_replay`` / ``reasoning_scope`` /
    ``extra_body``.
  - ``effort`` — the model's effort table, one layer: ``knob``, the field
    its thinking controls are spelled in on this platform, and one cell
    per kernel tier (:data:`EFFORT_TIERS` — ``off`` / ``low`` / ``medium``
    / ``high``, beside the levels a platform carries past them,
    ``minimal`` / ``xhigh`` / ``max``) holding the value the model takes
    for it in its own vocabulary. A fold is data too: a platform with no
    word for ``medium`` names the word its ``medium`` asks for. A host's
    ``reasoning_effort`` selects the cell and :func:`apply_preset` writes
    it through the knob as ``LLMConfig`` fields (:data:`EFFORT_KNOBS`).
    Every table names all four tiers, so :func:`effort_levels` is what a
    host may ask for. A cell of ``None`` keeps the field off the wire, and
    :data:`OFF_NEVER` in the ``off`` cell says the model cannot be
    switched off — a host asking for it is told so here, with the model
    named, instead of by the endpoint's 400.
  - ``input`` — the modalities the model takes, for a host deciding what
    to send it. It goes on no wire itself.

  A model no entry names keeps the platform's fields alone. A field to
  be sent is written here only where a request of that shape was answered
  by the live endpoint. Limits and modalities are the platform's own
  catalog values, asked of the endpoint once on the day they were written
  (the output limit as a request's ``max_tokens``, an image where
  ``image`` is named), and expire like any preset.

  OpenCode Go's entries are two tables read side by side:
  :data:`_GO_CATALOG`, the catalog's line per model, and
  :data:`_GO_CHECKED`, what was asked of the endpoint for it — so the
  first can be taken from the catalog again without touching the second
  (:func:`_entries`). DashScope's Beijing endpoint lists ids and nothing
  else in its catalog, so its first table is what could be asked of the
  endpoint and read of the platform's documentation instead: the output
  limit it names when it refuses one, a context window where a source
  states one, ``image`` where it read one. DeepSeek's official endpoint and
  Moonshot's mainland-China one are read the way Go's are: the first table
is the catalog's limits per model — DeepSeek's says its output limit too
— and the effort tables are the second; each serves chat-completions only,
  so no entry names a protocol. Their modalities were read of each
  platform's documentation on 2026-12-10 (DeepSeek's catalog states them,
  Moonshot's does through its capability flags) and asked of neither
  endpoint: an image was sent to no model of either. Kimi Code's are the
  one table read of a documentation alone — the subscription's API, asked
  of no endpoint when it was written on 2026-12-13 — and its tables say so.
  The relay's (:data:`_TINYTIPS_RELAY_MODELS`) is the maintainer's own: one
  entry per model its ``/responses`` entry serves, the limits the
  upstream's own, and one effort table for the one spelling the relay
  carries through to every upstream.
- ``max_tokens_by_model`` / ``context_window_by_model`` — the two knobs
  that are per-model by nature (and ``max_tokens`` is mandatory on one
  protocol), by model *family*: the fallback for an id a relay decorates
  (``us.anthropic.claude-sonnet-4-5-20250929-v1:0`` carries its family's
  name). Kept as metadata next to ``notes``; :func:`apply_preset` turns
  each into the plain field for the model actually named, and only when
  the host left that field unset.
- ``pricing`` — omitted: prices vary per model, not per provider; set it
  on the profile that also pins the model.

Usage::

    from lithe.bundles.providers import apply_preset

    kwargs = apply_preset("zai", model="glm-4.6", api_key=KEY,
                          extra_body={"thinking": {"type": "enabled"}})
    cfg = LLMConfig(**kwargs)

    # the model's entry on its platform: its limits, and its own spelling
    # of an effort level
    kwargs = apply_preset("opencode_go", model="claude-haiku-5-5", api_key=KEY,
                          reasoning_effort="low")
"""
from __future__ import annotations

from typing import Any

# Keys that are LLMConfig fields vs. this module's own metadata.
_PRESET_META_KEYS = ("notes", "models", "max_tokens_by_model", "context_window_by_model",
                     "adaptive_thinking")
_PRESET_CONFIG_KEYS = ("base_url", "transport", "document_format",
                       "extra_body", "default_headers", "pricing", "max_tokens",
                       "context_window")

# What a model entry may hold: the LLMConfig fields that are the model's
# (the address and the key are the endpoint's, the account's), what only
# describes it, and its effort table.
_MODEL_CONFIG_KEYS = ("protocol", "context_window", "max_tokens",
                      "document_format", "reasoning_replay", "reasoning_scope",
                      "extra_body")
_MODEL_INFO_KEYS = ("input",)
_PROTOCOLS = ("chat", "responses", "messages")
_INPUTS = ("text", "image", "pdf", "audio", "video")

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

# The kernel's effort tiers: the vocabulary a host asks in, whatever the
# platform. Every effort table names all four, so a host's selector shows
# the same tiers for every model and :func:`effort_levels` answers what may
# be asked for — where a table naming only the tiers asked of the endpoint
# left most models with ``off`` alone. A platform may carry levels past the
# four; a table names those where it has them.
EFFORT_TIERS: tuple[str, ...] = ("off", "low", "medium", "high")
EFFORT_EXTRA_TIERS: tuple[str, ...] = ("minimal", "xhigh", "max")
_EFFORT_LEVELS = frozenset(EFFORT_TIERS + EFFORT_EXTRA_TIERS)

# The ``off`` cell's third state, after a value and ``None`` (nothing to
# send: the model does not think unless asked). Written for a model that
# thought through every spelling asked of it: :func:`apply_preset` refuses
# a host's ``off`` there, naming the model, instead of sending a word for
# the endpoint's 400 to explain.
OFF_NEVER = "never"

# The knobs: the field a model's thinking controls are spelled in on its
# platform — one per effort table — and what :func:`apply_preset` writes
# for a tier's value through it. Each is a shape a live endpoint answered
# with, the tables below naming where (``reasoning`` alone is a platform's
# documentation, asked of no endpoint by this module yet); one is added
# when an endpoint shows it, never ahead of it. A level is the platform's
# own word unless the cell says otherwise.
#
# - ``reasoning_effort`` — the word, top-level (a Responses path's
#   frontend spells it ``reasoning.effort`` itself); ``off`` is the word
#   in its cell, a model's own ``none``.
# - ``reasoning`` — the word as ``reasoning: {"effort": ...}``, the object
#   OpenRouter's family reads on chat-completions.
# - ``adaptive`` — the Messages protocol's adaptive mode:
#   ``thinking: {"type": "adaptive"}`` beside ``output_config.effort``;
#   ``off`` is a ``thinking.type`` word.
# - ``thinking`` — levels are top-level ``reasoning_effort`` words and
#   ``off`` a ``thinking.type`` word: a model switched off by the object
#   and asked for intensity by the field.
# - ``enable_thinking`` — ``enable_thinking: true`` with no intensity to
#   ask for; ``off`` sends ``false``, or nothing where the cell is ``None``.
EFFORT_KNOBS: tuple[str, ...] = (
    "reasoning_effort", "reasoning", "adaptive", "thinking", "enable_thinking")

# The Messages protocol's adaptive thinking mode per model family. The
# newest models take ONLY this mode (a manual ``type: "enabled"`` budget is
# a 400 on them); on 4.6 it is the recommended one and the manual budget is
# deprecated; older models do not know it. When the host turns thinking on
# via ``reasoning_effort``, the preset names adaptive for these families in
# ``extra_body["thinking"]["type"]`` (the transport reads it) — a host that
# sets the thinking object itself keeps the last word per key.
_ANTHROPIC_ADAPTIVE_THINKING: tuple[str, ...] = (
    "claude-fable-5", "claude-mythos-5", "claude-mythos-preview",
    "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6",
    "claude-sonnet-5", "claude-sonnet-4-6",
)

# The tables several models share, each flat as any entry's own: a cell
# holds the model's word, so a tier keeps its own name wherever the
# platform takes the kernel's word as given — which is all that was asked
# of most models besides ``off``.
_EFFORT_NONE = {"knob": "reasoning_effort",
                "off": "none", "low": "low", "medium": "medium", "high": "high"}
_EFFORT_DEFAULT_OFF = {"knob": "reasoning_effort",
                       "off": None, "low": "low", "medium": "medium", "high": "high"}
_EFFORT_NEVER = {"knob": "reasoning_effort",
                 "off": OFF_NEVER, "low": "low", "medium": "medium", "high": "high"}
_THINKING_OFF = {"knob": "thinking",
                 "off": "disabled", "low": "low", "medium": "medium", "high": "high"}
_ADAPTIVE = {"knob": "adaptive", "off": "disabled", "low": "low",
             "medium": "medium", "high": "high", "max": "max", "xhigh": "xhigh"}
# Thinking asked for where the model reads no effort field at all, and
# cannot tell one level from another.
_ENABLE_THINKING = {"knob": "enable_thinking", "off": None, "low": True,
                    "medium": True, "high": True,
                    "minimal": True, "xhigh": True, "max": True}
# A platform that names ``low`` / ``high`` / ``max`` and no ``medium``: the
# tier between asks for the model's ``high``, its top word left to ``max``.
_LOW_HIGH_MAX = {"knob": "reasoning_effort", "off": "none",
                 "low": "low", "medium": "high", "high": "high", "max": "max"}
# A model switched off by ``reasoning_effort: none`` that has no levels to
# ask for: every tier sends nothing, and thinking stays as the model
# default once it is on.
_OFF_ALONE = {"knob": "reasoning_effort", "off": "none",
              "low": None, "medium": None, "high": None}
# A platform that names every level the kernel does, and the two past them,
# in the kernel's own words: a tier keeps its name, ``off`` is ``none``.
_ALL_LEVELS = {"knob": "reasoning_effort", "off": "none",
               "minimal": "minimal", "low": "low", "medium": "medium",
               "high": "high", "xhigh": "xhigh", "max": "max"}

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
# ``medium`` asks for ``high``.
_DASHSCOPE_BEIJING_CHECKED: dict[str, dict[str, Any]] = {
    "MiniMax-M2.5": {"effort": _EFFORT_NEVER},
    "deepseek-v4-flash-0731": {"effort": _THINKING_OFF},
    "deepseek-v4-pro": {"effort": _THINKING_OFF},
    "deepseek-v4-pro-0813": {"effort": _EFFORT_NONE},
    "deepseek-v4.1-flash": {"effort": _EFFORT_NONE},
    "deepseek-v4.1-flash-1017": {"effort": _EFFORT_NONE},
    "glm-5": {"effort": _EFFORT_NONE},
    "glm-5.1": {"effort": _EFFORT_NONE},
    "glm-5.2": {"effort": _EFFORT_NONE},
    "glm-5.2-fast-preview": {"effort": _EFFORT_NONE},
    "glm-5.3": {"effort": {**_LOW_HIGH_MAX, "off": OFF_NEVER}},
    "glm-5.3-prime": {"effort": _EFFORT_NEVER},
    "glm-5.4": {"effort": _EFFORT_NEVER},
    "kimi-k2.7-code": {"effort": _EFFORT_NEVER},
    "kimi-k3": {"effort": _EFFORT_NONE},
    "kimi-k3.1-pro": {"effort": _EFFORT_NONE},
    "qwen-flash": {"effort": _ENABLE_THINKING},
    "qwen-flash-2025-07-28": {"effort": _ENABLE_THINKING},
    "qwen-plus": {"effort": _ENABLE_THINKING},
    "qwen-plus-2025-07-14": {"effort": _ENABLE_THINKING},
    "qwen-plus-2025-12-01": {"effort": _ENABLE_THINKING},
    "qwen-plus-latest": {"effort": _ENABLE_THINKING},
    "qwen3.5-122b-a10b": {"effort": _EFFORT_NONE},
    "qwen3.5-27b": {"effort": _EFFORT_NONE},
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
    "qwen3.6-plus": {"effort": _EFFORT_NONE},
    "qwen3.6-plus-2026-04-02": {"effort": _EFFORT_NONE},
    "qwen3.7-flash": {"effort": _EFFORT_NONE},
    "qwen3.7-flash-2026-07-15": {"effort": _EFFORT_NONE},
    "qwen3.7-max": {"effort": _EFFORT_NONE},
    "qwen3.7-max-2026-05-17": {"effort": _EFFORT_NEVER},
    "qwen3.7-max-2026-05-20": {"effort": _EFFORT_NONE},
    "qwen3.7-max-2026-06-08": {"effort": _EFFORT_NONE},
    "qwen3.7-max-preview": {"effort": _EFFORT_NEVER},
    "qwen3.7-plus": {"effort": _EFFORT_NONE},
    "qwen3.7-plus-2026-05-26": {"effort": _EFFORT_NONE},
    "qwen3.8-2.4t-a95b": {"effort": _EFFORT_NEVER},
    "qwen3.8-27b": {"effort": _EFFORT_NONE},
    "qwen3.8-flash": {"effort": _EFFORT_NONE},
    "qwen3.8-max": {"effort": _EFFORT_NONE},
    "qwen3.8-max-0902": {"effort": _EFFORT_NONE},
    "qwen3.8-omni-flash": {"effort": _EFFORT_NONE},
    "qwen4-35b-a3b": {"effort": _EFFORT_NONE},
    "qwen4-max": {"effort": _EFFORT_NONE},
    "tongyi-xiaomi-analysis-pro": {"effort": _ENABLE_THINKING},
}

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
# carries no chain and no reasoning count. The other levels the endpoint
# names — ``minimal``, ``low``, ``medium``, ``high``, ``xhigh``, ``ultra``,
# ``max``, ``high`` the default — are the kernel's own words, taken as
# given with thinking on, and any other value is a 422 naming them.
_DEEPSEEK_CHECKED: dict[str, dict[str, Any]] = {
    "deepseek-flash": {"effort": _EFFORT_NONE},
    "deepseek-v4-pro": {"effort": _EFFORT_NONE},
}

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

# What Kimi Code's documentation said on 2026-12-13 (the model configuration
# page under https://www.kimi.com/code/docs/) of each model ID it lists
# that is not retiring within the week, as ``(context window, output limit,
# input modalities)``; the API serves chat-completions beside two other
# protocols, so none is named. **Asked of no endpoint**: no Kimi Code key
# was at hand, and the subscription is for interactive use. The context
# window is the one every plan that can call the model has — the
# documentation gives the K3.1 Pro pair "up to 1048576 (for higher-tier
# members)", a Pro / Allegretto plan and above, and refuses the others past
# 256K (403) — so a higher-tier host raises it; K2.8 Preview's 1048576 is
# every plan's that has the model. No output limit is stated, so none is
# written. The modalities are the page's own. ``k3`` and ``k3-256k`` retire
# from the plan on 2026-12-18 and have no entry.
_KIMI_CODE_CN_CATALOG: dict[str, tuple[int | None, int | None, tuple[str, ...]]] = {
    "k3.1-pro": (262144, None, ("text", "image", "video")),
    "k3.1-pro-highspeed": (262144, None, ("text", "image", "video")),
    "kimi-for-coding": (1048576, None, ("text", "image", "video")),
    "kimi-for-coding-highspeed": (262144, None, ("text", "image", "video")),
}

# Each model's effort table, read of the same page's mapping table and
# asked of no endpoint. The endpoint takes ``low`` / ``high`` / ``max`` and
# maps ``medium`` to ``high`` and ``xhigh`` / ``ultra`` to ``max`` itself;
# the kernel's ``minimal`` is in neither list and is a 400 there, so it is
# said as the model's own ``low``, and the tier between asks for ``high``
# in the table rather than through the endpoint's mapping. ``off`` is a
# value where the documentation says what it does: on K2.8 Preview and
# K2.7 Code Highspeed a request with thinking switched off is served by
# K2.8 Preview without thinking. The K3.1 Pro pair takes none (400 ``K3.1
# Pro does not support disabled thinking mode``): its ``off`` is
# :data:`OFF_NEVER`. K2.7 Code Highspeed "does not support adjustable
# thinking effort": every level of its own sends nothing.
_KIMI_CODE_LEVELS = {**_LOW_HIGH_MAX, "minimal": "low", "xhigh": "max"}
_KIMI_CODE_CN_ROWS: dict[str, dict[str, Any]] = {
    "k3.1-pro": {"effort": {**_KIMI_CODE_LEVELS, "off": OFF_NEVER}},
    "k3.1-pro-highspeed": {"effort": {**_KIMI_CODE_LEVELS, "off": OFF_NEVER}},
    "kimi-for-coding": {"effort": _KIMI_CODE_LEVELS},
    "kimi-for-coding-highspeed": {"effort": _OFF_ALONE},
}

# The maintainer's own relay — ``https://models.tinytips.me/api/v1``, one
# key in front of DashScope, OpenCode Go and CommandCode, a model's
# upstream named by its id's suffix (``(OC)``, ``(CC)``) and by
# ``owned_by`` in ``GET {root}/models``. Asked of it on 2026-12-15, with
# the workspace kernel and raw requests alike:
#
# - **Three entries, one spelling.** ``/chat/completions``, ``/responses``
#   and ``/messages`` all answer (Bearer on each; ``/messages`` takes
#   ``x-api-key`` too), and only ``/responses`` carries a thinking control
#   through to an upstream: ``reasoning: {"effort": <word>}``, the word
#   from ``none`` to ``max``, each of the seven answered by both models
#   that had credits, ``none`` leaving no reasoning item and no reasoning
#   token, an invented one refused with the seven named. On
#   ``/chat/completions`` the DashScope model is switched off by
#   ``enable_thinking: false`` or ``thinking.type: disabled`` and takes no
#   level (``reasoning_effort`` is ignored there, an invented one a 200),
#   and ``qwen3.8-flash(OC)`` answers every spelling still thinking; on
#   ``/messages`` no spelling moved either. So the preset is the
#   ``/responses`` entry alone, and a model through another entry would be
#   another table.
# - **The catalog states no limit.** Its ``features`` give the input
#   modalities, ``can_use_responses`` and ``inject_session_header``; prices
#   per model too. The limits written here are the upstream's own line in
#   this module (DashScope's and Go's ``qwen3.8-flash``), asked of neither
#   through the relay: the relay refuses no ``max_output_tokens`` (131072,
#   131073 and 400000 were all taken).
# - **What was read.** A solid red square through ``input_image`` and a
#   one-page receipt through ``input_file`` (the inline-file dialect; the
#   relay turns the page into image tokens), on both models. A real tool
#   loop through the runtime, plain and streamed, its second request
#   carrying the reasoning item back. No session header is sent by the
#   Responses frontend and none is needed: the relay puts
#   ``x-opencode-session`` on an OpenCode Go model's request itself when
#   the client sends none.
# - **Not asked.** ``GPT-6 Luna latest(CC)`` is routed on ``/responses``
#   but its upstream had no credits that day: its modalities are the
#   catalog's alone. ``Claude Haiku 5.5 (CC)`` and ``Qwen 3.8 Flash(CC)``
#   are refused on ``/responses`` by the relay's own 400 (the first "must
#   be called via /provider/v1/messages", the second "Call it on
#   /provider/v1/chat/completions instead"), so no entry names them.
_TINYTIPS_RELAY_MODELS: dict[str, dict[str, Any]] = {
    "Qwen3.8 Flash": {
        "context_window": _DASHSCOPE_BEIJING_CATALOG["qwen3.8-flash"][0],
        "max_tokens": _DASHSCOPE_BEIJING_CATALOG["qwen3.8-flash"][1],
        "document_format": "inline-file",
        "input": ("text", "image", "pdf"),
        "effort": _ALL_LEVELS,
    },
    "qwen3.8-flash(OC)": {
        "context_window": _GO_CATALOG["qwen3.8-flash"][1],
        "max_tokens": _GO_CATALOG["qwen3.8-flash"][2],
        "document_format": "inline-file",
        "input": ("text", "image", "pdf"),
        "effort": _ALL_LEVELS,
    },
    "GPT-6 Luna latest(CC)": {"input": ("text", "image")},
}


def _copied(value: Any) -> Any:
    """The value, sharing no dict with the preset it was read from."""
    if isinstance(value, dict):
        return {key: _copied(item) for key, item in value.items()}
    return value


def _entries(catalog: dict[str, tuple], checked: dict[str, dict]) -> dict[str, dict]:
    """``{model: entry}`` for a platform, out of two tables read side by
    side.

    A line of *catalog* is what is known of a model before anything is
    asked of the endpoint for it: ``(protocol, context window, output
    limit, input modalities)`` on a gateway that serves several
    protocols, ``(context window, output limit, input modalities)`` on an
    endpoint that serves one. ``None`` where a limit would be is one no
    source states, and names no field. A line of *checked* names, for a
    model, what was asked of the endpoint beyond that: the effort rows
    (``thinking``) and the document dialect a PDF was read through
    (``document_format``). A model only one table names gets that table's
    fields alone.
    """
    out: dict[str, dict] = {}
    for model, line in catalog.items():
        protocol, window, output, modalities = line if len(line) == 4 else (None, *line)
        entry = {"context_window": window, "max_tokens": output, "input": modalities}
        if protocol is not None:
            entry = {"protocol": protocol, **entry}
        out[model] = {**{k: v for k, v in entry.items() if v is not None},
                      **_copied(checked.get(model) or {})}
    return out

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
                  "也让内核的中途裁剪按 token 校准。off 一档是模型自己的 "
                  "reasoning_effort: none；文档给的映射是 minimal→low、"
                  "medium/xhigh→high、ultra→max。"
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
    },
    "dashscope_beijing": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "transport": "dashscope_beijing",
        "document_format": "none",
        "models": _entries(_DASHSCOPE_BEIJING_CATALOG, _DASHSCOPE_BEIJING_CHECKED),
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
                  "deepseek-v4.1-flash）。",
    },
    "moonshot_cn": {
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
    },
    "kimi_code_cn": {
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
                 "low/high/max（K3.1 Pro 两个默认 high，kimi-for-coding 默认 max）；"
                 "minimal 端点不认（400），条目把它说成 low。K3.1 Pro 两个只支持思考"
                  "模式，关闭是 400，off 一档写 never，宿主要 off 时 apply_preset 报错；"
                  "kimi-for-coding 和 "
                  "kimi-for-coding-highspeed 的 off（reasoning_effort: none）会让端点"
                  "改用无思考的 K2.8 Preview 应答。effort 表四档写全：low→low、"
                  "medium→high、high→high、max→max、xhigh→max。kimi-for-coding-highspeed "
                  "不支持调整思考程度，除 off 外各档什么都不发。模型 ID 要照写：k3.1-pro、"
                 "k3.1-pro-highspeed、kimi-for-coding、kimi-for-coding-highspeed；"
                 "写错不会报错，而是悄悄兜底到无思考的 K2.8 Preview。k3、k3-256k "
                 "2026-12-18 下线，没有条目。上下文长度：kimi-for-coding 是 1048576；"
                 "K3.1 Pro 两个写 262144（能调用它们的档位都有这么大），Pro 及以上"
                 "档位在配置里把 context_window 设成 1048576。一次请求的 messages "
                 "总大小上限 2 MB，超出是 400。同一会话里换模型或换思考程度会让"
                 "上下文缓存失效。User-Agent 必须是工具的真实标识，篡改客户端标识"
                 "违反 Kimi Code 的使用规定：内核发 lithe/<版本>，宿主要用自己的名字"
                 "就经 default_headers 设真实的。订阅只供交互式使用，不要拿它跑脚本化"
                 "的批量任务。文档在 kimi.com/code/docs。"
                 "**本预设和前端读自 2026-12-13 的官方文档，没有向端点问过任何一件事**"
                 "（当时没有 Kimi Code 密钥，订阅也不允许脚本调用）；第一次实际跑"
                  "工具循环就是核对，结果应记回前端的文件说明。",
    },
    "tinytips_relay": {
        "base_url": "https://models.tinytips.me/api/v1/responses",
        "transport": "responses",
        "document_format": "none",
        "models": _TINYTIPS_RELAY_MODELS,
        "notes": "维护者自建的中转，根地址 https://models.tinytips.me/api/v1：一把密钥"
                  "后面是 DashScope、OpenCode Go、CommandCode 三个上游，模型 id 用后缀"
                  "区分（(OC)、(CC)），GET /models 按模型给出 owned_by、features"
                  "（entry_formats、can_use_responses、inject_session_header、输入模态）"
                  "和单价，不给出任何上限。三个入口 /chat/completions、/responses、"
                  "/messages 都收 Bearer（/messages 也收 x-api-key）。**本预设只走 "
                  "/responses**：它是唯一把思考开关翻译到各上游的入口——"
                  "reasoning.effort 取 none/minimal/low/medium/high/xhigh/max，七个值在"
                  "两个有额度的模型上逐个问过，乱填的值 400 并点名词表，none 关掉思考"
                  "（回复里没有推理项、推理 token 为 0）。/chat/completions 上只有 "
                  "Qwen3.8 Flash 认 enable_thinking: false 和 thinking.type: disabled，"
                  "分不出档位（reasoning_effort 被无视，乱填也是 200）；"
                  "qwen3.8-flash(OC) 在 /chat/completions 上任何写法都不起作用；"
                  "/messages 上两个模型的思考开关都无效。同一个模型换入口是另一张表。"
                  "条目（2026-12-15）：输入模态取中转的目录，图像和一页 PDF 都实读出过，"
                  "文档块按 inline-file 方言发（中转把 PDF 转成图像 token）；上下文和"
                  "输出上限取上游平台自己的那一行（DashScope 和 Go 的 qwen3.8-flash："
                  "1000000 / 131072），没有向中转眼证，中转对 max_output_tokens 不做"
                  "校验（131072、131073、400000 都收）。GPT-6 Luna latest(CC) 只有目录"
                  "里的模态：它的上游当天额度不足，思考开关没有问过，没有 effort 表。"
                  "Claude Haiku 5.5 (CC) 和 Qwen 3.8 Flash(CC) 没有条目，中转在 "
                  "/responses 上拒绝它们（前者 must be called via /provider/v1/messages，"
                  "后者 Call it on /provider/v1/chat/completions instead）。会话头："
                  "OpenCode Go 的模型由中转自己补 x-opencode-session（目录的 "
                  "inject_session_header），Responses 前端不发它，宿主不用设置，客户端"
                  "带了就透传。提示缓存：同一前缀重复发送会命中（/chat/completions 上 "
                  "DashScope 模型第二次命中 3072；qwen3.8-flash(OC) 在 /chat/completions "
                  "上没有命中），跨请求共享的那一段在 /responses 上也命中过（2048）。"
                  "工具循环（第二个请求带回推理项）、流式、图像和文档都经内核在 "
                  "/responses 上跑通。用量：非流式回复带 cost，DashScope 模型的流式"
                  "回复不带——要在流式运行里算费用，按 /models 的单价在档案里设 pricing"
                  "（input_token_price / output_token_price / cache_hit_token_price，"
                  "每百万 token，美元）。",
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


def _merge(base: dict, over: dict, *, effort_row: bool = False) -> dict:
    """``base`` with ``over`` laid onto it; a key of ``over`` wins.

    A dict laid over a dict wins it key by key at every depth, so a layer
    that names one key of ``extra_body["thinking"]`` leaves the others as
    they were. In an effort row (``effort_row``) a value of ``None`` takes
    its key off instead: the model is asked in another shape, and that
    field is not to be sent.
    """
    out = dict(base)
    for key, value in over.items():
        if effort_row and value is None:
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value, effort_row=effort_row)
        else:
            out[key] = _copied(value)
    return out


def _entry(preset: dict, model: Any) -> dict:
    """The model entry whose id is *model* exactly, or nothing."""
    if not isinstance(model, str):
        return {}
    entry = (preset.get("models") or {}).get(model)
    return entry if isinstance(entry, dict) else {}


def _effort_table(preset: dict, entry: dict, model: Any) -> dict:
    """The effort table that applies to *model*.

    The one in its entry; or, for a model no entry names, of a family the
    preset lists as taking the Messages protocol's adaptive mode only: the
    adaptive table, its ``off`` sending nothing (Anthropic's own endpoint
    thinks only when asked).
    """
    if entry:
        table = entry.get("effort")
        return table if isinstance(table, dict) else {}
    if isinstance(model, str) and any(
            family in model.lower()
            for family in preset.get("adaptive_thinking") or ()):
        return {**_ADAPTIVE, "off": None}
    return {}


def _effort_fields(knob: str, tier: str, value: Any) -> dict[str, Any]:
    """The ``LLMConfig`` fields that ask for *tier* through *knob*, with
    the value in its cell (:data:`EFFORT_KNOBS`). ``reasoning_effort: None``
    is the effort merge's word for keeping that field off the wire.
    """
    if value is None:
        return {"reasoning_effort": None}
    if tier != "off":
        if knob in ("reasoning_effort", "thinking"):
            return {"reasoning_effort": value}
        if knob == "reasoning":
            return {"reasoning_effort": None,
                    "extra_body": {"reasoning": {"effort": value}}}
        if knob == "adaptive":
            return {"reasoning_effort": value,
                    "extra_body": {"thinking": {"type": "adaptive"}}}
        return {"reasoning_effort": None, "extra_body": {"enable_thinking": True}}
    if knob == "reasoning_effort":
        return {"reasoning_effort": value}
    if knob == "reasoning":
        return {"reasoning_effort": None,
                "extra_body": {"reasoning": {"effort": value}}}
    if knob == "enable_thinking":
        return {"reasoning_effort": None, "extra_body": {"enable_thinking": False}}
    return {"reasoning_effort": None, "extra_body": {"thinking": {"type": value}}}


def apply_preset(provider: str, **overrides: Any) -> dict[str, Any]:
    """Merge a provider preset under host overrides → ``LLMConfig`` kwargs.

    *provider* names a platform: the endpoint to call, and the table of
    its models. A custom endpoint — a relay, a router of one's own — names
    the platform it behaves as and gives its own address as ``base_url``.

    The result is laid in four layers, each winning over the ones before:

    1. **The platform** — ``base_url``, ``transport``, ``document_format``
       and whatever else the preset sets for the endpoint as a whole.
    2. **The model** — ``overrides["model"]``, matched as a whole against
       the preset's ``models``: its ``protocol``, ``context_window``,
       ``max_tokens``, ``document_format``, ``reasoning_replay``,
       ``reasoning_scope`` and ``extra_body``. A model no entry names gets
       only the family tables here (``max_tokens`` / ``context_window`` by
       family name, for an id a relay decorates), and only where the field
       is still unset.
    3. **The effort** — the cell of the model's effort table named by
       ``overrides["reasoning_effort"]``, written through the table's knob
       in the model's own spelling. A level the table does not name adds
       nothing; an ``off`` the table marks :data:`OFF_NEVER` raises.
    4. **The host** — every override.

    What each override does:

    - ``model`` / ``api_key`` — always the caller's: a preset describes an
      endpoint and its models, not an account. ``model`` selects layers 2
      and 3.
    - ``base_url`` — the platform's address unless the host gives one.
    - ``transport`` — the frontend that sends: the platform's unless the
      host names another.
    - ``protocol`` — the protocol a multi-protocol gateway serves the model
      through: the model entry's unless the host names one.
    - ``reasoning_effort`` — the tier asked for, and the key to layer 3.
      Where the knob spells a tier as ``reasoning_effort``, the cell's word
      stands: restated (``"off"`` said as ``"none"``) or dropped (``None``,
      the model being asked in another shape, or in nothing). Otherwise the
      value passes as given: which levels a model takes past its table is
      the endpoint's to say, and its own error names them. ``"off"`` asked
      of a model whose table marks it :data:`OFF_NEVER` raises
      :class:`ValueError`, the model named.
    - ``extra_body`` / ``default_headers`` — merged over the layers below
      key by key at every depth, the host winning each key.
    - ``max_tokens`` / ``context_window`` / ``document_format`` /
      ``reasoning_replay`` / ``reasoning_scope`` — the host's value, else
      what the layers below set, else unset.

    An override of ``None`` means "not set" and is skipped, so a caller
    may pass a config's fields straight through. ``None`` inside an effort
    table's cell means the opposite: "keep this field off the wire". No
    ``notes`` and no part of a model entry (``effort``, ``input``) reaches
    the result, and nothing in :data:`PRESETS` is ever written to.
    """
    preset = _raw_preset(provider)
    merged = {key: _copied(value) for key, value in preset.items()
              if key in _PRESET_CONFIG_KEYS}
    model = overrides.get("model")
    entry = _entry(preset, model)
    merged = _merge(merged, {key: value for key, value in entry.items()
                             if key in _MODEL_CONFIG_KEYS})
    if isinstance(model, str):
        for field in _BY_MODEL_FIELDS:
            if field in merged:
                continue
            for family, value in sorted(preset.get(f"{field}_by_model") or (),
                                        key=lambda item: -len(item[0])):
                if family in model.lower():
                    merged[field] = value
                    break
    row: dict = {}
    effort = overrides.get("reasoning_effort")
    if isinstance(effort, str):
        table = _effort_table(preset, entry, model)
        tier = effort.strip().lower()
        if tier in _EFFORT_LEVELS and tier in table:
            value = table[tier]
            if value == OFF_NEVER:
                raise ValueError(
                    f"{provider} / {model}：关不掉思考（effort 表的 off 一档是 "
                    f"{OFF_NEVER}），可要的档位：{', '.join(effort_levels(provider, str(model)))}")
            row = _effort_fields(table["knob"], tier, value)
    if row:
        merged = _merge(merged, row, effort_row=True)
    for key, value in overrides.items():
        governs = "reasoning_effort" in row and key == "reasoning_effort"
        if value is None or governs:
            continue
        merged = _merge(merged, {key: value})
    return merged


def effort_levels(provider: str, model: str) -> tuple[str, ...]:
    """The effort tiers a model's table answers for on a platform, sorted.

    What a host may ask for through ``apply_preset(provider, model=model,
    reasoning_effort=tier)``: the kernel's four (:data:`EFFORT_TIERS`)
    wherever the table has something to send for them, with the levels the
    platform carries past them. An ``off`` marked :data:`OFF_NEVER` is not
    among them, nor a level whose cell sends nothing. Empty for a model no
    entry and no family rule names: what it takes is then the endpoint's
    to say, in its own error.
    """
    preset = _raw_preset(provider)
    table = _effort_table(preset, _entry(preset, model), model)
    return tuple(sorted(tier for tier in table if tier in _EFFORT_LEVELS and (
        table[tier] not in (None, OFF_NEVER) or (tier == "off" and table[tier] is None))))


def _table_problems(presets: dict[str, dict[str, Any]]) -> list[str]:
    """What is wrong with the keys of *presets*; nothing when all is well.

    A platform may carry only the config keys and the metadata this module
    reads, and a model entry only the keys of a model entry, so a misspelt
    key fails here rather than letting a model run without a default
    nobody noticed being dropped. An entry's effort table is held to
    :func:`_effort_problems`.
    """
    problems: list[str] = []
    for name, preset in presets.items():
        stray = sorted(set(preset) - set(_PRESET_CONFIG_KEYS) - set(_PRESET_META_KEYS))
        if stray:
            problems.append(f"{name}: {stray}")
        for model, entry in (preset.get("models") or {}).items():
            bad = sorted(set(entry) - set(_MODEL_CONFIG_KEYS)
                         - set(_MODEL_INFO_KEYS) - {"effort"})
            if entry.get("protocol") is not None and entry["protocol"] not in _PROTOCOLS:
                bad.append(f"protocol={entry['protocol']!r}")
            modalities = entry.get("input") or ()
            if not isinstance(modalities, (list, tuple)) \
                    or not set(modalities) <= set(_INPUTS):
                bad.append(f"input={modalities!r}")
            bad.extend(_effort_problems(entry.get("effort")))
            if bad:
                problems.append(f"{name} / {model}: {bad}")
    return problems


def _cell_problem(knob: Any, tier: str, value: Any) -> str:
    """What is wrong with one cell of an effort table; ``""`` when all is
    well. ``None`` sends nothing anywhere; :data:`OFF_NEVER` is the ``off``
    cell's alone; a value is what its knob reads — a word, or
    ``enable_thinking``'s true / false."""
    if value is None:
        return ""
    if value == OFF_NEVER:
        return "" if tier == "off" else f"only 'off' may be {OFF_NEVER!r}"
    if knob == "enable_thinking":
        return "" if isinstance(value, bool) else f"expected true / false, got {value!r}"
    return "" if isinstance(value, str) else f"expected a word, got {value!r}"


def _effort_problems(table: Any) -> list[str]:
    """What is wrong with one model's effort table; nothing when all is
    well: a knob this module reads, only tiers it knows, all four of
    :data:`EFFORT_TIERS` named, and every cell a value its knob can send."""
    if table is None:
        return []
    if not isinstance(table, dict):
        return ["effort"]
    bad: list[str] = []
    knob = table.get("knob")
    if knob not in EFFORT_KNOBS:
        bad.append(f"effort.knob={knob!r}")
    stray = sorted(set(table) - {"knob"} - _EFFORT_LEVELS)
    if stray:
        bad.append(f"effort: {stray}")
    lacking = [tier for tier in EFFORT_TIERS if tier not in table]
    if lacking:
        bad.append(f"effort lacks {lacking}")
    for tier in sorted(set(table) & _EFFORT_LEVELS):
        problem = _cell_problem(knob, tier, table[tier])
        if problem:
            bad.append(f"effort[{tier!r}]: {problem}")
    return bad


def _check_tables() -> None:
    problems = _table_problems(PRESETS)
    if problems:
        raise ValueError(
            "provider presets name keys that are not read: "
            + "; ".join(problems))


_check_tables()


__all__ = ["EFFORT_KNOBS", "EFFORT_TIERS", "OFF_NEVER", "PRESETS", "apply_preset",
           "effort_levels", "get_preset", "known_providers"]
