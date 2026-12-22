"""Background-jobs bundle: run code or a command past ``run_code``'s limit.

``run_code`` has a hard per-call timeout, and a timeout was the commonest
failed ``run_code`` in one host's logs (23 of 69 — see
``register_code_tools``): the model kept asking for runs that could not
finish in the seconds a tool call may take. One production host wrote its
own ``start_job`` tool for it. This is the kernel's.

A job is launched through the host's own runner — the same
:class:`~lithe.bundles.sandbox.CodeRunner` that serves ``run_code``, or the
:class:`~lithe.bundles.command.CommandRunner` behind ``run_command`` — on a
shallow copy whose ``timeout`` is the job limit. So it runs in the
workspace, under the same isolation (or lack of it) and behind the same
fences as the synchronous tools: the approval for executing a downloaded
file, the dangerous-command fence. The tool call returns at once with a job
id; ``check_job`` is how the model follows up.

Jobs are kept in memory for the lifetime of the process and no longer:
nothing is persisted, so a restart forgets them, and a job still running
then is stopped by nothing here. A host shuts the board down with
:meth:`JobBoard.cancel_all` before it stops its event loop — that is what
ends the processes of its running jobs. All config (the limits, the
capacity) is host-supplied; the bundle knows nothing of app.config.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import os
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from lithe.context import AgentContext
from lithe.bundles.command import CommandRunner, _enforce, _external_guard
from lithe.bundles.sandbox import (
    CodeRunner, _TIMEOUT_MARK, _isolation_note, _under_downloads,
)
from lithe.tools import ToolCategory, ToolRegistry, ToolResult, ToolSpec

log = logging.getLogger("lithe.jobs")

# What a job is called in ``list_jobs``: its label on one line, this many
# characters — the model's own label, else the first line of its code.
_LABEL_CAP = 40
# ... and what is stored. The label is model-written, so it is bounded like
# any other model text.
_LABEL_STORE_CAP = 120
# An exception's text, folded into a job's ``error`` — the runtime's own cap
# for a failed run: a traceback-shaped message must not flood the tool
# result or the store row.
_ERROR_CAP = 300

# What the board runs: any zero-argument async callable returning the dict
# every kernel runner returns (``stdout`` / ``stderr`` / ``exit_code`` /
# ``duration`` / ``timed_out``). A callable and not a runner object, so the
# board needs neither CodeRunner nor CommandRunner as a type.
JobLauncher = Callable[[], Awaitable[dict]]


class JobStatus:
    """The states of a job, as ``Job.status`` spells them. ``running`` is
    the only one a job leaves; the other four are final, and ``check_job``
    reports each in its own words."""

    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"


@dataclass
class Job:
    """One background job.

    Everything after ``started_at`` is stamped when the job ends (see
    :class:`JobBoard`). ``error`` is set when the runner raised instead of
    reporting a result; ``stdout`` / ``stderr`` are what the run printed
    and are empty for a cancelled job, whose output nobody collects.
    """

    id: str
    user_id: str
    run_id: str
    kind: str
    label: str
    status: str
    started_at: float
    finished_at: float | None = None
    exit_code: int | None = None
    duration: float = 0.0
    timed_out: bool = False
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    # The limit the run actually had, as its runner reported it. A host's
    # runner may hand each run to one built per call, with a timeout of its
    # own, and the job's timeout message must name that one — the reason
    # ``sandbox._format`` reads the same key.
    limit: float | None = None

    @property
    def finished(self) -> bool:
        """True once the job left ``running``."""
        return self.status != JobStatus.RUNNING


def snapshot(job: Job) -> dict:
    """A job as a plain dict — a status endpoint, a UI row — without its
    output: ``stdout`` / ``stderr`` are as large as the runner's cap, and a
    list of jobs is not where they belong."""
    return {
        "id": job.id, "user_id": job.user_id, "run_id": job.run_id,
        "kind": job.kind, "label": job.label, "status": job.status,
        "started_at": job.started_at, "finished_at": job.finished_at,
        "exit_code": job.exit_code, "duration": job.duration,
        "timed_out": job.timed_out, "error": job.error, "limit": job.limit,
    }


class JobBoardFull(RuntimeError):
    """Raised by :meth:`JobBoard.submit`: the board already holds
    ``max_jobs`` jobs and every one is still running, so there is nothing
    to evict for the new one. Nothing was started."""


class JobBoard:
    """In-memory registry of a host's background jobs (see the module
    docstring for what a job is).

    Every job is scoped to ``ctx.user_id``: to another user it behaves
    exactly like an id that never existed — a tenant can neither read
    another's output nor cancel another's work.

    ``max_jobs`` bounds what the board keeps, finished jobs included,
    because a job's output has to stay readable by ``check_job`` after the
    run that started it is over. A submission that finds the board full
    first drops the oldest finished job; when every job is still running it
    is refused with :class:`JobBoardFull`. A running job is never evicted:
    its process would outlive the only record able to cancel it.

    ``job_timeout`` is the limit the tools registered against this board
    give a job (:func:`register_job_tools` puts it on the runner). The board
    records it and enforces nothing itself.

    The board knows nothing of runners: ``launch`` is any
    :data:`JobLauncher`. All of its methods run on the event loop the board
    was first used on.
    """

    def __init__(self, max_jobs: int = 64, job_timeout: float = 1800.0) -> None:
        if max_jobs < 1:
            raise ValueError(f"max_jobs must be at least 1, got {max_jobs}")
        if not job_timeout > 0:
            raise ValueError(f"job_timeout must be positive, got {job_timeout!r}")
        self.max_jobs = int(max_jobs)
        self.job_timeout = float(job_timeout)
        # Insertion-ordered, so "newest first" and "oldest finished" are a
        # sort away and need no second index.
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._done: dict[str, asyncio.Event] = {}

    async def submit(self, ctx: AgentContext, kind: str, label: str,
                     launch: JobLauncher) -> Job:
        """Start *launch* as a background task owned by ``ctx.user_id`` and
        return its :class:`Job` at once, still ``running``.

        ``kind`` and ``label`` are the tools' words for what the job is
        (``code`` / ``path`` / ``command``); the board keeps them and reads
        neither. What *launch* reports decides the job's final status; an
        exception it raises ends the job ``failed`` with ``error`` set.
        """
        finished = [job for job in self._jobs.values() if job.finished]
        while len(self._jobs) >= self.max_jobs:
            if not finished:
                raise JobBoardFull(
                    f"the board holds {self.max_jobs} jobs, all still running")
            # min() takes the first of equals, and the list is in insertion
            # order: a tie on the clock still evicts the job submitted first.
            victim = min(finished, key=lambda job: job.finished_at or 0.0)
            finished.remove(victim)
            log.debug("evicting finished job %s to make room", victim.id)
            self._forget(victim.id)
        job_id = _new_job_id()
        while job_id in self._jobs:
            job_id = _new_job_id()
        job = Job(job_id, ctx.user_id, ctx.run_id, kind, label,
                  JobStatus.RUNNING, time.time())
        done = asyncio.Event()
        self._jobs[job_id] = job
        self._done[job_id] = done
        # The reference is kept on purpose: a task nobody holds may be
        # garbage-collected mid-flight, along with the job's output.
        self._tasks[job_id] = asyncio.create_task(
            self._run(job, launch), name=f"lithe-job-{job_id}")
        return job

    async def _run(self, job: Job, launch: JobLauncher) -> None:
        try:
            res = await launch()
        except asyncio.CancelledError:
            # ``cancel`` asked for it, and the runner has already stopped
            # the process: the kernel runners kill their tree on it.
            self._end(job, JobStatus.CANCELLED)
            raise
        except BaseException as exc:  # noqa: BLE001 — the job fails, not the host
            # BaseException, not Exception: whatever ends the launch, the
            # job must not be left ``running`` with a dead task behind it.
            # What is not an Exception (a SystemExit from a host runner) is
            # re-raised for the loop.
            job.error = _error_text(exc)
            self._end(job, JobStatus.FAILED)
            if not isinstance(exc, Exception):
                raise
        else:
            job.exit_code = res.get("exit_code")
            job.timed_out = bool(res.get("timed_out"))
            job.stdout = str(res.get("stdout") or "")
            job.stderr = str(res.get("stderr") or "")
            job.limit = _as_float(res.get("timeout"), self.job_timeout)
            self._end(job, (JobStatus.TIMEOUT if job.timed_out
                            else JobStatus.DONE if job.exit_code == 0
                            else JobStatus.FAILED))
        finally:
            # After the status, before anything else can observe the job: a
            # waiter woken by ``done`` finds it settled, and the task is no
            # longer one ``cancel`` can reach.
            self._close(job.id)

    def _end(self, job: Job, status: str) -> None:
        job.status = status
        job.finished_at = time.time()
        job.duration = round(job.finished_at - job.started_at, 3)

    def _close(self, job_id: str) -> None:
        self._tasks.pop(job_id, None)
        event = self._done.get(job_id)
        if event is not None:
            event.set()

    def _settle_unstarted(self) -> None:
        """Stamp the jobs whose task was cancelled before its first step:
        ``_run`` never ran — the coroutine is closed unstarted — so nothing
        stamped them, and they would have stayed ``running`` for good: ghosts
        holding a place, with a ``wait`` that never returns."""
        for job_id, task in list(self._tasks.items()):
            if task.done():
                job = self._jobs.get(job_id)
                if job is not None:
                    self._end(job, JobStatus.CANCELLED)
                self._close(job_id)

    def _forget(self, job_id: str) -> None:
        self._jobs.pop(job_id, None)
        self._done.pop(job_id, None)

    def get(self, job_id: str, user_id: str) -> Job | None:
        """The job ``job_id`` if it is ``user_id``'s, else ``None`` — which
        is also what another user's job looks like."""
        job = self._jobs.get(job_id)
        return job if job is not None and job.user_id == user_id else None

    def list(self, user_id: str) -> list[Job]:
        """``user_id``'s jobs, newest first."""
        # Sorted from the newest insertion backwards: the sort is stable,
        # so two jobs that share a clock reading keep their real order.
        newest_first = reversed(list(self._jobs.values()))
        return [job for job in sorted(newest_first, key=lambda job: -job.started_at)
                if job.user_id == user_id]

    async def wait(self, job_id: str, user_id: str, timeout: float) -> Job | None:
        """The job once it is no longer running; ``None`` while it still is
        after ``timeout`` seconds, and for an id that is not ``user_id``'s.
        Woken by the job's own end, not by a clock."""
        job = self.get(job_id, user_id)
        if job is None:
            return None
        done = self._done.get(job_id)
        if done is None or done.is_set():
            return job
        # A wait that is not positive is no wait: a NaN from a hand-written
        # argument would otherwise become a timer that never fires.
        if not timeout > 0:
            return None
        try:
            await asyncio.wait_for(done.wait(), timeout)
        except asyncio.TimeoutError:
            return None
        return job

    async def cancel(self, job_id: str, user_id: str) -> bool:
        """Stop a running job of ``user_id`` and leave it ``cancelled``.

        Cancelling the task is what ends the run — the kernel runners kill
        their process tree on it — and this waits for that, so on return
        the job is settled and no process of it is left. True when there
        was a running job to stop; a finished job, another user's job and
        an unknown id are all False.
        """
        task = self._tasks.get(job_id) if self.get(job_id, user_id) else None
        if task is None:
            return False
        task.cancel()
        # asyncio.wait, not ``await task``: a cancelled task raises
        # CancelledError into whoever awaits it, indistinguishable from the
        # waiter's own cancellation, while wait() merely returns.
        await asyncio.wait({task})
        self._settle_unstarted()
        return True

    async def cancel_all(self) -> int:
        """Stop every running job, whoever owns it — host shutdown. Waits
        for each to end, so that no process of a job outlives the loop that
        is about to stop. Returns how many were running."""
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)
        self._settle_unstarted()
        return len(tasks)


def _new_job_id() -> str:
    """Twelve hex characters from ``secrets``: short enough for a model to
    copy, random enough that ids need no coordination across runs and never
    encode a user or a sequence."""
    return secrets.token_hex(6)


def _error_text(exc: BaseException) -> str:
    """``Type: message`` on one line, capped — the shape of the runtime's
    own error detail: a multi-line traceback must not flood a tool result.
    The cap includes the ellipsis that marks a cut."""
    text = " ".join(str(exc).split())
    detail = f"{type(exc).__name__}: {text}" if text else type(exc).__name__
    return detail if len(detail) <= _ERROR_CAP else detail[:_ERROR_CAP - 1] + "…"


def _as_float(value: object, fallback: float) -> float:
    """*value* as a positive float when the runner reported one, else
    *fallback*."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    return fallback


def _clip_label(text: str, cap: int = _LABEL_CAP) -> str:
    """*text* on one line, at most ``cap`` characters."""
    label = " ".join(text.split())
    return label if len(label) <= cap else label[:cap - 1] + "…"


def register_job_tools(
    registry: ToolRegistry,
    workspace_for: Callable[[AgentContext], str | Path],
    runner: CodeRunner,
    *,
    command_runner: CommandRunner | None = None,
    board: JobBoard | None = None,
    approver: Callable[[str], Awaitable[bool]] | None = None,
    download_dirs: tuple[str, ...] = ("downloads",),
    job_timeout: float = 1800.0,
    max_jobs: int = 64,
    wait_max: float = 60.0,
) -> JobBoard:
    """Register ``start_job`` / ``check_job`` / ``list_jobs`` / ``cancel_job``
    against the host's *runner* and return the :class:`JobBoard` they
    share — the handle a host keeps for ``cancel_all`` at shutdown.

    A job runs through a shallow copy of *runner* with its ``timeout`` set
    to the job limit. ``copy.copy`` keeps the class, so a host's
    :class:`CodeRunner` subclass that overrides ``_full_argv`` still shapes
    the command of every job; the host's runner itself is left as it is,
    serving ``run_code`` under its own, shorter limit. Rebuilt from its
    fields, the copy would silently drop such an override.

    ``command_runner`` (the one behind ``run_command``) adds the
    ``command`` kind, behind the same dangerous-command fence: a denied
    command is refused, an approve-class one needs ``approver`` and is
    refused with guidance without it. Its limit is the job limit as well,
    capped by the command runner's own per-call maximum.

    ``path`` under one of ``download_dirs`` needs ``approver`` exactly as
    ``run_file`` does (``register_code_tools``): executing a downloaded
    file is running network code, and a job is not a way around asking.

    ``job_timeout`` and ``max_jobs`` size the board created here. A host
    that passes ``board`` — one shared between registrations, or one it
    keeps a handle on — gets its limits: the job limit is the board's.

    ``check_job`` waits at most ``wait_max`` seconds per call, however long
    a wait the model asks for. ``start_job`` itself carries no dispatch
    timeout: it returns as soon as the job is on the board, and the only
    thing it can wait for is ``approver`` — a human, whom a bound would
    either never reach or cut off mid-approval.
    """
    if not wait_max > 0:
        raise ValueError(f"wait_max must be positive, got {wait_max!r}")
    board = board if board is not None else JobBoard(
        max_jobs=max_jobs, job_timeout=job_timeout)
    job_runner = copy.copy(runner)
    job_runner.timeout = board.job_timeout

    def _run_code(root: str, code: str, stdin: str | None) -> JobLauncher:
        async def launch() -> dict:
            return await job_runner.run_code(root, code, stdin)
        return launch

    def _run_file(root: str, rel: str, stdin: str | None, argv: list[str]) -> JobLauncher:
        async def launch() -> dict:
            return await job_runner.run_file(root, rel, stdin, argv)
        return launch

    def _run_command(cr: CommandRunner, root: str, command: str, shell: str,
                     stdin: str | None, limit: float) -> JobLauncher:
        async def launch() -> dict:
            # *limit* is what the command runner made of the job limit: the
            # job is told the limit its run really had, not the one it asked for.
            res = await cr.run(root, command, shell, stdin, timeout=limit)
            return {**res, "timeout": limit}
        return launch

    async def _approve_download(rel: str) -> ToolResult | None:
        """The rule ``register_code_tools`` applies to ``run_file``, in its
        words. ``None`` lets the job start."""
        if approver is None:
            return ToolResult(
                False, "需用户审批",
                f"{rel} 是下载得到的文件，运行它等同于执行来自网络的代码，"
                f"需要用户确认：\n当前没有交互审批通道，请把该文件的作用说明给用户，"
                f"由用户决定是否手动运行。")
        try:
            allowed = await approver(f"运行下载的文件：{rel}")
        except Exception:  # noqa: BLE001 — a broken approver denies, never runs
            return ToolResult(False, "审批失败",
                              "审批通道异常，为安全起见文件未执行。")
        if not allowed:
            return ToolResult(False, "用户已拒绝",
                              f"用户拒绝运行下载的文件：{rel}\n"
                              f"请询问用户希望如何处理，不要原样重试。")
        return None

    def _ran(job: Job) -> str:
        """How long the job has taken, in the words ``check_job`` and
        ``list_jobs`` both use."""
        if job.finished:
            return f"运行了 {job.duration:.1f} 秒"
        return f"已运行 {max(0.0, time.time() - job.started_at):.0f} 秒"

    def _unknown(job_id: str) -> ToolResult:
        return ToolResult(
            False, "作业不存在",
            f"没有 id 为 {job_id} 的后台作业：作业只属于发起它的用户，进程重启后不再保留，"
            f"已结束的作业过多时最早的会被清理。请用 list_jobs 查看当前的作业。")

    async def start_job(ctx: AgentContext, args: dict) -> ToolResult:
        # ``or ""``: the source a call did not give is absent, not None.
        code = args.get("code") or ""
        path = args.get("path") or ""
        command = args.get("command") or ""
        given = [name for name, value in (("code", code), ("path", path), ("command", command))
                 if isinstance(value, str) and value.strip()]
        has_command = command_runner is not None
        offered = "code、path" + ("、command" if has_command else "")
        if not given:
            return ToolResult(
                False, "缺少参数",
                f"start_job 需要 {offered} 之一：code 是内联 Python 代码，"
                f"path 是工作区内的 .py 文件"
                + ("，command 是一条 shell 命令" if has_command else "") + "。")
        if len(given) > 1:
            return ToolResult(
                False, "参数错误",
                f"start_job 的 {offered} 只能提供一个，当前提供了 {' 和 '.join(given)}。")
        kind = given[0]
        stdin = args.get("stdin")
        # Fixed at launch, not looked up when the job gets to run: the
        # workspace is the one the call was made in.
        root = os.fspath(workspace_for(ctx))
        label = str(args.get("label") or "").strip()
        launch: JobLauncher
        limit = board.job_timeout
        if kind == "path":
            rel = path.strip()
            if download_dirs and _under_downloads(rel, download_dirs):
                blocked = await _approve_download(rel)
                if blocked is not None:
                    return blocked
            argv = args.get("argv") or []
            if not isinstance(argv, (list, tuple)):
                return ToolResult(False, "argv 无效", "argv 应是字符串数组，如 ['16', '0']。")
            launch = _run_file(root, rel, stdin, [str(a) for a in argv])
            label = label or rel
        elif kind == "command":
            cmd_runner = command_runner
            if cmd_runner is None:
                return ToolResult(
                    False, "不支持 command",
                    "当前主机没有为后台作业启用 shell 命令，只能运行 Python：请改用 code 或 path。")
            cmd = command.strip()
            # The fence of run_command, unless the host wired its own for
            # this tool too — then it asks once, not twice.
            if not _external_guard(registry, "start_job"):
                blocked = await _enforce(cmd, stdin, approver)
                if blocked is not None:
                    return blocked
            # What the command runner will make of the job limit: it clamps.
            limit = cmd_runner._call_timeout(board.job_timeout)
            launch = _run_command(cmd_runner, root, cmd, args.get("shell") or "auto",
                                  stdin, limit)
            label = label or cmd
        else:
            launch = _run_code(root, code, stdin)
            label = label or next(
                (line.strip() for line in code.splitlines() if line.strip()), "")
        try:
            job = await board.submit(ctx, kind, _clip_label(label, _LABEL_STORE_CAP), launch)
        except JobBoardFull:
            return ToolResult(
                False, "作业已达上限",
                f"后台作业数量已达上限（{board.max_jobs} 个，而且都还在运行），"
                f"无法再启动新的作业。请用 check_job 等待其中一些结束，"
                f"或用 cancel_job 取消不再需要的作业，然后再试。")
        return ToolResult(
            True, "已启动后台作业",
            f"已启动后台作业，id：{job.id}（{kind}，最多运行 {limit:g} 秒）。\n"
            f"它在后台运行，结果不会自动送达：用 check_job(id=\"{job.id}\", wait=秒数) "
            f"查看进度并取回输出——短作业给一个 wait 就能一次拿到结果，"
            f"长作业先做别的，稍后再查。")

    async def check_job(ctx: AgentContext, args: dict) -> ToolResult:
        job_id = str(args.get("id") or "").strip()
        if not job_id:
            return ToolResult(False, "缺少 id", "check_job 需要 id：start_job 返回的作业 id。")
        job = board.get(job_id, ctx.user_id)
        if job is None:
            return _unknown(job_id)
        if not job.finished:
            # Clamped to wait_max; junk, NaN and negatives read as no wait.
            try:
                seconds = float(args.get("wait") or 0)
            except (TypeError, ValueError):
                seconds = 0.0
            if seconds > 0:
                settled = await board.wait(job_id, ctx.user_id, min(seconds, wait_max))
                if settled is not None:
                    job = settled
        return _render(job)

    def _render(job: Job) -> ToolResult:
        """One job for the model: what became of it, then what it printed —
        laid out the way ``run_code`` lays out a result, so a job's output
        reads like the run it replaces."""
        head = f"作业 {job.id}（{job.kind}，{_clip_label(job.label)}）"
        if not job.finished:
            return ToolResult(
                True, "作业仍在运行",
                f"{head}仍在运行，{_ran(job)}（时间上限 {board.job_timeout:g} 秒）。"
                f"稍后再用 check_job 查看结果。")
        if job.status == JobStatus.CANCELLED:
            return ToolResult(False, "作业已取消",
                              f"{head}已被取消，{_ran(job)}；取消前的输出不保留。")
        if job.error is not None:
            return ToolResult(False, "作业出错",
                              f"{head}没能跑完，{_ran(job)}：{job.error}")
        # The runner's mark stays on the job (a host's own listing shows that
        # one); the model gets the sentence below instead, in the words of
        # the limit the run actually had — as sandbox ``_format`` does.
        err = _TIMEOUT_MARK.sub("", job.stderr) if job.timed_out else job.stderr
        parts = [job.stdout] if job.stdout.strip() else []
        if err.strip():
            parts.append(f"[stderr]\n{err}")
        if job.timed_out:
            note = f"{head}超时：超过 {job.limit or board.job_timeout:g} 秒的时间上限后被终止，{_ran(job)}。"
            return ToolResult(
                False, "作业超时",
                "\n".join([note, *parts,
                           "（终止前已输出的内容在上面；它当时在写的文件可能不完整，"
                           "再次运行前先检查。）"]))
        code = "未知" if job.exit_code is None else job.exit_code
        if job.status == JobStatus.FAILED:
            return ToolResult(False, "作业出错",
                              "\n".join([f"{head}出错：退出码 {code}，{_ran(job)}。", *parts]))
        line = f"{head}完成：退出码 {code}，{_ran(job)}。"
        if not err.strip():
            body = (f"运行结果：\n{job.stdout}".rstrip()
                    if job.stdout.strip() else "（无输出）")
            return ToolResult(True, "作业完成", f"{line}\n{body}")
        return ToolResult(True, "作业完成", "\n".join([line, *parts]))

    async def list_jobs(ctx: AgentContext, args: dict) -> ToolResult:
        jobs = board.list(ctx.user_id)
        if not jobs:
            return ToolResult(True, "没有作业", "当前没有后台作业。")
        lines = [f"{job.id}  {job.kind}  {job.status}  {_ran(job)}  {_clip_label(job.label)}"
                 for job in jobs]
        return ToolResult(True, f"{len(jobs)} 个作业",
                          "后台作业（新的在前；每行：id  类型  状态  时长  标签）：\n"
                          + "\n".join(lines))

    async def cancel_job(ctx: AgentContext, args: dict) -> ToolResult:
        job_id = str(args.get("id") or "").strip()
        if not job_id:
            return ToolResult(False, "缺少 id", "cancel_job 需要 id：start_job 返回的作业 id。")
        job = board.get(job_id, ctx.user_id)
        if job is None:
            return _unknown(job_id)
        if job.finished or not await board.cancel(job_id, ctx.user_id):
            return ToolResult(
                False, "作业已结束",
                f"作业 {job.id} 已经结束（{job.status}），无需取消；用 check_job 查看结果。")
        return ToolResult(True, "作业已取消",
                          f"作业 {job.id} 已取消，{_ran(job)}；它没有留下输出。")

    # The description says the limit and where the code runs, for the
    # reasons register_code_tools gives its own: a model told only "超时
    # 终止" plans work for a limit it was never told, and one never told
    # the isolation assumed one it did not have. The isolation sentence
    # follows the backend that will actually run the job.
    isolation = _isolation_note(runner)
    limit = f"单个作业最多运行 {board.job_timeout:g} 秒，到时终止"
    has_command = command_runner is not None
    sources = "code、path" + ("、command" if has_command else "")
    pick = "code、path、command 三选一" if has_command else "code、path 二选一"
    command_note = ""
    properties: dict = {
        "code": {"type": "string", "description": f"内联 Python 代码（{pick}）"},
        "path": {"type": "string", "description": f"工作区内 .py 文件的相对路径（{pick}）"},
        "argv": {"type": "array", "items": {"type": "string"},
                 "description": "path 脚本的命令行参数，即脚本的 sys.argv[1:]，如 ['16', '0']"},
        "stdin": {"type": "string", "description": "标准输入（可选）；不是命令行参数"},
        "label": {"type": "string",
                  "description": "作业标签（可选），list_jobs 里显示；省略时取代码首行、文件路径或命令"},
    }
    if command_runner is not None:
        # The command runner clamps what it is given; say what a command
        # job really gets when that is less than the job limit.
        capped = command_runner._call_timeout(board.job_timeout)
        command_note = ("command 是一条 shell 命令，在工作区根目录执行，拥有当前用户的主机权限，"
                        "危险命令与 run_command 一样会被拦截或需要用户审批；"
                        + (f"command 作业单次最长 {capped:g} 秒；" if capped < board.job_timeout else ""))
        properties["command"] = {"type": "string", "description": f"shell 命令（{pick}）"}
        properties["shell"] = {"type": "string",
                               "enum": ["auto", "bash", "sh", "powershell", "cmd", "wsl"],
                               "description": "command 用的 shell，省略时按当前操作系统自动选择"}
    downloaded = (f"运行 {download_dirs[0]}/ 下下载得到的文件需要用户确认——"
                  "那等同于执行来自网络的代码。" if download_dirs else "")
    # No required property: each of the sources is optional on its own, and
    # "exactly one" is not a shape JSON Schema's ``required`` can say — the
    # handler answers it in words the model can act on.
    registry.register(
        ToolSpec("start_job",
                 f"启动后台作业并立即返回作业 id（{isolation}{limit}；"
                 "可能写入文件，故按写工具对待）。"
                 f"{sources} 必须且只能给一个：code 是内联 Python 代码；"
                 "path 是工作区内已保存的 .py 文件，argv 是它的命令行参数（脚本的 sys.argv[1:]），"
                 "stdin 是标准输入，两者不是一回事。" + command_note
                 + "工作目录是工作区根目录，与 run_code 相同，根目录下的模块可以直接 import。"
                 f"凡是可能超过 run_code 单次时限（{runner.timeout:g} 秒）的计算——训练、批量处理、"
                 "长时间的测试——都用本工具，不要用 run_code 硬跑。"
                 "作业在后台运行，结果不会自动送达：启动后用 check_job(id=...) 查看进度、取回输出；"
                 "用 list_jobs 找回 id，用 cancel_job 取消。"
                 "注意：作业造成的文件改动不会产生可撤销记录，undo 无法回滚；"
                 "重要内容请先用 write_file/edit_file 保存，或让代码把产物写到新文件。"
                 + downloaded,
                 {"type": "object", "properties": properties},
                 ToolCategory.WRITE,
                 # No dispatch timeout, on purpose (see the docstring): the
                 # launch is instantaneous and the approver is a human.
                 ),
        start_job)
    registry.register(
        ToolSpec("check_job",
                 "查看一个后台作业（id 来自 start_job，忘了用 list_jobs 找回）。"
                 "作业还在运行时返回状态和已运行时长；"
                 "已经结束（done / failed / timeout / cancelled）时返回退出码、耗时和输出，"
                 "排布与 run_code 相同：先 stdout，再 [stderr] 块。"
                 f"wait 是最多等待的秒数（0–{wait_max:g}，默认 0）：作业还在运行时先等它结束，"
                 "短作业给一个 wait 就能一次调用取回结果；长作业不要一直等，先做别的再查。"
                 "作业只属于发起它的用户，进程重启后不再存在。",
                 {"type": "object",
                  "properties": {"id": {"type": "string", "description": "作业 id"},
                                 "wait": {"type": "number",
                                          "description": f"最多等待的秒数（0–{wait_max:g}），默认 0"}},
                  "required": ["id"]},
                 ToolCategory.READ,
                 # Above the longest poll, so a full wait always ends in the
                 # tool's own "still running" answer — never in the
                 # dispatch timeout.
                 timeout=wait_max + 10),
        check_job)
    registry.register(
        ToolSpec("list_jobs",
                 "列出当前用户的后台作业，新的在前，每行：id、类型（code / path / command）、"
                 "状态、已运行时长、标签。用它找回作业 id，或看哪些作业还占着后台作业的名额。",
                 {"type": "object", "properties": {}},
                 ToolCategory.READ),
        list_jobs)
    registry.register(
        ToolSpec("cancel_job",
                 "取消一个仍在运行的后台作业：它的进程会被立即终止，取消前产生的输出不保留，"
                 "它已经造成的文件改动同样无法撤销。作业已经结束时不做任何事，只说明其状态。",
                 {"type": "object",
                  "properties": {"id": {"type": "string", "description": "作业 id"}},
                  "required": ["id"]},
                 ToolCategory.WRITE,
                 # A backstop over the process-tree teardown, not a bound on
                 # the job: a cancel that takes this long is wedged.
                 timeout=30.0),
        cancel_job)
    return board
