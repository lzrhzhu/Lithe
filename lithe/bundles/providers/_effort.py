"""The effort vocabulary — the kernel's tiers, the knobs a platform spells
them in, and the tables several models share — and what holds one model's
table to it. Pure data and pure checks; every platform module starts here."""
from __future__ import annotations

from typing import Any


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
# documentation still — OpenRouter's — asked of no endpoint by this
# module); one is added when an endpoint shows it, never ahead of it. A
# level is the platform's own word unless the cell says otherwise.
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
# The levels a platform carries past the four, where the endpoint named
# them: none to max, and none to xhigh where it has no max; the same for a
# model that thinks only when asked.
_EFFORT_FULL = {**_EFFORT_NONE, "minimal": "minimal", "xhigh": "xhigh", "max": "max"}
_EFFORT_XHIGH = {**_EFFORT_NONE, "minimal": "minimal", "xhigh": "xhigh"}
_EFFORT_ASKED_FULL = {**_EFFORT_DEFAULT_OFF, "minimal": "minimal",
                      "xhigh": "xhigh", "max": "max"}
# Nothing to ask for. The model does not think (``_NO_THINKING``), or
# thinks always and reads no level (``_THINKING_ONLY``): every tier sends
# nothing. A model that thinks by default at one setting and is switched
# off by the ``thinking`` object alone (``_SWITCH_ALONE``).
_NO_THINKING = {"knob": "enable_thinking", "off": None,
                "low": None, "medium": None, "high": None}
_THINKING_ONLY = {"knob": "reasoning_effort", "off": OFF_NEVER,
                  "low": None, "medium": None, "high": None}
_SWITCH_ALONE = {"knob": "thinking", "off": "disabled",
                 "low": None, "medium": None, "high": None}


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
