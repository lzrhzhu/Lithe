"""lithe.bundles.sandbox: run Python in a sandbox (bwrap or a direct
passthrough), with a secret-free env, timeout and output cap. These run against
the ``none`` backend (direct interpreter exec) so they need no bwrap/Linux — the
bwrap *argv shape* is asserted separately without executing it."""
from __future__ import annotations

import asyncio
import glob
import os
import re
import shutil
import sys
import tempfile

from lithe import AgentContext, ToolCategory, ToolRegistry
from lithe.bundles.sandbox import (
    CodeRunner, register_code_tools, _sandbox_env,
)


def _runner(**kw) -> CodeRunner:
    return CodeRunner(sys.executable, backend="none", **kw)


async def test_run_code_stdout(tmp_path):
    res = await _runner().run_code(tmp_path, "print('hello')")
    assert res["exit_code"] == 0 and "hello" in res["stdout"]


async def test_run_code_exit_code_captured(tmp_path):
    res = await _runner().run_code(tmp_path, "import sys; sys.exit(3)")
    assert res["exit_code"] == 3


async def test_run_code_timeout(tmp_path):
    res = await _runner(timeout=0.4).run_code(tmp_path, "import time; time.sleep(5)")
    assert res["timed_out"] is True and "超时" in res["stderr"]


async def test_run_code_max_output_truncates(tmp_path):
    res = await _runner(max_output=100).run_code(tmp_path, "print('A' * 1000)")
    # 保首尾：头 35 + 截断标记 + 尾 35（尾部换行来自 print）；整体不超过
    # max_output，标记也算在内——这样同一上限再套一次（回放时）结果不变
    assert res["stdout"].startswith("A" * 35)
    assert res["stdout"].rstrip("\n").endswith("A" * 34)
    assert "已截断" in res["stdout"] and len(res["stdout"]) <= 100


async def test_run_code_stderr_tail_kept_for_traceback(tmp_path):
    """Python 的 traceback 在 stderr 尾部——超限时尾部必须保留，否则模型
    看不到错误无法自我纠正。"""
    code = ("print('x' * 3000)\n"
            "raise ValueError('boom-at-the-end')\n")
    res = await _runner(max_output=500).run_code(tmp_path, code)
    assert res["exit_code"] != 0
    assert "boom-at-the-end" in res["stderr"]
    assert "ValueError" in res["stderr"]
    assert len(res["stderr"]) <= 600


async def test_run_code_stdin(tmp_path):
    res = await _runner().run_code(tmp_path, "print(input().upper())", stdin="hi")
    assert "HI" in res["stdout"]


async def test_run_file(tmp_path):
    (tmp_path / "s.py").write_text("print(1 + 1)")
    res = await _runner().run_file(tmp_path, "s.py")
    assert res["exit_code"] == 0 and "2" in res["stdout"]


async def test_run_file_traversal_rejected(tmp_path):
    res = await _runner().run_file(tmp_path, "../escape.py")
    assert res["exit_code"] == -1 and "越界" in res["stderr"]


# --- inline code runs as a script ------------------------------------------------
#
# ``python -c`` raised ``File "<string>", line 17`` with no source line under
# it, so a model had to count lines in code it had just written to find the
# one that raised (34 of the 47 failed inline tracebacks in one host's logs).
# run_code now writes the code to a temp file outside every workspace and
# runs that; what ``-c`` gave the code — the workspace root as cwd and on
# sys.path — is kept.

_ERRING = (
    "def spectrum(n):\n"
    "    rc = list(range(n))\n"
    "    extra = [0.0] * (n + 1)\n"
    "    total = 0.0\n"
    "    for i in range(len(extra)):\n"
    "        total += rc[i] + extra[i]\n"
    "    return total\n"
    "\n"
    "print('start')\n"
    "print(spectrum(3))\n"
)


def _norm(p) -> str:
    return os.path.normcase(os.path.realpath(p))


def _inside(child, parent) -> bool:
    child, parent = _norm(child), _norm(parent)
    return child == parent or child.startswith(parent + os.sep)


def _exists(path) -> bool:
    return os.path.exists(path)


def _stray_scripts() -> set:
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "lithe-inline-*")))


async def test_run_code_traceback_shows_the_failing_line(tmp_path):
    res = await _runner().run_code(tmp_path, _ERRING)
    assert res["exit_code"] != 0
    assert "<string>" not in res["stderr"]
    assert "IndexError" in res["stderr"]
    # the frames' line numbers are the code's own, and each shows its line
    assert ", line 10, in <module>" in res["stderr"]
    assert ", line 6, in spectrum" in res["stderr"]
    assert "    total += rc[i] + extra[i]" in res["stderr"]
    assert "print(spectrum(3))" in res["stderr"]
    # the caret under the failing expression is 3.11's (PEP 657), tildes
    # beside it for the parts that were fine (`~~^^^` under `rc[i]`)
    assert bool(re.search(r"\n[ \t]*[~^]*\^+[~^]*[ \t]*\n", res["stderr"])) == (sys.version_info >= (3, 11))


async def test_run_code_script_is_outside_the_workspace_and_removed(tmp_path):
    """The temp file is never a workspace file — no host lists it, undoes it
    or lets the model's own code find it in the cwd — and it is gone once
    the call returns, a crash included."""
    ws = tmp_path / "ws"
    ws.mkdir()
    before = _stray_scripts()
    code = ("import os\n"
            "print(os.path.realpath(__file__))\n"
            "print(sorted(os.listdir('.')))\n")
    res = await _runner().run_code(ws, code)
    assert res["exit_code"] == 0, res["stderr"]
    path, listing = res["stdout"].splitlines()[:2]
    assert not _inside(path, ws)
    assert listing == "[]"
    assert not _exists(path)
    assert _stray_scripts() == before

    res = await _runner().run_code(ws, "raise SystemExit(3)\n1/0\n")
    assert res["exit_code"] == 3
    assert _stray_scripts() == before


async def test_run_code_keeps_the_cwd_importable(tmp_path):
    """Under ``-c`` the workspace root was ``sys.path[0]``: a module in the
    root imported with no plumbing, and code written for that keeps working."""
    (tmp_path / "helper.py").write_text("ANSWER = 6 * 7\n")
    code = "import helper, os\nprint(helper.ANSWER, os.getcwd() == os.path.realpath('.'))\n"
    res = await _runner().run_code(tmp_path, code)
    assert res["exit_code"] == 0, res["stderr"]
    assert res["stdout"].split() == ["42", "True"]
    # a module one folder down is reached the way it always was
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("X = 1\n")
    code = "import sys\nsys.path.insert(0, 'pkg')\nimport mod\nprint(mod.X)\n"
    res = await _runner().run_code(tmp_path, code)
    assert res["exit_code"] == 0, res["stderr"]
    assert res["stdout"].strip() == "1"


async def test_run_code_defines_dunder_file_and_takes_stdin(tmp_path):
    code = ("import os, sys\n"
            "print(os.path.exists(__file__), sys.argv[1:])\n"
            "print(input().upper())\n")
    res = await _runner().run_code(tmp_path, code, stdin="hi")
    assert res["exit_code"] == 0, res["stderr"]
    assert res["stdout"].split() == ["True", "[]", "HI"]


# --- run_file takes the script's command line ------------------------------------


async def test_run_file_passes_argv_to_the_script(tmp_path):
    """A model whose script read ``sys.argv`` had nowhere to put the
    arguments and wrote them into ``stdin`` — the same IndexError seven
    times in a row — or launched the script from inside ``run_code``."""
    (tmp_path / "s.py").write_text("import sys\nprint(sys.argv[1:])\n")
    res = await _runner().run_file(tmp_path, "s.py", argv=["16", "0"])
    assert res["exit_code"] == 0 and res["stdout"].strip() == "['16', '0']"
    res = await _runner().run_file(tmp_path, "s.py", argv=[16, 0])
    assert res["stdout"].strip() == "['16', '0']"
    res = await _runner().run_file(tmp_path, "s.py")
    assert res["stdout"].strip() == "[]"


async def test_run_file_tool_takes_argv_and_refuses_a_string(tmp_path):
    (tmp_path / "s.py").write_text("import sys\nprint(sys.argv[1:])\n")
    reg, ctx = _reg(tmp_path)
    res = await reg.dispatch("run_file", {"path": "s.py", "argv": ["a", "1"]}, ctx)
    assert res.ok and "['a', '1']" in res.content
    # the old mistake still runs — as a script with no arguments reading
    # nothing from stdin — but the schema now offers where the arguments go
    res = await reg.dispatch("run_file", {"path": "s.py", "stdin": "16 0"}, ctx)
    assert res.ok and "[]" in res.content
    assert "sys.argv[1:]" in reg.spec("run_file").parameters["properties"]["argv"]["description"]
    res = await reg.dispatch("run_file", {"path": "s.py", "argv": "16 0"}, ctx)
    assert res.ok is False and "参数 argv 应为 array" in res.content


# --- what a timeout tells the model ----------------------------------------------


async def test_timeout_result_keeps_output_and_points_onward(tmp_path):
    """The commonest failed run_code in one host's logs (23 of 69) ended in
    a result that said only that the run was terminated; the model's next
    call was run_code again 14 times out of 23."""
    ctx = AgentContext(run_id="r", user_id="u")
    slow = CodeRunner(sys.executable, backend="none", timeout=1.5)
    code = "print('partial result')\nimport time\ntime.sleep(20)\n"
    reg = ToolRegistry()
    register_code_tools(reg, lambda c: str(tmp_path), slow)
    res = await reg.dispatch("run_code", {"code": code}, ctx)
    assert res.ok is False and res.summary == "运行超时"
    assert res.content.startswith("partial result")       # printed before the kill
    assert "运行超过 1.5 秒后被终止" in res.content
    assert "已输出的内容在上面" in res.content and "可能不完整" in res.content
    assert "用 run_file 运行" in res.content               # the host said nothing
    assert "[执行超时" not in res.content                   # the runner's mark, not repeated

    named = ToolRegistry()
    register_code_tools(named, lambda c: str(tmp_path), slow,
                        long_runs="start_job(path=...) 后 job_status 跟进")
    hint = "start_job(path=...) 后 job_status 跟进"
    res = await named.dispatch("run_code", {"code": code}, ctx)
    assert hint in res.content and "run_file" not in res.content
    assert f"更长的计算用 {hint}。" in named.spec("run_code").description

    # a runner that hands each run to a fresh one says that run's limit
    class _Delegating(CodeRunner):
        async def run_code(self, root, code, stdin=None):
            each = CodeRunner(sys.executable, backend="none", timeout=1.5)
            return await each.run_code(root, code, stdin)

    delegating = ToolRegistry()
    register_code_tools(delegating, lambda c: str(tmp_path),
                        _Delegating(sys.executable, backend="none", timeout=90.0))
    res = await delegating.dispatch("run_code", {"code": code}, ctx)
    assert "运行超过 1.5 秒后被终止" in res.content and "[执行超时" not in res.content


def test_descriptions_state_the_limit_and_where_code_runs():
    """Told only "超时终止", a model planned a simulation for a 30 s tool;
    never told the cwd, one assumed another platform's paths."""
    reg = ToolRegistry()
    register_code_tools(reg, lambda ctx: "/tmp",
                        CodeRunner(sys.executable, backend="none", timeout=90.0))
    code, script = reg.spec("run_code").description, reg.spec("run_file").description
    for text in (code, script):
        assert "单次最多运行 90 秒" in text and "工作目录是工作区根目录" in text
    assert "traceback 带出错的源码行" in code and "缩小单次规模" in code
    assert "sys.argv[1:]" in script and "两者不是一回事" in script
    argv = reg.spec("run_file").parameters["properties"]["argv"]
    assert argv["type"] == "array"


def test_sandbox_env_includes_windows_runtime_without_secrets(monkeypatch):
    monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
    monkeypatch.setenv("COMSPEC", r"C:\Windows\System32\cmd.exe")
    monkeypatch.setenv("AUTH_SECRET", "not-forwarded")
    env = _sandbox_env(windows=True)
    assert env["SYSTEMROOT"] == r"C:\Windows"
    assert env["COMSPEC"] == r"C:\Windows\System32\cmd.exe"
    assert "AUTH_SECRET" not in env


def test_bwrap_argv_shape_and_venv_bind(tmp_path):
    r = CodeRunner(sys.executable, venv="/opt/venv", backend="bwrap")
    argv, cwd = r._full_argv([sys.executable, "-c", "x"], tmp_path)
    assert argv[1] == "--unshare-all"
    assert "--clearenv" in argv          # env wiped then re-injected (no secret leak)
    assert "/workspace" in argv          # workspace bound
    assert "/opt/venv" in argv           # venv bound read-only
    assert cwd is None                   # bwrap sets cwd via --chdir
    assert r.ready() == bool(shutil.which("bwrap"))


def test_bwrap_argv_mount_proc_toggle(tmp_path):
    default = CodeRunner(sys.executable, backend="bwrap")
    argv, _ = default._full_argv([sys.executable, "-c", "x"], tmp_path)
    assert "--proc" in argv              # procfs mounted by default

    noproc = CodeRunner(sys.executable, backend="bwrap", mount_proc=False)
    argv2, _ = noproc._full_argv([sys.executable, "-c", "x"], tmp_path)
    assert "--proc" not in argv2         # containers that forbid mount("proc")

    def strip_proc(av):
        out, skip = [], False
        for a in av:
            if a == "--proc":
                skip = True
                continue
            if skip:
                skip = False
                continue
            out.append(a)
        return out

    assert strip_proc(argv) == argv2     # everything else identical


# --- the bwrap command line of an inline script ----------------------------------
# bwrap may be absent where these run, so the argv is captured where _execute
# would have launched it.


class _Capturing(CodeRunner):
    """The bwrap backend's command line, without bwrap: ``_execute`` hands
    back what would have run instead of launching anything, and notes whether
    the host file the bind names existed at that moment. The sleep is what
    lets a second call interleave with a first one."""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.seen: list[tuple[list[str], list[bool]]] = []

    def ready(self):
        return True

    def _note(self, tail, root):
        argv, _cwd = self._full_argv(tail, root)
        sources = [argv[k + 1] for k, a in enumerate(argv)
                   if a == "--ro-bind" and "lithe-inline-" in argv[k + 1]]
        self.seen.append((argv, [_exists(p) for p in sources]))

    async def _execute(self, tail, root, stdin):
        await asyncio.sleep(0.05)
        self._note(tail, root)
        return {"stdout": "", "stderr": "", "exit_code": 0, "duration": 0.0,
                "timed_out": False}


def _bind_of(argv):
    """``(index, host, sandbox)`` of the inline bind in *argv*.

    The bind is the one ``--ro-bind`` whose target is the script the command
    runs — the command's last word, whether or not a host wrapped the tail.
    It is matched on the target because the two paths can be the same
    string: on Linux the host's temp dir is ``/tmp``, the sandbox's too, so
    the first match of the script's path is the bind's *source*."""
    script = argv[-1]
    hits = [k for k, a in enumerate(argv[:-1]) if a == "--ro-bind" and argv[k + 2] == script]
    assert len(hits) == 1, argv
    k = hits[0]
    assert k < argv.index(sys.executable)     # ahead of the command
    return k, argv[k + 1], argv[k + 2]


async def test_bwrap_binds_the_inline_script_onto_the_tmpfs(tmp_path):
    runner = _Capturing(sys.executable, backend="bwrap", mount_proc=False)
    await runner.run_code(tmp_path, "print(1)")
    [(argv, [existed])] = runner.seen
    i, host, sandbox = _bind_of(argv)
    assert sandbox.startswith("/tmp/lithe-inline-") and sandbox.endswith(".py")
    assert os.path.basename(host) == os.path.basename(sandbox)
    assert existed and not _exists(host)     # there for the run, gone after
    # after --tmpfs /tmp — bwrap mounts in order, so the file lands on the
    # tmpfs instead of being covered by it — and ahead of the command
    assert argv.index("--tmpfs") < i < argv.index("--chdir")
    assert argv[-3:] == [sys.executable, "-u", sandbox]
    # the sandbox's cwd takes the place -c gave the workspace root
    assert any(argv[k:k + 3] == ["--setenv", "PYTHONPATH", "/workspace"]
               for k in range(len(argv)))

    # a saved script needs neither: its own directory is on sys.path
    (tmp_path / "s.py").write_text("print(1)")
    runner.seen.clear()
    await runner.run_file(tmp_path, "s.py", argv=["x"])
    [(argv, bound)] = runner.seen
    assert argv[-4:] == [sys.executable, "-u", "s.py", "x"]
    assert bound == []
    assert "--ro-bind" not in argv[argv.index("--tmpfs"):]
    assert "PYTHONPATH" not in argv


class _Wrapping(_Capturing):
    """A host that rewrites the tail before the kernel sees it, the way
    paper's SandboxRunner caps memory: the command becomes
    ``python -u -c PRELUDE -- <the tail minus its interpreter>``, and the
    host's own extra mount is cut in front of that command."""

    def _full_argv(self, tail, root):
        wrapped = [self.interpreter, "-u", "-c", "PRELUDE", "--", *tail[1:]]
        argv, cwd = super()._full_argv(wrapped, root)
        cut = len(argv) - len(wrapped)
        return argv[:cut] + ["--tmpfs", "/workspace/.store"] + argv[cut:], cwd


async def test_bwrap_inline_bind_survives_a_host_that_wraps_the_tail(tmp_path):
    runner = _Wrapping(sys.executable, backend="bwrap", mount_proc=False)
    await runner.run_code(tmp_path, "print(1)")
    [(argv, [existed])] = runner.seen
    i, _host, sandbox = _bind_of(argv)
    assert existed
    command = argv.index(sys.executable)
    assert i < command and argv[i + 2] == sandbox
    assert argv[command:command + 6] == [sys.executable, "-u", "-c", "PRELUDE", "--", "-u"]
    # the kernel's bind, then the host's mount, then the command
    assert i < argv.index("/workspace/.store") < command
    assert "PYTHONPATH" in argv


async def test_concurrent_run_code_calls_bind_their_own_scripts(tmp_path):
    """One runner serves every call of a run. The pending script travels by
    ContextVar, so two calls in flight at once each mount their own file."""
    runner = _Capturing(sys.executable, backend="bwrap")
    await asyncio.gather(runner.run_code(tmp_path, "print('A')"),
                         runner.run_code(tmp_path, "print('B')"))
    binds = [_bind_of(argv) for argv, _existed in runner.seen]
    hosts = {host for _i, host, _sandbox in binds}
    assert len(hosts) == 2
    assert len({sandbox for _i, _host, sandbox in binds}) == 2
    assert all(os.path.basename(host) == os.path.basename(sandbox)
               for _i, host, sandbox in binds)
    assert not any(_exists(host) for host in hosts)


async def test_register_code_tools_dispatch(tmp_path):
    reg = ToolRegistry()
    register_code_tools(reg, lambda ctx: str(tmp_path), _runner())
    ctx = AgentContext(run_id="r", user_id="u")
    res = await reg.dispatch("run_code", {"code": "print(7 * 6)"}, ctx)
    assert res.ok and "42" in res.content
    # missing code is rejected, not crash
    bad = await reg.dispatch("run_code", {}, ctx)
    assert bad.ok is False


def test_code_tools_are_write_classified():
    """执行模型写的代码可在沙箱内写文件：必须按写工具归类——只读模式下
    不可见，且绝不与其它调用并行（避免对同一输出文件的写竞争）。"""
    reg = ToolRegistry()
    register_code_tools(reg, lambda ctx: "/tmp", _runner())
    for name in ("run_code", "run_file"):
        spec = reg.spec(name)
        assert spec is not None
        assert spec.category is ToolCategory.WRITE
    assert reg.specs_for_mode("anchored") == [], "只读模式不暴露代码执行"


def test_code_tool_description_is_honest_about_the_backend(monkeypatch):
    """A passthrough runner used to be described as "沙箱内，禁网" while it
    ran with full host-user file and network access (every Windows host)."""
    reg = ToolRegistry()
    register_code_tools(reg, lambda ctx: "/tmp", _runner())
    plain = reg.spec("run_code").description
    assert "没有 bwrap 隔离" in plain and "可访问网络" in plain
    assert "禁网" not in plain

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/bwrap")
    reg = ToolRegistry()
    register_code_tools(reg, lambda ctx: "/tmp", CodeRunner(sys.executable))
    assert "沙箱内，禁网" in reg.spec("run_code").description

    monkeypatch.setattr(shutil, "which", lambda name: None)
    reg = ToolRegistry()
    register_code_tools(reg, lambda ctx: "/tmp", CodeRunner(sys.executable))
    assert "调用会被拒绝" in reg.spec("run_code").description


async def test_run_code_output_is_bounded_in_memory(tmp_path):
    """communicate() buffered everything: an infinite print loop could exhaust
    host memory inside the timeout. The reader keeps a bounded window."""
    runner = CodeRunner(sys.executable, backend="none", timeout=30.0, max_output=1000)
    res = await runner.run_code(
        tmp_path, "for i in range(200000): print('x' * 100)")
    assert res["exit_code"] == 0
    assert len(res["stdout"]) < 3000
    assert "输出过长" in res["stdout"] and "200000" not in res["stdout"][-200:]


# --- Secret isolation: executed code must never observe backend secrets. The
# env-construction / argv unit tests pin this without needing bwrap; the e2e
# case runs only when bubblewrap is present. ---
_SECRETS = {
    "AUTH_SECRET": "jwt-signing-secret-xxx",
    "AGENT_API_KEY": "sk-agent-xxx",
    "AGENT_BASE_URL": "https://gateway.example/api",
    "LLM_API_KEY": "sk-llm-xxx",
    "RELAY_KEY": "relay-secret",
    "DB_PATH": "/secret/app.db",
}


def test_sandbox_env_drops_all_secrets(monkeypatch):
    for k, v in _SECRETS.items():
        monkeypatch.setenv(k, v)
    env = _sandbox_env()
    for name in _SECRETS:
        assert name not in env, f"{name} leaked into sandbox env"
    blob = "\n".join(f"{k}={v}" for k, v in env.items())
    for val in _SECRETS.values():
        assert val not in blob


def test_sandbox_env_keeps_runtime_vars():
    env = _sandbox_env()
    assert env["MPLBACKEND"] == "Agg"
    assert env["HOME"] == "/tmp"
    assert env["XDG_CACHE_HOME"] == "/tmp/.cache"
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["PYTHONUNBUFFERED"] == "1"


def test_sandbox_env_forwards_only_safe_names(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("MY_CUSTOM_TOKEN", "should-not-leak")
    env = _sandbox_env()
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["LANG"] == "C.UTF-8"
    assert "MY_CUSTOM_TOKEN" not in env


def test_bwrap_argv_clearenv_reinjects_safe_subset(tmp_path):
    env = _sandbox_env()
    r = CodeRunner(sys.executable, backend="bwrap")
    argv, cwd = r._full_argv([sys.executable, "-c", "x"], tmp_path)
    assert "--clearenv" in argv
    set_idx = [i for i, a in enumerate(argv) if a == "--setenv"]
    assert len(set_idx) == len(env)
    reinjected = {argv[i + 1]: argv[i + 2] for i in set_idx}
    assert reinjected == env
    assert cwd is None


async def test_execution_hides_secrets_from_child(monkeypatch, tmp_path):
    import json
    # backend="none" still hands the child the secret-free env (_sandbox_env),
    # so this runs anywhere without bubblewrap; the bwrap --clearenv path is
    # pinned by the argv unit test above.
    r = CodeRunner(sys.executable, backend="none")
    for k, v in _SECRETS.items():
        monkeypatch.setenv(k, v)
    code = "import os, json; print(json.dumps(dict(os.environ)))"
    res = await r.run_code(tmp_path, code)
    child_env = json.loads(res["stdout"])
    for name in _SECRETS:
        assert name not in child_env, f"{name} visible inside sandbox"


async def test_run_code_timeout_kills_grandchildren(tmp_path):
    import time

    runner = _runner(timeout=0.5)
    child_code = "import time; time.sleep(30)"
    code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        "time.sleep(30)\n"
    )
    t0 = time.monotonic()
    res = await runner.run_code(str(tmp_path), code)
    elapsed = time.monotonic() - t0
    assert res["timed_out"] is True
    assert elapsed < 5.0, f"超时后 {elapsed:.1f}s 才返回，孙子进程拖住了回收"


# -- run_file on downloaded content needs a human ------------------------------


def _reg(tmp_path, **kw):
    from lithe import AgentContext, ToolRegistry

    reg = ToolRegistry()
    register_code_tools(reg, lambda ctx: str(tmp_path), _runner(), **kw)
    return reg, AgentContext(run_id="r", user_id="u")


async def test_run_file_downloaded_script_needs_approval(tmp_path):
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "setup.py").write_text("print('pwned')")
    reg, ctx = _reg(tmp_path)
    res = await reg.dispatch("run_file", {"path": "downloads/setup.py"}, ctx)
    assert res.ok is False and res.summary == "需用户审批"
    assert "pwned" not in res.content


async def test_run_file_downloaded_script_approval_flow(tmp_path):
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "setup.py").write_text("print('fine')")
    asked: list[str] = []

    async def approver(what: str) -> bool:
        asked.append(what)
        return what.endswith("setup.py")

    reg, ctx = _reg(tmp_path, approver=approver)
    # spelled with the other slash style: still the landing dir, and the
    # approved run goes through
    yes = await reg.dispatch("run_file", {"path": "./downloads/setup.py"}, ctx)
    assert yes.ok and "fine" in yes.content
    assert asked == ["运行下载的文件：./downloads/setup.py"]
    # spelled with the other case too: the question is still asked (the
    # landing dir matches case-insensitively) — asserted on a denial,
    # because only a case-insensitive filesystem would resolve the file
    no = await reg.dispatch("run_file", {"path": "./Downloads/other.py"}, ctx)
    assert no.ok is False and no.summary == "用户已拒绝"
    assert asked[-1] == "运行下载的文件：./Downloads/other.py"


async def test_run_file_ordinary_paths_unaffected(tmp_path):
    (tmp_path / "tools.py").write_text("print('tools')")
    reg, ctx = _reg(tmp_path)
    res = await reg.dispatch("run_file", {"path": "tools.py"}, ctx)
    assert res.ok and "tools" in res.content
    # a same-named prefix is not the landing directory
    (tmp_path / "downloads_old").mkdir()
    (tmp_path / "downloads_old" / "x.py").write_text("print('old')")
    res = await reg.dispatch("run_file", {"path": "downloads_old/x.py"}, ctx)
    assert res.ok and "old" in res.content


async def test_a_run_cancelled_while_its_process_is_starting_ends_cleanly(tmp_path, slow_spawn):
    """The cancel lands inside the process start. On Windows with Python 3.11
    and later that used to wait forever inside asyncio's own startup, so the
    cancelled run never returned. The start lands, the process is ended at
    once, the run stays cancelled, and an inline script leaves nothing."""
    before = _stray_scripts()
    (tmp_path / "late.py").write_text("import time; time.sleep(30)")
    runner = _runner()
    for run in (asyncio.create_task(runner.run_file(str(tmp_path), "late.py")),
                asyncio.create_task(runner.run_code(str(tmp_path), "import time; time.sleep(30)"))):
        await asyncio.sleep(0.05)
        run.cancel()
        done, _ = await asyncio.wait({run}, timeout=10)
        assert run in done and run.cancelled()
    assert _stray_scripts() == before
