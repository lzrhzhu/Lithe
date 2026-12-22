"""Sandbox bundle: run Python in an isolated sandbox with a secret-free
environment, timeout and output cap. Provides run_code / run_file tools.

``run_code`` runs its inline code as a script — written to a temp file
outside every workspace — so a traceback prints the failing line, where
``python -c`` only ever said ``File "<string>", line 17`` (see
``_PENDING_INLINE``). ``run_file`` takes the script's command line in
``argv``.

Optional bundle. The backend is pluggable:

- ``bwrap`` (default, Linux): a bubblewrap mount namespace — filesystem and
  network isolated, sibling users' files / /etc / /root / .env secrets invisible,
  and ``--clearenv`` so AUTH_SECRET / *_API_KEY never leak via os.environ.
- any other value (``"none"`` / ``"passthrough"``): runs the interpreter
  directly with only the secret-free env (NO filesystem/network isolation) —
  for local dev / tests; never expose untrusted code this way. The tool
  description tells the model and the user exactly that: an unsandboxed run
  must never be presented as an isolated one.

All config (interpreter, venv, extra binds, timeout) is host-supplied; the
bundle knows nothing of app.config.
"""
from __future__ import annotations

import asyncio
import contextlib
import locale
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Awaitable, Callable

from lithe.context import AgentContext
from lithe.bundles.command import _decode_output, _write_stdin
from lithe.memory import truncate_tool_result
from lithe.tools import ToolCategory, ToolRegistry, ToolResult, ToolSpec

# Parent-process vars safe to forward: pure runtime config, never secrets.
_SAFE_ENV_NAMES = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM")

# Windows runtime vars the child cannot start or work without: SYSTEMROOT is
# required to initialize hash randomization (CryptoAPI lives under it) — a
# Python started without it dies with "_Py_HashRandomization_Init" before
# running any code. TEMP/TMP back tempfile, COMSPEC/PATHEXT back subprocess
# spawning. USERNAME/USERDOMAIN/COMPUTERNAME back account lookups (icacls /
# ACL checks in the code under test). None of these carry secrets.
_WIN_SAFE_ENV_NAMES = (
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "TEMP", "TMP", "OS", "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE", "USERNAME", "USERDOMAIN", "COMPUTERNAME",
)


def _sandbox_env(*, windows: bool | None = None) -> dict[str, str]:
    """Secret-free env for the child: a fixed allow-list forwarded from the
    parent plus a few hard-coded runtime vars. Never copies os.environ wholesale,
    so secrets (AUTH_SECRET / *_API_KEY / ...) can never reach executed code."""
    is_windows = os.name == "nt" if windows is None else windows
    env = {"HOME": "/tmp", "MPLBACKEND": "Agg", "XDG_CACHE_HOME": "/tmp/.cache",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

    names = _SAFE_ENV_NAMES + (_WIN_SAFE_ENV_NAMES if is_windows else ())
    for name in names:
        val = os.environ.get(name)
        if val:
            env[name] = val
    return env


def _err_result(msg: str) -> dict:
    return {"stdout": "", "stderr": msg, "exit_code": -1,
            "duration": 0.0, "timed_out": False}


def _timeout_mark(seconds: float) -> str:
    return f"\n[执行超时（{seconds:g}s 已终止）]"


# The same mark, wherever a run leaves it: a runner may delegate the run to
# one built per call, with a timeout of its own.
_TIMEOUT_MARK = re.compile(r"\n\[执行超时（[^（）]*s 已终止）\]$")


# Inline code runs as a script, not through ``python -c``.
#
# ``-c`` is the obvious way to run model-written code, and its tracebacks
# are useless to the one who has to fix them: every frame reads
# ``File "<string>", line 17`` with no source line under it, because there
# is no file for the traceback to read. In one host's run logs 34 of the 47
# failed inline tracebacks looked like that, and the model had to count
# lines in code it had just written to find the one that raised. So
# ``run_code`` writes the code to a temp file outside every workspace and
# runs that: the traceback names the file and prints the failing line with
# its caret, ``__file__`` is defined, and a warning quotes its line — what
# ``run_file`` always showed. What ``-c`` gave the code is kept: the
# workspace root is the cwd and sits on ``sys.path`` (through
# ``PYTHONPATH``, since a script's own directory takes ``sys.path[0]``).
#
# Under bwrap the file has to be bound into the sandbox, and only
# ``_full_argv`` knows where the command starts — a host's override may
# have wrapped the tail — so ``run_code`` leaves the pending script here
# for ``_full_argv`` to mount. A ContextVar and not an attribute because one
# runner serves every concurrent call of a run: each call's task sets and
# reads its own value.
_PENDING_INLINE: ContextVar[_InlineScript | None] = ContextVar(
    "lithe_sandbox_inline", default=None)

# Where bwrap shows the host's temp file: the sandbox's own ``/tmp``, the
# tmpfs the base command line mounts before the bind lands on it.
_INLINE_DIR_IN_SANDBOX = "/tmp"


@dataclass(frozen=True)
class _InlineScript:
    host: str       # the temp file, on the host
    sandbox: str    # where bwrap shows it


def _write_inline(code: str) -> _InlineScript:
    fd, path = tempfile.mkstemp(prefix="lithe-inline-", suffix=".py")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(code)
    return _InlineScript(path, f"{_INLINE_DIR_IN_SANDBOX}/{os.path.basename(path)}")


def _drop_inline(script: _InlineScript) -> None:
    with contextlib.suppress(OSError):
        os.unlink(script.host)


def _with_pythonpath(env: dict[str, str], path: str) -> dict[str, str]:
    """``env`` with *path* in front of ``PYTHONPATH``."""
    old = env.get("PYTHONPATH")
    return {**env, "PYTHONPATH": path + (os.pathsep + old if old else "")}


class _Capped:
    """Bounded reader for one child pipe.

    ``communicate()`` buffered everything the child printed, so an infinite
    ``print`` loop could exhaust host memory inside the timeout. This keeps a
    first + tail byte window (at most ``cap`` bytes) and the total count, and
    — unlike a plain ``read()`` — still holds what arrived before a timeout
    cancellation, so partial output survives the kill.
    """

    __slots__ = ("stream", "cap", "fallback", "complete", "first", "tail", "total")

    def __init__(self, stream, limit: int, fallback: str | None):
        self.stream = stream
        self.cap = max(1, limit)
        self.fallback = fallback
        self.complete = b""
        self.first = b""
        self.tail = b""
        self.total = 0

    def feed(self, chunk: bytes) -> None:
        self.total += len(chunk)
        if self.first:
            self.tail = (self.tail + chunk)[-(self.cap - self.cap // 2):]
        else:
            self.complete += chunk
            if len(self.complete) > self.cap:
                half = self.cap // 2
                self.first = self.complete[:half]
                self.tail = self.complete[-(self.cap - half):]
                self.complete = b""

    async def read_all(self) -> None:
        while chunk := await self.stream.read(65536):
            self.feed(chunk)

    def overflowed(self) -> bool:
        return bool(self.first)

    def text(self, char_cap: int) -> str:
        """Decoded output; when the window overflowed, the first and tail
        ``char_cap // 2`` characters around a marker naming the real total."""
        if not self.first:
            return _decode_output(self.complete, self.fallback)
        keep = max(char_cap // 2, 1)
        marker = f"\n…[输出过长，共 {self.total} 字节，已省略中间部分]…\n"
        return (_decode_output(self.first, self.fallback)[:keep] + marker
                + _decode_output(self.tail, self.fallback)[-keep:])


async def _kill_tree(proc) -> None:
    """Kill the child and its subprocess tree. POSIX: the child started a new
    session, so killpg takes spawned grandchildren too. Windows: no process
    groups (and no os.killpg) — taskkill /T /F walks the tree instead."""
    if os.name == "nt":
        taskkill = shutil.which("taskkill")
        if taskkill:
            try:
                killer = await asyncio.create_subprocess_exec(
                    taskkill, "/PID", str(proc.pid), "/T", "/F",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(killer.wait(), timeout=3)
            except (OSError, asyncio.TimeoutError):
                pass
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        return
    # os.killpg/getpgid/SIGKILL are POSIX-only (Windows returns above);
    # resolved dynamically so this module type-checks on a Windows typeshed.
    killpg = getattr(os, "killpg", None)
    getpgid = getattr(os, "getpgid", None)
    sigkill = getattr(signal, "SIGKILL", None)
    try:
        if killpg is not None and getpgid is not None and sigkill is not None:
            killpg(getpgid(proc.pid), sigkill)
    except (ProcessLookupError, PermissionError, OSError):
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass


class CodeRunner:
    """Runs Python in a sandbox (see module docstring for the two backends)."""

    def __init__(self, interpreter, *, venv=None, extra_ro_binds=(),
                 timeout: float = 15.0, max_output: int = 8000,
                 backend: str = "bwrap", mount_proc: bool = True):
        self.interpreter = str(interpreter)
        self.venv = str(venv) if venv else None
        self.extra_ro_binds = [str(b) for b in extra_ro_binds]
        self.timeout = float(timeout)
        self.max_output = int(max_output)
        self.backend = backend
        # Docker containers commonly forbid mounting a fresh procfs even with
        # seccomp/apparmor unconfined (mount("proc") → EPERM), while pid/mount
        # namespaces work fine. mount_proc=False skips --proc: ordinary
        # compute code doesn't need /proc (no multiprocessing/psutil).
        self.mount_proc = bool(mount_proc)

    def ready(self) -> bool:
        if not Path(self.interpreter).is_file():
            return False
        if self.backend == "bwrap":
            return bool(shutil.which("bwrap"))
        return True

    @property
    def sandboxed(self) -> bool:
        """True when runs are actually isolated (bwrap present)."""
        return self.backend == "bwrap" and bool(shutil.which("bwrap"))

    async def run_code(self, root, code: str, stdin: str | None = None) -> dict:
        """Run *code* as a script (``_PENDING_INLINE`` says why not ``-c``):
        a temp file outside every workspace, removed once the run returns.
        The workspace root is the cwd and is on ``sys.path``, so the root's
        modules import the way they did under ``-c``."""
        # The thread that writes the script cannot be interrupted, and a run
        # cancelled while it is at it — a background job cancelled right
        # after it was started — never learned the file's name, so the file
        # stayed in the temp dir. Shielded, the name is still collected
        # below, and the file removed.
        writing = asyncio.ensure_future(asyncio.to_thread(_write_inline, code))
        try:
            script = await asyncio.shield(writing)
        except asyncio.CancelledError:
            written = (await asyncio.gather(writing, return_exceptions=True))[0]
            if isinstance(written, _InlineScript):
                await asyncio.to_thread(_drop_inline, written)
            raise
        token = _PENDING_INLINE.set(script)
        try:
            path = script.sandbox if self.backend == "bwrap" else script.host
            return await self._execute([self.interpreter, "-u", path], root, stdin)
        finally:
            _PENDING_INLINE.reset(token)
            await asyncio.to_thread(_drop_inline, script)

    async def run_file(self, root, rel: str, stdin: str | None = None, argv=()) -> dict:
        """Run a saved script; ``argv`` is its command line (``sys.argv[1:]``)."""
        root = Path(root)
        target = (root / rel).resolve()
        root_resolved = root.resolve()
        if target != root_resolved and root_resolved not in target.parents:
            return _err_result("路径越界，拒绝执行。")
        if not target.is_file():
            return _err_result(f"文件不存在: {rel}")
        tail = [self.interpreter, "-u", rel, *[str(a) for a in argv]]
        return await self._execute(tail, root, stdin)

    def _full_argv(self, tail, root) -> tuple[list[str], str | None]:
        """Return ``(argv, cwd)``. bwrap wraps *tail* (cwd=None); none returns
        *tail* unchanged with cwd=root.

        An inline script in flight (``_PENDING_INLINE``) is bound read-only
        into the sandbox here, right before the tail — so an override that
        wraps the tail afterwards still cuts the command out of what this
        returns."""
        if self.backend != "bwrap":
            return tail, str(root)
        env = _sandbox_env()
        argv = [
            shutil.which("bwrap") or "bwrap", "--unshare-all", "--die-with-parent",
            "--ro-bind", "/usr", "/usr",
            "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64",
            "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/sbin", "/sbin",
            "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache",
            "--ro-bind", "/etc/fonts", "/etc/fonts",
        ]
        if self.venv:
            argv += ["--ro-bind", self.venv, self.venv]
        for src in self.extra_ro_binds:
            argv += ["--ro-bind", src, src]
        argv += ["--bind", str(Path(root).resolve()), "/workspace",
                 "--dev", "/dev", "--tmpfs", "/tmp"]
        if self.mount_proc:
            argv += ["--proc", "/proc"]
        script = _PENDING_INLINE.get()
        if script is not None:
            # After --tmpfs /tmp: bwrap mounts in order, so the file lands
            # on that tmpfs instead of being covered by it.
            argv += ["--ro-bind", script.host, script.sandbox]
            # The sandbox's cwd (below) takes the place ``-c`` gave it.
            env = _with_pythonpath(env, "/workspace")
        argv += ["--chdir", "/workspace", "--clearenv"]
        for k, v in env.items():
            argv += ["--setenv", k, v]
        return argv + tail, None

    async def _execute(self, tail, root, stdin: str | None) -> dict:
        if not self.ready():
            return _err_result("代码沙箱不可用（缺少解释器或 bwrap），已禁止执行。")
        env = _sandbox_env()
        full, cwd = self._full_argv(tail, root)
        if cwd is not None and _PENDING_INLINE.get() is not None:
            # Passthrough: the script sits in the host's temp dir, so the
            # workspace root — the cwd — goes on the path by hand.
            env = _with_pythonpath(env, str(root))
        started = time.time()
        process_options = (
            {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
            if os.name == "nt"
            else {"start_new_session": True}
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                *full,
                cwd=cwd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                **process_options,
            )

        except FileNotFoundError:
            return _err_result(f"执行器未找到: {full[0]}")

        timed_out = False
        # Output is read through bounded windows (see _Capped) instead of
        # communicate(): memory stays capped no matter how much the child
        # prints, and what arrived before a timeout is kept. Three bytes per
        # output character: nothing that fits the char cap is ever cut.
        cap = max(self.max_output * 3, 4096)
        fallback = locale.getpreferredencoding(False) if os.name == "nt" else None
        out_reader = _Capped(proc.stdout, cap, fallback)
        err_reader = _Capped(proc.stderr, cap, fallback)
        readers = [asyncio.ensure_future(r.read_all())
                   for r in (out_reader, err_reader) if r.stream is not None]
        writer = (asyncio.ensure_future(_write_stdin(proc.stdin, stdin))
                  if proc.stdin is not None else None)
        tasks = ([writer] if writer is not None else []) + readers
        gathered = asyncio.gather(*tasks)
        try:
            try:
                await asyncio.wait_for(gathered, timeout=self.timeout)
                await proc.wait()
            except asyncio.TimeoutError:
                timed_out = True
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await _kill_tree(proc)
                await proc.wait()
        except asyncio.CancelledError:
            # A cancelled run (a background job the user cancelled, the
            # dispatch timeout) used to leave its child alive: wait_for()
            # cancelled the readers with the run, and nothing stopped the
            # process itself — on a passthrough backend it went on running
            # with the host user's authority until it happened to finish.
            # It ends the way a timed-out run does. The handler wraps the
            # timeout branch too, so a cancellation landing while a timed-out
            # run is being torn down still ends with the tree dead.
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await _kill_tree(proc)
            await proc.wait()
            # wait_for() cancelled the gather without reading its outcome;
            # unread, it would only surface as "exception was never
            # retrieved" when it is collected.
            with contextlib.suppress(asyncio.CancelledError, asyncio.InvalidStateError):
                gathered.exception()
            raise

        # Head+tail truncation, not head-only: Python prints tracebacks at the
        # END of stderr and results at the END of stdout — cutting the tail
        # would hide exactly the part the model needs to self-correct. An
        # overflowed window already is that (with the true byte total in its
        # marker); otherwise the char-level cap below still applies.
        out_text = out_reader.text(self.max_output).replace("\r\n", "\n")
        err_text = err_reader.text(self.max_output).replace("\r\n", "\n")
        out = out_text if out_reader.overflowed() else truncate_tool_result(out_text, self.max_output)
        err = err_text if err_reader.overflowed() else truncate_tool_result(err_text, self.max_output)
        if timed_out:
            err += _timeout_mark(self.timeout)
        return {"stdout": out, "stderr": err,
                "exit_code": proc.returncode if not timed_out else -1,
                "duration": round(time.time() - started, 3), "timed_out": timed_out,
                "timeout": self.timeout}


def _under_downloads(rel: str, dirs: tuple[str, ...]) -> bool:
    """True when *rel* (workspace-relative, any slash style) sits under one
    of the download landing directories — matched case-insensitively, since
    the filesystem that resolves it may be."""
    norm = rel.replace("\\", "/").lstrip("/").casefold()
    while norm.startswith("./"):
        norm = norm[2:]
    return any(norm == d.casefold() or norm.startswith(d.casefold() + "/")
               for d in dirs)


def _isolation_note(runner: CodeRunner) -> str:
    """The sentence a tool description opens with: what a run of *runner*
    actually is. It follows the backend that will run — a passthrough runner
    used to be described as "沙箱内，禁网" while it ran with full host-user
    file and network access — and is the one copy the jobs bundle puts in
    its own descriptions, where the same lie would cover a job's whole run
    instead of a tool call's seconds."""
    if runner.backend == "bwrap":
        return ("沙箱内，禁网，" if runner.sandboxed
                else "bwrap 沙箱未安装，调用会被拒绝；")
    return ("注意：当前主机没有 bwrap 隔离，代码在普通子进程中以当前用户权限运行，"
            "可访问网络和工作区之外的文件，等同于直接在主机上执行 Python；")


def register_code_tools(
    registry: ToolRegistry,
    workspace_for: Callable[[AgentContext], str],
    runner: CodeRunner,
    *,
    approver: Callable[[str], Awaitable[bool]] | None = None,
    download_dirs: tuple[str, ...] = ("downloads",),
    long_runs: str | None = None,
) -> None:
    """Register ``run_code`` (inline) and ``run_file`` (saved file) tools bound
    to a host-supplied ``workspace_for(ctx) -> root path``.

    ``run_file`` on a file under one of ``download_dirs`` (the download
    bundle's landing directory by default) needs ``approver``: that file
    came off the network, and executing it — with the host user's
    authority on a passthrough backend — is arbitrary downloaded code. With
    no approver the call is refused with guidance, like every other
    approval-gated escalation. Pass ``download_dirs=()`` to disable.

    ``long_runs`` is the host's own sentence for what outlasts
    ``runner.timeout`` — the background-job tool it registered, e.g.
    ``"start_job(path=...)"``; the ``run_code`` description and every
    timed-out result repeat it. Without one the advice is to run less per
    call, or to save the code and use ``run_file``. A timeout was the
    commonest failed ``run_code`` in one host's logs (23 of 69), its result
    said only that the run was terminated, and the model's next call was
    ``run_code`` again 14 times out of 23.
    """

    def _timeout_note(limit: float) -> str:
        onward = (f"更长的计算用 {long_runs}。" if long_runs
                  else "更长的计算请缩小单次规模、分批运行，或把代码存成文件后用 run_file 运行。")
        return (f"（执行超时：运行超过 {limit:g} 秒后被终止。"
                f"终止前已输出的内容在上面；它当时在写的文件可能不完整，"
                f"再次运行前先检查。{onward}）")

    def _format(res: dict) -> ToolResult:
        timed_out = res["timed_out"]
        ok = res["exit_code"] == 0
        if ok and not res["stderr"].strip():
            return ToolResult(True, "运行成功",
                              f"运行结果：\n{res['stdout']}".rstrip() or "（无输出）")
        # The runner's mark stays in the dict it returns (a host's own run
        # button shows that one); the model gets the sentence below instead,
        # in the words of the limit the run actually had.
        err = (_TIMEOUT_MARK.sub("", res["stderr"]) if timed_out else res["stderr"])
        parts = []
        if res["stdout"].strip():
            parts.append(res["stdout"])
        if err.strip():
            parts.append(f"[stderr]\n{err}")
        if timed_out:
            parts.append(_timeout_note(res.get("timeout", runner.timeout)))
        return ToolResult(ok, "运行超时" if timed_out else ("运行完成" if ok else "运行出错"),
                          "\n".join(parts) or "（无输出）")

    async def run_code(ctx, args):
        code = args.get("code") or ""
        if not code.strip():
            return ToolResult(False, "缺少 code", "run_code 需要 code。")
        return _format(await runner.run_code(workspace_for(ctx), code, args.get("stdin")))

    async def run_file(ctx, args):
        rel = (args.get("path") or "").strip()
        if not rel:
            return ToolResult(False, "缺少 path", "run_file 需要 path。")
        argv = args.get("argv") or []
        if not isinstance(argv, (list, tuple)):
            return ToolResult(False, "argv 无效", "argv 应是字符串数组，如 ['16', '0']。")
        if download_dirs and _under_downloads(rel, download_dirs):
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
        return _format(await runner.run_file(workspace_for(ctx), rel, args.get("stdin"), argv))

    # Executing model-written code can mutate the workspace (run_code may
    # create/overwrite files), so both tools are WRITE-classified: they are
    # excluded from read-only agent modes and never run in parallel with
    # other tool calls — two run_code invocations racing on the same output
    # file is exactly the write race the runtime's grouping prevents.
    #
    isolation = _isolation_note(runner)
    # Both descriptions say the limit and where the code runs. Told only
    # "超时终止", a model planned a simulation for a 30 s tool (the timeouts
    # above); never told the cwd, one assumed another platform's paths —
    # `sys.path.insert(0, '/userdata/code')` — and could not import a module
    # that sat in its own workspace.
    limit = f"单次最多运行 {runner.timeout:g} 秒，到时终止"
    onward = (f"更长的计算用 {long_runs}。" if long_runs
              else "更长的计算请缩小单次规模、分批运行。")
    registry.register(
        ToolSpec("run_code", f"运行内联 Python 代码（{isolation}{limit}；"
                              "可能写入文件，故按写工具对待）。"
                              "工作目录是工作区根目录，根目录下的模块可以直接 import，"
                              "子目录里的模块先把该目录加进 sys.path。"
                              "代码在临时文件里执行，报错时 traceback 带出错的源码行。"
                              f"只适合限时内跑完的快速检查；{onward}"
                              "注意：代码造成的文件改动不会产生可撤销记录，"
                              "undo 无法回滚 run_code 的副作用；重要内容请先用 "
                              "write_file/edit_file 保存，或让代码把产物写到新文件。",
                  {"type": "object",
                   "properties": {"code": {"type": "string", "description": "Python 代码"},
                                  "stdin": {"type": "string",
                                            "description": "标准输入（可选）；不是命令行参数"}},
                   "required": ["code"]}, ToolCategory.WRITE,
                  # Kernel-level backstop past the runner's own timeout, so a
                  # drain edge case can never wedge the whole step.
                  timeout=runner.timeout + 10),
        run_code)
    registry.register(
        ToolSpec("run_file", "运行工作区内已保存的 Python 文件"
                             f"（同样按写工具对待；其文件改动同样不可撤销；{limit}）。"
                             "argv 是传给脚本的命令行参数（脚本的 sys.argv[1:]），"
                             "stdin 是标准输入，两者不是一回事：脚本读 sys.argv 的用 argv。"
                             "工作目录是工作区根目录，脚本所在目录自动在 sys.path 上，"
                             "可以直接 import 同目录的模块。"
                             "运行 downloads/ 下下载得到的文件需要用户确认——"
                             "那等同于执行来自网络的代码。",
                  {"type": "object",
                   "properties": {
                       "path": {"type": "string", "description": "工作区内 .py 相对路径"},
                       "argv": {"type": "array", "items": {"type": "string"},
                                "description": "命令行参数，即脚本的 sys.argv[1:]，"
                                               "如 ['16', '0']"},
                       "stdin": {"type": "string",
                                 "description": "标准输入（可选）；不是命令行参数"}},
                   "required": ["path"]}, ToolCategory.WRITE,
                  timeout=runner.timeout + 10),
        run_file)
