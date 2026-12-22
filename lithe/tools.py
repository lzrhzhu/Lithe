"""Tool registry, dispatch, and the tool result contract.

Hosts register their tools (spec + handler + optional reverter + category); the
registry produces the OpenAI function spec list for a given mode, dispatches
calls, and feeds the undo engine its reverters. The kernel never hardcodes a
toolset — a host's tool list is just a series of ``register`` calls.

A tool handler returns a :class:`ToolResult` (ok / summary / content / ui). The
``ui`` list carries arbitrary domain events (file diffs, guidance proposals,
library changes) that the runtime forwards to sinks/frontend verbatim — that is
how a host surfaces business-specific UI without the kernel knowing about it.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from dataclasses import dataclass, field, replace
from typing import Any, Protocol, cast
from collections.abc import Awaitable, Callable

from lithe.context import AgentContext
from lithe.modes import AgentMode, ToolCategory, categories_for

log = logging.getLogger("lithe.tools")


def _takes_keyword(fn: Any, name: str) -> bool:
    """Whether callable *fn* takes a keyword argument *name*, named or
    through ``**kwargs``. A signature that cannot be read is taken not to:
    handing a keyword a callable cannot absorb is a ``TypeError`` in the
    middle of a call."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    for param in params.values():
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
        if (param.name == name and param.kind in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY)):
            return True
    return False


# A tool handler runs against the context + parsed args and yields a result.
ToolHandler = Callable[[AgentContext, dict], Awaitable["ToolResult"]]

# A middleware runs before the handler (after argument validation). Returning
# a ToolResult short-circuits the call (deny / request confirmation / audit
# substitute); returning None lets the call proceed.
ToolMiddleware = Callable[[AgentContext, str, dict], Awaitable["ToolResult | None"]]

# A transform rewrites one call's arguments *before* validation:
# ``async (ctx, name, args) -> args``. Unlike middleware it cannot veto —
# it normalizes what the model sent (canonicalize paths, inject defaults,
# redact secrets) so validation and the handler see corrected args.
ToolTransform = Callable[[AgentContext, str, dict], Awaitable[dict]]


class ToolAfterMiddleware(Protocol):
    """An after-middleware sees every result of one tool call on its way
    back to the model: ``async (ctx, name, args, result)``. Returning
    ``None`` keeps the result; a :class:`ToolResult` replaces it.

    A callable may declare one more, keyword-only, parameter with a
    default — ``elapsed_ms=None`` — and is then handed how long the
    handler phase took in milliseconds (the pre-middlewares and the
    handler), or ``None`` when the call never got that far (an unknown
    tool, a validation failure, a refused call).
    """

    async def __call__(self, ctx: AgentContext, name: str, args: dict,
                       result: ToolResult) -> ToolResult | None: ...


# JSON-Schema "type" names → python checks for minimal argument validation.
# bool is excluded from number/integer (python bools are ints — a model passing
# true where a number is required must be corrected, not silently accepted).
_TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _matches_type(value: Any, want: Any) -> bool:
    if isinstance(want, list):  # e.g. ["string", "null"]
        return any(_matches_type(value, w) for w in want)
    check = _TYPE_CHECKS.get(want) if isinstance(want, str) else None
    return check(value) if check else True  # unknown/missing type: don't guess


def _json_equal(a: Any, b: Any) -> bool:
    """JSON's equality: ``true`` is not ``1``, whatever Python thinks."""
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(
            _json_equal(x, y) for x, y in zip(a, b, strict=True))
    return bool(a == b)


# How deep into a value's structure the argument check follows the schema:
# a model's tool arguments are a few levels deep at most, and a bound keeps
# a hostile nesting from being a recursion error.
_VALIDATE_DEPTH = 32


def _validate_at(value: Any, schema: dict, path: str, depth: int = 0) -> list[str]:
    """Problems of ``value`` against ``schema`` at ``path``, following the
    structure both have: an object's ``properties`` and ``required``, an
    array's ``items`` (one schema for every element, or one per position),
    and a union (``anyOf`` / ``oneOf``) whose branches must hold at least
    one — a ``oneOf`` that fits several is let through: rejecting it would
    break a tool whose schema was merely written loosely, and the endpoint
    decides what it takes. Each problem names where it is
    (``filters[0].path``), so the model can fix that one value. A keyword
    not read here (``$ref``, ``format``, bounds, ...) checks nothing."""
    if depth > _VALIDATE_DEPTH or not isinstance(schema, dict):
        return []
    problems: list[str] = []
    label = f"参数 {path}"
    want = schema.get("type")
    if want is not None and not _matches_type(value, want):
        # The wrong kind of value: nothing deeper can be checked sensibly.
        return [f"{label} 应为 {want}，得到 {type(value).__name__}"]
    const = schema.get("const")
    if const is not None and not _json_equal(value, const):
        problems.append(f"{label} 只能为 {const!r}，得到 {value!r}")
    enum = schema.get("enum")
    # Enum membership is listed with the allowed values: the model
    # can act on "must be one of [a, b]" without another round trip
    # through the schema.
    if isinstance(enum, list) and not any(_json_equal(value, option)
                                          for option in enum):
        problems.append(f"{label} 只能取 {enum} 之一，得到 {value!r}")
    for keyword in ("anyOf", "oneOf"):
        branches = schema.get(keyword)
        if isinstance(branches, list) and branches:
            fits = any(not _validate_at(value, branch, path, depth + 1)
                       for branch in branches if isinstance(branch, dict))
            if not fits:
                problems.append(f"{label} 不符合任何一种允许的形状（{keyword}）")
    if isinstance(value, dict):
        for name in schema.get("required") or ():
            if isinstance(name, str) and name not in value:
                problems.append(f"缺少必填参数 {path}.{name}")
        props = schema.get("properties")
        if isinstance(props, dict):
            for name, decl in props.items():
                if name in value and isinstance(decl, dict):
                    problems.extend(_validate_at(value[name], decl,
                                                 f"{path}.{name}", depth + 1))
    elif isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for i, item in enumerate(value):
                problems.extend(_validate_at(item, items, f"{path}[{i}]",
                                             depth + 1))
        elif isinstance(items, list):  # one schema per position (older drafts)
            for i, (item, decl) in enumerate(zip(value, items, strict=False)):
                if isinstance(decl, dict):
                    problems.extend(_validate_at(item, decl, f"{path}[{i}]",
                                                 depth + 1))
    return problems


def validate_args(parameters: dict, args: dict) -> str | None:
    """JSON-Schema check of one tool call's arguments.

    Covers the failure classes a model most often makes and can
    self-correct from feedback: a declared ``required`` property missing, a
    property whose declared ``type`` the value violates, and one whose
    declared ``enum`` doesn't contain the value — at the top level, and
    the same inside nested objects and arrays, where a wrong value used to
    pass and surface as the handler's own exception (``KeyError`` in a
    filter the schema had perfectly described). ``anyOf`` / ``oneOf`` must
    be fit by at least one branch. Each problem names the exact spot
    (``filters[0].path``). Anything else (refs, formats, bounds) is the
    handler's business.

    Returns a human-readable error for the model, or ``None`` when valid /
    when the schema is too loose to check (non-dict, no properties).
    """
    if not isinstance(parameters, dict) or not isinstance(args, dict):
        # Non-dict args cannot be checked property-by-property — and callers
        # feed violations back to the model, so say what was wrong instead
        # of raising (dispatch treats this path as a failed call).
        if not isinstance(args, dict):
            return f"参数应为 JSON 对象，得到 {type(args).__name__}"
        return None
    problems: list[str] = []
    for name in parameters.get("required") or ():
        if isinstance(name, str) and name not in args:
            problems.append(f"缺少必填参数 {name}")
    props = parameters.get("properties")
    if isinstance(props, dict):
        for name, decl in props.items():
            if name not in args or not isinstance(decl, dict):
                continue
            problems.extend(_validate_at(args[name], decl, str(name)))
    return "；".join(problems) if problems else None


@dataclass
class ToolSpec:
    """Declarative description of one tool (mirrors an OpenAI function spec)."""
    name: str
    description: str
    parameters: dict = field(
        default_factory=lambda: {"type": "object", "properties": {}})
    category: ToolCategory = ToolCategory.READ
    # Validate dispatched args against `parameters` (required present, declared
    # types and enums — nested included) and feed violations back to the model.
    # Set False for tools with deliberately loose/hostile schemas.
    validate: bool = True
    # Per-call execution timeout in seconds. None (default) waits forever —
    # set it on any tool that can hang (external services, MCP calls) so one
    # stuck call cannot freeze the whole step; on timeout the handler task is
    # cancelled and the model receives an error tool result.
    timeout: float | None = None

    def to_openai(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolResult:
    """Standard contract every tool handler returns.

    ``usage`` is for a tool that made its own model call on the side (a
    vision or document analysis, a summarizer): the gateway's usage block
    in any vendor shape. The runtime folds it into the run's token / cost
    accounting and emits a ``usage`` event for it (``source="tool"``), so
    the ``done`` event and the budget see what the call cost — a side call
    used to be invisible to both.
    """
    ok: bool
    summary: str
    content: str = ""
    ui: list[dict] = field(default_factory=list)
    usage: dict | None = None

    def as_dict(self) -> dict:
        return {"ok": self.ok, "summary": self.summary,
                "content": self.content, "ui": self.ui,
                **({"usage": self.usage} if self.usage else {})}

    @classmethod
    def from_dict(cls, d: dict) -> ToolResult:
        usage = d.get("usage")
        return cls(ok=bool(d.get("ok", True)),
                   summary=d.get("summary", ""),
                   content=d.get("content", ""),
                   ui=list(d.get("ui") or []),
                   usage=usage if isinstance(usage, dict) and usage else None)


def _error_result(msg: str) -> ToolResult:
    return ToolResult(ok=False, summary="工具调用失败", content=msg)


@dataclass
class _Entry:
    spec: ToolSpec
    handler: ToolHandler
    reverter: Callable | None
    revert_kind: str = ""


class ToolRegistry:
    """Holds the host's tools and drives dispatch + mode filtering + undo wiring."""

    def __init__(self) -> None:
        self._entries: dict[str, _Entry] = {}
        self._middlewares: list[ToolMiddleware] = []
        self._transforms: list[ToolTransform] = []
        # (after-middleware, whether its callable takes ``elapsed_ms``)
        self._afters: list[tuple[ToolAfterMiddleware, bool]] = []

    def add_middleware(self, middleware: ToolMiddleware) -> None:
        """Install a pre-dispatch middleware: ``async (ctx, name, args)``.

        Middlewares run in installation order after argument validation and
        before the handler. A returned :class:`ToolResult` short-circuits the
        call (its content goes straight back to the model); ``None`` lets the
        next middleware / the handler run. This is the hook for audit logging,
        quotas, and human-in-the-loop confirmation of WRITE tools, e.g.::

            async def confirm_writes(ctx, name, args):
                if registry.spec(name).category is ToolCategory.WRITE:
                    return ToolResult(False, "待确认",
                                      f"工具 {name} 需要用户确认后才会执行。")
                return None

            registry.add_middleware(confirm_writes)
        """
        self._middlewares.append(middleware)

    @property
    def middlewares(self) -> tuple[ToolMiddleware, ...]:
        """The installed middleware chain in run order (read-only view) —
        lets a bundled tool notice a host that already wired its own guard
        instead of asking twice."""
        return tuple(self._middlewares)

    def add_transform(self, transform: ToolTransform) -> None:
        """Install a pre-validation argument transform:
        ``async (ctx, name, args) -> args``.

        Transforms run in installation order *before* ``validate_args`` and
        before any middleware, on every dispatch. They normalize what the
        model sent — canonicalize paths, inject defaults, clamp sizes,
        redact secrets — and must return the (possibly same) args dict.
        Unlike a middleware a transform cannot veto; to deny a call use
        :meth:`add_middleware`, which sees the transformed args. e.g.::

            async def strip_dot_slash(ctx, name, args):
                if "path" in args and isinstance(args["path"], str):
                    args = {**args, "path": args["path"].lstrip("./")}
                return args

            registry.add_transform(strip_dot_slash)
        """
        self._transforms.append(transform)

    def add_after_middleware(self, after: ToolAfterMiddleware) -> None:
        """Install a post-call middleware: ``async (ctx, name, args, result)``.

        After-middlewares run in installation order after the call, on
        every result the model is about to get — the handler's, and equally
        a validation failure, a refused call or a timeout — so a host can
        redact what a tool echoed, cap what it returned, or count calls and
        time per tool. A returned :class:`ToolResult` replaces the result
        (the next after-middleware sees the replacement); ``None`` keeps
        it. ``args`` is what the handler was invoked with, after the
        transforms. A callable may take one more, keyword-only, parameter
        with a default — ``elapsed_ms=None`` — and is then handed the
        length of the handler phase in milliseconds, or ``None`` when the
        call never reached it. e.g.::

            per_tool: dict[str, int] = {}

            async def count_calls(ctx, name, args, result, *, elapsed_ms=None):
                per_tool[name] = per_tool.get(name, 0) + 1

            registry.add_after_middleware(count_calls)

        Unlike a pre-middleware, one that raises does not fail the call:
        the work is done, so the result stands and the failure is logged.
        """
        self._afters.append((after, _takes_keyword(after, "elapsed_ms")))

    @property
    def after_middlewares(self) -> tuple[ToolAfterMiddleware, ...]:
        """The installed after-middleware chain in run order (read-only view)."""
        return tuple(after for after, _timed in self._afters)

    def register(
        self,
        spec: ToolSpec,
        handler: ToolHandler,
        *,
        reverter: Callable | None = None,
        revert_kind: str | None = None,
    ) -> None:
        """Register one tool.

        ``reverter`` feeds the UndoEngine. It is keyed by *undo kind* — the
        ``Action.kind`` the reverter serves — which defaults to the tool name
        but usually differs for bundled tools (``write_file``'s reverter
        serves ``file_write`` actions, because the undo record's kind comes
        from the ``file_change`` event, not the tool name). Pass
        ``revert_kind="file_write"`` style keys so the registry's default
        :meth:`reverters` map lines up with stored actions.
        """
        if spec.name in self._entries:
            raise ValueError(f"tool already registered: {spec.name}")
        self._entries[spec.name] = _Entry(spec, handler, reverter,
                                          revert_kind or spec.name)

    def unregister(self, name: str) -> bool:
        """Remove one tool (e.g. an MCP server's tools after the server was
        dropped from config). Its reverter, if any, goes with it. Returns
        True when the name was registered."""
        return self._entries.pop(name, None) is not None

    def names(self) -> list[str]:
        return list(self._entries)

    def spec(self, name: str) -> ToolSpec | None:
        entry = self._entries.get(name)
        return entry.spec if entry else None

    def handler(self, name: str) -> ToolHandler | None:
        """The registered handler for *name* (read-only). For identity
        checks — e.g. a bundle recognising its own tools by a marker on the
        handler rather than by a name another tool could share."""
        entry = self._entries.get(name)
        return entry.handler if entry else None

    def reverters(self) -> dict[str, Callable]:
        """``{undo kind: reverter}`` for the UndoEngine.

        Keys are the ``revert_kind`` each tool registered with (defaulting to
        the tool name), so the map lines up with stored action kinds —
        ``register_file_tools`` registers ``file_write`` / ``file_edit``
        keys, matching the rows a ``StoreSink`` writes.
        """
        return {e.revert_kind: e.reverter
                for e in self._entries.values() if e.reverter}

    def specs_for_mode(
        self,
        mode: AgentMode | str = AgentMode.AUTONOMOUS,
        disabled: frozenset[str] | None = None,
    ) -> list[dict]:
        allowed = categories_for(mode)
        dis = disabled or frozenset()
        return [e.spec.to_openai() for name, e in self._entries.items()
                if e.spec.category in allowed and name not in dis]

    async def dispatch(self, name: str, args: dict | Any, ctx: AgentContext) -> ToolResult:
        """Resolve and run one tool call; the result is what the model gets.

        Stages, in order: the argument transforms, validation, the
        pre-middlewares, the handler (under the spec's ``timeout``), and
        last the :meth:`add_after_middleware` chain, which sees the result
        of every one of those stages — a handler's answer as much as a
        validation failure, a refused call or a timeout.
        """
        timing: dict[str, Any] = {"elapsed_ms": None, "args": args}
        result = await self._dispatch(name, args, ctx, timing)
        return await self._after(name, timing["args"], ctx, result,
                                 timing["elapsed_ms"])

    async def _dispatch(self, name: str, args: dict | Any, ctx: AgentContext,
                        timing: dict[str, Any]) -> ToolResult:
        """The stages up to and including the handler (see :meth:`dispatch`);
        what the handler was finally called with, and how long its phase
        took, are left in ``timing`` for the after-middleware chain."""
        entry = self._entries.get(name)
        if entry is None:
            return _error_result(f"未知工具：{name}")
        if name in ctx.disabled_tools:
            return _error_result(f"工具 {name} 已被停用")
        if not isinstance(args, dict):
            try:
                args = json.loads(args) if args else {}
            except Exception:  # noqa: BLE001 — unparseable → error result
                args = None
            if not isinstance(args, dict):
                # This is the public dispatch API: hosts and tests call it
                # directly with raw values. A JSON string that parses to a
                # non-object (or any junk) previously escaped as a TypeError
                # from validate_args — outside the handler try — instead of
                # the failed-tool-result contract everything else follows.
                return ToolResult(
                    False, "参数校验失败",
                    f"工具 {name} 的参数应为 JSON 对象，"
                    f"得到 {type(args).__name__ if args is not None else '无法解析的 JSON'}。"
                    f"请修正后重新调用。")
        for tf in self._transforms:
            # Transforms run before validation by design: normalization is
            # supposed to fix what the model got wrong (paths, defaults,
            # redaction), so validation and middlewares see corrected args.
            # A raising transform is caught like a raising handler: it used
            # to escape dispatch and kill the run with no ERROR event,
            # breaking the failed-tool-result contract everything else follows.
            try:
                args = await tf(ctx, name, args)
            except Exception as exc:  # noqa: BLE001
                return _error_result(f"{name} 参数变换异常：{exc}")
        if not isinstance(args, dict):
            # A broken transform must not smuggle junk into validate_args or
            # the handler — surface it as the same failed-call contract.
            return ToolResult(
                False, "参数校验失败",
                f"工具 {name} 的参数变换产生了非对象结果"
                f"（{type(args).__name__}），已拒绝执行。")
        # From here on the after-middlewares see what the handler sees.
        timing["args"] = args
        if entry.spec.validate:
            problem = validate_args(entry.spec.parameters, args)
            if problem is not None:
                return ToolResult(False, "参数校验失败",
                                  f"工具 {name} 参数无效：{problem}。"
                                  f"请修正参数后重新调用。")
        started = time.perf_counter()
        try:
            for mw in self._middlewares:
                verdict = await mw(ctx, name, args)
                if verdict is None:
                    continue
                if isinstance(verdict, ToolResult):
                    return verdict
                if isinstance(verdict, dict):
                    return ToolResult.from_dict(verdict)
                # Anything else is a broken middleware: never hand a stray
                # value to a caller expecting ToolResult (res.ok would
                # raise AttributeError outside any guard).
                return _error_result(f"{name} 的中间件返回了无效结果"
                                     f"（{type(verdict).__name__}），未执行。")
            handler = entry.handler(ctx, args)
            if entry.spec.timeout is not None:
                result = await asyncio.wait_for(handler, entry.spec.timeout)
            else:
                result = await handler
        except asyncio.TimeoutError:
            timing["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
            return ToolResult(
                False, "执行超时",
                f"工具 {name} 超过 {entry.spec.timeout:g}s 未返回，已被中止。"
                f"请换一种做法或稍后重试。")
        except Exception as exc:  # noqa: BLE001
            timing["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
            return _error_result(f"{name} 执行异常：{exc}")
        timing["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
        if isinstance(result, dict):
            result = ToolResult.from_dict(result)
        return result

    async def _after(self, name: str, args: Any, ctx: AgentContext,
                     result: ToolResult, elapsed_ms: int | None) -> ToolResult:
        """Run the after-middleware chain over one result.

        Each in installation order sees the result the previous one left.
        A returned :class:`ToolResult` (or a dict of one) replaces the
        result; ``None`` keeps it. One that raises or answers anything else
        is logged and skipped: the call is over and paid for, so a broken
        after-middleware must neither fail the call nor hide what the
        handler produced. A replacement carries the original's ``usage``
        when it brings none of its own — what a side call cost is
        accounting, not content, and a redactor rewriting the result must
        not make that cost vanish from the budget.
        """
        for after, timed in self._afters:
            call = cast("Callable[..., Awaitable[ToolResult | None]]", after)
            try:
                verdict = (await call(ctx, name, args, result, elapsed_ms=elapsed_ms)
                           if timed else await call(ctx, name, args, result))
            except Exception as exc:  # noqa: BLE001
                log.warning("after-middleware %s failed on %s (result kept): %s",
                            getattr(after, "__name__", type(after).__name__), name, exc)
                continue
            if verdict is None:
                continue
            if isinstance(verdict, dict):
                verdict = ToolResult.from_dict(verdict)
            if not isinstance(verdict, ToolResult):
                log.warning("after-middleware %s returned %s on %s (result kept)",
                            getattr(after, "__name__", type(after).__name__),
                            type(verdict).__name__, name)
                continue
            if verdict.usage is None and result.usage is not None:
                verdict = replace(verdict, usage=result.usage)
            result = verdict
        return result
