"""Provider presets: known-good ``LLMConfig`` fields per OpenAI-compatible
vendor, as reusable data.

The kernel deliberately knows nothing about vendors — ``extra_body`` /
``default_headers`` are honest pipes, and deciding *which* fields a gateway
understands is the host's job. This bundle is where that job is done once,
for every host: each preset is a plain dict of ``LLMConfig`` constructor
kwargs (endpoint credentials excluded), maintained as community knowledge
that can expire — presets are **defaults under overrides, never truth**.

:data:`PRESETS` names public vendors alone. An endpoint only one host
knows — a relay it runs, a proxy of its own — has no place in a public
table: the host writes that preset itself and hands it to
:func:`register_preset`, which reads it the way this module reads a
built-in one.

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

  A model no entry names keeps the platform's fields alone, save for its
  effort table, which two more keys of a preset may still give it:
  ``effort_by_family`` — ``(family, table)`` pairs, the first whose family
  name the model's id contains winning, longest family first (Anthropic's
  models differ by family, and an id a relay decorates still carries the
  family's name) — and ``effort``, the platform's own table, for a gateway
  that speaks one normalized vocabulary for every model behind it
  (OpenRouter's). A field to be sent is written here only where a request
  of that shape was answered by the live endpoint — or where the
  platform's documentation states it, which is said where it is so.
  Limits and modalities are the platform's own catalog values, asked of
  the endpoint once on the day they were written (the output limit as a
  request's ``max_tokens``, an image where ``image`` is named), and expire
  like any preset.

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

  Read of a documentation alone on 2026-12-16, and asked of no endpoint
  for it: the effort tables of Zhipu's and OpenAI's models (``zai``,
  ``openai``), OpenRouter's platform table, Anthropic's family tables, and
  Model Studio's for the models its catalog lists and its documentation
  describes — beside what the endpoint had said of a model on 2026-12-10
  where that is kept (the modes it does not read, the values it names in
  a 400). Each such table says so where it stands. Six of Model Studio's
  models have no table: their pages say nothing of a thinking mode.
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

    # an endpoint only the host knows is the host's to register, and is
    # read like a built-in preset from then on
    from lithe.bundles.providers import register_preset

    register_preset("my_relay", {
        "base_url": "https://relay.example/v1/responses", "transport": "responses",
        "models": {"m": {"effort": {"knob": "reasoning_effort", "off": "none",
                                    "low": "low", "medium": "medium", "high": "high"}}},
    })
    kwargs = apply_preset("my_relay", model="m", api_key=KEY, reasoning_effort="medium")

Layout: this module holds the keys of the vocabulary, the registry
(:data:`PRESETS`), the merge and the checks of a table. One module per
platform beside it carries that platform's tables and its preset:
``_openai``, ``_anthropic``, ``_zai``, ``_deepseek``, ``_openrouter``,
``_dashscope`` (with ``qwen``), ``_moonshot`` (with ``moonshot``),
``_opencode_go``, ``_kimi``, ``_nanogpt`` — each starting from ``_effort``,
the shared vocabulary and tables, and ``_tables``, the readers of a
catalog. Every name this module exported before the split is still
importable from it.
"""
from __future__ import annotations

from typing import Any

from lithe.bundles.providers._effort import (
    EFFORT_TIERS, EFFORT_EXTRA_TIERS, _EFFORT_LEVELS, OFF_NEVER, EFFORT_KNOBS,  # noqa: F401
    _EFFORT_NONE, _EFFORT_DEFAULT_OFF, _EFFORT_NEVER, _THINKING_OFF, _ADAPTIVE,  # noqa: F401
    _ENABLE_THINKING, _LOW_HIGH_MAX, _OFF_ALONE, _EFFORT_FULL, _EFFORT_XHIGH,  # noqa: F401
    _EFFORT_ASKED_FULL, _NO_THINKING, _THINKING_ONLY, _SWITCH_ALONE,  # noqa: F401
    _effort_fields, _cell_problem, _effort_problems,  # noqa: F401
)
from lithe.bundles.providers._tables import _copied, _entries  # noqa: F401
from lithe.bundles.providers._openai import (
    _OPENAI_NONE_XHIGH, _OPENAI_NONE_MAX, _OPENAI_EFFORT, OPENAI,  # noqa: F401
)
from lithe.bundles.providers._anthropic import (
    _ANTHROPIC_MAX_TOKENS, _ANTHROPIC_CONTEXT_WINDOW,  # noqa: F401
    _ANTHROPIC_EFFORT_BY_FAMILY, ANTHROPIC,  # noqa: F401
)
from lithe.bundles.providers._zai import _ZAI_EFFORT, ZAI  # noqa: F401
from lithe.bundles.providers._openrouter import _OPENROUTER_EFFORT, OPENROUTER  # noqa: F401
from lithe.bundles.providers._deepseek import (
    _DEEPSEEK_CATALOG, _DEEPSEEK_CHECKED, DEEPSEEK,  # noqa: F401
)
from lithe.bundles.providers._moonshot import (
    _MOONSHOT_CN_CATALOG, _MOONSHOT_CN_CHECKED, MOONSHOT_CN, MOONSHOT,  # noqa: F401
)
from lithe.bundles.providers._opencode_go import (
    _GO_CATALOG, _GO_CHECKED, OPENCODE_GO,  # noqa: F401
)
from lithe.bundles.providers._dashscope import (
    _DASHSCOPE_BEIJING_CATALOG, _DASHSCOPE_BEIJING_CHECKED,  # noqa: F401
    _DASHSCOPE_BEIJING_READ, _DASHSCOPE_BEIJING_ROWS, DASHSCOPE_BEIJING, QWEN,  # noqa: F401
)
from lithe.bundles.providers._kimi import (
    _KIMI_CODE_CN_CATALOG, _KIMI_CODE_LEVELS, _KIMI_CODE_CN_ROWS, KIMI_CODE_CN,  # noqa: F401
)
from lithe.bundles.providers._nanogpt import (
    _NANOGPT_CATALOG, _NANOGPT_NONE_TO_MAX, _NANOGPT_LOW_TO_MAX, _NANOGPT_ROWS,  # noqa: F401
    NANOGPT,  # noqa: F401
)


# Keys that are LLMConfig fields vs. this module's own metadata.
_PRESET_META_KEYS = ("notes", "models", "max_tokens_by_model", "context_window_by_model",
                     "effort_by_family", "effort")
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


PRESETS: dict[str, dict[str, Any]] = {
    "openai": OPENAI,
    "anthropic": ANTHROPIC,
    "zai": ZAI,
    "deepseek": DEEPSEEK,
    "openrouter": OPENROUTER,
    "qwen": QWEN,
    "moonshot": MOONSHOT,
    "opencode_go": OPENCODE_GO,
    "dashscope_beijing": DASHSCOPE_BEIJING,
    "moonshot_cn": MOONSHOT_CN,
    "kimi_code_cn": KIMI_CODE_CN,
    "nanogpt": NANOGPT,
}

# The presets this module ships. A host's own (:func:`register_preset`) are
# laid beside them, under any name but one of these.
_BUILT_IN = frozenset(PRESETS)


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


def register_preset(name: str, preset: dict[str, Any]) -> None:
    """A host's own endpoint as a preset, under *name*, in :data:`PRESETS`.

    The built-in table names public vendors alone. An endpoint only the
    host knows — a relay it runs, a proxy of its own — is written by the
    host and handed here, to be read by every function of this module as a
    built-in one is: :func:`apply_preset`, :func:`effort_levels` and
    :func:`known_providers` name it from then on. *preset* is held to what
    the built-in ones are — the keys this module reads, every effort table
    whole — and a misspelt key is refused here, rather than letting a
    model run without a default nobody noticed being dropped. It is kept
    as a copy: what the host does with its dict afterwards changes nothing
    registered. A name of the host's own, registered again, replaces that
    preset; a built-in's name is never replaced.

    Nothing registered here reaches a release but the host's: the table
    ships with the host, and its endpoint is asked of by the host.
    """
    key = (name or "").strip().lower()
    if not key:
        raise ValueError("provider 预设需要一个名字")
    if key in _BUILT_IN:
        raise ValueError(
            f"内置的 provider 预设不能替换：{name!r}（宿主自己的预设另起一个名字）")
    problems = _table_problems({key: preset})
    if problems:
        raise ValueError("provider 预设里有这个模块不读的键：" + "; ".join(problems))
    PRESETS[key] = _copied(preset)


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

    The one in its entry; else the first family table whose family name the
    model's id contains, longest family first (``effort_by_family`` — a
    vendor whose models differ by family, where an id a relay decorates
    still carries the family's name); else the platform's own table
    (``effort`` — a gateway speaking one vocabulary for every model behind
    it); else nothing.
    """
    if entry:
        table = entry.get("effort")
        return table if isinstance(table, dict) else {}
    name = model.lower() if isinstance(model, str) else ""
    for family, table in sorted(preset.get("effort_by_family") or (),
                                key=lambda item: -len(item[0])):
        if family in name:
            return table if isinstance(table, dict) else {}
    platform = preset.get("effort")
    return platform if isinstance(platform, dict) else {}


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
    3. **The effort** — the cell of the model's effort table (its entry's,
       else its family's, else the platform's) named by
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
    entry, no family table and no platform table names: what it takes is
    then the endpoint's to say, in its own error.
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
    nobody noticed being dropped. An entry's effort table, a platform's own
    and its family tables are held to :func:`_effort_problems`.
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
        if preset.get("effort") is not None:
            platform = preset["effort"]
            problems.extend(
                f"{name}: platform effort table: {problem}"
                for problem in (
                    _effort_problems(platform) if isinstance(platform, dict)
                    else ["expected a table"]))
        problems.extend(_family_problems(name, preset.get("effort_by_family")))
    return problems


def _family_problems(name: str, families: Any) -> list[str]:
    """What is wrong with a preset's ``effort_by_family``; nothing when all
    is well: ``(family, table)`` pairs, each family a name and each table
    whole like any other."""
    if families is None:
        return []
    if not isinstance(families, (list, tuple)):
        return [f"{name}: effort_by_family: expected (family, table) pairs"]
    problems: list[str] = []
    for item in families:
        if not (isinstance(item, (list, tuple)) and len(item) == 2
                and isinstance(item[0], str) and item[0]):
            problems.append(f"{name}: effort_by_family: {item!r} is no (family, table) pair")
            continue
        problems.extend(f"{name}: effort_by_family {item[0]!r}: {problem}"
                        for problem in _effort_problems(item[1]))
    return problems


def _check_tables() -> None:
    problems = _table_problems(PRESETS)
    if problems:
        raise ValueError(
            "provider presets name keys that are not read: "
            + "; ".join(problems))


_check_tables()


__all__ = ["EFFORT_KNOBS", "EFFORT_TIERS", "OFF_NEVER", "PRESETS", "apply_preset",
           "effort_levels", "get_preset", "known_providers", "register_preset"]
