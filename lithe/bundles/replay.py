"""Replay-evaluation bundle: record what a run asked the model, replay it offline.

A recording is made by wrapping the transport a host would use anyway in
:class:`RecordingTransport` — ``LLMConfig(transport=RecordingTransport(
make_transport("chat")))`` — and running a task once for real. Every model
call that passes through is written down as a small *fingerprint* of the
request (how many messages were sent, a digest of the last one and one of
the whole list, which tools were offered and with what ``tool_choice``)
next to the response that came back. Later a :class:`ReplayTransport` answers the same calls with the same
responses, through the real :class:`~lithe.bundles.host.AgentHost`, the real
runtime and the real tools, and :func:`evaluate` scores what happened
against a :class:`Case`'s expectations.

What an evaluation here proves, and what it does not. With the model's
answers fixed, it is a statement about the *kernel's* behaviour: which tools
ran, in what order and with what arguments; what the model was shown at the
next call — every request's fingerprint is compared with the recorded one,
and a difference is :class:`ReplayDrift`, the signal that something between
the model and the tools changed (a tool's output, a trim, a different task
or history); the run's status; its cost, priced from the recorded usage.

It says nothing about a live model's behaviour: whether a model would answer
differently, whether a prompt reads better or a tool description steers
better, whether the agent got any good at the task — none of that is in a
replay, and a green suite does not mean the agent improved, only that the
kernel still does what it did when the recording was made. A reworded
system prompt or an edited earlier turn is caught by the digest of the
whole message list, which still keeps no text: the first thing a fingerprint
compares is whether the model was shown exactly what it was shown before.

Two properties follow from the shape and are worth knowing. The tools run
for real: point the registry at throwaway state (a temporary workspace, a
fake backend) as you would for a test. And a recording file carries no
request text — only counts and digests — plus the model's responses, so it
stays small and does not copy a conversation's prompts and tool outputs
into the suite.

Every existing test is an offline unit or conformance test; there was no
way to check, from one recorded run, that a kernel change still sends the
model the same requests and still runs the same tools. This bundle is that
check: record a run once, keep the file with the suite, replay it on every
change.

Optional bundle — the core engine never imports this.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any
from collections.abc import (
    AsyncGenerator, AsyncIterator, Callable, Iterable, Mapping, Sequence,
)

from lithe import AgentContext, EventType, LLMConfig, ToolRegistry
from lithe.bundles.host import AgentHost
from lithe.bundles.store.protocol import StoredMessage
from lithe.transports import LLMTransport, TransportResult, make_transport

RECORDING_FORMAT = "lithe-replay"
RECORDING_VERSION = 1

# Hex characters of a digest a fingerprint keeps (the last message's, and
# the whole list's). Sixteen is
# far more than it takes to tell two different messages apart over a suite of
# runs, and short enough to read in a drift message.
_TAIL_HEX = 16


def _tool_names(tools: Sequence[Any] | None) -> list[str]:
    """Tool names in an OpenAI function spec list (``{"type": "function",
    "function": {"name": …}}``, or a top-level ``name`` for a provider
    built-in passed through unchanged), sorted and deduplicated — the same
    names the runtime's dispatch fence reads off the list."""
    names: set[str] = set()
    for spec in tools or ():
        if not isinstance(spec, Mapping):
            continue
        fn = spec.get("function")
        name = fn.get("name") if isinstance(fn, Mapping) else spec.get("name")
        if isinstance(name, str) and name:
            names.add(name)
    return sorted(names)


def _tail_digest(message: Any) -> str:
    """The first :data:`_TAIL_HEX` hex characters of the last message's SHA-256
    over its JSON. Key order is normalized, so two requests carrying the same
    message built differently still agree. A message JSON cannot serialize
    falls back to its ``repr``: a recording must never be what fails a live
    run, and a digest of the ``repr`` still tells two messages apart."""
    try:
        payload = json.dumps(message, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        payload = repr(message)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:_TAIL_HEX]


def _context_digest(messages: Sequence[Any]) -> str | None:
    """The same digest over the whole message list: what a change to any
    earlier message moves — a reworded system prompt, an edited history
    turn — where the last message alone would show nothing."""
    return _tail_digest(list(messages)) if messages else None


def call_fingerprint(
    *,
    messages: Sequence[Any] | None,
    tools: Sequence[Any] | None = None,
    tool_choice: Any = None,
) -> dict[str, Any]:
    """What a recording keeps of one request — enough to tell whether the
    runtime sends the same request at the same point of a run, and nothing
    more.

    ``n_messages`` and ``tail`` (the digest of the last message, see
    :func:`_tail_digest`) say what the model was shown last: the last
    message is the tool result of the round that just ran, so a tool whose
    output changed, a trim, or a different task moves it. ``context`` is
    the digest of the whole list, so a change anywhere else — the system
    prompt, an earlier turn — moves that. ``tools`` is the sorted list of
    names offered (``None`` when none were) and ``tool_choice`` the value
    sent — together they say which tools the model could have called. The
    model, the endpoint and the session are left out on purpose: a
    recording replays through any config, and none of them changes what the
    runtime *asked*. Only counts and digests are kept, never the text.
    """
    sent = list(messages or ())
    names = _tool_names(tools)
    return {
        "n_messages": len(sent),
        "tail": _tail_digest(sent[-1]) if sent else None,
        "context": _context_digest(sent),
        "tools": names or None,
        "tool_choice": copy.deepcopy(tool_choice),
    }


def _response_of(result: TransportResult) -> dict[str, Any]:
    """The five fields of a transport result the runtime reads, as copies.
    The runtime fills missing tool-call ids into the result it was handed;
    a recording that kept references would hold those mutated objects, not
    what the model said."""
    content = result.get("content")
    return {
        "content": content if isinstance(content, str) and content else "",
        "tool_calls": copy.deepcopy(result.get("tool_calls") or []),
        "reasoning": copy.deepcopy(result.get("reasoning") or []),
        "usage": copy.deepcopy(result.get("usage") or {}),
        "finish_reason": result.get("finish_reason"),
    }


def _recording_stream(
    record: Callable[[dict[str, Any], TransportResult], None],
    stream: Callable[..., AsyncGenerator[dict, Any]],
) -> Callable[..., AsyncIterator[dict]]:
    """``complete_stream`` for a recording wrapper: the inner stream's parts
    pass through untouched, and the final result is written down when it
    arrives — one entry per call, exactly as ``complete`` would have it, so
    a recording made with ``LLMConfig(stream=True)`` replays either way."""

    async def complete_stream(client: Any, **kw: Any) -> AsyncIterator[dict]:
        async with contextlib.aclosing(stream(client, **kw)) as parts:
            async for part in parts:
                if "result" in part:
                    record(kw, part["result"])
                yield part

    return complete_stream


class RecordingTransport:
    """An :class:`~lithe.transports.LLMTransport` that writes down every
    model call it carries.

    Wrap the transport a host would use anyway — ``LLMConfig(transport=
    RecordingTransport(make_transport("chat")))`` — and run the task once
    against the live endpoint. Each call is appended to :attr:`calls` once
    its answer came back (a call that raised is recorded nowhere: it has no
    answer to replay) as ``{"fingerprint": …, "response": …}`` holding
    copies (see :func:`_response_of`).

    Of the request only the fingerprint is kept (:func:`call_fingerprint`),
    of the result only the fields the runtime reads. ``inner`` is what
    ``LLMConfig.transport`` takes — a transport instance or a protocol
    name — resolved the way the runtime resolves it (see :meth:`__init__`).
    Constructed without one it is a record read back from a file (see
    :meth:`load`), and there is nothing to forward to.

    ``complete_stream`` exists on the instance only when the wrapped
    transport has one. The runtime decides whether to stream by
    ``getattr(transport, "complete_stream", None)``: a wrapper that offered
    the attribute unconditionally would send a recording of a non-streaming
    transport down a path with nothing to forward to.
    """

    # Declared, never defaulted: the attribute is set per instance in
    # __init__, and absent when the inner transport does not stream.
    complete_stream: Callable[..., AsyncIterator[dict]]

    def __init__(self, inner: str | LLMTransport | None = None) -> None:
        # Resolved through make_transport because nobody resolves the
        # wrapper: it takes **kwargs, so make_transport returns it as it is
        # and never wraps it in the legacy shim — an older host transport
        # placed inside it has to be adapted here instead, or its first
        # call would fail on a keyword it never knew (session_id,
        # protocol) in the middle of the run being recorded.
        self._inner = make_transport(inner) if inner is not None else None
        self.calls: list[dict[str, Any]] = []
        stream: Callable[..., AsyncGenerator[dict, Any]] | None = getattr(
            self._inner, "complete_stream", None)
        if callable(stream):
            self.complete_stream = _recording_stream(self._record, stream)

    def _record(self, request: dict[str, Any], result: TransportResult) -> None:
        self.calls.append({
            "fingerprint": call_fingerprint(
                messages=request.get("messages"), tools=request.get("tools"),
                tool_choice=request.get("tool_choice")),
            "response": _response_of(result),
        })

    async def complete(self, client: Any, **kw: Any) -> TransportResult:
        if self._inner is None:
            raise RuntimeError(
                "this RecordingTransport wraps no transport (it was loaded "
                "from a file): there is no model call to forward to")
        result = await self._inner.complete(client, **kw)
        self._record(kw, result)
        return result

    def to_dict(self) -> dict[str, Any]:
        """The recording as plain JSON data: ``{"format": "lithe-replay",
        "version": 1, "calls": […]}``."""
        return {"format": RECORDING_FORMAT, "version": RECORDING_VERSION,
                "calls": copy.deepcopy(self.calls)}

    def save(self, path: str | Path) -> None:
        """Write :meth:`to_dict` to *path* as UTF-8 JSON. Line endings are LF
        whatever the platform, so a recording file diffs and versions
        cleanly; the parent directory is made when it does not exist."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2, default=str)
            fh.write("\n")

    @classmethod
    def load(cls, path: str | Path) -> RecordingTransport:
        """A recording read back from *path*: :attr:`calls` filled, and no
        transport to forward to — a record, not a live wrapper."""
        recording = cls()
        recording.calls = load_recording(path)
        return recording


# What names a recording: the entries themselves (``RecordingTransport.calls``),
# a ``to_dict()`` document, the transport a run was recorded with, or the path
# of a file :meth:`RecordingTransport.save` wrote.
Recording = (
    RecordingTransport | Sequence[dict[str, Any]] | Mapping[str, Any] | str | Path
)


def _read_json(path: Path) -> Any:
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{path}: not a lithe replay recording (invalid JSON: {exc})") from exc


def _recording_entries(data: Any, source: str) -> list[dict[str, Any]]:
    """The call list behind either recorded form — a bare list of entries or
    the ``to_dict()`` document — checked for what a replay relies on. A file
    that is not a recording raises :class:`ValueError` naming the source and
    what was found: a wrong file must never read as an empty recording, which
    would only surface as an unexplained drift at call 1."""
    calls: Any = data
    if isinstance(data, Mapping):
        fmt = data.get("format")
        if fmt != RECORDING_FORMAT:
            raise ValueError(
                f"{source}: not a lithe replay recording (format {fmt!r}, "
                f"expected {RECORDING_FORMAT!r})")
        version = data.get("version")
        if version != RECORDING_VERSION:
            raise ValueError(
                f"{source}: unsupported replay recording version {version!r} "
                f"(this lithe reads version {RECORDING_VERSION})")
        calls = data.get("calls")
    if not isinstance(calls, list):
        raise ValueError(
            f"{source}: a replay recording is a list of calls, "
            f"got {type(calls).__name__}")
    entries: list[dict[str, Any]] = []
    for index, entry in enumerate(calls):
        if not (isinstance(entry, Mapping)
                and isinstance(entry.get("fingerprint"), Mapping)
                and isinstance(entry.get("response"), Mapping)):
            raise ValueError(
                f"{source}: call {index + 1} is not a recorded call "
                f"(it needs a 'fingerprint' and a 'response')")
        entries.append({"fingerprint": dict(entry["fingerprint"]),
                        "response": dict(entry["response"])})
    return entries


def _recording_of(recording: Recording) -> list[dict[str, Any]]:
    """The entries behind whichever form names a recording."""
    data: Any
    if isinstance(recording, RecordingTransport):
        source, data = "RecordingTransport.calls", recording.calls
    elif isinstance(recording, (str, Path)):
        source, data = str(recording), _read_json(Path(recording))
    else:
        source, data = "the recording", recording
    return _recording_entries(data, source)


def load_recording(path: str | Path) -> list[dict[str, Any]]:
    """The recorded calls in the file at *path* — what ``to_dict()["calls"]``
    holds — as fresh copies a :class:`ReplayTransport` or a :class:`Case`
    can be built from directly."""
    return _recording_entries(_read_json(Path(path)), str(path))


class ReplayDrift(RuntimeError):
    """A replay could not answer a model call the way it was recorded.

    Raised by :class:`ReplayTransport` in two situations, named in the
    message: the request a run made differs from the recorded one at that
    call (*drift* — something between the model and the tools changed), or
    the run asked for more calls than the recording holds (*exhausted*).
    :attr:`call` is the 1-based number of the call. The runtime reports it
    like any failed model call — an ``error`` event, ``status="failed"``,
    the message in ``RunStats.error`` — so a replaying host sees it where it
    looks for every other failure.
    """

    call: int


def _show(value: Any) -> str:
    """A fingerprint value for a drift message: bare words and numbers as
    they are, ``none`` for what was not sent, lists and dicts by ``repr``."""
    if value is None:
        return "none"
    if isinstance(value, str):
        return value
    return repr(value)


def _drift_description(recorded: Mapping[str, Any], replayed: Mapping[str, Any]) -> str:
    """How two fingerprints differ — ``"n_messages 7 vs 6; tools ['a', 'b']
    vs ['a']"``, recorded first — or an empty string when they do not."""
    differences = [
        f"{key} {_show(recorded.get(key))} vs {_show(replayed.get(key))}"
        for key in ("n_messages", "tail", "context", "tools", "tool_choice")
        if recorded.get(key) != replayed.get(key)
    ]
    return "; ".join(differences)


class ReplayTransport:
    """Answers model calls from a recording instead of a model.

    Call *n* gets entry *n*'s response, as a fresh copy (the runtime mutates
    the results it is handed). With ``strict`` (the default) a request whose
    fingerprint differs from the recorded one raises :class:`ReplayDrift`
    naming the call and the difference — the evaluation's main signal. With
    ``strict=False`` the answers come in order whatever was asked: for
    looking at what a changed kernel makes of the recorded answers, at the
    price of answering questions that were never asked. Running past the end
    of the recording raises either way.

    ``complete_stream`` is always offered, so a recording made with
    ``LLMConfig(stream=True)`` replays through the streaming path it was
    recorded on instead of silently falling back to ``complete``.
    """

    def __init__(self, calls: Recording, *, strict: bool = True) -> None:
        self._entries = _recording_of(calls)
        self.strict = strict
        # The number of calls answered so far — the number, 1-based, of the
        # call the next request is.
        self.index = 0
        # The first drift raised, kept whole for a caller watching the run
        # from outside: the runtime's copy of the message is capped for
        # display.
        self.drift: ReplayDrift | None = None

    def _answer(self, request: dict[str, Any]) -> TransportResult:
        index = self.index
        if index >= len(self._entries):
            raise self._drift(
                index, "exhausted", f"the recording holds {len(self._entries)} calls")
        entry = self._entries[index]
        if self.strict:
            difference = _drift_description(
                entry["fingerprint"],
                call_fingerprint(messages=request.get("messages"),
                                 tools=request.get("tools"),
                                 tool_choice=request.get("tool_choice")))
            if difference:
                raise self._drift(index, "drift", f"{difference} (recorded vs replayed)")
        self.index += 1
        response: dict[str, Any] = entry["response"]
        return copy.deepcopy(response)

    def _drift(self, index: int, kind: str, what: str) -> ReplayDrift:
        exc = ReplayDrift(f"replay {kind} at call {index + 1}: {what}")
        exc.call = index + 1
        if self.drift is None:
            self.drift = exc
        return exc

    async def complete(self, client: Any, **kw: Any) -> TransportResult:
        return self._answer(kw)

    async def complete_stream(self, client: Any, **kw: Any) -> AsyncIterator[dict]:
        """The recorded answer as a stream: its content as one delta, then
        the result — the parts a streaming transport ends with, so the run
        sees the same text it was recorded seeing."""
        result = self._answer(kw)
        if result.get("content"):
            yield {"delta": result["content"]}
        yield {"result": result}


class NullRunStore:
    """The store an evaluation gives its :class:`~lithe.bundles.host.AgentHost`:
    one that keeps nothing. It implements exactly the surface the host and
    its :class:`~lithe.bundles.host.StoreSink` write through — runs,
    messages, the action rows a write tool's UI events become — and
    discards all of it. A replay has no conversation to persist (the
    recording already is it), and a host's real store must never learn of a
    replayed run."""

    def create_run(
        self, run_id: str, user_id: str, task: str, *,
        conversation_id: int | None = None, model: str | None = None,
    ) -> None:
        return None

    def add_message(self, msg: StoredMessage) -> None:
        return None

    def finish_run(
        self, run_id: str, status: str, steps: int, cost: float, final: str | None, *,
        prompt_tokens: int | None = None, completion_tokens: int | None = None,
        cached_tokens: int | None = None, total_tokens: int | None = None,
        error: str | None = None,
    ) -> None:
        return None

    def log_action(
        self, run_id: str, user_id: str, kind: str, target: str,
        old_value: Any, new_value: Any, *, status: str = "applied",
        subagent: str | None = None,
    ) -> int:
        return 0


@dataclass
class Case:
    """One recorded run as a regression case.

    ``task`` / ``system_prompt`` / ``history`` are what the host is asked,
    as the run was recorded (the first call's fingerprint carries the task's
    digest: a different task is drift at call 1). ``recording`` names the
    recorded calls — the entry list itself, a ``RecordingTransport.to_dict()``
    document, the transport a run was recorded with, or the path of a saved
    file.

    The ``expect_*`` fields are optional assertions: each one that is set
    becomes one check, an unset one is not judged. ``runtime`` is forwarded
    as keyword arguments to the
    :class:`~lithe.bundles.host.AgentHost` (``max_steps``, ``max_cost``,
    ``context_budget``, …): what the host would have configured live, other
    than ``sinks``, which the evaluation sets itself.
    """

    name: str
    task: str
    recording: Recording
    system_prompt: str | None = None
    history: list[dict] | None = None
    expect_status: str | None = None
    # The run's final text, exactly.
    expect_final: str | None = None
    expect_final_contains: str | None = None
    # The tool calls in the order the model issued them, as many as it
    # issued: a bare name (any arguments) or a ``(name, args)`` pair whose
    # ``args`` must all be present with those values among the actual
    # arguments — a subset, the arguments the case cares about, not every
    # one the model sent. A lone name string is one expected call; a single
    # pair still goes in a list.
    expect_tool_calls: Sequence[str | tuple[str, dict]] | str | None = None
    expect_no_tool_errors: bool = False
    expect_max_cost: float | None = None
    runtime: dict[str, Any] | None = None


@dataclass
class Check:
    """One scored assertion: ``ok`` says whether it held; ``detail`` says
    what was seen, or why it could not be judged."""

    name: str
    ok: bool
    detail: str = ""


@dataclass
class CaseReport:
    """The outcome of one replayed case — plain data, safe to keep, print or
    serialize.

    ``checks`` holds ``completed`` and one check per set expectation;
    ``passed`` is their conjunction. ``status`` and ``final_text`` are the
    run's (``status`` is empty when the run never started). ``tool_calls``
    are ``(name, args)`` in the order the model issued them — including any
    the kernel then refused — and ``tool_errors`` the failed tool results.
    ``error`` says why the run did not complete (a drift, an exception), or
    is ``None``. ``stats`` is the run's accounting: ``steps``,
    ``model_calls``, ``cost``, ``tokens``, ``prompt_tokens``,
    ``completion_tokens``, ``duration_s`` and, when a budget ended the run,
    ``budget``.
    """

    name: str
    passed: bool
    checks: list[Check]
    status: str
    final_text: str
    tool_calls: list[tuple[str, dict]]
    tool_errors: list[str]
    stats: dict[str, Any]
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """JSON-compatible data (tuples become ``{"name", "args"}`` rows)."""
        return {
            "name": self.name,
            "passed": self.passed,
            "status": self.status,
            "final_text": self.final_text,
            "tool_calls": [{"name": name, "args": args} for name, args in self.tool_calls],
            "tool_errors": list(self.tool_errors),
            "stats": dict(self.stats),
            "error": self.error,
            "checks": [asdict(check) for check in self.checks],
        }


@dataclass
class SuiteReport:
    """Every case's report, in the order the cases were given. ``passed`` and
    ``failed`` count the cases; a suite is green when ``failed == 0``."""

    reports: list[CaseReport]

    @property
    def passed(self) -> int:
        """How many cases passed every check."""
        return sum(1 for report in self.reports if report.passed)

    @property
    def failed(self) -> int:
        """How many cases failed at least one check."""
        return len(self.reports) - self.passed

    def summary(self) -> str:
        """One line per case — ``ok`` or ``FAIL`` and its name — under a count
        of the passing cases, each failing check of a failing case indented
        beneath it with its detail."""
        lines = [f"{self.passed} of {len(self.reports)} cases passed"]
        for report in self.reports:
            lines.append(f"  {'ok  ' if report.passed else 'FAIL'} {report.name}")
            lines.extend(f"        {check.name}: {check.detail}"
                         for check in report.checks if not check.ok)
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"total": len(self.reports), "passed": self.passed,
                "failed": self.failed,
                "cases": [report.to_dict() for report in self.reports]}


def _clip(text: str, cap: int = 160) -> str:
    """A text for a check's detail, cut to ``cap`` characters behind an
    ellipsis: a final answer can be a page long, and the detail has to stay
    readable where it is read — in a suite summary, a CI log."""
    return text if len(text) <= cap else text[:cap] + "…"


def _unjudged(name: str) -> Check:
    """The check for an expectation a run that stopped early never gave
    something to compare against. Failing, not skipped: a suite counts it,
    and a case whose run broke must not read as passing for lack of
    evidence. The cause is on ``completed``; repeating it here would say it
    once per expectation."""
    return Check(name, False,
                 "could not be judged: the run stopped early (see 'completed')")


def _is_pair(value: Any) -> bool:
    return (isinstance(value, Sequence) and not isinstance(value, str) and len(value) == 2
            and isinstance(value[0], str) and isinstance(value[1], dict))


def _expected_calls(
    expected: str | Sequence[str | tuple[str, dict]],
) -> list[str | tuple[str, dict]]:
    """The expected tool calls as a list — a lone name is one call, and each
    pair's arguments are copied. Anything but a name or a ``(name, args)``
    pair is refused here, before a run: a miswritten expectation would
    otherwise be unpacked into nonsense and fail every replay for a reason
    no detail could name."""
    calls: list[str | tuple[str, dict]] = []
    for item in [expected] if isinstance(expected, str) else list(expected):
        if isinstance(item, str):
            calls.append(item)
        elif _is_pair(item):
            calls.append((item[0], dict(item[1])))
        else:
            raise ValueError(
                "expect_tool_calls must hold tool names or (name, args) pairs, "
                f"a single pair included in a list — got {item!r}")
    return calls


def _call_matches(expected: str | tuple[str, dict], name: str, args: dict) -> bool:
    """One expected tool call against one actual call: the name, and — for a
    ``(name, args)`` pair — every given argument present with that value."""
    want_name, want_args = (expected, {}) if isinstance(expected, str) else expected
    if name != want_name:
        return False
    return all(key in args and args[key] == value for key, value in want_args.items())


def _dumps(value: dict) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _render_call(name: str, args: dict) -> str:
    return f"{name}({_dumps(args)})"


def _render_expected(expected: str | tuple[str, dict]) -> str:
    if isinstance(expected, str):
        return f"{expected} (any arguments)"
    name, args = expected
    return f"{name} with {_dumps(args)}" if args else name


def _names(calls: list[tuple[str, dict]]) -> str:
    return ", ".join(name for name, _ in calls) or "none"


def _expected_names(expected: Sequence[str | tuple[str, dict]]) -> str:
    return ", ".join(want if isinstance(want, str) else want[0] for want in expected) or "none"


def _check_status(expected: str, status: str, error: str | None) -> Check:
    if not status:
        return _unjudged("status")
    ok = status == expected
    return Check("status", ok,
                 f"status {status!r}" if ok else f"status {status!r}, expected {expected!r}")


def _check_final(expected: str, final_text: str, error: str | None) -> Check:
    if error is not None:
        return _unjudged("final")
    ok = final_text == expected
    return Check("final", ok, f"final text {_clip(final_text)!r}" + (
        "" if ok else f", expected {_clip(expected)!r}"))


def _check_final_contains(needle: str, final_text: str, error: str | None) -> Check:
    if error is not None:
        return _unjudged("final_contains")
    ok = needle in final_text
    return Check("final_contains", ok, f"final text {_clip(final_text)!r} " + (
        f"contains {_clip(needle)!r}" if ok else f"does not contain {_clip(needle)!r}"))


def _check_tool_calls(
    expected: list[str | tuple[str, dict]], actual: list[tuple[str, dict]],
    error: str | None,
) -> Check:
    """The actual calls against the expected ones, position by position, and
    as many as were expected: a call the case did not list is a tool the
    kernel ran that the recording says should not have run, so it fails
    instead of passing as an unnoticed tail."""
    if error is not None:
        return _unjudged("tool_calls")
    for position, (name, args) in enumerate(actual[:len(expected)]):
        if not _call_matches(expected[position], name, args):
            return Check(
                "tool_calls", False,
                f"tool call {position + 1} is {_render_call(name, args)}, "
                f"expected {_render_expected(expected[position])}")
    if len(actual) != len(expected):
        return Check(
            "tool_calls", False,
            f"{len(actual)} tool calls ({_names(actual)}), expected "
            f"{len(expected)} ({_expected_names(expected)})")
    detail = f"{len(actual)} tool calls: {_names(actual)}" if actual else "no tool calls"
    return Check("tool_calls", True, detail)


def _check_no_tool_errors(errors: list[str], error: str | None) -> Check:
    if error is not None:
        return _unjudged("no_tool_errors")
    if errors:
        return Check("no_tool_errors", False,
                     f"{len(errors)} failed tool results: "
                     + "; ".join(_clip(each, 120) for each in errors))
    return Check("no_tool_errors", True, "no failed tool results")


def _check_max_cost(limit: float, cost: float, error: str | None) -> Check:
    if error is not None:
        return _unjudged("max_cost")
    ok = cost <= limit
    return Check("max_cost", ok, f"cost {cost:.6g} {'<=' if ok else '>'} {limit:.6g}")


class _Collector:
    """The sink an evaluation watches a run through: every ``tool_call`` the
    model issued, every ``tool_result`` that failed, every ``error`` event.
    A sink rather than the yielded stream because that is the channel a
    host's own observers get. Records are not collected: the recording
    already holds the conversation's model side, and the store is a
    :class:`NullRunStore`."""

    def __init__(self) -> None:
        self.tool_calls: list[tuple[str, dict]] = []
        self.tool_errors: list[str] = []
        self.errors: list[str] = []

    async def on_event(self, ctx: Any, event: dict) -> None:
        kind = event.get("type")
        if kind == EventType.TOOL_CALL:
            # The arguments as the model sent them: a registry transform
            # may rewrite the dict in place on its way to the handler.
            args = event.get("args")
            self.tool_calls.append(
                (str(event.get("name") or ""),
                 dict(args) if isinstance(args, dict) else {}))
        elif kind == EventType.TOOL_RESULT:
            if not event.get("ok"):
                self.tool_errors.append(
                    f"{event.get('name') or ''}: "
                    f"{event.get('error') or event.get('summary') or ''}")
        elif kind == EventType.ERROR:
            self.errors.append(str(event.get("message") or ""))

    async def on_record(self, ctx: Any, record: dict) -> None:
        return None


def _run_error(
    transport: ReplayTransport, stats: Mapping[str, Any], errors: Sequence[str],
) -> str | None:
    """Why a replayed run did not complete, or ``None`` when it did: the
    drift whole (the runtime's copy is capped for display), else the
    diagnostic of a failed run, else its first error event. Only ``failed``
    counts: a run that ended ``max_steps`` or ``budget_exceeded`` reproduced
    a recorded outcome; it did not break."""
    if transport.drift is not None:
        return str(transport.drift)
    if stats.get("status") != "failed":
        return None
    return str(stats.get("error") or (errors[0] if errors else "the run failed"))


async def evaluate(
    case: Case,
    registry: ToolRegistry,
    llm_config: LLMConfig,
    *,
    mode: str = "autonomous",
) -> CaseReport:
    """Replay *case* through the real host, runtime and tools, and score it.

    The host is built over *registry* with *llm_config*, whose transport is
    replaced by a strict :class:`ReplayTransport` — the host's own transport
    is never called, so no evaluation can reach a model — and a
    :class:`NullRunStore`. ``completed`` passes when the run neither drifted
    nor raised and did not end ``failed``; each set expectation is one more
    check, judged against what the run did, or reported as not judgeable
    when the run stopped before it could show. An exception from the run
    never escapes here: it is the ``completed`` check's detail, like a
    drift. A malformed ``expect_tool_calls`` raises :class:`ValueError`
    before anything runs — that is a miswritten case, not a finding.
    """
    expected_calls = (None if case.expect_tool_calls is None
                      else _expected_calls(case.expect_tool_calls))
    collector = _Collector()
    stats: dict[str, Any] = {}
    error: str | None = None
    transport: ReplayTransport | None = None
    try:
        transport = ReplayTransport(case.recording)
        host = AgentHost(
            registry,
            replace(llm_config, transport=transport),
            NullRunStore(),
            sinks=[collector],
            **(case.runtime or {}),
        )
        ctx = AgentContext(run_id=f"replay-{case.name}", user_id="replay")
        async for _ in host.run(
                ctx, case.task, mode=mode, history=case.history,
                system_prompt=case.system_prompt, stats=stats):
            pass
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    model_calls = transport.index if transport is not None else 0
    if error is None and transport is not None:
        error = _run_error(transport, stats, collector.errors)

    status = str(stats.get("status") or "")
    final_text = str(stats.get("final_text") or "")
    steps = int(stats.get("last_step") or 0)
    cost = float(stats.get("total_cost") or 0.0)
    run_stats: dict[str, Any] = {
        "steps": steps,
        "model_calls": model_calls,
        "cost": cost,
        "tokens": int(stats.get("total_tokens") or 0),
        "prompt_tokens": int(stats.get("prompt_tokens") or 0),
        "completion_tokens": int(stats.get("completion_tokens") or 0),
        "duration_s": float(stats.get("duration_s") or 0.0),
    }
    if stats.get("budget"):
        run_stats["budget"] = stats["budget"]
    checks = [
        Check("completed", error is None,
              error or f"status {status!r}, {steps} steps, {model_calls} model calls"),
    ]
    if case.expect_status is not None:
        checks.append(_check_status(case.expect_status, status, error))
    if case.expect_final is not None:
        checks.append(_check_final(case.expect_final, final_text, error))
    if case.expect_final_contains is not None:
        checks.append(_check_final_contains(case.expect_final_contains, final_text, error))
    if expected_calls is not None:
        checks.append(_check_tool_calls(expected_calls, collector.tool_calls, error))
    if case.expect_no_tool_errors:
        checks.append(_check_no_tool_errors(collector.tool_errors, error))
    if case.expect_max_cost is not None:
        checks.append(_check_max_cost(case.expect_max_cost, cost, error))
    return CaseReport(
        name=case.name,
        passed=all(check.ok for check in checks),
        checks=checks,
        status=status,
        final_text=final_text,
        tool_calls=collector.tool_calls,
        tool_errors=collector.tool_errors,
        stats=run_stats,
        error=error,
    )


async def evaluate_suite(
    cases: Iterable[Case], registry: ToolRegistry, llm_config: LLMConfig, *,
    mode: str = "autonomous",
) -> SuiteReport:
    """Evaluate every case in order, one after the other. The registry is
    shared, so tools keep whatever state a case left them in, as they would
    between a host's own runs; what differs from one case to the next is the
    recording, the task and the expectations, nothing else."""
    reports = [await evaluate(case, registry, llm_config, mode=mode) for case in cases]
    return SuiteReport(reports)


__all__ = [
    "Case", "CaseReport", "Check", "NullRunStore", "RECORDING_FORMAT",
    "RECORDING_VERSION", "Recording", "RecordingTransport", "ReplayDrift",
    "ReplayTransport", "SuiteReport", "call_fingerprint", "evaluate",
    "evaluate_suite", "load_recording",
]
