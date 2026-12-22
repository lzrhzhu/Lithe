"""The ReAct loop: :class:`AgentRuntime` drives the model ↔ tool loop and
emits events.

``AgentRuntime.run`` is the kernel's only active component. It owns the step
loop, calls the model (via an :class:`~lithe.transports.LLMTransport`),
dispatches returned ``tool_calls`` through the :class:`~lithe.tools.ToolRegistry`,
and yields display events. It never persists anything: every assistant turn
and tool result is also handed to attached :class:`~lithe.events.EventSink`\\ s
via ``on_record``, so a host decides whether and how to store the conversation.

The runtime is storage-free and host-agnostic: a host builds the initial
``messages`` (system prompt + history + user task) and the tool spec list,
then iterates ``run`` to stream events to its frontend. The display-event
vocabulary is minimal; domain UI (file diffs, guidance proposals, ...) rides
inside each tool result's ``ui`` list and is forwarded verbatim.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Literal, TypedDict, cast
from collections.abc import (
    AsyncGenerator, AsyncIterator, Awaitable, Callable, Collection,
)

import httpx

from lithe.context import AgentContext
from lithe.events import EVENTS_VERSION, Event, EventSink, EventType
from lithe.memory import (
    DEFAULT_TOOL_RESULT_CAP, reasoning_summary_text, truncate_tool_result,
)
from lithe.modes import ToolCategory
from lithe.runtime.accounting import (
    as_int as _as_int,
    call_cost as _call_cost,
)
from lithe.runtime.config import LLMConfig, RunBudget, RunStats
from lithe.runtime.protocol import (
    drain_inbox as _drain_inbox,
    normalize_assistant as _normalize_assistant,
    parse_args as _parse_args,
    stop_triggered as _stop_triggered,
)
from lithe.tools import ToolRegistry, ToolResult, validate_args
from lithe.transports import LLMTransport, make_transport, norm_usage
from lithe.windowing import (
    DEFAULT_CONTEXT_BUDGET, _RECAP_HEAD, _context_size, _is_recap, _message_size,
    _replace_omission_note, _trim_context,
)

log = logging.getLogger("lithe.runtime")

_MAX_STEPS_FALLBACK = "（已达到最大步数。如尚未完成，请补充细节后继续提问。）"

# Cap for the exception detail folded into error events / RunStats.error: a
# traceback-shaped blob must not flood the display channel or the store row.
_ERROR_DETAIL_CAP = 300


def _exc_detail(exc: BaseException) -> str:
    """Compact single-line diagnostic for a failed model call:
    ``"ConnectError: [Errno 11001] getaddrinfo failed"``. This is the string
    that must reach the user (error event), the run record (RunStats.error →
    run_final row) and delegation summaries — a generic ``请稍后重试`` with
    the detail only in a stderr log leaves a failed run undiagnosable after
    the fact."""
    text = " ".join(str(exc).split())
    detail = f"{type(exc).__name__}: {text}" if text else type(exc).__name__
    return detail[:_ERROR_DETAIL_CAP] + ("…" if len(detail) > _ERROR_DETAIL_CAP
                                         else "")


def _http_detail(exc: httpx.HTTPStatusError) -> str:
    """The gateway's own words from a transport-raised HTTP error — the
    ``"HTTP 401: <body>"`` message minus its label and query-free URL
    bracket — capped for the display channel. Empty when there are none."""
    text = str(exc)
    m = re.match(r"HTTP \d+(?:-\d+)?:?\s*(.*)", text, re.DOTALL)
    detail = (m.group(1) if m else text).strip()
    detail = re.sub(r"\s*\[[^\]]*\]\s*$", "", detail).strip()
    return detail[:_ERROR_DETAIL_CAP] + ("…" if len(detail) > _ERROR_DETAIL_CAP else "")


# A gateway refusing the request for exceeding the model's context window.
# Anthropic: ``prompt is too long: 213456 tokens > 200000 maximum``; OpenAI
# chat: ``your messages resulted in 130000 tokens ... maximum context length
# is 128000 tokens`` (``code: context_length_exceeded``); OpenAI Responses
# and relays: ``Your input exceeds the context window of this model.``
_OVERFLOW_STATUS = frozenset({400, 413})
_OVERFLOW_MARKERS = (
    "prompt is too long", "context_length_exceeded", "context window",
    "context length", "maximum context", "too many tokens",
)


def _context_overflow(exc: httpx.HTTPStatusError) -> tuple[int | None, int | None] | None:
    """``(sent_tokens, limit_tokens)`` when *exc* is that rejection — either
    number ``None`` when the gateway said no digit — or ``None`` when the
    error is something else. The numbers size the trim; an unrelated 400
    must never shed context for nothing, so only a body that says so counts.
    """
    response = getattr(exc, "response", None)
    if getattr(response, "status_code", None) not in _OVERFLOW_STATUS:
        return None
    body = str(getattr(response, "text", "") or "").lower()
    if not any(marker in body for marker in _OVERFLOW_MARKERS):
        return None

    def _num(pattern: str) -> int | None:
        m = re.search(pattern, body)
        return int(m.group(1).replace(",", "")) if m else None

    sent = _num(r"(\d[\d,]*)\s*tokens?\s*>") or _num(r"resulted in\s*(\d[\d,]*)")
    limit = _num(r">\s*(\d[\d,]*)") or _num(
        r"(?:maximum context length|context window|context length|limit)\D{0,24}?(\d[\d,]*)")
    return sent, limit


def _advertised_names(tools_spec: list[dict] | None) -> frozenset[str]:
    """Tool names in an OpenAI function spec list — ``{"type": "function",
    "function": {"name": …}}``, or a top-level ``name`` for a provider
    built-in spec passed through unchanged. Empty when nothing was offered,
    which is what makes the dispatch fence hold on a no-tools call too."""
    names: set[str] = set()
    for spec in tools_spec or ():
        if not isinstance(spec, dict):
            continue
        fn = spec.get("function")
        name = fn.get("name") if isinstance(fn, dict) else spec.get("name")
        if isinstance(name, str) and name:
            names.add(name)
    return frozenset(names)

# Run cut short by its cost/token budget (instead of the step cap): the notice
# becomes the run's final text so the frontend can show why it stopped.
_BUDGET_FALLBACK = ("（已达到本次运行的成本或 token 预算，运行提前结束。"
                    "已完成的步骤仍然有效；如需继续，请提高预算后重新提问。）")
_TIME_BUDGET_FALLBACK = ("（已达到本次运行的时间预算，运行提前结束。"
                         "已完成的步骤仍然有效；如需继续，请提高预算后重新提问。）")


def _budget_notice(budget: RunBudget) -> str:
    """The final text for a run a budget ended: the time budget has its own
    notice, so the user raises the right one."""
    return _TIME_BUDGET_FALLBACK if budget == "duration" else _BUDGET_FALLBACK


# The recap of dropped exchanges — who writes it. ``None`` (the default)
# keeps the fixed omission note; ``"model"`` has the run's own model write
# it, through the transport every loop call of the run takes; an async
# ``(ctx, transcript) -> str | None`` is a host's own (another model,
# another language), ``None`` keeping the note for that pass.
ContextSummarizer = Callable[[AgentContext, str], Awaitable[str | None]]


class ModelCall(TypedDict):
    """One model call as the runtime's hooks see it (``AgentRuntime(
    before_model_call=`` / ``after_model_call=``).

    ``purpose`` says which call it is: ``"loop"`` — the step's own call,
    the only kind most hooks care about —, ``"compaction"`` — the recap of
    dropped exchanges — or ``"structured"`` (:meth:`AgentRuntime.ask_structured`).
    ``messages`` is the very list the runtime keeps: read it, never mutate
    it; a hook that wants another list returns one. ``tools`` and
    ``tool_choice`` are what the call offers (``None`` / ``"none"`` on a
    call that offers nothing).
    """

    purpose: str
    step: int
    model: str
    stream: bool
    messages: list[dict]
    tools: list[dict] | None
    tool_choice: Any
    max_tokens: int | None
    temperature: float | None
    reasoning_effort: str | None
    extra_body: dict | None


# What a before-hook may send back instead: the parts of a call that go on
# the wire. Which step, model or purpose the call has is the run's to say.
_CALL_OVERRIDES = frozenset({
    "messages", "tools", "tool_choice", "max_tokens", "temperature",
    "reasoning_effort", "extra_body",
})

# Hooks around every model call the runtime makes. ``before_model_call``
# returns ``None`` to let the call go as built, or a dict of the keys above
# to put in their place; ``after_model_call`` returns ``None`` to keep the
# transport's result, or a result dict of the same shape in its place.
BeforeModelCall = Callable[[AgentContext, ModelCall], Awaitable[dict | None]]
AfterModelCall = Callable[[AgentContext, ModelCall, dict], Awaitable[dict | None]]

_SUMMARIZE_PROMPT = (
    "You are compacting the context of a tool-using agent run. The messages "
    "below are earlier steps of that run, about to leave the model's "
    "context. Write a compact recap in plain text (no preamble, at most "
    "about 400 words) that lets the run continue without redoing them: what "
    "was read or tried and what it showed, files created or edited and how, "
    "decisions made and why, errors hit and their causes, and anything left "
    "unfinished. Keep exact paths, identifiers and numbers. Write in the "
    "language of the messages. Add nothing that is not in them.")
# Bounds on a recap: what a summarizer is shown of the dropped exchanges
# (each item, and the whole — its most recent part kept) and what of the
# recap re-enters the context. A recap longer than the note it replaces
# would defeat the trim that asked for it.
_TRANSCRIPT_ITEM_CAP = 1_500
_TRANSCRIPT_CAP = 24_000
_RECAP_CAP = 4_000


def _clip(text: str, cap: int) -> str:
    return text if len(text) <= cap else text[:cap] + "…"


def _transcript(dropped: list[dict]) -> str:
    """The dropped exchanges as plain text for a summarizer: one line per
    message — its text, the tool it called and with what arguments, what the
    tool answered — most of each item kept and the whole bounded to its most
    recent part. A recap an earlier trim left leads the list, so the new one
    can carry it forward. Reasoning items are left out: the encrypted items
    mean nothing to a reader, and their digests were display-only."""
    lines: list[str] = []
    for m in dropped:
        role = m.get("role")
        if _is_recap(m):
            lines.append(f"[earlier recap] {_clip(str(m.get('content')), _TRANSCRIPT_ITEM_CAP)}")
        elif role == "assistant":
            text = str(m.get("content") or "").strip()
            if text:
                lines.append(f"[assistant] {_clip(text, _TRANSCRIPT_ITEM_CAP)}")
            for call in m.get("tool_calls") or []:
                fn = call.get("function") or {}
                args = _clip(str(fn.get("arguments") or ""), 300)
                lines.append(f"[tool call] {fn.get('name')}({args})")
        elif role == "tool":
            text = _clip(str(m.get("content") or ""), _TRANSCRIPT_ITEM_CAP)
            lines.append(f"[tool result] {text}")
        else:
            text = _clip(str(m.get("content") or ""), _TRANSCRIPT_ITEM_CAP)
            lines.append(f"[{role}] {text}")
    text = "\n".join(lines)
    if len(text) > _TRANSCRIPT_CAP:
        text = "（更早的部分已略）\n" + text[-_TRANSCRIPT_CAP:]
    return text

# Nudge appended to a tool result when the *identical* (tool, args) call is
# issued more than this many times with no mutating (WRITE/META) tool in
# between — the classic stuck-model loop. A mutating tool bumps the "epoch"
# and resets every signature's count: a read after a write is a fresh
# observation (the workspace stale-file guard even demands re-reads), not a
# stuck repeat. None disables the repeat guard.
DEFAULT_REPEAT_CALL_LIMIT = 3


# Asking for an answer of a given shape (AgentRuntime.ask_structured) ---------
#
# The schema travels in the prompt and the answer is checked here, on every
# frontend alike. A wire field for it (a response format, a forced tool)
# would be each protocol's own spelling, and this kernel sends on the wire
# only what was asked of the endpoint that takes it; a host whose endpoint
# is known to take one puts it in LLMConfig.extra_body. The price is one
# repair call when the model wraps its JSON in prose or gets a value wrong,
# and the check is the tool-argument one, nested values included.
_STRUCTURED_HEAD = (
    "Answer with one JSON value and nothing else — no prose before or after "
    "it, no code fence. The value must satisfy this JSON Schema:\n")
_STRUCTURED_REPAIR = (
    "That answer could not be used: {problem}. Answer again with one JSON "
    "value that satisfies the schema, and nothing else.")
_FENCE = re.compile(r"```[a-zA-Z]*\s*|\s*```")


@dataclass
class StructuredAnswer:
    """What :meth:`AgentRuntime.ask_structured` got.

    ``ok`` — ``data`` was read out of the answer and satisfies the schema.
    ``raw`` is the model's last answer as it came. ``error`` says what was
    wrong with it when ``ok`` is false. ``repairs`` is how many further
    calls that took, each spending tokens like any call.
    """

    data: Any = None
    raw: str = ""
    ok: bool = False
    error: str | None = None
    repairs: int = 0


def _parse_json_value(text: str) -> tuple[Any, str | None]:
    """The first JSON value in *text*, and why there is none: the whole
    text when it is one value, the same inside a code fence, else the
    first ``{`` / ``[`` that starts a value the decoder reads to its end.
    A model told to answer with JSON alone still opens with a sentence
    often enough that refusing every such answer would cost a repair."""
    text = text.strip()
    if not text:
        return None, "the model answered nothing"
    for candidate in (text, _FENCE.sub("", text).strip()):
        if not candidate:
            continue
        try:
            return json.loads(candidate), None
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                value, _end = decoder.raw_decode(text, i)
            except ValueError:
                continue
            return value, None
    return None, "no JSON value in the answer"


def _check_schema(data: Any, schema: Any) -> str | None:
    """Why ``data`` does not satisfy ``schema``, or ``None`` when it does.

    The tool-argument check — required, types, enums, unions, nested
    values — run on the answer under a one-property wrapper, so the same
    code covers an object, an array or a scalar; the wrapper's name is
    taken out of what it reports. A schema that is not an object (a bare
    type name, ``true``) checks nothing, as it does for a tool.
    """
    if not isinstance(schema, dict):
        return None
    problem = validate_args(
        {"type": "object", "properties": {"value": schema},
         "required": ["value"]},
        {"value": data})
    if problem is None:
        return None
    return problem.replace("参数 value ", "").replace("value.", "")


# HTTP statuses a call falls back on (AgentRuntime(fallbacks=)): the primary
# cannot serve it now — overloaded, out of quota, too slow, or no longer
# carrying the model — and the next endpoint may. A 400 is not among them:
# the request itself is wrong there and the next endpoint would say so too
# (a context rejection has its own recovery, the trim). Nor 401 / 403: a
# key the primary refuses is a misconfiguration to show the host, not to
# route around — unless the host lists them (``fallback_on``).
_FALLBACK_STATUSES = frozenset({404, 408, 429, 500, 502, 503, 504, 529})


class AgentRuntime:
    """Drives one ReAct run, yielding display events and feeding sinks.

    Construct once (with a registry, an :class:`LLMConfig`, optional sinks, a
    step cap — ``max_steps=None`` is no cap, the loop then ending only by the
    model's answer, an error, the stop handle or a budget — and optional run
    budgets ``max_cost`` / ``max_total_tokens`` / ``max_duration`` that end a
    runaway run with ``status="budget_exceeded"``); call :meth:`run`
    per task. ``repeat_call_limit`` (default 3) nudges the model when it
    issues the *identical* (tool, args) call yet again with no WRITE/META
    tool in between (a mutating tool resets the counters — reads after
    writes are fresh observations, not stuck repeats) — the hint rides inside
    the tool result, invisible to display events. Pass ``run`` a ``stats`` to
    read the final status / cost / step count after the generator is
    exhausted.

    ``before_model_call`` / ``after_model_call`` are hooks around every
    model call the runtime makes — a step's own, the recap of dropped
    exchanges, :meth:`ask_structured` — each handed the call
    (:class:`ModelCall`: what goes to the model, and which kind of call it
    is) and, after it, the transport's result. A hook that returns
    ``None`` changes nothing; one that wants another request returns the
    keys to put in place of :class:`ModelCall`'s (``messages``, ``tools``,
    ``tool_choice``, ``max_tokens``, ``temperature``, ``reasoning_effort``,
    ``extra_body``), one that wants another result returns a result of the
    same shape. This is where a host redacts what leaves for a third party,
    logs or meters every call, or turns the effort down on late steps. A
    hook that raises fails that call like a transport error does (an
    ``error`` event, the run ``failed`` with its message): a guard that is
    silently skipped guards nothing.

    ``fallbacks`` are other endpoints, in order, for a call the primary
    cannot serve — it answered 404 / 408 / 429 / a 5xx, or the connection
    failed or timed out (``fallback_on`` adds statuses; 400 and a context
    rejection never qualify, they are the request's own). The failed call
    is made again at once on the next endpoint and the run stays there: a
    primary that is down would fail every later call the same way, and each
    would cost its latency first. Each move is announced in a
    ``model_fallback`` event and named in ``RunStats.fallbacks``; a new run
    starts at the primary again. Every fallback is priced, limited and
    spoken to by its own config.

    :meth:`ask_structured` is a call for one answer of a given JSON shape,
    outside the tool loop: the schema in the prompt, the answer read and
    checked here, one repair call when it fails.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        llm_config: LLMConfig,
        *,
        sinks: list[EventSink] | None = None,
        # Steps a run may take. None is no cap (see the class docstring); a
        # count ends the run at its last step with a forced toolless wrap-up.
        max_steps: int | None = 35,
        context_budget: int | None = DEFAULT_CONTEXT_BUDGET,
        context_token_threshold: float | None = 0.8,
        strict_records: bool = False,
        max_cost: float | None = None,
        max_total_tokens: int | None = None,
        # Wall-clock seconds a run may take from its first step. Like the
        # other budgets it is checked before a model call and again before
        # the tools of the call that crossed it run — so a run may overrun
        # by the one call and tool round in flight, never by a whole step.
        max_duration: float | None = None,
        repeat_call_limit: int | None = DEFAULT_REPEAT_CALL_LIMIT,
        http_client: httpx.AsyncClient | None = None,
        emit_envelope: bool = False,
        # Who writes the recap of exchanges a trim drops (see
        # ContextSummarizer): None keeps the fixed omission note.
        summarizer: ContextSummarizer | Literal["model"] | None = None,
        # Hooks around every model call the runtime makes (ModelCall): see
        # the class docstring.
        before_model_call: BeforeModelCall | None = None,
        after_model_call: AfterModelCall | None = None,
        # Other endpoints, in order, for a call the primary cannot serve.
        fallbacks: list[LLMConfig] | None = None,
        # Further HTTP statuses to fall back on (the defaults are the
        # transient ones, _FALLBACK_STATUSES).
        fallback_on: Collection[int] | None = None,
    ):
        if (isinstance(summarizer, str) and summarizer != "model"):
            raise ValueError(
                f"summarizer must be None, 'model' or an async callable, "
                f"got {summarizer!r}")
        self.summarizer = summarizer
        self.before_model_call = before_model_call
        self.after_model_call = after_model_call
        self.fallback_on = frozenset(_FALLBACK_STATUSES) | frozenset(fallback_on or ())
        self.registry = registry
        self.llm_config = llm_config
        self.sinks = sinks or []
        self.max_steps = max_steps
        self.context_budget = context_budget
        # Token-calibrated trim trigger: when set (>0) and the host declared
        # LLMConfig.context_window, the mid-run char budget derives from the
        # real token window (window × threshold × measured chars-per-token)
        # instead of the plain char budget — the token window is the
        # authoritative limit, and chars-per-token auto-calibrates per traffic
        # mix (CJK vs code). None disables token calibration.
        self.context_token_threshold = context_token_threshold
        self.strict_records = strict_records
        self.max_cost = max_cost
        self.max_total_tokens = max_total_tokens
        self.max_duration = max_duration
        self.repeat_call_limit = repeat_call_limit
        # Host-injected HTTP client: when set it is REUSED across runs and
        # never closed here (the host owns its lifetime) — a long-lived
        # service keeps connection pooling, limits, proxy / verify / redirect
        # settings that a fresh per-run AsyncClient cannot carry. Default
        # (None): one client per run, closed when the run ends.
        self.http_client = http_client
        # Emit the run envelope (RUN_START before / DONE after the step loop)
        # from the runtime itself, for hosts that use AgentRuntime directly
        # instead of through AgentHost (which builds a richer envelope).
        # Off by default so AgentHost-based hosts never see duplicates.
        self.emit_envelope = emit_envelope
        self.transport = make_transport(llm_config.transport)
        # The endpoints of a run, in the order a call may take them: the
        # host's, then its fallbacks, each through the frontend its own
        # config names. A run starts at the first and moves down only when
        # a call fails on one it falls back for, and stays there (see
        # _failover). Built here, so a fallback naming an unknown transport
        # is refused at construction like the primary's, not mid-run.
        self._chain: list[tuple[LLMConfig, LLMTransport]] = [
            (llm_config, self.transport)]
        for fallback in fallbacks or ():
            if not isinstance(fallback, LLMConfig):
                raise TypeError(
                    "fallbacks must be LLMConfig instances, got "
                    f"{type(fallback).__name__}")
            self._chain.append(
                (fallback, make_transport(fallback.transport)))
        # Per-run monotonic event counters, keyed by the running context and
        # reset at each run() start (see _emit): consumers multiplexing runs
        # over one channel get stable ordering and gap detection without
        # re-implementing enrichment. One shared counter used to give two
        # overlapping runs on one runtime duplicate, non-monotonic seqs.
        self._seqs: dict[int, itertools.count] = {}

    def _fold_usage(self, ctx: AgentContext, stats: RunStats, cfg: LLMConfig,
                    usage: dict) -> dict:
        """Fold one side call's usage into the run's accounting — tokens,
        cost priced like any call, the orchestrator's published spend — and
        return the ``usage`` event's numeric fields. A call the runtime
        makes beside the loop (a tool's own model call, the recap of dropped
        exchanges) then counts toward the budget and the ``done`` totals
        exactly like a loop call, instead of being invisible to both."""
        prompt = _as_int(usage.get("prompt_tokens"))
        completion = _as_int(usage.get("completion_tokens"))
        cached = _as_int(usage.get("cached_tokens"))
        cache_written = _as_int(usage.get("cache_write_tokens"))
        total = _as_int(usage.get("total_tokens")) or (prompt + completion)
        call_cost = _call_cost(cfg, usage)
        stats.prompt_tokens += prompt
        stats.completion_tokens += completion
        stats.cached_tokens += cached
        stats.cache_write_tokens += cache_written
        stats.total_tokens += total
        stats.total_cost += call_cost
        if ctx.subagent is None:
            ctx.shared["_runtime_spend"] = {"cost": stats.total_cost,
                                            "tokens": stats.total_tokens}
        return {
            "prompt_tokens": prompt, "completion_tokens": completion,
            "cached_tokens": cached, "cache_write_tokens": cache_written,
            "total_tokens": total, "cost": call_cost,
        }

    def _side_usage_event(self, ctx: AgentContext, stats: RunStats,
                          cfg: LLMConfig, tool_name: str, usage: dict) -> Event:
        """Fold a tool's own model call into the run's accounting and return
        the ``usage`` event for it: tokens, cost (priced like any call) and
        the orchestrator's published spend — so a side call (a vision or
        document analysis) counts toward the budget and the ``done`` totals
        exactly like a loop call, instead of being invisible to both."""
        return {
            "type": EventType.USAGE, "source": "tool", "tool": tool_name,
            "step": stats.last_step,
            **self._fold_usage(ctx, stats, cfg, usage),
        }

    def _spend_with_siblings(self, ctx: AgentContext,
                             stats: RunStats) -> tuple[float, int]:
        """The run's cost and token spend, plus the live spend of the
        context's in-flight sibling delegations (``ctx.shared[
        "_inflight_sub_usage"]``, maintained by lithe.bundles.subagents)."""
        cost = stats.total_cost
        tokens = stats.total_tokens
        inflight = ctx.shared.get("_inflight_sub_usage")
        if inflight:
            me = ctx.extra.get("_delegation_slot")
            for slot, usage in inflight.items():
                if slot != me:
                    cost += usage.get("cost", 0.0)
                    tokens += usage.get("tokens", 0)
        return cost, tokens

    def _over_budget(self, ctx: AgentContext, stats: RunStats) -> bool:
        """True when cumulative cost / token accounting has crossed the
        configured budget caps. Checked after each model call (before any
        further tool execution) and before the next call — the latter matters
        when a host seeds ``stats`` with prior-conversation totals to budget
        across runs.

        Parallel-delegation visibility: when the context carries in-flight
        sibling usage, a subagent runtime counts its concurrently running
        siblings' live spend against its own cap — N parallel workers each
        capped at ``max_cost`` can no longer burn N × max_cost together
        before any check fires. Completed (sequential) delegations stay
        outside this check; their spend folds into the run-wide accounting
        accumulator at delegation end, as before.
        """
        cost, tokens = self._spend_with_siblings(ctx, stats)
        return (
            (self.max_cost is not None and cost > self.max_cost)
            or (self.max_total_tokens is not None and tokens > self.max_total_tokens)
        )

    def _exceeded_budget(self, ctx: AgentContext, stats: RunStats,
                         size_state: dict) -> RunBudget | None:
        """Which run budget the run has crossed — ``"cost"``, ``"tokens"`` or
        ``"duration"`` — or ``None`` when none has. Checked where
        :meth:`_over_budget` always was (the step's start, and after the
        model call before its tools run); the time budget is the run's
        deadline (``size_state["deadline"]``, set when the run starts)
        against the clock."""
        cost, tokens = self._spend_with_siblings(ctx, stats)
        if self.max_cost is not None and cost > self.max_cost:
            return "cost"
        if self.max_total_tokens is not None and tokens > self.max_total_tokens:
            return "tokens"
        deadline = size_state.get("deadline")
        if deadline is not None and time.perf_counter() > deadline:
            return "duration"
        return None

    def _effective_char_budget(self, cfg: LLMConfig, size_state: dict) -> int | None:
        """Char budget for mid-run trimming, token-calibrated when possible.

        Token mode (active when ``context_token_threshold`` is set and the
        host declared ``cfg.context_window``) supersedes the plain char
        ``context_budget``: budget_chars = window × threshold × cpt, where
        cpt (chars per token) is calibrated from the last measured API usage
        (``size_state["cpt"]``; a conservative 2.0 default stands in before
        the first measurement — CJK-heavy traffic). Without a declared window
        the classic char budget applies unchanged.
        """
        if (self.context_token_threshold is not None
                and self.context_token_threshold > 0 and cfg.context_window):
            cpt = size_state.get("cpt") or 2.0
            return int(cfg.context_window * self.context_token_threshold * cpt)
        return self.context_budget

    async def _publish(self, ctx: AgentContext, event: Event) -> None:
        """Fan an event out to sinks. Display sinks are best-effort by design:
        a broken frontend/metrics sink logs and gets out of the way — it must
        never kill the agent run it is only observing."""
        for sink in self.sinks:
            try:
                await sink.on_event(ctx, event)
            except Exception as exc:  # noqa: BLE001
                log.warning("sink %s on_event failed (ignored): %s",
                            type(sink).__name__, exc)

    async def _record(self, ctx: AgentContext, record: dict) -> None:
        """Persist one message record. Also best-effort by default (a flaky
        sink delays nothing); hosts that treat silent persistence gaps as
        worse than a dead run construct the runtime with
        ``strict_records=True`` and the first record failure fails the run."""
        for sink in self.sinks:
            try:
                await sink.on_record(ctx, record)
            except Exception as exc:  # noqa: BLE001
                if self.strict_records:
                    raise
                log.warning("sink %s on_record failed (ignored): %s",
                            type(sink).__name__, exc)

    async def _synth_end(self, ctx: AgentContext, messages: list[dict],
                         size_state: dict, text: str) -> Event:
        """Close a run with synthesized fallback text (max-step / budget
        notices): append to ``messages`` AND record it, then build the
        ASSISTANT event. Previously the notice was only emitted as an event,
        so sinks and the next run's replay never learned why the run ended."""
        messages.append({"role": "assistant", "content": text})
        size_state["chars"] += _message_size(messages[-1])
        await self._record(ctx, {"role": "assistant", "content": text,
                                 "tool_calls": None})
        return await self._emit(ctx, {"type": EventType.ASSISTANT, "text": text})

    async def _budget_cut(self, ctx: AgentContext, messages: list[dict],
                          size_state: dict, stats: RunStats,
                          crossed: RunBudget) -> list[Event]:
        """End the run on the budget ``crossed`` before any model call of
        this step: the notice for that budget becomes the final text (and
        is recorded like any final answer). Returns the events to yield."""
        stats.status = "budget_exceeded"
        stats.budget = crossed
        stats.final_text = _budget_notice(crossed)
        return [await self._synth_end(ctx, messages, size_state,
                                      stats.final_text)]

    async def _emit(self, ctx: AgentContext, event: Event) -> Event:
        """Publish to sinks and return the event for the caller to yield.

        Every event is stamped with its run's id and a monotonic per-run
        sequence number before fan-out, so a consumer multiplexing several
        runs over one channel can attribute and order what it sees (and
        detect gaps) without re-implementing enrichment per host.
        """
        event.setdefault("run_id", ctx.run_id)
        counter = self._seqs.get(id(ctx))
        if counter is None:
            counter = self._seqs[id(ctx)] = itertools.count()
        event["seq"] = next(counter)
        await self._publish(ctx, event)
        return event

    async def run(
        self,
        ctx: AgentContext,
        messages: list[dict],
        tools_spec: list[dict],
        *,
        stats: RunStats | None = None,
        stop: asyncio.Event | threading.Event | Callable[[], bool] | None = None,
        inbox: Any | None = None,
    ) -> AsyncGenerator[Event, None]:
        """Run the model ↔ tool loop until a final answer, an error, the step
        cap, or a cancellation. See :meth:`_run_steps` for the semantics;
        this wrapper only guarantees that every way out leaves ``stats``
        telling the truth (see below).
        """
        stats = stats if stats is not None else RunStats()
        # perf_counter everywhere a span is measured: on Windows monotonic()
        # ticks every ~15 ms, so a short run's duration rounded to 0.0.
        started = time.perf_counter()
        if ctx.subagent is None:
            # The run's start, published for the delegation engine: a
            # delegation's time budget is what is left of the run's
            # (SubagentEngine._remaining_time), measured from here.
            ctx.shared["_runtime_started"] = started
        try:
            async with contextlib.aclosing(self._run_steps(
                    ctx, messages, tools_spec, stats=stats, stop=stop,
                    inbox=inbox)) as stream:
                async for event in stream:
                    yield event
        except asyncio.CancelledError:
            # A task cancellation used to leave status at its default
            # "done": a run that was cut mid-flight read as complete.
            stats.status = "cancelled"
            raise
        except GeneratorExit:
            # The consumer stopped iterating and closed the generator.
            stats.status = "cancelled"
            raise
        except Exception as exc:  # noqa: BLE001
            if stats.status in ("", "done"):
                stats.status = "failed"
                stats.error = _exc_detail(exc)
            raise
        finally:
            if not stats.duration_s:
                stats.duration_s = round(time.perf_counter() - started, 3)
            self._seqs.pop(id(ctx), None)
            # The run's handles are run-scoped: a subagent dispatched on the
            # same context after the run must not inherit a finished run's
            # stop handle (a host that sets it to mean "done" would cancel
            # the worker on its first check).
            ctx.shared.pop("_runtime_stop", None)
            ctx.shared.pop("_runtime_inbox", None)
            ctx.shared.pop("_runtime_started", None)

    def _overflow_budget(self, overflow: tuple[int | None, int | None],
                         size_state: dict) -> int:
        """Char budget for the trim-and-retry after a context-window
        rejection: the gateway's limit less the trim policy's own headroom,
        in chars at the ratio the rejected payload itself measured (fallback:
        the running calibration); with no number to go on, half the
        conversation."""
        sent, limit = overflow
        if limit:
            threshold = self.context_token_threshold or 0.8
            cpt = (size_state["chars"] / sent if sent else None) \
                or size_state.get("cpt") or 2.0
            return int(limit * min(max(threshold, 0.1), 0.9) * cpt)
        return int(size_state["chars"]) // 2

    async def _before_call(
        self, ctx: AgentContext, *, purpose: str, step: int, cfg: LLMConfig,
        messages: list[dict], tools: list[dict] | None, tool_choice: Any,
        session_id: str | None,
    ) -> tuple[ModelCall, dict[str, Any]]:
        """What goes to the transport for one model call, after the
        before-hook: the :class:`ModelCall` the hook was shown (updated to
        what it sent back) and the transport's keyword arguments.

        ``session_id``, ``attempts`` and the other keys of the call that
        are the config's, not the hook's, are read off ``cfg`` here once,
        so every call the runtime makes is built the same way.
        """
        stream = purpose == "loop" and cfg.stream
        call: ModelCall = {
            "purpose": purpose, "step": step, "model": cfg.model,
            "stream": stream, "messages": messages, "tools": tools,
            "tool_choice": tool_choice, "max_tokens": cfg.max_tokens,
            "temperature": cfg.temperature,
            "reasoning_effort": cfg.reasoning_effort, "extra_body": cfg.extra_body,
        }
        req: dict[str, Any] = {
            "base_url": cfg.base_url, "api_key": cfg.api_key, "model": cfg.model,
            "messages": messages,
            "attempts": cfg.attempts, "sleep_429": cfg.sleep_429,
            "sleep_err": cfg.sleep_err, "extra_body": cfg.extra_body,
            "extra_headers": cfg.default_headers, "session_id": session_id,
            "protocol": cfg.protocol,
        }
        if purpose == "loop":
            # What only a step's call carries: the tools, the sampling and
            # the reasoning pass-back. A call beside the loop sends none of
            # them, not even as None — that is how a test's stand-in tells
            # a recap from a forced toolless wrap-up, which sends None.
            req.update({
                "tools": tools, "tool_choice": tool_choice,
                "max_tokens": cfg.max_tokens, "temperature": cfg.temperature,
                "include_reasoning": cfg.reasoning_replay,
                "reasoning_scope": cfg.reasoning_scope,
                "reasoning_effort": cfg.reasoning_effort,
            })
        if self.before_model_call is not None:
            overrides = await self.before_model_call(ctx, call)
            if overrides is not None:
                if not isinstance(overrides, dict):
                    raise TypeError(
                        "before_model_call must return None or a dict, got "
                        f"{type(overrides).__name__}")
                outside = sorted(set(overrides) - _CALL_OVERRIDES)
                if outside:
                    raise ValueError(
                        "before_model_call may override only "
                        f"{sorted(_CALL_OVERRIDES)}, got {outside}")
                call = cast(ModelCall, {**call, **overrides})
                req.update(overrides)
        return call, req

    async def _after_call(self, ctx: AgentContext, call: ModelCall,
                          result: dict) -> dict:
        """The transport's result of one model call, after the after-hook:
        the hook's replacement when it sent one, the result otherwise."""
        if self.after_model_call is None:
            return result
        replaced = await self.after_model_call(ctx, call, result)
        if replaced is None:
            return result
        if not isinstance(replaced, dict):
            raise TypeError(
                "after_model_call must return None or a result dict, got "
                f"{type(replaced).__name__}")
        return replaced

    async def _side_call(
        self, ctx: AgentContext, *, purpose: str, step: int, cfg: LLMConfig,
        transport: LLMTransport, client: Any, session_id: str | None,
        messages: list[dict],
    ) -> dict:
        """One model call beside the loop — the recap of dropped exchanges,
        a structured answer — through the same hooks a step's call passes
        and the same transport contract, with no tools offered. The caller
        accounts for its usage."""
        call, req = await self._before_call(
            ctx, purpose=purpose, step=step, cfg=cfg, messages=messages,
            tools=None, tool_choice=None, session_id=session_id)
        result = await transport.complete(client, **req)
        return await self._after_call(ctx, call, result)

    def _failover(self, active: dict, exc: BaseException) -> str | None:
        """Move a run to the next endpoint of its fallback chain when
        *exc* is one this runtime falls back on, and return the moved-to
        model's name; ``None`` when the call was not such a failure or no
        endpoint is left, and the run keeps the one it has.

        ``active`` is the run's place in the chain (``_run_steps``): the
        config and transport in use, and the index of them. The move is
        for the rest of the run — the index only ever grows — so a primary
        that is down is not asked again at every step, each time at the
        cost of its latency.
        """
        if not self._falls_back(exc):
            return None
        index: int = active["index"] + 1
        if index >= len(self._chain):
            return None
        cfg, transport = self._chain[index]
        active["index"] = index
        active["cfg"], active["transport"] = cfg, transport
        moved: str = cfg.model
        return moved

    def _falls_back(self, exc: BaseException) -> bool:
        """Whether a failed call may be made on the next endpoint: an HTTP
        status in the fallback set, or the connection itself failing or
        timing out. Anything else — a 400, a refused key, a hook's own
        error — is the request's or the host's, and the next endpoint
        would answer it the same."""
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code in self.fallback_on
        return isinstance(exc, (httpx.TransportError, httpx.TimeoutException))

    def _moved(self, active: dict, client: Any, stats: RunStats) -> LLMConfig:
        """The config of the endpoint a run was just moved to, with what
        follows a move applied: the run reports that endpoint's context
        window, and the HTTP client takes its timeout where the runtime
        owns the client (a host's own keeps the one its host set). Every
        move is on the record (``stats.fallbacks``)."""
        cfg: LLMConfig = active["cfg"]
        stats.context_window = cfg.context_window
        if active["owns_client"] and client is not None:
            client.timeout = cfg.timeout
        stats.fallbacks.append(cfg.model)
        return cfg

    async def ask_structured(
        self, ctx: AgentContext, task: str, schema: Any, *,
        system: str | None = None, repairs: int = 1,
        stats: RunStats | None = None,
    ) -> StructuredAnswer:
        """Ask for one answer of the shape ``schema`` describes — outside
        the tool loop, no tools offered.

        ``schema`` is JSON Schema of any shape (an object, an array, a
        scalar). It is put in the prompt and the answer is read and
        checked here on every frontend alike (``_STRUCTURED_HEAD`` says why
        not on the wire): the tool-argument check, nested values included.
        An answer that is not JSON or fails the check is asked for again,
        up to ``repairs`` times, each time told what was wrong with the
        last one; ``StructuredAnswer`` says what came of it. A call cut
        short by the output limit is not retried for that reason alone.

        Each call spends tokens like any call: its usage is folded into
        ``stats`` (the run's, when the host passes it) and announced to the
        runtime's sinks in a ``usage`` event with ``source="structured"``.
        The call passes the before- and after-hooks like a step's own, with
        ``purpose="structured"``, and is made on the host's primary
        endpoint. A hook that raises raises here.
        """
        cfg = self.llm_config
        stats = stats if stats is not None else RunStats()
        if self.http_client is not None:
            return await self._ask_structured(
                ctx, self.http_client, cfg, task, schema, system, repairs, stats)
        async with httpx.AsyncClient(timeout=cfg.timeout) as client:
            return await self._ask_structured(
                ctx, client, cfg, task, schema, system, repairs, stats)

    async def _ask_structured(
        self, ctx: AgentContext, client: Any, cfg: LLMConfig, task: str,
        schema: Any, system: str | None, repairs: int, stats: RunStats,
    ) -> StructuredAnswer:
        head = (f"{system}\n\n" if system else "") + _STRUCTURED_HEAD \
            + json.dumps(schema, ensure_ascii=False)
        messages: list[dict] = [{"role": "system", "content": head},
                                {"role": "user", "content": task}]
        session_id = cfg.session_id or ctx.run_id or None
        answer = StructuredAnswer()
        # Outside a run the context has no event counter yet; one made
        # here goes with the call, as a run's goes with the run.
        fresh = id(ctx) not in self._seqs
        try:
            for attempt in range(max(0, repairs) + 1):
                result = await self._side_call(
                    ctx, purpose="structured", step=stats.last_step, cfg=cfg,
                    transport=self.transport, client=client,
                    session_id=session_id, messages=messages)
                usage = norm_usage(result.get("usage") or {})
                if _as_int(usage.get("total_tokens")):
                    await self._emit(ctx, {
                        "type": EventType.USAGE, "source": "structured",
                        "step": stats.last_step,
                        **self._fold_usage(ctx, stats, cfg, usage)})
                raw = str(result.get("content") or "")
                answer.raw, answer.repairs = raw, attempt
                data, problem = _parse_json_value(raw)
                if problem is None:
                    problem = _check_schema(data, schema)
                if problem is None:
                    answer.data, answer.ok = data, True
                    return answer
                answer.error = problem[:_ERROR_DETAIL_CAP]
                if attempt >= repairs:
                    break
                messages = messages + [
                    {"role": "assistant", "content": raw},
                    {"role": "user", "content": _STRUCTURED_REPAIR.format(
                        problem=problem)}]
        finally:
            if fresh:
                self._seqs.pop(id(ctx), None)
        return answer

    async def _model_recap(self, ctx: AgentContext, cfg: LLMConfig,
                           stats: RunStats, transport: LLMTransport,
                           client: Any, session_id: str | None,
                           transcript: str) -> tuple[str, list[Event]]:
        """``summarizer="model"``: the run's own model writes the recap. One
        call through the transport every loop call of this run takes, with
        nothing only a loop needs (tools, streaming, reasoning and its
        replay, the output limit) — the shape of a perception call. Its
        usage is folded into the run's accounting and announced like a
        tool's side call, under ``source="compaction"``."""
        result = await self._side_call(
            ctx, purpose="compaction", step=stats.last_step, cfg=cfg,
            transport=transport, client=client, session_id=session_id,
            messages=[{"role": "system", "content": _SUMMARIZE_PROMPT},
                      {"role": "user", "content": transcript}])
        events: list[Event] = []
        usage = norm_usage(result.get("usage") or {})
        if _as_int(usage.get("total_tokens")):
            events.append(await self._emit(ctx, {
                "type": EventType.USAGE, "source": "compaction",
                "step": stats.last_step,
                **self._fold_usage(ctx, stats, cfg, usage)}))
        return str(result.get("content") or ""), events

    async def _summarize(self, ctx: AgentContext, cfg: LLMConfig,
                         stats: RunStats, transport: LLMTransport,
                         client: Any, session_id: str | None,
                         dropped: list[dict]) -> tuple[str | None, list[Event]]:
        """The recap that takes the omission note's place for ``dropped``,
        under its head — or ``None`` to keep the note: no summarizer is set,
        or the one that is failed or answered nothing. Second, the events
        to yield first (the recap call's usage). The trim itself is already
        committed, so a summarizer that fails never costs the run more than
        the note it would have had."""
        if self.summarizer is None or not dropped:
            return None, []
        transcript = _transcript(dropped)
        events: list[Event] = []
        text: str | None
        try:
            if self.summarizer == "model":
                text, events = await self._model_recap(
                    ctx, cfg, stats, transport, client, session_id, transcript)
            else:
                text = await self.summarizer(ctx, transcript)
        except Exception as exc:  # noqa: BLE001
            log.warning("dropped-exchange summarizer failed "
                        "(omission note kept): %s", exc)
            return None, events
        text = (text or "").strip()
        if not text:
            return None, events
        return f"{_RECAP_HEAD}\n{_clip(text, _RECAP_CAP)}", events

    async def _trim_live_context(
        self, ctx: AgentContext, messages: list[dict], size_state: dict,
        stats: RunStats, step: int, budget: int, *,         reason: str,
        client: Any = None, session_id: str | None = None,
        overflow: tuple[int | None, int | None] | None = None,
        cfg: LLMConfig | None = None, transport: LLMTransport | None = None,
    ) -> list[Event]:
        """Shrink the live context to ``budget`` chars — old tool outputs
        first, whole old exchanges if need be, the pairing staying valid
        (:func:`~lithe.windowing._trim_context`) — have the dropped
        exchanges recapped when a ``summarizer`` is set, and say so.
        Dropped turns stay recorded with the sinks; only the model's view
        of them shrinks. The rewrite also ends the prompt-cache prefix at
        the first changed block: a cost of recovering, not a choice.

        Returns the events to yield: the recap call's usage first (when a
        recap was asked for), then ``context_trimmed`` — naming the reason
        (``budget``: the trim before a call; ``overflow``: the recovery
        after the gateway refused the request), what went, and how many
        whole exchanges. A ``budget`` trim that changed nothing announces
        nothing; an ``overflow`` recovery always does, even when nothing
        could be shed."""
        before = size_state["chars"]
        dropped: list[dict] = []
        size_state["chars"] = _trim_context(messages, budget=budget,
                                            dropped=dropped)
        if reason == "budget" and size_state["chars"] >= before:
            return []
        if dropped:
            # The endpoint in use when the trim comes — the run may have
            # moved to a fallback since it started.
            recap, events = await self._summarize(
                ctx, cfg if cfg is not None else self.llm_config, stats,
                transport if transport is not None else self.transport,
                client, session_id, dropped)
            if recap is not None:
                size_state["chars"] = _replace_omission_note(messages, recap)
        else:
            recap, events = None, []
        event: Event = {
            "type": EventType.CONTEXT_TRIMMED, "step": step, "reason": reason,
            "removed_chars": before - size_state["chars"],
            "context_chars": size_state["chars"],
            "dropped_exchanges": sum(
                1 for m in dropped if m.get("role") == "assistant"
                and m.get("tool_calls")),
        }
        if recap is not None:
            event["summarized"] = True
        if overflow is not None:
            sent, limit = overflow
            log.warning(
                "context window exceeded on step %d (sent=%s limit=%s tokens); "
                "trimmed %d -> %d chars and retrying once",
                step, sent, limit, before, size_state["chars"])
            event["sent_tokens"] = sent
            event["limit_tokens"] = limit
        events.append(await self._emit(ctx, event))
        return events

    async def _run_steps(
        self,
        ctx: AgentContext,
        messages: list[dict],
        tools_spec: list[dict],
        *,
        stats: RunStats | None = None,
        stop: asyncio.Event | threading.Event | Callable[[], bool] | None = None,
        inbox: Any | None = None,
    ) -> AsyncGenerator[Event, None]:
        """Run the model ↔ tool loop until a final answer, an error, the step
        cap, or a cancellation.

        ``messages`` is the host-built initial list (system + history + user
        task); the runtime appends each assistant/tool turn in place, so a
        host or sink can read the full conversation afterwards. ``tools_spec`` is the
        OpenAI function spec list (e.g. ``registry.specs_for_mode(...)``), and
        it is also the dispatch fence: a returned tool call naming a tool
        this list did not offer is answered with a failed result and never
        executed, whatever the registry holds.

        ``stop`` is a cancellation handle — an ``asyncio.Event``, a
        ``threading.Event``, or any zero-arg callable returning truthiness. It
        is checked before each model call, again before dispatching tool
        calls, and between streaming deltas (a cancellation mid-generation
        closes the in-flight model stream instead of paying for the rest of a
        response nobody wants); when triggered the run ends with a
        ``cancelled`` event and ``stats.status == "cancelled"`` (in-flight
        tool calls still complete, so no mutation is left half-applied).

        ``inbox`` is the steering channel: a queue of user texts (anything
        with ``get_nowait()`` — ``asyncio.Queue`` in-loop, ``queue.Queue``
        cross-thread) drained at each step boundary. Queued texts are
        appended as user messages (and recorded / announced via
        ``user_injected`` events) so the model incorporates them on its next
        call — "the user typed while the agent worked". Precedence: stop
        and budgets are checked first (steering cannot buy budget); the
        forced wrap-up step skips the drain, since its tools are already
        withheld and a new request could not be acted on — unconsumed items
        stay in the host's queue.
        """
        stats = stats if stats is not None else RunStats()
        cfg = self.llm_config
        stats.context_window = cfg.context_window
        started = time.perf_counter()
        self._seqs[id(ctx)] = itertools.count()
        # Where the run is on the host's chain of endpoints (see _failover):
        # the config and transport in use, the index of them, and whether
        # the runtime owns the HTTP client (a fallback's timeout is then
        # the client's; a host's client keeps the timeout its host set).
        active: dict[str, Any] = {
            "cfg": cfg, "transport": self.transport, "index": 0,
            "owns_client": self.http_client is None}
        # Publish the stop handle into the run's shared state so derived
        # runtimes (subagents) can propagate cancellation. Always set (even
        # to None) so a reused context never inherits a previous run's handle.
        ctx.shared["_runtime_stop"] = stop
        # The steering handle is stashed for symmetry (a host-side tool or
        # middleware may find it via ctx.shared), but subagent runtimes
        # deliberately do NOT forward it: steering addresses the orchestrator.
        ctx.shared["_runtime_inbox"] = inbox
        if self.emit_envelope:
            yield await self._emit(ctx, {"type": EventType.RUN_START,
                                         "run_id": ctx.run_id,
                                         "model": cfg.model,
                                         "max_steps": self.max_steps,
                                         "events_version": EVENTS_VERSION})
        # Running conversation size (chars), maintained incrementally so the
        # per-step context-fullness report doesn't rescan/serialize everything.
        # The time budget's deadline rides here too (None: no such budget).
        size_state: dict = {"chars": _context_size(messages)}
        if self.max_duration is not None:
            size_state["deadline"] = time.perf_counter() + self.max_duration
        # Per-run identical-repeat state, feeding the stuck-model nudge:
        # ``counts`` maps (tool name, canonical args) → (invocations, epoch);
        # ``epoch`` bumps whenever a WRITE/META tool dispatches, which resets
        # every signature's count (see _dispatch_at). Fresh for every `run`.
        repeat_state: dict = {"epoch": 0, "counts": {}}
        if self.http_client is not None:
            # An injected client keeps whatever timeout its host configured —
            # except the httpx default (5s reads), which is far below the
            # kernel's own cfg.timeout and fatal for long reasoning calls.
            # Upgrade that default to cfg.timeout; a deliberately narrowed or
            # widened host timeout (or a duck-typed client without one) is
            # left untouched.
            if (cfg.timeout is not None
                    and getattr(self.http_client, "timeout", None)
                    == httpx.Timeout(5.0)):
                self.http_client.timeout = cfg.timeout
            async for event in self._drive(ctx, messages, tools_spec,
                                           self.http_client, active, stats,
                                           size_state, repeat_state, stop,
                                           inbox):
                yield event
        else:
            async with httpx.AsyncClient(timeout=cfg.timeout) as client:
                async for event in self._drive(ctx, messages, tools_spec,
                                               client, active, stats,
                                               size_state, repeat_state, stop,
                                               inbox):
                    yield event
        stats.duration_s = round(time.perf_counter() - started, 3)
        if self.emit_envelope:
            yield await self._emit(ctx, {
                "type": EventType.DONE, "run_id": ctx.run_id,
                "steps": stats.last_step, "status": stats.status,
                "cost": round(stats.total_cost, 6),
                "tokens": stats.total_tokens,
                "duration_s": stats.duration_s})

    async def _drive(
        self, ctx: AgentContext, messages: list[dict], tools_spec: list[dict],
        client: httpx.AsyncClient, active: dict, stats: RunStats,
        size_state: dict, repeat_state: dict, stop=None, inbox=None,
    ) -> AsyncIterator[Event]:
        """The step loop over an established HTTP client (see :meth:`run`).
        ``active`` is the run's place on the endpoint chain (``_run_steps``).

        ``max_steps=None`` is no cap: the loop is left only by a step that
        finishes the run (the model's answer, an error, the stop handle, a
        budget), so the forced wrap-up below never comes and ``stats.status``
        is never ``max_steps``.
        """
        for step in itertools.count(1):
            if self.max_steps is not None and step > self.max_steps:
                break
            stats.last_step = step
            # The last step of a multi-step budget is a forced wrap-up:
            # tools are withheld (tool_choice="none") so the model must
            # summarize what it has instead of starting another tool round
            # it cannot finish. Single-step budgets (max_steps=1) behave
            # like a normal call — withholding tools there would mean the
            # host's tools never work at all.
            wrap_up = (self.max_steps is not None
                       and step == self.max_steps and step > 1)
            if wrap_up:
                stats.status = "max_steps"  # honest marker; errors overwrite
            state: dict = {"finished": False}
            # aclosing: when the consumer abandons this run mid-step, the
            # step generator is closed deterministically instead of waiting
            # for the GC's asyncgen finalizer.
            async with contextlib.aclosing(self._loop_step(
                    ctx, messages, tools_spec, client, active, stats, step,
                    state, size_state, repeat_state, stop, wrap_up=wrap_up,
                    inbox=inbox)) as step_stream:
                async for event in step_stream:
                    yield event
            if state["finished"]:
                return
        stats.status = "max_steps"
        stats.final_text = _MAX_STEPS_FALLBACK
        yield await self._synth_end(ctx, messages, size_state, stats.final_text)

    async def _loop_step(
        self, ctx: AgentContext, messages: list[dict], tools_spec: list[dict],
        client: httpx.AsyncClient, active: dict, stats: RunStats, step: int,
        state: dict, size_state: dict, repeat_state: dict, stop=None,
        wrap_up: bool = False, inbox=None,
    ) -> AsyncGenerator[Event, None]:
        """Execute one model step, yielding its events as they happen.

        Sets ``state["finished"] = True`` when the loop should stop (final
        answer, error, cancellation, or budget cap); yields a
        streaming-friendly event sequence (``step`` → ``assistant_delta``* →
        ``assistant`` → ``usage`` → tool events, with every ``tool_call``
        announced before any of them executes). ``wrap_up`` runs the model
        with tools withheld (``tool_choice="none"``) for the forced final
        summary of a run that exhausted its step budget. Mutates ``messages``
        and ``stats``. A model call the gateway rejects for exceeding the
        context window gets one trim-and-retry (``context_trimmed`` event,
        then the call again over the shortened context); one that fails on
        an endpoint the runtime falls back for is made again at the next of
        the chain (``active``, see :meth:`_failover`).
        """
        # The endpoint this step starts on; a failover below moves it.
        cfg: LLMConfig = active["cfg"]
        if _stop_triggered(stop):
            stats.status = "cancelled"
            state["finished"] = True
            yield await self._emit(ctx, {"type": EventType.CANCELLED, "step": step})
            return
        crossed = self._exceeded_budget(ctx, stats, size_state)
        if crossed:
            # Budget guard before spending another model call. For cost and
            # tokens the post-call guard below cuts first, so this one is for
            # a host seeding `stats` with prior-conversation totals to budget
            # across runs; the time budget can also run out under a slow tool
            # round, which this guard catches before another call.
            state["finished"] = True
            for event in await self._budget_cut(ctx, messages, size_state,
                                                stats, crossed):
                yield event
            return
        yield await self._emit(ctx, {"type": EventType.STEP, "step": step})

        if inbox is not None and not wrap_up:
            # Steering channel: host-queued user texts enter the loop at the
            # step boundary. Order of guarantees: stop and budgets were
            # checked above (steering cannot buy budget, cancel always
            # wins); wrap-up steps skip the drain — their tools are already
            # withheld, so an injected request could not be acted on.
            for text in await _drain_inbox(inbox):
                if not (isinstance(text, str) and text.strip()):
                    log.warning("ignoring non-text steering message: %r", text)
                    continue
                messages.append({"role": "user", "content": text})
                size_state["chars"] += _message_size(messages[-1])
                await self._record(ctx, {"role": "user", "content": text})
                yield await self._emit(
                    ctx, {"type": EventType.USER_INJECTED, "step": step,
                          "text": text})

        # The conversation identifier a frontend may put on the wire (an
        # endpoint that keys its prompt cache by session keeps its cache
        # hits from one value across a run's steps): the host's, else this
        # run's id — every step of one run shares one value with zero host
        # setup. What it is used for, if anything, is the frontend's
        # decision; the runtime only carries it.
        session_id = cfg.session_id or ctx.run_id or None

        if self.context_budget is not None or (
                self.context_token_threshold and cfg.context_window):
            # Safety valve for long runs: without it a long run of fat tool
            # results grows past the model's context window mid-run and the
            # API hard-fails the run. Old tool outputs shrink head+tail; the
            # structure (tool_call ↔ tool_result pairing) stays valid. The
            # budget is token-calibrated when the host declared a window.
            # When shrinking cannot reach the budget, whole old exchanges are
            # dropped (see _trim_context) — and if even that is not enough,
            # the run logs once and still sends, rather than silently
            # overflowing the window.
            budget = self._effective_char_budget(cfg, size_state)
            if budget is not None:
                for event in await self._trim_live_context(
                        ctx, messages, size_state, stats, step, budget,
                        reason="budget", client=client,
                        session_id=session_id, cfg=cfg,
                        transport=active["transport"]):
                    yield event
                # A recap is a model call like any other: when it used up a
                # budget, this step's own call is the one not to make.
                crossed = self._exceeded_budget(ctx, stats, size_state)
                if crossed:
                    state["finished"] = True
                    for event in await self._budget_cut(
                            ctx, messages, size_state, stats, crossed):
                        yield event
                    return
                if (size_state["chars"] > budget
                        and not size_state.get("over_budget_logged")):
                    size_state["over_budget_logged"] = True
                    log.warning(
                        "context still over budget after trimming and "
                        "dropping old exchanges (%d > %d chars); the next "
                        "model call may be rejected if the payload exceeds "
                        "the model's window",
                        size_state["chars"], budget)
        ctx_chars = size_state["chars"]

        eff_tools = None if wrap_up else (tools_spec or None)
        tool_choice = "none" if wrap_up else "auto"
        # Dispatch fence: only a tool this call advertised may execute. The
        # spec list already encodes every policy — the mode (specs_for_mode
        # drops out-of-mode categories), disabled tools, a subagent's trimmed
        # toolset, a host's hand-picked list — but shaping what the model is
        # *told* is not a fence: a hallucinated call, or one primed by a
        # prior turn's history, to a write tool in a read-only run used to be
        # dispatched all the same.
        advertised = _advertised_names(eff_tools)
        # Retries, each available once per step: an empty response (no text,
        # no tool calls — a transient gateway hiccup that previously ended
        # the run "successfully" with an empty final answer), a
        # context-window rejection (the live context is trimmed, then the
        # call is resent — previously the run just failed, whatever the
        # trim policy could have saved), and a failover to each next
        # endpoint of the chain.
        overflow_retried = False
        for _attempt in range(3 + len(self._chain) - 1):
            result = None
            call_t0 = time.perf_counter()
            ttft_ms: int | None = None  # first streamed delta of this call
            call: ModelCall
            try:
                # What goes to the transport, through the before-hook.
                call, req = await self._before_call(
                    ctx, purpose="loop", step=step, cfg=cfg, messages=messages,
                    tools=eff_tools, tool_choice=tool_choice,
                    session_id=session_id)
                stream_fn = getattr(active["transport"], "complete_stream", None)
                if call["stream"] and stream_fn is not None:
                    stream = stream_fn(client, **req)
                    # aclosing: a cancellation (or a mid-stream failure) must
                    # close the transport stream — and drop the underlying
                    # HTTP response — instead of leaving it to the GC.
                    async with contextlib.aclosing(stream):
                        async for part in stream:
                            if _stop_triggered(stop):
                                # Cancelled mid-generation: the partial
                                # deltas were display-only; no assistant turn
                                # is recorded, so memory replay has nothing
                                # dangling to reconcile.
                                stats.status = "cancelled"
                                state["finished"] = True
                                yield await self._emit(
                                    ctx, {"type": EventType.CANCELLED,
                                          "step": step})
                                return
                            if part.get("delta"):
                                delta_ev: Event = {
                                    "type": EventType.ASSISTANT_DELTA,
                                    "text": part["delta"]}
                                if ttft_ms is None:
                                    # Time-to-first-token: the key UX metric
                                    # for streaming, stamped on the delta
                                    # that proves generation started (and
                                    # echoed on the call's usage event).
                                    ttft_ms = round(
                                        (time.perf_counter() - call_t0) * 1000)
                                    delta_ev["ttft_ms"] = ttft_ms
                                yield await self._emit(ctx, delta_ev)
                            elif "result" in part:
                                result = part["result"]
                else:
                    result = await active["transport"].complete(client, **req)
                if result is not None:
                    # What came back, through the after-hook.
                    result = await self._after_call(ctx, call, result)
            except httpx.HTTPStatusError as exc:
                overflow = None if overflow_retried else _context_overflow(exc)
                if overflow is not None:
                    overflow_retried = True
                    for event in await self._trim_live_context(
                            ctx, messages, size_state, stats, step,
                            self._overflow_budget(overflow, size_state),
                            reason="overflow", client=client,
                            session_id=session_id, overflow=overflow,
                            cfg=cfg, transport=active["transport"]):
                        yield event
                    ctx_chars = size_state["chars"]
                    continue
                moved = self._failover(active, exc)
                if moved is not None:
                    yield await self._emit(ctx, {
                        "type": EventType.MODEL_FALLBACK, "step": step,
                        "model": moved, "previous": cfg.model,
                        "error": _exc_detail(exc)})
                    cfg = self._moved(active, client, stats)
                    continue
                log.warning("agent model error: %s", exc)
                message = f"模型请求失败（{exc.response.status_code}）"
                detail = _http_detail(exc)
                if detail:
                    # What the gateway said ("Incorrect API key provided",
                    # "insufficient_quota", "The model `x` does not exist"):
                    # without it a bad key and a missing model read the same.
                    message = f"{message}：{detail}"
                hint = getattr(exc, "lithe_hint", None)
                if hint:
                    # Annotated by the transport: a 400 that may stem from
                    # host-supplied extra_body fields the endpoint rejects.
                    message = f"{message}。{hint}"
                yield await self._emit(
                    ctx, {"type": EventType.ERROR, "code": exc.response.status_code,
                          "message": message})
                stats.status = "failed"
                stats.error = _exc_detail(exc)
                state["finished"] = True
                return
            except Exception as exc:  # noqa: BLE001
                moved = self._failover(active, exc)
                if moved is not None:
                    yield await self._emit(ctx, {
                        "type": EventType.MODEL_FALLBACK, "step": step,
                        "model": moved, "previous": cfg.model,
                        "error": _exc_detail(exc)})
                    cfg = self._moved(active, client, stats)
                    continue
                log.warning("agent model error: %s", exc)
                # The exception detail rides the event and stats (not just
                # the log): a transient gateway / network failure is the
                # single most common hard failure, and hiding its nature
                # behind a generic message leaves the store unable to say
                # later why the run — or a delegation inside it — died.
                detail = _exc_detail(exc)
                yield await self._emit(
                    ctx, {"type": EventType.ERROR,
                          "message": f"模型请求出错（{detail}），请稍后重试。"})
                stats.status = "failed"
                stats.error = detail
                state["finished"] = True
                return
            if result is None:
                yield await self._emit(
                    ctx, {"type": EventType.ERROR,
                          "message": "模型流式响应未返回结果，请稍后重试。"})
                stats.status = "failed"
                stats.error = "stream returned no result"
                state["finished"] = True
                return

            content = result.get("content") or ""
            tool_calls = result.get("tool_calls") or []
            finish_reason = result.get("finish_reason")
            reasoning = result.get("reasoning") or []
            usage = result.get("usage") or {}
            prompt = _as_int(usage.get("prompt_tokens"))
            completion = _as_int(usage.get("completion_tokens"))
            cached = _as_int(usage.get("cached_tokens"))
            cache_written = _as_int(usage.get("cache_write_tokens"))
            reason_tok = _as_int(usage.get("reasoning_tokens"))
            total = _as_int(usage.get("total_tokens")) or (prompt + completion)
            call_cost = _call_cost(cfg, usage)
            stats.prompt_tokens += prompt
            stats.completion_tokens += completion
            stats.cached_tokens += cached
            stats.cache_write_tokens += cache_written
            stats.reasoning_tokens += reason_tok
            stats.total_tokens += total
            stats.total_cost += call_cost
            stats.context_tokens = prompt  # measured input length of this call
            if ctx.subagent is None:
                # The orchestrator's running total, for the delegation budget
                # (SubagentEngine._remaining_budget): the run's cap must
                # cover every call the run makes, not only a worker's own.
                ctx.shared["_runtime_spend"] = {"cost": stats.total_cost,
                                                "tokens": stats.total_tokens}
            if prompt > 0:
                # Calibrate chars-per-token from the measured request: this
                # ratio converts the token-window-based trim budget into the
                # char unit _trim_context works in (updated every call, so it
                # tracks the conversation's actual CJK/code mix).
                size_state["cpt"] = max(1.0, size_state["chars"]) / prompt

            if (not state.get("empty_retried") and not wrap_up and not tool_calls
                    and not content.strip()
                    and finish_reason not in ("length", "stream_cut", "content_filter")):
                # Empty, untruncated, toolless: almost certainly a gateway
                # hiccup — pay one extra call before trusting it. A cut
                # stream or a content filter is not a hiccup: retrying would
                # buy the same outcome again.
                log.warning("model returned an empty response (step %d); "
                            "retrying once", step)
                state["empty_retried"] = True
                continue
            break

        truncated = finish_reason in ("length", "stream_cut")
        if truncated:
            # The generation was cut mid-flight (the max_tokens cap, or a
            # stream that ended before its terminal event): mark that for
            # the model and the user instead of silently treating a partial
            # answer (or a half-written tool_call) as complete.
            notice = ("（连接在输出完成前中断，内容可能被截断。）"
                      if finish_reason == "stream_cut"
                      else "（输出已达到 max_tokens 上限，内容被截断。）")
            content = f"{content.rstrip()}\n\n{notice}" if content.strip() else notice
        elif finish_reason == "content_filter" and not tool_calls:
            if not content.strip():
                # Nothing came through: a filtered generation is not an
                # "empty response" to retry — the same request buys the
                # same refusal — and the reason must not be lost.
                stats.status = "empty_response"
                stats.final_text = ""
                stats.error = ("model output was blocked by the provider's "
                               "content filter")
                state["finished"] = True
                yield await self._emit(
                    ctx, {"type": EventType.ERROR, "code": "content_filter",
                          "message": ("模型输出被提供方的内容过滤拦截"
                                      "（finish_reason=content_filter）。"
                                      "请调整请求的表述，或换一种方式完成该任务。")})
                return
            content = f"{content.rstrip()}\n\n（输出被提供方的内容过滤提前结束。）"

        messages.append(_normalize_assistant(
            {"content": content, "tool_calls": tool_calls or None,
             "reasoning": reasoning or None}))
        size_state["chars"] += _message_size(messages[-1])
        # reasoning rides the record only when present: the persisted-turn
        # contract stays byte-identical for reasoning-less models.
        rec: dict[Any, Any] = {"role": "assistant", "content": content,
                               "tool_calls": tool_calls or None}
        if reasoning:
            rec["reasoning"] = reasoning
        await self._record(ctx, rec)
        reasoning_digest = reasoning_summary_text(reasoning)
        if reasoning_digest:
            # Display-only digest of the model's reasoning (gateway-sent
            # summaries). The encrypted items themselves ride the message
            # records for pass-back; losing this event loses no state.
            yield await self._emit(ctx, {"type": EventType.REASONING,
                                         "step": step, "text": reasoning_digest})
        if content:
            yield await self._emit(ctx, {"type": EventType.ASSISTANT, "text": content})

        window = cfg.context_window
        percent = round(100.0 * prompt / window, 1) if window and prompt else None
        yield await self._emit(ctx, {
            "type": EventType.USAGE, "step": step,
            "prompt_tokens": prompt, "completion_tokens": completion,
            "cached_tokens": cached, "cache_write_tokens": cache_written,
            "reasoning_tokens": reason_tok,
            "total_tokens": total, "cost": call_cost,
            "context_tokens": prompt, "context_chars": ctx_chars,
            "context_window": window, "context_percent": percent,
            "finish_reason": finish_reason,
            "ttft_ms": ttft_ms if cfg.stream else None,
        })

        if not tool_calls:
            if not content.strip() and not truncated:
                # Still empty after the one retry: end with a distinguishable
                # status instead of "successfully" reporting empty text.
                stats.status = "empty_response"
                stats.final_text = ""
                stats.error = "model returned an empty response (no text, no tool calls)"
                state["finished"] = True
                yield await self._emit(
                    ctx, {"type": EventType.ERROR,
                          "message": "模型返回了空响应（无文本、无工具调用），"
                                     "请稍后重试或换一种问法。"})
                return
            stats.final_text = content
            state["finished"] = True
            return

        crossed = self._exceeded_budget(ctx, stats, size_state)
        if crossed:
            # The call that just accounted crossed the budget (or ran past
            # the time budget's deadline): execute no further tool calls
            # (their results would only buy another model call we refuse to
            # make). The run ends with the model's own text or the budget
            # notice; its unanswered tool_calls reconcile in memory replay
            # exactly like a cancellation's.
            stats.status = "budget_exceeded"
            stats.budget = crossed
            stats.final_text = content or _budget_notice(crossed)
            if not content:
                yield await self._synth_end(ctx, messages, size_state,
                                            stats.final_text)
            state["finished"] = True
            return

        if wrap_up:
            # Budget exhausted and the model STILL tried tool_calls on a
            # no-tools call: never execute them — the run ends with whatever
            # text the model produced, or the fallback notice.
            stats.final_text = content or _MAX_STEPS_FALLBACK
            if not content:
                yield await self._synth_end(ctx, messages, size_state,
                                            stats.final_text)
            state["finished"] = True
            return

        if _stop_triggered(stop):
            # The assistant turn is recorded; its tool calls stay unanswered,
            # which memory replay reconciles (orphan tool_calls are dropped).
            stats.status = "cancelled"
            state["finished"] = True
            yield await self._emit(ctx, {"type": EventType.CANCELLED, "step": step})
            return

        withheld: set[int] = set()
        nameless: set[int] = set()
        parsed: list[tuple[dict, dict, str | None]] = []
        for tc in tool_calls:
            if not (isinstance(tc, dict) and isinstance(tc.get("function"), dict)):
                continue
            args, err = _parse_args(tc)
            name = tc["function"].get("name")
            if not (isinstance(name, str) and name.strip()):
                # A function dict without a usable name cannot be dispatched;
                # answer it as a failed call (the id still needs a tool
                # result) instead of crashing the run with a KeyError.
                nameless.add(len(parsed))
                name = None
            elif name not in advertised:
                # Not offered on this call (mode fence, disabled, trimmed
                # subagent toolset, withheld on a wrap-up): answered below
                # like a failed call, never dispatched.
                withheld.add(len(parsed))
            parsed.append((tc, args, err))

        # Announce every tool call before anything executes: a slow tool must
        # not hide what the model just asked for — the frontend shows the
        # pending calls while they run. Result events still follow in model
        # order after execution, so turn reconstruction is unchanged.
        for tc, args, _err in parsed:
            yield await self._emit(
                ctx, {"type": EventType.TOOL_CALL, "step": step,
                      "id": tc.get("id"),
                      "name": tc["function"].get("name"),
                      "args": args})

        # Execution policy: calls run in the model's issued order, grouped so
        # that consecutive READ tools execute in parallel (the common
        # read-everything-first pattern), while every WRITE/META tool runs
        # alone — two writes to the same target can never race, and a read
        # never observes a half-applied write from its own step.
        def _batchable(name: str) -> bool:
            ts = self.registry.spec(name)
            return ts is None or ts.category == ToolCategory.READ

        groups: list[tuple[bool, list[int]]] = []
        for idx, (tc, _args, err) in enumerate(parsed):
            if err is not None or idx in withheld or idx in nameless:
                continue
            batch = _batchable(tc["function"].get("name"))
            if groups and groups[-1][0] == batch:
                groups[-1][1].append(idx)
            else:
                groups.append((batch, [idx]))

        results: dict[int, ToolResult] = {}
        timings: dict[int, int] = {}  # idx → dispatch wall-clock (ms)
        # Usage a tool reports for a model call it made on the side
        # (ToolResult.usage): accounted after the group, since a nested
        # coroutine cannot yield the event itself.
        side_usage: list[tuple[str, dict]] = []

        async def _dispatch_at(i: int) -> ToolResult:
            tc, args, _err = parsed[i]
            name = tc["function"].get("name")
            counts = repeat_state["counts"]
            bumped = False
            if not _batchable(name):
                # A WRITE/META tool may change state (even a failed one may
                # have mutated something before erroring): it invalidates
                # "same call → same result" reasoning for every OTHER
                # signature, so the epoch bump restarts their counters.
                repeat_state["epoch"] += 1
                bumped = True
            t0 = time.perf_counter()
            res = await self.registry.dispatch(name, args, ctx)
            timings[i] = round((time.perf_counter() - t0) * 1000)
            if res.usage:
                side_usage.append((name, norm_usage(res.usage)))
            if self.repeat_call_limit is not None:
                # Stuck-model guard: the identical (tool, args) call issued
                # yet again — with no mutating tool in between — gets an
                # inline nudge in its tool result, feeding self-correction
                # instead of burning steps on retries that cannot return
                # anything different.
                sig = name + "\n" + json.dumps(args, sort_keys=True,
                                               ensure_ascii=False, default=str)
                prev, epoch = counts.get(sig, (0, repeat_state["epoch"]))
                if bumped or epoch == repeat_state["epoch"]:
                    # `bumped`: a mutating tool's own retries still count —
                    # re-sending an identical write is the stuck loop this
                    # guard exists for, not a fresh observation.
                    n = prev + 1
                else:
                    n = 1  # state changed since the last identical call
                counts[sig] = (n, repeat_state["epoch"])
                if n > self.repeat_call_limit:
                    hint = (f"提示：这是连续第 {n} 次以完全相同的参数调用 "
                            f"{name}。重复同样的调用大概率得到相同结果；请修改"
                            f"参数、更换工具，或基于已有结果换一种做法。")
                    res.content = f"{res.content}\n\n{hint}" if res.content else hint
            return res

        for parallel, idxs in groups:
            if parallel and len(idxs) > 1:
                for i, res in zip(idxs, await asyncio.gather(
                        *[_dispatch_at(i) for i in idxs]), strict=True):
                    results[i] = res
            else:
                for i in idxs:
                    results[i] = await _dispatch_at(i)

        for tool_name, usage in side_usage:
            yield await self._emit(
                ctx, self._side_usage_event(ctx, stats, cfg, tool_name, usage))
        for idx, (tc, _args, err) in enumerate(parsed):
            name = (tc.get("function") or {}).get("name") or ""
            if idx in nameless:
                results[idx] = ToolResult(False, "参数错误", (
                    "工具调用缺少可用的 function.name，无法执行；"
                    "请重新发起带工具名的调用。"))
                continue
            if idx in withheld:
                results[idx] = ToolResult(False, "工具不可用", (
                    f"工具 {name} 不在本次运行的可用工具列表中，不会执行。"
                    f"请改用可用的工具，或基于已有信息直接回复；不要重复调用它。"))
                continue
            if err is None:
                continue
            if truncated:
                # finish_reason "length" / "stream_cut": the arguments JSON
                # was cut off — by the token cap or by the connection — not
                # mis-written by the model. Tell it so — "invalid JSON"
                # alone invites a byte-identical retry.
                cause = ("因连接在输出完成前中断" if finish_reason == "stream_cut"
                         else "因输出达到 max_tokens 上限")
                msg = (f"工具 {name} 的 arguments {cause}被截断，"
                       f"不是完整 JSON。请重新发起该调用，必要时精简参数或"
                       f"减少同一步的工具调用数量。")
            else:
                msg = (f"工具 {name} 的 arguments 不是合法 JSON 对象：{err}。"
                       f"请修正后重新调用。")
            results[idx] = ToolResult(False, "参数错误", msg)
        for idx, (tc, _args, _err) in enumerate(parsed):
            name = (tc.get("function") or {}).get("name") or ""
            tcid = tc.get("id")
            res = results[idx]
            tr: Event = {"type": EventType.TOOL_RESULT, "step": step, "id": tcid,
                         "name": name, "ok": res.ok, "summary": res.summary}
            if idx in timings:
                # wall-clock length of the dispatch ("search_files (2.3s)"),
                # machine-readable for frontends and metrics sinks
                tr["elapsed_ms"] = timings[idx]
            if not res.ok:
                tr["error"] = res.content
            yield await self._emit(ctx, tr)
            for ui in res.ui:
                yield await self._emit(ctx, ui)
            # One bound on a tool result's size in model context, applied
            # here — to what the model sees AND what the store keeps — and
            # again on replay: the two must agree, or the replayed turn
            # differs from what was sent and ends the prompt-cache prefix at
            # that block. No bundled or foreign tool needs its own ceiling
            # for the cache's sake any more; head + tail survive.
            model_content = truncate_tool_result(res.content, DEFAULT_TOOL_RESULT_CAP)
            await self._record(ctx, {
                "role": "tool", "content": model_content, "tool_name": name,
                "tool_call_id": tcid,
                "meta": {"ok": res.ok, "summary": res.summary, "ui": res.ui},
            })
            messages.append({"role": "tool", "tool_call_id": tcid, "content": model_content,
                             **({"is_error": True} if not res.ok else {})})
            size_state["chars"] += _message_size(messages[-1])
        return
