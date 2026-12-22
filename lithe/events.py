"""Event protocol for the agent runtime.

The kernel emits a small set of *generic* events describing the ReAct loop's
progress (run lifecycle, assistant steps, tool calls/results). Domain-specific
UI events (file changes, guidance proposals, library additions, ...) are NOT
defined here: they travel inside a tool result's ``ui`` list and the kernel
forwards them verbatim, so the frontend renders them with host-supplied
components. This keeps the kernel's event vocabulary minimal and stable.

Persistence is just another event consumer: a host wires an :class:`EventSink`
to write runs to a DB, a JSONL log, or nowhere at all.

Every event the kernel emits has a declared shape here — one TypedDict per
type tag (:class:`RunEvent` is their union) — and a version.
:data:`EVENTS_VERSION` is announced on every ``run_start`` as
``events_version``; :func:`validate_event` checks an event against its
shape at run time, for a host that stores or forwards events and for the
kernel's own tests. What a version promises is below.
"""
from __future__ import annotations

import json
import types
import typing
from typing import Any, Literal, Protocol, TypedDict, get_args, get_origin, get_type_hints


class EventType:
    """Generic event type tags emitted by the runtime.

    Hosts may emit additional tags via tool-result ``ui`` payloads; those are
    passed through untouched and need not (should not) be listed here.
    """
    RUN_START = "run_start"
    STEP = "step"
    # Per-model-call usage snapshot for live display: prompt/completion/total
    # tokens, that call's cost, and context fullness (measured context_tokens
    # when the API reports them, context_chars always, context_window and
    # context_percent when the host configured LLMConfig.context_window). A
    # call the runtime makes beside the loop reports under ``source``:
    # ``"tool"`` for a tool's own model call, ``"compaction"`` for the recap
    # of dropped exchanges.
    USAGE = "usage"
    # Streaming text fragment (only when LLMConfig.stream=True and the
    # transport supports it). A final ASSISTANT event with the full text still
    # follows, so frontends that ignore deltas lose nothing.
    ASSISTANT_DELTA = "assistant_delta"
    # Human-readable digest of the model's reasoning for one step (the
    # reasoning items' summary text, when the gateway sends any). Emitted
    # before the step's ASSISTANT event; frontends that ignore it lose nothing
    # — the encrypted reasoning itself rides the message records, not events.
    REASONING = "reasoning"
    ASSISTANT = "assistant"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    DONE = "done"
    ERROR = "error"
    # The run was cancelled through its ``stop`` handle before finishing.
    CANCELLED = "cancelled"
    # A host-queued user message injected at a step boundary while the run
    # was in flight (the steering channel: the user typed while the agent
    # worked). The text also enters `messages` and the record channel like
    # any user turn, so replay and persistence see it in order.
    USER_INJECTED = "user_injected"
    # The live context was shrunk mid-run. ``reason="overflow"``: the
    # recovery after the gateway refused the request for exceeding the
    # model's context window (the token counts it named, None when it named
    # none). ``reason="budget"``: the trim before a model call found the
    # context over its budget and changed something (never emitted when it
    # did not). Both say how many chars went, how many remain and
    # ``dropped_exchanges`` — whole exchanges dropped, not just tool results
    # shrunk — and ``summarized`` when a recap replaced the omission note.
    # The dropped turns stay recorded; only the model's view of them shrank.
    CONTEXT_TRIMMED = "context_trimmed"
    # A model call failed on an endpoint the runtime falls back for and was
    # made again, and the run goes on, at the next endpoint of
    # ``AgentRuntime(fallbacks=)``: ``model`` is the one now in use,
    # ``previous`` the one that failed, ``error`` why.
    MODEL_FALLBACK = "model_fallback"


# The version of the event vocabulary above: the tags, the keys each tag
# comes with and what they mean.
#
# Within one version, change is additive only — a new key, a new tag, a new
# value of a key that reads as a string — and a consumer written against
# the version keeps working: it ignores what it does not know. A removed
# key, a renamed tag, a key that changes meaning or takes another type, a
# key that becomes required, raises EVENTS_VERSION; from 1.0 on that is a
# minor-version change of the package itself, and until then the changelog
# says so in as many words. An optional key that starts arriving is not a
# change of version; one that stops arriving is.
#
# ``run_start`` carries it (``events_version``), so a consumer that reads a
# stream from another process knows which vocabulary it is reading without
# importing the package.
EVENTS_VERSION = 1


# An event is an ordinary dict carrying a ``type`` tag plus arbitrary fields.
Event = dict[str, Any]


class EventSink(Protocol):
    """Observer of the runtime's event stream.

    Two channels keep *display* and *persistence* concerns apart:

    - ``on_event`` receives the lightweight display events the runtime yields
      (step / assistant text / tool_call / tool_result summary / done / error).
      A host forwards these to the frontend (SSE) or uses them for metrics.
    - ``on_record`` receives the full, raw message records (an assistant turn
      with its ``tool_calls``, or a tool result with its ``content`` / ``meta``)
      so a host can persist the complete conversation — without the kernel ever
      touching a database.

    Both are entirely optional: a host that only wants the live stream attaches
    no sinks, and the kernel stores nothing. Multiple sinks may be attached.
    """

    async def on_event(self, ctx: Any, event: Event) -> None: ...

    async def on_record(self, ctx: Any, record: dict) -> None: ...


# The shapes of the events ----------------------------------------------
#
# One TypedDict per tag. A key in the small ``_…Extra`` base before a class
# is one the kernel sends only on some paths of that event (``error`` on a
# failed tool result, ``ttft_ms`` on a streamed call's usage); every other
# key comes with every event of that type. ``_Stamped`` is what
# ``AgentRuntime._emit`` puts on every event it emits — a host's own
# envelope (``AgentHost``'s ``run_start`` / ``done``) carries ``run_id`` and
# no ``seq``. A key no class declares is allowed by :func:`validate_event`:
# that is how an addition stays within a version. A host's domain events,
# which ride inside a tool result's ``ui`` list, are not declared here.
#
# Python 3.10 has no ``NotRequired``: an optional key is a key inherited
# from a ``total=False`` base.


class _Stamped(TypedDict, total=False):
    run_id: str
    seq: int


class _RunStartExtra(TypedDict, total=False):
    task: str
    memory: str | None
    events_version: int


class RunStartEvent(_Stamped, _RunStartExtra):
    type: Literal["run_start"]
    model: str
    # None: no step cap.
    max_steps: int | None


class StepEvent(_Stamped):
    type: Literal["step"]
    step: int


class _UsageExtra(TypedDict, total=False):
    # A call the runtime makes beside the loop reports under ``source``:
    # ``"tool"`` (with ``tool``), ``"compaction"``, ``"structured"``.
    source: str
    tool: str
    reasoning_tokens: int
    context_tokens: int
    context_chars: int
    context_window: int | None
    context_percent: float | None
    finish_reason: str | None
    ttft_ms: int | None


class UsageEvent(_Stamped, _UsageExtra):
    type: Literal["usage"]
    step: int
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    cache_write_tokens: int
    total_tokens: int
    cost: float


class _AssistantDeltaExtra(TypedDict, total=False):
    # On the first delta of a streamed call only.
    ttft_ms: int


class AssistantDeltaEvent(_Stamped, _AssistantDeltaExtra):
    type: Literal["assistant_delta"]
    text: str


class ReasoningEvent(_Stamped):
    type: Literal["reasoning"]
    step: int
    text: str


class AssistantEvent(_Stamped):
    type: Literal["assistant"]
    text: str


class ToolCallEvent(_Stamped):
    type: Literal["tool_call"]
    step: int
    # None when the transport named neither.
    id: str | None
    name: str | None
    args: dict


class _ToolResultExtra(TypedDict, total=False):
    # How long the dispatch took when the call reached its handler; the
    # model-facing reason when it failed.
    elapsed_ms: int
    error: str


class ToolResultEvent(_Stamped, _ToolResultExtra):
    type: Literal["tool_result"]
    step: int
    id: str | None
    name: str
    ok: bool
    summary: str


class _DoneExtra(TypedDict, total=False):
    # The token and context totals and the diagnostics ride AgentHost's
    # ``done``; the runtime's own envelope (``emit_envelope``) has the first
    # five keys alone.
    prompt_tokens: int
    completion_tokens: int
    context_tokens: int
    context_window: int | None
    context_percent: float | None
    error: str
    # Which cap ended a ``budget_exceeded`` run: ``cost`` / ``tokens`` /
    # ``duration``.
    budget: str
    subagent_delegations: int
    subagent_cost: float
    subagent_tokens: int
    # The models a run fell back to, in order.
    fallbacks: list[str]


class DoneEvent(_Stamped, _DoneExtra):
    type: Literal["done"]
    steps: int
    # A ``RunStatus``: done / max_steps / cancelled / budget_exceeded /
    # empty_response / failed / abandoned.
    status: str
    cost: float
    tokens: int
    duration_s: float


class _ErrorExtra(TypedDict, total=False):
    # The HTTP status, or ``"content_filter"``.
    code: int | str


class ErrorEvent(_Stamped, _ErrorExtra):
    type: Literal["error"]
    message: str


class CancelledEvent(_Stamped):
    type: Literal["cancelled"]
    step: int


class UserInjectedEvent(_Stamped):
    type: Literal["user_injected"]
    step: int
    text: str


class _ContextTrimmedExtra(TypedDict, total=False):
    # A recap replaced the omission note; the numbers the gateway named on
    # a context rejection.
    summarized: bool
    sent_tokens: int | None
    limit_tokens: int | None


class ContextTrimmedEvent(_Stamped, _ContextTrimmedExtra):
    type: Literal["context_trimmed"]
    step: int
    # ``budget``: the trim before a call. ``overflow``: the recovery after
    # the gateway refused the request.
    reason: str
    removed_chars: int
    context_chars: int
    dropped_exchanges: int


class ModelFallbackEvent(_Stamped):
    type: Literal["model_fallback"]
    step: int
    # The endpoint now in use, and the one whose call failed.
    model: str
    previous: str
    error: str


RunEvent = (RunStartEvent | StepEvent | UsageEvent | AssistantDeltaEvent
            | ReasoningEvent | AssistantEvent | ToolCallEvent | ToolResultEvent
            | DoneEvent | ErrorEvent | CancelledEvent | UserInjectedEvent
            | ContextTrimmedEvent | ModelFallbackEvent)

# Tag → shape. A tag the kernel does not emit (a host's own, passed through
# a tool result's ``ui`` list) has no entry and is never an error.
EVENT_TYPES: dict[str, type] = {
    EventType.RUN_START: RunStartEvent,
    EventType.STEP: StepEvent,
    EventType.USAGE: UsageEvent,
    EventType.ASSISTANT_DELTA: AssistantDeltaEvent,
    EventType.REASONING: ReasoningEvent,
    EventType.ASSISTANT: AssistantEvent,
    EventType.TOOL_CALL: ToolCallEvent,
    EventType.TOOL_RESULT: ToolResultEvent,
    EventType.DONE: DoneEvent,
    EventType.ERROR: ErrorEvent,
    EventType.CANCELLED: CancelledEvent,
    EventType.USER_INJECTED: UserInjectedEvent,
    EventType.CONTEXT_TRIMMED: ContextTrimmedEvent,
    EventType.MODEL_FALLBACK: ModelFallbackEvent,
}


def event_types() -> dict[str, type]:
    """The kernel's event tags and the TypedDict declaring each one's shape
    (a copy: ``{"step": StepEvent, ...}``)."""

    return dict(EVENT_TYPES)


def to_sse(event: Event) -> str:
    """Serialize one event as a Server-Sent-Events ``data:`` line.

    Framework-agnostic: the host's web layer calls this when forwarding events
    over an SSE/streaming response. Non-ASCII is preserved (``ensure_ascii`` is
    False) so e.g. Chinese content isn't escaped, and non-JSON values (a
    ``datetime`` inside a tool's ``ui`` payload, a Path, ...) fall back to
    ``str()`` instead of raising TypeError out of the host's SSE layer.
    """
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


_Hints = dict[str, Any]

# Resolved annotations per shape (they are written as strings under
# ``from __future__ import annotations``), filled on first use.
_DECLARED: dict[type, _Hints] = {}


def _declared(shape: type) -> _Hints:
    hints = _DECLARED.get(shape)
    if hints is None:
        hints = _DECLARED[shape] = get_type_hints(shape)
    return hints


def _fits(value: Any, annotation: Any) -> bool:
    """Whether *value* is what *annotation* declares — a literal, a union,
    a type, a list or dict of one more annotation — read one level into a
    container. ``True`` is not an ``int`` here, whatever Python says of
    ``True == 1``: an event's count is never a flag. An annotation this
    does not know fits everything: it is not for the validator to reject a
    value over its own limits."""
    if annotation is Any or annotation is object:
        return True
    origin = get_origin(annotation)
    if origin is Literal:
        return any(value == option and isinstance(value, bool)
                   == isinstance(option, bool) for option in get_args(annotation))
    if origin in (typing.Union, types.UnionType):
        return any(_fits(value, arg) for arg in get_args(annotation))
    if origin is list:
        if not isinstance(value, list):
            return False
        item = get_args(annotation)[:1]
        return not item or all(_fits(elt, item[0]) for elt in value)
    if origin is dict:
        return isinstance(value, dict)
    if annotation is None or annotation is type(None):
        return value is None
    if isinstance(annotation, type):
        if annotation is float:
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if annotation is int:
            return isinstance(value, int) and not isinstance(value, bool)
        return isinstance(value, annotation)
    return True


def validate_event(event: dict) -> list[str]:
    """Where *event* departs from the shape declared for its type: one line
    per problem, nothing when it fits.

    Checked: every key the shape (:func:`event_types`) requires is there,
    and every key that is both present and declared holds what it declares.
    A key the shape does not declare is no problem — that is how an
    addition stays within a version — and neither is an event of a type the
    kernel does not emit (a host's own, passed through a tool result's
    ``ui`` list): it comes back with no problems, as it should to a host
    that validates a whole stream.

    A consumer that stores or forwards events calls this on what it reads;
    the kernel's tests call it on everything a run emits.
    """
    if not isinstance(event, dict):
        return [f"an event is a dict, got {type(event).__name__}"]
    tag = event.get("type")
    shape = EVENT_TYPES.get(tag) if isinstance(tag, str) else None
    if shape is None:
        return []
    hints = _declared(shape)
    required: Any = getattr(shape, "__required_keys__", frozenset())
    problems = [f"{tag}: missing {key}" for key in sorted(required)
                if key not in event]
    for key, value in event.items():
        if key in hints and not _fits(value, hints[key]):
            problems.append(
                f"{tag}: {key} should be {hints[key]}, got {repr(value)[:60]}")
    return problems
