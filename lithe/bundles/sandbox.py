"""Sandbox bundle: run Python in an isolated sandbox with a secret-free
environment, timeout and output cap. Provides run_code / run_file tools.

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
import locale
import os
import signal
import shutil
import subprocess
import time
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
        return await self._execute([self.interpreter, "-u", "-c", code], root, stdin)

    async def run_file(self, root, rel: str, stdin: str | None = None) -> dict:
        root = Path(root)
        target = (root / rel).resolve()
        root_resolved = root.resolve()
        if target != root_resolved and root_resolved not in target.parents:
            return _err_result("路径越界，拒绝执行。")
        if not target.is_file():
            return _err_result(f"文件不存在: {rel}")
        return await self._execute([self.interpreter, "-u", rel], root, stdin)

    def _full_argv(self, tail, root) -> tuple[list[str], str | None]:
        """Return ``(argv, cwd)``. bwrap wraps *tail* (cwd=None); none returns
        *tail* unchanged with cwd=root."""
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
        argv += ["--chdir", "/workspace", "--clearenv"]
        for k, v in env.items():
            argv += ["--setenv", k, v]
        return argv + tail, None

    async def _execute(self, tail, root, stdin: str | None) -> dict:
        if not self.ready():
            return _err_result("代码沙箱不可用（缺少解释器或 bwrap），已禁止执行。")
        env = _sandbox_env()
        full, cwd = self._full_argv(tail, root)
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
        try:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=self.timeout)
            await proc.wait()
        except asyncio.TimeoutError:
            timed_out = True
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await _kill_tree(proc)
            await proc.wait()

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
            err += f"\n[执行超时（{self.timeout:.0f}s 已终止）]"
        return {"stdout": out, "stderr": err,
                "exit_code": proc.returncode if not timed_out else -1,
                "duration": round(time.time() - started, 3), "timed_out": timed_out}


def _under_downloads(rel: str, dirs: tuple[str, ...]) -> bool:
    """True when *rel* (workspace-relative, any slash style) sits under one
    of the download landing directories — matched case-insensitively, since
    the filesystem that resolves it may be."""
    norm = rel.replace("\\", "/").lstrip("/").casefold()
    while norm.startswith("./"):
        norm = norm[2:]
    return any(norm == d.casefold() or norm.startswith(d.casefold() + "/")
               for d in dirs)


def register_code_tools(
    registry: ToolRegistry,
    workspace_for: Callable[[AgentContext], str],
    runner: CodeRunner,
    *,
    approver: Callable[[str], Awaitable[bool]] | None = None,
    download_dirs: tuple[str, ...] = ("downloads",),
) -> None:
    """Register ``run_code`` (inline) and ``run_file`` (saved file) tools bound
    to a host-supplied ``workspace_for(ctx) -> root path``.

    ``run_file`` on a file under one of ``download_dirs`` (the download
    bundle's landing directory by default) needs ``approver``: that file
    came off the network, and executing it — with the host user's
    authority on a passthrough backend — is arbitrary downloaded code. With
    no approver the call is refused with guidance, like every other
    approval-gated escalation. Pass ``download_dirs=()`` to disable.
    """

    def _format(res: dict) -> ToolResult:
        ok = res["exit_code"] == 0
        if ok and not res["stderr"].strip():
            return ToolResult(True, "运行成功",
                              f"运行结果：\n{res['stdout']}".rstrip() or "（无输出）")
        parts = []
        if res["stdout"].strip():
            parts.append(res["stdout"])
        if res["stderr"].strip():
            parts.append(f"[stderr]\n{res['stderr']}")
        if res["timed_out"]:
            parts.append("（执行超时已终止）")
        return ToolResult(ok, "运行完成" if ok else "运行出错",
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
        return _format(await runner.run_file(workspace_for(ctx), rel, args.get("stdin")))

    # Executing model-written code can mutate the workspace (run_code may
    # create/overwrite files), so both tools are WRITE-classified: they are
    # excluded from read-only agent modes and never run in parallel with
    # other tool calls — two run_code invocations racing on the same output
    # file is exactly the write race the runtime's grouping prevents.
    #
    # The isolation sentence follows the backend that will actually run: a
    # passthrough runner used to be described as "沙箱内，禁网" while it ran
    # with full host-user file and network access.
    if runner.backend == "bwrap":
        isolation = ("沙箱内，禁网，" if runner.sandboxed
                     else "bwrap 沙箱未安装，调用会被拒绝；")
    else:
        isolation = ("注意：当前主机没有 bwrap 隔离，代码在普通子进程中以当前用户权限运行，"
                     "可访问网络和工作区之外的文件，等同于直接在主机上执行 Python；")
    registry.register(
        ToolSpec("run_code", f"运行内联 Python 代码（{isolation}超时终止；"
                              "可能写入文件，故按写工具对待）。"
                              "注意：代码造成的文件改动不会产生可撤销记录，"
                              "undo 无法回滚 run_code 的副作用；重要内容请先用 "
                              "write_file/edit_file 保存，或让代码把产物写到新文件。",
                 {"type": "object",
                  "properties": {"code": {"type": "string", "description": "Python 代码"},
                                 "stdin": {"type": "string", "description": "标准输入（可选）"}},
                  "required": ["code"]}, ToolCategory.WRITE,
                 # Kernel-level backstop past the runner's own timeout, so a
                 # drain edge case can never wedge the whole step.
                 timeout=runner.timeout + 10),
        run_code)
    registry.register(
        ToolSpec("run_file", "运行工作区内已保存的 Python 文件"
                             "（同样按写工具对待；其文件改动同样不可撤销）。"
                             "运行 downloads/ 下下载得到的文件需要用户确认——"
                             "那等同于执行来自网络的代码。",
                 {"type": "object",
                  "properties": {"path": {"type": "string", "description": "工作区内 .py 相对路径"},
                                 "stdin": {"type": "string", "description": "标准输入（可选）"}},
                  "required": ["path"]}, ToolCategory.WRITE,
                 timeout=runner.timeout + 10),
        run_file)
