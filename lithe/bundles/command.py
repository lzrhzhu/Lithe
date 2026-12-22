from __future__ import annotations

import asyncio
import base64
import contextlib
import locale
import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from lithe.context import AgentContext
from lithe.tools import ToolCategory, ToolRegistry, ToolResult, ToolSpec


_SHELLS = {"auto", "bash", "sh", "powershell", "cmd", "wsl"}
# Longest per-call timeout the model may request (seconds). The registry-level
# ToolSpec timeout sits above it so the runner's internal, output-preserving
# timeout always fires before asyncio's hard task cancellation.
_MAX_CALL_TIMEOUT = 1800.0
_PROXY_ENV = {"http_proxy", "https_proxy", "no_proxy"}
_UNIX_ENV = {
    "path", "home", "user", "logname", "shell", "term", "lang", "language",
    "lc_all", "lc_ctype", "tmpdir",
}
# Account identity vars (USERNAME / USERDOMAIN / COMPUTERNAME) are load-bearing
# for real tooling — icacls/ACL checks, git and pip user-path resolution all
# read them; stripping them broke pytest runs of this very project in the wild
# ("unable to determine current Windows account"). PSModulePath keeps
# PowerShell from re-scanning modules (the #< CLIXML "Preparing modules"
# stderr spam plus 1-3s startup per call). SYSTEMDRIVE/OS are read by many
# installers. None of these carry secrets.
_WINDOWS_ENV = {
    "path", "systemroot", "systemdrive", "windir", "os", "comspec", "pathext",
    "userprofile", "homedrive", "homepath", "temp", "tmp", "appdata",
    "localappdata", "programdata", "programfiles", "programfiles(x86)",
    "programw6432", "processor_architecture", "processor_identifier",
    "processor_level", "processor_revision", "number_of_processors", "public",
    "commonprogramfiles", "commonprogramfiles(x86)", "commonprogramw6432",
    "username", "userdomain", "computername", "psmodulepath",
}
# Opinionated runtime defaults for every child: children speaking UTF-8 is
# what makes the UTF-8 output decode reliable (on CP936 hosts a Python child
# pipes GBK otherwise). Explicit ``extra`` entries still win.
_RUNTIME_DEFAULTS = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}


def _command_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    allowed = _WINDOWS_ENV if os.name == "nt" else _UNIX_ENV
    env = {
        key: value for key, value in os.environ.items()
        if key.lower() in allowed or key.lower() in _PROXY_ENV
        or (os.name != "nt" and key.lower().startswith("lc_"))
    }
    env.update(_RUNTIME_DEFAULTS)
    env.update({str(key): str(value) for key, value in (extra or {}).items()})
    return env


def _find_shell(candidates: tuple[str, ...]) -> str | None:
    return next((path for name in candidates if (path := shutil.which(name))), None)


def _is_wsl_bash(path: str) -> bool:
    """True for WSL's bash stub under the Windows directory (System32/SysWOW64).

    That exe runs commands inside the Linux subsystem — a different OS with
    its own interpreters, PATH and filesystem view; a "bash" that silently
    crosses that boundary is the single largest failure source observed in
    real usage (python not found, venvs unusable on /mnt drvfs, ...).
    """
    low = str(path).replace("/", "\\").lower()
    windir = (os.environ.get("WINDIR") or os.environ.get("SystemRoot")
              or r"c:\windows").replace("/", "\\").lower().rstrip("\\")
    return low.startswith(windir + "\\") and (
        "\\system32\\" in low or low.endswith("\\system32")
        or "\\syswow64\\" in low or low.endswith("\\syswow64"))


def _windows_bash() -> str | None:
    """A Windows-side bash (Git for Windows), never WSL's stub.

    Git-Bash is the only "bash on Windows" that shares this OS's filesystem,
    PATH and interpreters, so it is the sole correct target when the model
    insists on POSIX syntax. Missing Git-Bash is *not* an error to paper
    over: the caller fails loudly with rewrite guidance instead (see
    ``_bash_unavailable_message``).
    """
    found = _find_shell(("bash",))
    if found and not _is_wsl_bash(found):
        return found
    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env_name)
        if not base:
            continue
        cand = Path(base) / "Git" / "bin" / "bash.exe"
        if cand.is_file():
            return str(cand)
    return None


def _workspace_root(root: str | Path) -> Path:
    """Resolve the workspace anchor (sync helper: pathlib stays out of the
    async bodies, which ASYNC240 polices)."""
    return Path(root).resolve()


def _resolve_cwd(root: str | Path, raw: str | Path | None,
                 *, allow_external: bool = False) -> Path:
    """Resolve a run_command *cwd* against the workspace *root*.

    Relative paths anchor at *root* (never at the process cwd); absolute
    paths are taken as-is. Containment is checked post-``resolve()`` so
    ``..`` segments and in-root symlinks pointing outside cannot slip the
    anchor. Results outside the root raise :class:`PermissionError` — the
    tool layer routes that through the host's approval channel (direct
    ``CommandRunner`` callers just get the refusal unless they pass
    ``allow_external``); a missing/non-directory raises
    :class:`NotADirectoryError` so the call fails fast with a clear
    message instead of a subprocess spawn error.
    """
    text = "" if raw is None else str(raw).strip()
    if not text or text in (".", "./"):
        return _workspace_root(root)
    candidate = Path(text)
    anchor = _workspace_root(root)
    target = candidate if candidate.is_absolute() else anchor / candidate
    target = target.resolve()
    if target != anchor and anchor not in target.parents and not allow_external:
        raise PermissionError(f"cwd escapes workspace: {raw}")
    if not target.is_dir():
        raise NotADirectoryError(f"cwd 不存在或不是目录：{raw}")
    return target


def _bash_unavailable_message() -> str:
    has_wsl = _find_shell(("wsl",)) is not None
    msg = ("未找到 Windows 侧的 bash（Git for Windows）。"
           "已排除 WSL 的 bash.exe——它运行在 Linux 子系统中，"
           "与本机的文件、PATH 和解释器不互通。")
    if has_wsl:
        msg += ('如确需 POSIX 环境请显式 shell="wsl"；'
                "否则请把命令改写为 PowerShell 语法后重试。")
    else:
        msg += "请把命令改写为 PowerShell 语法后重试。"
    return msg


def _host_shell_note() -> str:
    """Host-platform fact sheet appended to the run_command description.

    Resolved once at registration from what is actually installed, so the
    model never guesses the platform or dialect: auto's real target, the
    PowerShell 5.1 caveats (no ``&&`` / ``VAR=x cmd`` / POSIX utils), the
    shells this machine really has. Windows Terminal is a console host, not
    a shell — irrelevant here; pwsh/powershell/cmd are the guaranteed floor.
    """
    if os.name != "nt":
        auto = "bash" if _find_shell(("bash",)) else "sh"
        return (f"当前宿主是 Linux/macOS（POSIX），auto 使用 {auto}。"
                "惯用法：依赖前一条成功的命令用 && 连接；"
                "读取文件内容优先用文件工具，避免 shell 编码差异。")
    has_pwsh = _find_shell(("pwsh",)) is not None
    has_ps = has_pwsh or _find_shell(("powershell",)) is not None
    git_bash = _windows_bash()
    has_wsl = _find_shell(("wsl",)) is not None
    avail = (["powershell", "cmd"] if has_ps else ["cmd"])
    if git_bash:
        avail.append("bash（Git-Bash）")
    if has_wsl:
        avail.append("wsl（Linux 子系统，路径与解释器和 Windows 侧不同）")
    note = "当前宿主是 Windows"
    if has_ps:
        note += "，auto 使用 powershell"
        if not has_pwsh:
            note += ("（Windows PowerShell 5.1：不支持 && 连接、VAR=x 前缀和 "
                     "tail/head/grep 等 POSIX 写法）")
    else:
        note += "，auto 使用 cmd"
    note += f"；本机可用 shell：{'、'.join(avail)}"
    if not git_bash and has_wsl:
        note += ('；本机没有 Windows 侧 bash，shell="bash" 会直接报错——'
                 "POSIX 命令请改写为 PowerShell，或显式 shell=\"wsl\" 在 Linux "
                 "子系统中执行")
    if has_ps:
        note += ("。PowerShell 惯用法：依赖前一条成功的命令写 "
                 "cmd1; if ($?) { cmd2 }（5.1 没有 &&）；"
                 "调用当前目录下的程序必须带 .\\ 前缀（如 .\\tool.exe），"
                 "路径带空格时用调用操作符 & \"...\"；"
                 "读取文件内容优先用文件工具（编码可靠），"
                 "确需 Get-Content 时加 -Encoding UTF8，避免中文乱码；"
                 "特殊字符用反引号转义，子表达式用 $(...)")
    return note + "。"


def _powershell_script(command: str) -> str:
    return (
        "[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false); "
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        "$OutputEncoding = [Console]::OutputEncoding; "
        # A non-interactive host with redirected stderr serializes progress
        # records as #< CLIXML noise into stderr ("Preparing modules for
        # first use", ...) — silence them instead of making the model parse
        # XML garbage.
        "$ProgressPreference = 'SilentlyContinue'; "
        + command
    )


def _command_argv(command: str, shell: str = "auto", *, windows: bool | None = None) -> list[str]:
    is_windows = os.name == "nt" if windows is None else windows
    selected = (shell or "auto").lower()
    if selected not in _SHELLS:
        raise ValueError(f"不支持的 shell：{shell}")
    if selected == "auto":
        if is_windows:
            shell_path = _find_shell(("pwsh", "powershell"))
            if shell_path:
                selected = "powershell"
            else:
                selected = "cmd"
        else:
            selected = "bash" if _find_shell(("bash",)) else "sh"
    if selected == "bash":
        # Windows: only a same-OS bash counts (Git-Bash). WSL's bash.exe is
        # excluded by _windows_bash; falling back to it silently sent commands
        # into another OS — the dominant failure class in real usage. No
        # Windows-side bash at all: fail loudly with actionable guidance
        # rather than silently switching dialects (a POSIX command that runs
        # "successfully" under PowerShell-ish semantics is worse than an
        # error the model can self-correct from).
        executable = _windows_bash() if is_windows else _find_shell(("bash",))
        if executable:
            return [executable, "-lc", command]
        if is_windows:
            raise FileNotFoundError(_bash_unavailable_message())
    elif selected == "sh":
        executable = _find_shell(("sh",))
        if executable:
            return [executable, "-c", command]
    elif selected == "powershell":
        executable = _find_shell(("pwsh", "powershell", "powershell.exe"))
        if executable:
            script = _powershell_script(command)
            encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
            return [
                executable,
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-InputFormat",
                "Text",
                "-OutputFormat",
                "Text",
                "-EncodedCommand",
                encoded,
            ]
    elif selected == "cmd":
        executable = os.environ.get("COMSPEC") if is_windows else None
        executable = executable or _find_shell(("cmd.exe", "cmd"))
        if executable:
            if is_windows:
                command = "chcp 65001 >NUL & " + command
            return [executable, "/d", "/s", "/c", command]
    elif selected == "wsl":
        # Explicit cross-boundary choice: the command runs inside the Linux
        # subsystem. wsl.exe translates the Windows cwd to /mnt/<drive>/...
        # for the child; killing the Windows relay does not guarantee the
        # Linux-side process dies, so long-running WSL work should mind the
        # timeout.
        if not is_windows:
            raise ValueError('shell="wsl" 仅在 Windows 宿主上可用')
        executable = _find_shell(("wsl",))
        if executable:
            return [executable, "-e", "bash", "-lc", command]
    raise FileNotFoundError(f"未找到可用的 {selected} 执行器")


def _fallback_encoding() -> str | None:
    """Locale encoding used when a child's bytes are not valid UTF-8.

    On CP936 hosts native tools still emit locale-encoded output despite the
    UTF-8 setup around them; decoding that as UTF-8 produced mojibake
    (“δ��װ Numba...”). POSIX hosts are UTF-8 by convention — None there.
    """
    if os.name != "nt":
        return None
    try:
        return locale.getpreferredencoding(False) or None
    except Exception:  # noqa: BLE001 — diagnostics must not break dispatch
        return None


def _decode_output(data: bytes, fallback: str | None) -> str:
    """Decode a child's output: UTF-8 first, locale fallback, then replace."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if fallback:
        try:
            return data.decode(fallback)
        except (UnicodeDecodeError, LookupError):
            pass
    return data.decode("utf-8", "replace")


async def _read_capped(stream, limit: int, fallback: str | None = None) -> str:
    """Read one output pipe to EOF, keeping head+tail when it overflows.

    Buffers bytes (bounded: first + tail windows) and decodes at the end so a
    non-UTF-8 child can fall back to the locale encoding — an incremental
    UTF-8 decoder cannot retry. For every encoding a byte window of N bytes
    decodes to ≤ N chars, so the char cap holds unchanged.
    """
    cap = max(1, limit)
    first_limit = max(1, cap // 2)
    tail_limit = max(1, cap - first_limit)
    complete = b""
    first = b""
    tail = b""
    total = 0
    while chunk := await stream.read(65536):
        total += len(chunk)
        if first:
            tail = (tail + chunk)[-tail_limit:]
        else:
            complete += chunk
            if len(complete) > cap:
                first = complete[:first_limit]
                tail = complete[-tail_limit:]
                complete = b""
    if not first:
        return _decode_output(complete, fallback)
    marker = f"\n…[输出过长，共 {total} 字节，已省略中间部分]…\n"
    return (_decode_output(first, fallback) + marker
            + _decode_output(tail, fallback))


async def _write_stdin(stream, value: str | None) -> None:
    try:
        if value is not None:
            stream.write(value.encode("utf-8"))
            await stream.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        stream.close()


class _Uncancellable(asyncio.Task):
    """A task ``cancel()`` cannot stop: what it does, once begun, has to
    land. For starting a process and for nothing else (see :func:`_spawn`)."""

    def cancel(self, msg: str | None = None) -> bool:
        return False


async def _spawn(*argv: str, **options: Any) -> asyncio.subprocess.Process:
    """``asyncio.create_subprocess_exec`` that cancellation cannot catch
    mid-creation.

    A cancel that arrives while the process is being started is delivered
    only once the process exists, and by then the process is gone. Let into
    asyncio's own startup instead, the cancel lands in a place that cannot
    finish: on Windows with Python 3.11 and later, a subprocess transport
    cancelled there never completes its closing, because its waiters are
    woken only once every pipe has disconnected and the task connecting the
    pipes was cancelled along with everything else — the cancelled run waits
    forever, and a loop being closed with such a run on it never closes.
    Python 3.10 wakes the waiters on the process exit alone.

    A job cancelled right after ``start_job``, a run cancelled as its
    process starts, a second Ctrl+C while a timed-out run is being killed:
    each of them went through that startup.
    """
    loop = asyncio.get_running_loop()
    creating: asyncio.Task[asyncio.subprocess.Process] = _Uncancellable(
        asyncio.create_subprocess_exec(*argv, **options), loop=loop)
    try:
        return await asyncio.shield(creating)
    except asyncio.CancelledError:
        await asyncio.shield(asyncio.ensure_future(_reap(creating)))
        raise


async def _reap(creating: asyncio.Task) -> None:
    """End the process a cancelled creation went on to make."""
    try:
        proc = await creating
    except (OSError, ValueError, asyncio.CancelledError):
        return  # nothing was made
    await _stop_process(proc)
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(proc.wait(), timeout=5)
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        transport.close()


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    """End *proc* and its tree; on Windows also when cancelled while taskkill
    is starting: the tree may survive that, the process itself does not."""
    if os.name == "nt":
        taskkill = shutil.which("taskkill")
        try:
            if taskkill:
                killer = await _spawn(
                    taskkill, "/PID", str(proc.pid), "/T", "/F",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(killer.wait(), timeout=3)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
        return
    # POSIX-only APIs (Windows returns above); resolved dynamically so this
    # module type-checks on a Windows typeshed.
    killpg = getattr(os, "killpg", None)
    sigkill = getattr(signal, "SIGKILL", None)
    try:
        if killpg is not None and sigkill is not None:
            killpg(proc.pid, sigkill)
    except (ProcessLookupError, PermissionError, OSError):
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass


class CommandRunner:
    def __init__(
        self,
        *,
        timeout: float = 300.0,
        max_output: int = 16000,
        extra_env: Mapping[str, str] | None = None,
    ):
        self.timeout = float(timeout)
        self.max_output = int(max_output)
        self.extra_env = dict(extra_env or {})

    def _call_timeout(self, timeout: float | int | None) -> float:
        """Resolve one call's timeout: per-call value clamped to a sane range,
        the runner default when the caller (tests, hosts) passes none."""
        if timeout is None:
            return self.timeout
        try:
            value = float(timeout)
        except (TypeError, ValueError):
            return self.timeout
        return min(max(value, 1.0), _MAX_CALL_TIMEOUT)

    async def run(self, root: str | Path, command: str, shell: str = "auto",
                  stdin: str | None = None, timeout: float | None = None,
                  cwd: str | Path | None = None, *,
                  allow_external_cwd: bool = False) -> dict:
        call_timeout = self._call_timeout(timeout)
        if not command.strip():
            return {"stdout": "", "stderr": "命令不能为空。", "exit_code": -1,
                    "duration": 0.0, "timed_out": False}
        try:
            argv = _command_argv(command, shell)
        except (FileNotFoundError, ValueError) as exc:
            return {"stdout": "", "stderr": str(exc), "exit_code": -1,
                    "duration": 0.0, "timed_out": False}
        root_path = _workspace_root(root)
        try:
            cwd_path = _resolve_cwd(root_path, cwd,
                                    allow_external=allow_external_cwd)
        except NotADirectoryError as exc:
            return {"stdout": "", "stderr": str(exc), "exit_code": -1,
                    "duration": 0.0, "timed_out": False}
        except PermissionError:
            return {"stdout": "",
                    "stderr": (f"cwd 指向工作区之外：{cwd}。工作区外的执行"
                               "位置需要用户审批；交互式前端的审批通道"
                               "通过后才会到达这里。"),
                    "exit_code": -1, "duration": 0.0, "timed_out": False}
        cwd = os.fspath(cwd_path)
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        started = time.monotonic()
        try:
            if os.name == "nt":
                proc = await _spawn(
                    *argv,
                    cwd=cwd,
                    env=_command_env(self.extra_env),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    creationflags=creationflags,
                )
            else:
                proc = await _spawn(
                    *argv,
                    cwd=cwd,
                    env=_command_env(self.extra_env),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
        except (FileNotFoundError, NotADirectoryError, PermissionError, OSError) as exc:
            return {"stdout": "", "stderr": f"命令启动失败：{exc}", "exit_code": -1,
                    "duration": round(time.monotonic() - started, 3), "timed_out": False}

        fallback = _fallback_encoding()
        stdout_task = asyncio.create_task(_read_capped(proc.stdout, self.max_output, fallback))
        stderr_task = asyncio.create_task(_read_capped(proc.stderr, self.max_output, fallback))
        input_task = asyncio.create_task(_write_stdin(proc.stdin, stdin))
        wait_task = asyncio.create_task(proc.wait())
        timed_out = False
        try:
            await asyncio.wait_for(asyncio.shield(wait_task), call_timeout)
        except asyncio.TimeoutError:
            timed_out = True
            await _stop_process(proc)
            try:
                await asyncio.wait_for(asyncio.shield(wait_task), timeout=3)
            except asyncio.TimeoutError:
                pass
        except asyncio.CancelledError:
            await _stop_process(proc)
            input_task.cancel()
            stdout_task.cancel()
            stderr_task.cancel()
            raise
        if not input_task.done():
            input_task.cancel()
        try:
            stdout, stderr = await asyncio.wait_for(
                asyncio.gather(stdout_task, stderr_task), timeout=2
            )
        except asyncio.TimeoutError:
            await _stop_process(proc)
            stdout_task.cancel()
            stderr_task.cancel()
            stdout, stderr = "", ""
        if timed_out:
            stderr = (stderr + "\n" if stderr else "") + f"[执行超时（{call_timeout:g}s 已终止）]"
        return {
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": -1 if timed_out else proc.returncode,
            "duration": round(time.monotonic() - started, 3),
            "timed_out": timed_out,
        }


# --- dangerous-command policy ------------------------------------------------
#
# run_command runs with the host user's permissions, unsandboxed and
# irreversible. The guard classifies a command BEFORE execution:
#
# - ``"deny"``    — catastrophic (disk nukes, raw-device writes, shutdown,
#                   fork bombs, recursive deletion aimed at a filesystem
#                   anchor). Refused outright, no approver can override.
# - ``"approve"`` — plausibly legitimate but destructive (``rm -r`` on a
#                   scoped path, ``git push --force``, ``sudo``, broad
#                   kills...). Runs only when the host-supplied approver
#                   (a human) says yes.
# - ``None``      — ordinary command, runs as before.
#
# Shell is Turing-complete, so classification is a heuristic — it errs on
# the side of *asking*: anything that looks like a recursive deleter or a
# privilege escalator lands in "approve" even when the target analysis
# can't prove it dangerous. Only unambiguous catastrophes are denied.


def _norm_target(target: str) -> str:
    """Normalize a path token the way the anchor table is spelled."""
    t = target.strip().strip("'\"").lower()
    # `/./` and doubled separators name the same directory: ``rm -rf /./``
    # and ``rm -rf //usr`` are the anchors with a disguise on.
    t = re.sub(r"/\./", "/", re.sub(r"/{2,}", "/", t)).rstrip("/\\")
    t = t[:-2] if t.endswith("/*") or t.endswith("\\*") else t
    if t.startswith("${") and t.endswith("}"):
        t = "$" + t[2:-1]        # ${HOME} / ${home} spell the same anchor as $HOME
    return t


# Filesystem anchors whose recursive deletion is catastrophic.
_ANCHORS = frozenset({
    "",  # bare "/" or "c:\" after stripping separators
    ".", "..", "*", "$home", "~", "~/", "%systemdrive%", "$env:systemdrive",
    "/etc", "/usr", "/var", "/boot", "/bin", "/sbin", "/lib", "/lib64",
    "/opt", "/home", "/root", "/users", "/srv", "/windows", "/system32",
    "/program files", "/programdata", "/program files (x86)",
    "c:", "d:", "e:", "c:/users", "c:/windows",
})

# Every other drive root (``F:\``), a UNC share root and the ``\\?\`` /
# ``\\.\`` device spellings — enumerating them in the table would only fall
# behind the alphabet.
_ANY_ROOT = re.compile(
    r"^(?:[a-z]:|\\\\\?\\[a-z]:|\\\\\.\\[a-z]:|\\\\[^\\]+\\[^\\]+)$")


def _anchor(target: str) -> bool:
    """True for filesystem anchors whose recursive deletion is catastrophic."""
    t = _norm_target(target)
    return t in _ANCHORS or _ANY_ROOT.match(t) is not None


# ``find`` rooted at a filesystem or home anchor with a mutating action:
# ``find / -delete``, ``find ~ -exec rm``. A scoped find (``find . -delete``)
# is ordinary cleanup and stays unflagged.
_FIND_ROOT = re.compile(r"(?:^|[;&|(]\s*)find\s+(\S+)")
_FIND_ACTION = re.compile(r"\s-(?:delete|exec|execdir)\b")
_SCOPED_FIND_ROOTS = frozenset({".", "..", "*", "~/"})


def _find_verdict(text: str) -> str | None:
    m = _FIND_ROOT.search(text)
    if m is None or _FIND_ACTION.search(text) is None:
        return None
    return None if _norm_target(m.group(1)) in _SCOPED_FIND_ROOTS else "approve"


def _ps_recursive(f: str) -> bool:
    """PowerShell ``-Recurse`` in every legal spelling: the switch itself, a
    prefix (``-Rec`` / ``-Recurs`` — PowerShell completes parameter names,
    so ``-Rec`` is the real thing), ``-Recurse:$true``, or the ``-r`` alias."""
    if not f.startswith("-"):
        return False
    name = f.split(":", 1)[0]
    return name == "-r" or (len(name) >= 4 and "-recurse".startswith(name))


# (command word, recursion flag test) for the recursive-deleter family.
# Windows PowerShell aliases `rm`/`ri` to Remove-Item; cmd's `rd`/`del` take
# /s instead of -r — one table covers every dialect.
_DELETERS: dict[str, Callable[[str], bool]] = {
    "rm": lambda f: "recursive" in f or ("-" in f and not f.startswith("--")
                                          and "r" in f),
    "remove-item": _ps_recursive,
    "ri": _ps_recursive,
    "rd": lambda f: f in ("/s", "/s:"),
    "rmdir": lambda f: f in ("/s", "/s:"),
    "del": lambda f: f in ("/s", "/s:"),
    "erase": lambda f: f in ("/s", "/s:"),
    "chmod": lambda f: "recursive" in f or ("-" in f and not f.startswith("--")
                                             and "r" in f),
    "chown": lambda f: "recursive" in f or ("-" in f and not f.startswith("--")
                                             and "r" in f),
}

# command-position prefix: start of string or after a separator
_CMDPOS = r"(?:^|[;&|(]\s*)"

_GIT_PREFIX = r"(?:-C\s+\S+\s+|-c\s+\S+\s+)*"
_BLOCK_DEVICE = r"(?:sd|hd|vd|xvd|nvme|disk|mmcblk|md|dm-)"

# Catastrophes named by their command word. These run on the quote-masked
# text: a quoted string is data, so ``git commit -m "wip & shutdown
# handling"`` names no command. (A script handed to ``bash -c`` is unquoted
# and re-segmented on its own, so ``bash -c "mkfs /dev/sda"`` is still seen.)
_DENY_PATTERNS: tuple[re.Pattern[str], ...] = tuple(re.compile(p) for p in (
    rf"{_CMDPOS}(?:sudo\s+|doas\s+)?mkfs(?:\.\w+)?\b",
    rf"{_CMDPOS}(?:sudo\s+|doas\s+)?mke2fs\b",
    rf"{_CMDPOS}(?:sudo\s+|doas\s+)?(?:shutdown|reboot|halt|poweroff)\b",
    rf"{_CMDPOS}(?:sudo\s+|doas\s+)?(?:stop-computer|restart-computer)\b",
    rf"{_CMDPOS}(?:format-volume|clear-disk)\b",
    rf"{_CMDPOS}format\s+[a-z]:",
    rf"{_CMDPOS}diskpart\b",
    rf"{_CMDPOS}cipher\s+/w",
    rf"{_CMDPOS}(?:blkdiscard|wipefs)\b",
))
# Catastrophes that read their *arguments* (a device path, a registry hive):
# the argument is often quoted, so these run on the verbatim text.
_RAW_DENY_PATTERNS: tuple[re.Pattern[str], ...] = tuple(re.compile(p) for p in (
    r":\(\)\s*\{.*\}.*;",          # bash fork bomb, whitespace-insensitive
    r"%0\s*\|\s*%0",               # cmd fork bomb
    rf">\s*[\"']?/dev/{_BLOCK_DEVICE}",
    rf"{_CMDPOS}tee\s+(?:-a\s+)?[\"']?/dev/{_BLOCK_DEVICE}",
    rf"{_CMDPOS}(?:sudo\s+|doas\s+)?dd\b[^|]*\bof=[\"']?(?:/dev/|\\\\\.\\)",
    rf"{_CMDPOS}reg\s+delete\s+[\"']?(?:hklm|hkey_local_machine)\b[^|]*\s/f\b",
))

_APPROVE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(re.compile(p) for p in (
    rf"{_CMDPOS}(?:sudo|doas)\b",
    rf"{_CMDPOS}git\s+{_GIT_PREFIX}push\b[^|]*?(\s-f\b|\s--force(?!-with-lease)\b|\s\+[\w./:+-]+)",
    rf"{_CMDPOS}git\s+{_GIT_PREFIX}reset\s+--hard\b",
    rf"{_CMDPOS}git\s+{_GIT_PREFIX}clean\s+-\w*f\w*\b",
    rf"{_CMDPOS}git\s+{_GIT_PREFIX}(?:checkout|restore)\s+(?:--\s*)?\.",
    rf"{_CMDPOS}git\s+{_GIT_PREFIX}checkout\s+\S+\s+--\s*\.",
    rf"{_CMDPOS}git\s+{_GIT_PREFIX}restore\s+(?:--\S+\s+)*\.",
    rf"{_CMDPOS}git\s+{_GIT_PREFIX}(?:stash\s+(?:drop|clear)|reflog\s+expire|gc\b[^|]*--prune=now)\b",
    rf"{_CMDPOS}kill\s+-9\b",
    rf"{_CMDPOS}(?:stop-process|spps|kill)\s+-name\b",
    rf"{_CMDPOS}(?:killall|pkill)\b",
    rf"{_CMDPOS}taskkill\b[^|]*\s/f\b",
    rf"{_CMDPOS}shred\b",
    rf"{_CMDPOS}crontab\s+-r\b",
    rf"{_CMDPOS}truncate\s+-s\s*0\b[^|]*\s/",
    # remote / piped code: the download-and-run idioms, every shell spelling
    r"\b(?:curl|wget)\b[^|]*\|\s*(?:sudo\s+)?(?:/bin/|/usr/bin/env\s+)?(?:ba|z|da)?sh\b",
    r"\b(?:curl|wget)\b[^|]*\|\s*(?:python\d?|perl|ruby|node|php)\b",
    r"\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\s*$|\|\s*(?:python\d?|perl|ruby|node|php)\s+-?\s*$",
    # the recursion sits upstream of the pipeline
    r"-\s*recurse\b[^|\n]*\|\s*(?:remove-item|rm|ri|del|erase)\b",
    # mirrors, boot config, restore points, broad kills by name
    rf"{_CMDPOS}robocopy\b[^|]*\s/(?:mir|purge)\b",
    rf"{_CMDPOS}rsync\b[^|]*--delete\b",
    rf"{_CMDPOS}vssadmin\s+delete\s+shadows\b",
    rf"{_CMDPOS}bcdedit\b[^|]*\s/(?:set|delete|copy|create|import|default)\b",
    # accounts and persistence: a new login, a new autostart entry
    rf"{_CMDPOS}net\s+(?:user|localgroup)\b[^|]*\s/add\b",
    rf"{_CMDPOS}(?:useradd|adduser|chpasswd|passwd)\b",
    rf"{_CMDPOS}usermod\b[^|]*\s-[a-z]*[agg][a-z]*\b",
    rf"{_CMDPOS}reg\s+add\b[^|]*\\run\b",
    rf"{_CMDPOS}schtasks\s+/create\b",
    rf"{_CMDPOS}(?:new-service|sc\s+create)\b",
    # any writer aimed at a system location
    r"(?:>|>>|\btee\b|\bset-content\b|\bout-file\b|\badd-content\b|\bnew-item\b)"
    r"\s*[\"']?(?:/etc/|/boot/|/root/\.ssh/|~/?\.ssh/|\$home/\.ssh/|"
    r"c:[\\/]windows[\\/]|%systemroot%|\$env:windir)",
))

# ``iex`` on its own is just how PowerShell runs a computed string; paired
# with a download (a URL, a web cmdlet, WebClient) it is the Windows
# ``curl | sh``.
_IEX = re.compile(rf"{_CMDPOS}(?:iex|invoke-expression)\b")
_WEB_FETCH = re.compile(
    r"https?://|\b(?:irm|iwr|invoke-webrequest|invoke-restmethod|"
    r"downloadstring|downloadfile|downloaddata|webclient)\b")

# Calls inside an inline script (``python -c``, ``node -e``, ``iex``) that
# the classifier cannot follow: process spawning and the tree-removal
# primitives. Asking is the only honest verdict for code it cannot read.
_SCRIPT_APPROVE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(re.compile(p) for p in (
    r"\bchild_process\b",
    r"(?<![.\w])(?:execsync|execfilesync|spawn|spawnsync|system|popen)\s*\(",
    r"\bos\.(?:system|remove|unlink|rmdir)\b",
    r"(?:shutil\.)?rmtree\s*\(",
    r"__import__\s*\(\s*[\"']os[\"']",
    r"\bsubprocess\b",
))


def _deleter_verdict(norm: str) -> str | None:
    """Verdict for the recursive-deleter family (rm / rd / Remove-Item /
    chmod -R ...): deny at a filesystem anchor, approve scoped, None when
    not recursive."""
    for m in re.finditer(rf"{_CMDPOS}[\"']?(?:sudo\s+|doas\s+)?[\"']?(\w[\w.-]*)\b",
                         norm):
        word = m.group(1)
        flag_test = _DELETERS.get(word)
        if flag_test is None:
            continue
        tail = norm[m.end():].split()
        # cmd dialects spell flags /s; POSIX/PowerShell spell them -r/--recursive.
        # Only the matching syntax counts, so `rm -rf /usr` keeps "/usr" a
        # TARGET (bash), while `rd /s /q C:\` keeps its slash flags (cmd).
        slash_flags = word in ("rd", "rmdir", "del", "erase")
        flags: list[str] = []
        targets: list[str] = []
        for tok in tail:
            if tok == "--":
                targets.extend(tail[tail.index("--") + 1:])
                break
            if tok.startswith("-") or (slash_flags and tok.startswith("/")):
                flags.append(tok)
            else:
                targets.append(tok)
        if not any(flag_test(f) for f in flags):
            continue
        if any(_anchor(t) for t in targets):
            return "deny"
        return "approve"
    return None


# Characters a quote must *follow* to open a quoted word, and must *precede*
# to close it. An apostrophe inside a word (``it's``) is not a quote, and a
# stray quote must not swallow the rest of the line: ``echo it's; rm -rf /``
# stays two commands, the second of which is classified.
_QUOTE_OPENS_AFTER = frozenset(" \t=&|;({,")
_QUOTE_CLOSES_BEFORE = frozenset(" \t\r\n;&|()<>")
_SEPARATORS = ";&|()"


def _scan(text: str) -> tuple[list[str], list[str], str]:
    """Quote-aware command segmentation.

    Splits at the separators that sit *outside* quotes (newline, ``&&``,
    ``||``, ``; & | ( )`` and ``$(``) and returns every segment twice —
    verbatim, and with its quoted regions blanked to ``""`` — plus the whole
    text in that blanked form, separators included. The blanked form is
    what command-word patterns run on: a quoted string is data (a commit
    message, a grep pattern), so ``git commit -m "wip & shutdown handling"``
    names no command and no longer reads as a denial.
    """
    segs: list[str] = []
    masked: list[str] = []
    buf: list[str] = []
    mbuf: list[str] = []
    whole: list[str] = []

    def flush() -> None:
        segs.append("".join(buf))
        masked.append("".join(mbuf))
        buf.clear()
        mbuf.clear()

    quote: str | None = None
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            buf.append(ch)
            if ch == quote and (i + 1 == n or text[i + 1] in _QUOTE_CLOSES_BEFORE):
                mbuf.append(ch)
                whole.append(ch)
                quote = None
            elif (ch == "\\" and quote == '"' and i + 1 < n
                  and text[i + 1] in "\"\\"):
                buf.append(text[i + 1])   # \" inside double quotes stays quoted
                i += 1
            i += 1
            continue
        if ch in "\"'" and (i == 0 or text[i - 1] in _QUOTE_OPENS_AFTER):
            quote = ch
            buf.append(ch)
            mbuf.append(ch)
            whole.append(ch)
            i += 1
            continue
        if ch == "\n":
            flush()
            whole.append(ch)
            i += 1
            continue
        if text[i:i + 2] in ("&&", "||", "$("):
            flush()
            whole.append(text[i:i + 2])
            i += 2
            continue
        if ch in _SEPARATORS:
            flush()
            whole.append(ch)
            i += 1
            continue
        buf.append(ch)
        mbuf.append(ch)
        whole.append(ch)
        i += 1
    flush()
    return segs, masked, "".join(whole)


def _mask_quotes(text: str) -> str:
    """*text* with every quoted region blanked, separators kept (see
    :func:`_scan`)."""
    return _scan(text)[2]


def _dequote(text: str) -> str:
    """*text* with quote characters replaced by spaces — the view of an
    inline script in which its string literals are plain words."""
    return text.replace("'", " ").replace('"', " ")


# Words that merely precede the real command. Skipped together with their own
# leading options, assignments and numeric arguments, so the command behind
# ``time -n 10 rm -rf /`` / ``X=1 rm -rf /`` / ``then rm -rf /`` / ``xargs -0
# rm -rf /`` is what gets classified — not the wrapper.
_INTERPRETERS = frozenset({
    "python", "python3", "py", "node", "nodejs", "perl", "ruby", "php", "lua",
})
# PowerShell words that run what follows — a script block, a computed
# string, a spawned process — rather than doing anything themselves.
_PS_RUNNERS = frozenset({
    "iex", "invoke-expression", "source", ".", "start-process", "saps",
    "start", "start-job", "start-threadjob", "invoke-command", "icm",
    "foreach-object", "%",
})
_WRAPPERS = frozenset({
    "sudo", "doas", "time", "nice", "nohup", "exec", "command", "env",
    "builtin", "xargs", "then", "do", "else", "elif", "if", "while", "until",
    "!", "{", "}", "su", "call",
    "/c", "/k",                     # cmd switches: the payload of Start-Process
}) | _INTERPRETERS | _PS_RUNNERS
# Options of those wrappers that consume the following token.
_WRAPPER_VALUE_FLAGS = {
    "sudo": {"-u", "-g", "-h", "-p", "-c", "-d", "-r", "-t"},
    "doas": {"-u", "-c"},
    "nice": {"-n", "-a", "--adjustment"},
    "xargs": {"-i", "-n", "-d", "-s", "-l", "-p", "-e"},
    "env": {"-u", "-c", "-s"},
    "time": {"-o", "-f", "--format"},
    "invoke-command": {"-computername", "-hostname", "-vmname", "-uri"},
}
# Words carrying a script rather than running themselves: an inline shell
# (``bash -c "..."``, ``powershell -EncodedCommand ...``), ``eval``, an
# interpreter's ``-c`` payload or a PowerShell runner. What follows them is
# segmented again on its own separators, so the inner text is what gets
# classified — not the wrapper.
_SHELL_WORDS = frozenset({
    "bash", "sh", "zsh", "dash", "ksh", "powershell", "pwsh", "cmd", "wsl",
    "eval",
})
_SCRIPT_WORDS = _SHELL_WORDS | _INTERPRETERS | _PS_RUNNERS
_SHELL_VALUE_FLAGS = {
    "powershell": {"-executionpolicy", "-windowstyle", "-inputformat",
                   "-outputformat", "-workingdir", "-enc", "-encodedcommand"},
    "pwsh": {"-executionpolicy", "-windowstyle", "-inputformat",
             "-outputformat", "-workingdir", "-enc", "-encodedcommand"},
    "wsl": {"-u", "--user", "-d", "--distribution"},
}
_ENCODED_FLAGS = frozenset({"-enc", "-encodedcommand"})
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:=|\+=|-=|\?=).*")
_MAX_WRAP_DEPTH = 4
# Programs that run what they read on stdin (a shell, an interpreter, a
# shell-fed ``xargs``). Only for these is stdin text classified: grep /
# sort / cat read data, and a file that happens to contain ``rm -rf /``
# must not turn ``grep -c rm < file`` into a denial.
_STDIN_EXECUTORS = _SHELL_WORDS | _INTERPRETERS | {"xargs", "su", "cmd"}
_STDIN_SKIPPED = frozenset({
    "sudo", "doas", "env", "time", "nohup", "nice", "command", "exec",
    "builtin",
})


def _decode_encoded_command(token: str) -> str | None:
    """PowerShell ``-EncodedCommand`` payload (UTF-16LE base64), or None."""
    try:
        raw = base64.b64decode(token + "=" * (-len(token) % 4), validate=True)
        return raw.decode("utf-16-le")
    except (ValueError, UnicodeDecodeError):
        return None


def _effective_segments(
    text: str, depth: int = 0,
) -> tuple[list[str], list[str], list[str]]:
    """Every stretch of *text* that starts at a command position, three ways:
    verbatim (lower-cased), quote-masked, and the bare payloads of script
    carriers (what follows ``bash -c`` / ``iex`` / ``python -c`` …).

    Each segment is returned raw and again with wrapper words (and an inline
    shell's own options) stripped, so a pattern anchored at ``^`` sees the
    command that would actually run; a script carrier's payload is segmented
    recursively on its own separators.
    """
    if depth > _MAX_WRAP_DEPTH:
        return [], [], []
    texts: list[str] = []
    masked: list[str] = []
    payloads: list[str] = []
    raw_segs, masked_segs, _ = _scan(text)
    for raw, masked_raw in zip(raw_segs, masked_segs, strict=True):
        seg = raw.strip()
        if not seg:
            continue
        low = seg.lower()
        texts.append(low)
        masked.append(" ".join(masked_raw.lower().split()))
        # The words keep their case: a base64 ``-EncodedCommand`` payload
        # must decode, and lower-casing it first turns it into garbage.
        words = seg.split()
        i = 0
        carrier = False
        while i < len(words):
            w = words[i].lower().lstrip("\\").strip("\"'")
            if _ASSIGNMENT.fullmatch(w):        # VAR=value prefix
                i += 1
                continue
            shell = w in _SHELL_WORDS
            if not shell and w not in _WRAPPERS:
                break
            carrier = carrier or w in _SCRIPT_WORDS
            i += 1
            value_flags = (_SHELL_VALUE_FLAGS.get(w, set()) if shell
                           else _WRAPPER_VALUE_FLAGS.get(w, set()))
            while i < len(words):
                tok = words[i]
                low_tok = tok.lower().strip("\"'")
                if _ASSIGNMENT.fullmatch(low_tok) or low_tok == "{}":
                    i += 1
                    continue
                if low_tok.startswith("-") or (w == "cmd" and low_tok.startswith("/")):
                    payload: str | None = None
                    if low_tok in _ENCODED_FLAGS and i + 1 < len(words):
                        payload = words[i + 1].strip("\"'")
                    else:
                        # ``-EncodedCommand:<b64>`` — PowerShell accepts the
                        # colon form, and the flag-only test missed it. The
                        # payload is taken with its case intact.
                        head, colon, inline = tok.strip("\"'").partition(":")
                        if colon and head.lower() in _ENCODED_FLAGS:
                            payload = inline
                    if payload:
                        decoded = _decode_encoded_command(payload)
                        if decoded:
                            sub = _effective_segments(decoded.lower(), depth + 1)
                            texts += sub[0]
                            masked += sub[1]
                            payloads += sub[2]
                    i += 1
                    if low_tok in value_flags and i < len(words):
                        i += 1
                    continue
                if tok.isdigit():
                    i += 1
                    continue
                break
        stripped = " ".join(words[i:]).strip().strip("\"'").lstrip("\\")
        if stripped and stripped.lower() != low:
            s_low = stripped.lower()
            texts.append(s_low)
            masked.append(_mask_quotes(s_low))
            if carrier:
                payloads.append(s_low)
                sub = _effective_segments(s_low, depth + 1)
                texts += sub[0]
                masked += sub[1]
                payloads += sub[2]
    return texts, masked, payloads


def _executes_stdin(command: str) -> bool:
    """True when *command*'s program runs what it reads (a shell, an
    interpreter, ``xargs``), so its stdin is code or arguments rather than
    data. Only then is stdin text classified: grep / sort / cat read data,
    and a file that happens to contain ``rm -rf /`` must not turn
    ``grep -c rm < file`` into a refusal."""
    value_flags = set().union(*_WRAPPER_VALUE_FLAGS.values())
    expect_value = False
    for tok in command.split():
        word = tok.strip("\"'").lower()
        if expect_value:
            expect_value = False
            continue
        if _ASSIGNMENT.fullmatch(word) or word in _STDIN_SKIPPED:
            continue
        if word.startswith("-"):
            expect_value = word.split(":", 1)[0] in value_flags
            continue
        name = re.split(r"[\\/]", word)[-1]
        if name.endswith(".exe"):
            name = name[:-4]
        return name in _STDIN_EXECUTORS
    return False


def _script_verdict(script: str) -> str | None:
    """Verdict for a script the classifier cannot follow (an interpreter's
    inline code, a shell's stdin): ``"approve"`` when it spawns processes or
    reaches for the tree-removal primitives, or names a refused command —
    possibly as a bare string literal (``print("rm -rf /")``) — so it asks
    rather than denies."""
    if any(rx.search(script) for rx in _SCRIPT_APPROVE_PATTERNS):
        return "approve"
    for piece in _scan(_dequote(script))[0]:
        piece = piece.strip()
        if not piece:
            continue
        verdict = (_deleter_verdict(piece) or _find_verdict(piece)
                   or ("deny" if any(rx.search(piece) for rx in _DENY_PATTERNS)
                       else None))
        if verdict is not None:
            return "approve"
    return None


def classify_command(command: str) -> str | None:
    """Classify *command* as ``"deny"`` / ``"approve"`` / ``None`` (safe).

    Pure and dialect-agnostic: POSIX shells, PowerShell and cmd patterns are
    all matched against the normalized text. Heuristic by necessity — the
    guard errs toward asking. Every command position is classified on its
    own (newlines and ``then``/``time``/``VAR=``/``xargs``/inline-shell
    prefixes included), so a destructive line can no longer hide behind the
    line before it. Splitting is quote-aware: a quoted string is data, and a
    script handed to a shell / interpreter / PowerShell runner is segmented
    again on its own. Patterns that span separators (``curl | sh``, fork
    bombs, raw-device redirects) run on the whole text.
    """
    norm = " ".join((command or "").split()).lower()
    if not norm:
        return None
    texts, masked, payloads = _effective_segments(command or "")
    texts.append(norm)
    masked.append(_mask_quotes(norm))
    for text in texts:
        verdict = _deleter_verdict(text)
        if verdict is None:
            verdict = _find_verdict(text)
        if verdict is not None:
            return verdict
    for text in masked:
        if any(rx.search(text) for rx in _DENY_PATTERNS):
            return "deny"
    for text in texts:
        if any(rx.search(text) for rx in _RAW_DENY_PATTERNS):
            return "deny"
    # Approve-class patterns run on the masked text too: a commit message
    # quoting ``curl x | sh`` is prose, not a pipeline.
    for text in masked:
        if any(rx.search(text) for rx in _APPROVE_PATTERNS):
            return "approve"
    masked_norm = masked[-1]
    if _IEX.search(masked_norm) and _WEB_FETCH.search(masked_norm):
        return "approve"
    for payload in payloads:
        if _script_verdict(payload) is not None:
            return "approve"
    return None


def classify_call(command: str, stdin: str | None = None) -> str | None:
    """Verdict for a whole ``run_command`` call: the command line, and — when
    the program runs what it reads — the stdin text too, so
    ``{"command": "sh", "stdin": "rm -rf /\\n"}`` cannot carry a refused
    command past the guard, and a heredoc script that removes a tree asks."""
    command = command or ""
    verdict = classify_command(command)
    if verdict is not None or not (stdin and stdin.strip()):
        return verdict
    if not _executes_stdin(command):
        return None
    return classify_command(stdin) or _script_verdict(stdin.lower())



# Marker a host-wired guard carries, so the tool's own built-in fence can
# stand down instead of asking the approver twice.
_GUARD_MARK = "_lithe_command_guard"


def _external_guard(registry: ToolRegistry, tool_name: str) -> bool:
    """True when the host already wired :func:`make_command_guard` for
    *tool_name* onto this registry."""
    return any(getattr(mw, _GUARD_MARK, None) == tool_name
               for mw in registry.middlewares)


async def _enforce(
    command: str,
    stdin: str | None,
    approve: Callable[[str], Awaitable[bool]] | None,
) -> ToolResult | None:
    """The dangerous-command decision for one call: ``None`` lets it run;
    anything else is the failed result the model sees instead."""
    verdict = classify_call(command, stdin)
    if verdict is None:
        return None
    preview = command if len(command) <= 120 else command[:117] + "..."
    if verdict == "deny":
        return ToolResult(
            False, "危险命令已拦截",
            f"命令属于不可逆的毁灭性操作，已被安全策略直接拒绝，"
            f"不会执行：\n{preview}\n"
            f"请改用安全方式完成目标（如限定目录的删除、版本控制回退），"
            f"或把该命令原样告诉用户由其手动执行。")
    if approve is None:
        return ToolResult(
            False, "需用户审批",
            f"命令具有破坏性，需用户确认后才允许执行：\n{preview}\n"
            f"当前没有交互审批通道：请把命令原样告诉用户、由用户自行"
            f"执行；或在交互式界面（TUI）中运行以获得审批确认。")
    try:
        allowed = await approve(command)
    except Exception:  # noqa: BLE001 — a broken approver denies, never runs
        return ToolResult(False, "审批失败",
                          "审批通道异常，为安全起见命令未执行。")
    if allowed:
        return None
    return ToolResult(
        False, "用户已拒绝",
        f"用户拒绝执行该命令：\n{preview}\n"
        f"请询问用户希望如何调整，不要原样重试。")


def make_command_guard(
    approve: Callable[[str], Awaitable[bool]] | None = None,
    *,
    tool_name: str = "run_command",
) -> Callable[[AgentContext, str, dict], Awaitable[ToolResult | None]]:
    """Build a pre-dispatch middleware guarding ``run_command``.

    ``approve`` is the host's human-confirmation channel: ``async
    (command) -> bool``. Without one, "approve"-class commands are denied
    with guidance to hand them to the user — an unattended agent must not
    run destructive operations silently.

    Kept for hosts that wired it before the fence became part of the tool
    itself (:func:`register_command_tools` applies the same decision in its
    handler). A registry carrying this middleware is recognised by the tool,
    so an approve-class command asks once, not twice.
    """

    async def guard(ctx: AgentContext, name: str, args: dict) -> ToolResult | None:
        if name != tool_name:
            return None
        command = (args.get("command") or "").strip()
        if not command:
            return None
        return await _enforce(command, args.get("stdin"), approve)

    setattr(guard, _GUARD_MARK, tool_name)
    return guard


def register_command_tools(
    registry: ToolRegistry,
    workspace_for: Callable[[AgentContext], str | Path],
    runner: CommandRunner | None = None,
    approver: Callable[[str], Awaitable[bool]] | None = None,
) -> None:
    """Register ``run_command`` with the dangerous-command fence built in.

    The handler classifies every call (the command line, plus stdin when the
    program runs what it reads) before anything executes: catastrophic
    commands are refused outright, destructive-but-scoped ones need
    ``approver`` — the host's human-confirmation channel — and are refused
    with guidance when there is none. The tool description promised exactly
    this, but until now it held only for hosts that also wired
    :func:`make_command_guard` as a middleware; a minimal host ran
    ``rm -rf /`` unchecked. A registry that does carry that middleware is
    recognised, so the two never ask twice.

    ``approver`` also gates the one escalation ``cwd`` represents: a working
    directory outside the workspace. Without an approver, external cwd is
    refused with guidance — an unattended agent must not relocate execution
    silently.
    """
    command_runner = runner or CommandRunner()

    async def run_command(ctx: AgentContext, args: dict) -> ToolResult:
        command = args.get("command") or ""
        if not command.strip():
            return ToolResult(False, "缺少 command", "run_command 需要非空 command。")
        if not _external_guard(registry, "run_command"):
            blocked = await _enforce(command.strip(), args.get("stdin"), approver)
            if blocked is not None:
                return blocked
        shell = args.get("shell") or "auto"
        root_path = _workspace_root(workspace_for(ctx))
        external_approved = False
        try:
            cwd_path = _resolve_cwd(root_path, args.get("cwd"))
        except NotADirectoryError as exc:
            return ToolResult(
                False, "cwd 无效",
                f"run_command 的 {exc}。cwd 必须是已存在的目录："
                f"相对工作区根的路径，或工作区内的绝对路径。")
        except PermissionError:
            preview = command if len(command) <= 100 else command[:97] + "..."
            if approver is None:
                return ToolResult(
                    False, "需用户审批",
                    f"cwd 指向工作区之外，需要用户确认后才允许在那里执行：\n"
                    f"cwd={args.get('cwd')}\n命令：{preview}\n"
                    f"请改用工作区内的目录（相对工作区根），"
                    f"或在交互式界面（TUI）中运行以获得审批确认。")
            try:
                allowed = await approver(f"{command}（cwd={args.get('cwd')}）")
            except Exception:  # noqa: BLE001 — a broken approver denies
                return ToolResult(False, "审批失败",
                                  "审批通道异常，为安全起见命令未执行。")
            if not allowed:
                return ToolResult(
                    False, "用户已拒绝",
                    f"用户拒绝在工作区之外执行（cwd={args.get('cwd')}）：\n{preview}\n"
                    f"请改用工作区内目录，不要原样重试。")
            cwd_path = _resolve_cwd(root_path, args.get("cwd"),
                                    allow_external=True)
            external_approved = True
        # cwd kwargs only when they carry information: custom runners with
        # the pre-cwd signature keep working for the default (root) case.
        run_kwargs: dict = {}
        if cwd_path != root_path:
            run_kwargs["cwd"] = cwd_path
            if external_approved:
                run_kwargs["allow_external_cwd"] = True
        result = await command_runner.run(
            workspace_for(ctx), command, shell, args.get("stdin"),
            timeout=args.get("timeout"), **run_kwargs)
        parts = []
        if result["stdout"].strip():
            parts.append(result["stdout"].rstrip())
        if result["stderr"].strip():
            parts.append(f"[stderr]\n{result['stderr'].rstrip()}")
        if result["timed_out"]:
            parts.append("（命令超时，已终止）")
        elif result["exit_code"] != 0:
            parts.append(f"（退出码：{result['exit_code']}）")
        content = "\n".join(parts) or "（无输出）"
        return ToolResult(
            result["exit_code"] == 0,
            f"命令完成，退出码 {result['exit_code']}，耗时 {result['duration']:.1f}s",
            content,
        )

    description = (
        "在主机上执行系统 shell 命令，默认在工作区根目录执行；"
        "需要在内层目录运行时（子项目、嵌套仓库、CI/构建脚本的相对路径）"
        "用 cwd 参数指定工作目录，不要在命令里拼接 cd。"
        "auto 在 Linux/macOS 使用 bash（缺少时用 sh），"
        "在 Windows 使用 PowerShell（缺少时用 cmd）；也可指定 bash（仅 Windows 侧的 Git-Bash / POSIX 主机）、"
        "sh、powershell、cmd，或 wsl（仅在 Windows 宿主可用：命令在 Linux 子系统中执行，"
        "路径与解释器和 Windows 侧不同）。命令拥有当前用户的主机权限，可访问工作区以外的文件和网络，"
        "副作用不可撤销；仅在用户明确启用此能力后调用。"
        "危险命令有防线：毁灭性操作（如 rm -rf /、mkfs、format 盘符）会被直接拒绝；"
        "破坏性但可控的操作（如 rm -r 指定目录、git push --force、sudo）需要用户审批，"
        "被拒后不要原样重试；工作区之外的 cwd 同样需要用户审批。\n"
        + _host_shell_note()
    )

    registry.register(
        ToolSpec(
            "run_command",
            description,
            {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的系统命令"},
                    "cwd": {
                        "type": "string",
                        "description": (
                            "可选工作目录：相对工作区根的路径，或工作区内的"
                            "绝对路径，必须是已存在的目录。项目里的命令"
                            "（pytest、构建脚本、CI 步骤）假设自己在项目根"
                            "执行，对子项目/嵌套仓库运行时用它指定目录。"
                            "省略时在工作区根执行；工作区之外的 cwd 需要"
                            "用户审批"),
                    },
                    "shell": {
                        "type": "string",
                        "enum": ["auto", "bash", "sh", "powershell", "cmd", "wsl"],
                        "description": "shell 类型，省略时按当前操作系统自动选择",
                    },
                    "stdin": {"type": "string", "description": (
                        "可选标准输入。程序是 shell / 解释器 / xargs 时，"
                        "stdin 里的内容同样会经过危险命令检查")},
                    "timeout": {
                        "type": "number",
                        "description": (
                            "可选执行超时（秒），范围 1-1800，默认 300。"
                            "pip install、构建、测试等长命令请显式给较大值，"
                            "超时后命令被终止并返回已产生的输出"),
                    },
                },
                "required": ["command"],
            },
            ToolCategory.WRITE,
            # Above the per-call maximum so the runner's internal timeout
            # (which preserves partial output) always fires first.
            timeout=_MAX_CALL_TIMEOUT + 15,
        ),
        run_command,
    )
