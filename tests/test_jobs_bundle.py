"""lithe.bundles.jobs: background jobs that outlive run_code's limit — the
board (status, scoping, capacity, cancel) and the four tools around it. The
processes are real (the ``none`` backend with the system interpreter, so no
bwrap is needed) and must be gone when each test ends."""
from __future__ import annotations

import asyncio
import glob
import os
import re
import shutil
import sys
import tempfile
import time

import pytest

from lithe import (
    AgentContext, AgentRuntime, EventType, LLMConfig, RunStats, ToolCategory,
    ToolRegistry,
)
from lithe.bundles.command import CommandRunner, make_command_guard
from lithe.bundles.jobs import (
    Job, JobBoard, JobBoardFull, JobStatus, register_job_tools, snapshot,
)
from lithe.bundles.sandbox import CodeRunner

from _fakes import FakeTransport, Sink, resp, tc


def _runner(timeout: float = 15.0) -> CodeRunner:
    return CodeRunner(sys.executable, backend="none", timeout=timeout)


def _ctx(user: str = "u") -> AgentContext:
    return AgentContext(run_id="r", user_id=user)


def _reg(tmp_path, runner=None, **kw) -> tuple[ToolRegistry, JobBoard]:
    reg = ToolRegistry()
    board = register_job_tools(reg, lambda ctx: str(tmp_path), runner or _runner(), **kw)
    return reg, board


def _id_of(res) -> str:
    """The job id a start_job result names."""
    match = re.search(r"[0-9a-f]{12}", res.content)
    assert match, res.content
    return match.group(0)


def _result(exit_code=0, stdout="", stderr="", timed_out=False, **extra) -> dict:
    return {"stdout": stdout, "stderr": stderr, "exit_code": exit_code,
            "duration": 0.0, "timed_out": timed_out, **extra}


def _quick(delay=0.0, **fields):
    """A launch that reports a finished run after *delay* seconds."""
    async def launch() -> dict:
        await asyncio.sleep(delay)
        return _result(**fields)
    return launch


class _Sleeper:
    """A launch that runs until released — or until cancelled, which it notes."""

    def __init__(self):
        self.gate = asyncio.Event()
        self.cancelled = False

    async def __call__(self) -> dict:
        try:
            await self.gate.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return _result(stdout="released")


def _alive(pid: int) -> bool:
    """Whether process *pid* still exists and has not exited."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        handle = k32.OpenProcess(0x1000, False, pid)      # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259          # STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def _until(predicate, timeout: float = 10.0) -> None:
    """Poll *predicate* until it holds; fail if it never does."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not reached in time")


def _pids_in(path) -> list[int]:
    """The pids a job wrote — none while the file is missing or half-written."""
    text = path.read_text().strip() if path.exists() else ""
    if not re.fullmatch(r"\d+( \d+)*", text):
        return []
    return [int(p) for p in text.split()]


def _stray_scripts() -> set:
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "lithe-inline-*")))


# --- the board: statuses, scoping, capacity ------------------------------------


async def test_board_runs_a_launch_and_maps_a_clean_exit_to_done():
    board = JobBoard()
    job = await board.submit(_ctx(), "code", "print(1)", _quick(stdout="1"))
    assert job.status == JobStatus.RUNNING and job.finished_at is None and not job.finished
    assert len(job.id) == 12 and job.user_id == "u" and job.run_id == "r"
    done = await board.wait(job.id, "u", 5)
    assert done is job and done.status == JobStatus.DONE
    assert done.exit_code == 0 and done.stdout == "1" and done.finished
    assert done.finished_at is not None and done.duration >= 0.0


async def test_board_maps_timeout_failure_exception_and_cancel():
    board = JobBoard(job_timeout=7.0)
    timed = await board.submit(_ctx(), "code", "t",
                               _quick(timed_out=True, exit_code=-1, stderr="x"))
    failed = await board.submit(_ctx(), "code", "f", _quick(exit_code=3))

    async def boom() -> dict:
        raise ValueError("boom\n  on two lines")

    async def flooded() -> dict:
        raise RuntimeError("x" * 1000)

    errored = await board.submit(_ctx(), "code", "e", boom)
    huge = await board.submit(_ctx(), "code", "h", flooded)
    sleeper = _Sleeper()
    cancelled = await board.submit(_ctx(), "code", "c", sleeper)
    for job in (timed, failed, errored, huge):
        assert await board.wait(job.id, "u", 5) is job
    assert timed.status == JobStatus.TIMEOUT and timed.timed_out
    assert failed.status == JobStatus.FAILED and failed.exit_code == 3
    assert errored.status == JobStatus.FAILED
    assert errored.error == "ValueError: boom on two lines"      # one line, with the type
    assert len(huge.error) == 300 and huge.error.endswith("…")    # capped
    # still running after the wait: None, and the job is untouched
    assert await board.wait(cancelled.id, "u", 0.05) is None
    assert cancelled.status == JobStatus.RUNNING
    assert await board.cancel(cancelled.id, "u") is True
    assert cancelled.status == JobStatus.CANCELLED and sleeper.cancelled
    assert cancelled.finished_at is not None
    assert await board.cancel(cancelled.id, "u") is False          # nothing left to stop
    assert await board.wait(cancelled.id, "u", 5) is cancelled


async def test_a_job_is_invisible_to_another_user():
    board = JobBoard()
    sleeper = _Sleeper()
    mine = await board.submit(_ctx("alice"), "code", "secret", sleeper)
    assert board.get(mine.id, "bob") is None and board.list("bob") == []
    started = time.monotonic()
    assert await board.wait(mine.id, "bob", 30) is None            # no wait for what is not yours
    assert time.monotonic() - started < 1
    assert await board.cancel(mine.id, "bob") is False
    assert mine.status == JobStatus.RUNNING and not sleeper.cancelled
    # the owner still has it, and only the owner
    sleeper.gate.set()
    assert await board.wait(mine.id, "alice", 5) is mine
    assert [job.id for job in board.list("alice")] == [mine.id]


async def test_list_is_newest_first_and_wait_times_out_while_running():
    board = JobBoard()
    first = await board.submit(_ctx(), "code", "1", _Sleeper())
    second = await board.submit(_ctx(), "code", "2", _Sleeper())
    third = await board.submit(_ctx(), "code", "3", _Sleeper())
    # submitted within one clock tick: the order is still the real one
    assert [job.id for job in board.list("u")] == [third.id, second.id, first.id]
    assert await board.wait(second.id, "u", 0.05) is None
    assert second.status == JobStatus.RUNNING
    assert await board.cancel_all() == 3
    assert all(job.status == JobStatus.CANCELLED for job in board.list("u"))
    assert await board.cancel_all() == 0


async def test_full_board_evicts_the_oldest_finished_then_refuses():
    board = JobBoard(max_jobs=3)
    jobs = [await board.submit(_ctx(), "code", str(n), _quick()) for n in range(3)]
    for job in jobs:
        assert await board.wait(job.id, "u", 5) is job
    fourth = await board.submit(_ctx(), "code", "4", _quick())
    assert board.get(jobs[0].id, "u") is None                      # the oldest made room
    assert [job.id for job in board.list("u")] == [fourth.id, jobs[2].id, jobs[1].id]
    assert await board.wait(fourth.id, "u", 5) is fourth

    # nothing finished to evict: refused, and the launch never runs
    tight = JobBoard(max_jobs=2)
    running = [await tight.submit(_ctx(), "code", "r", _Sleeper()) for _ in range(2)]
    launched: list[int] = []

    async def probe() -> dict:
        launched.append(1)
        return _result()

    with pytest.raises(JobBoardFull):
        await tight.submit(_ctx(), "code", "x", probe)
    assert launched == [] and len(tight.list("u")) == 2
    assert all(job.status == JobStatus.RUNNING for job in running)  # never evicted
    assert await tight.cancel_all() == 2


async def test_a_job_cancelled_before_its_task_ever_ran_is_still_settled():
    """Nothing yields between submit and cancel, so the task is cancelled
    unstarted and its body — the part that stamps the status — never runs.
    The job must not stay ``running`` for good: a ghost holding a place,
    with a wait that never returns."""
    board = JobBoard()
    job = await board.submit(_ctx(), "code", "x", _Sleeper())
    assert await board.cancel(job.id, "u") is True
    assert job.status == JobStatus.CANCELLED and job.finished
    assert await board.wait(job.id, "u", 0) is job
    ghost = await board.submit(_ctx(), "code", "y", _Sleeper())
    assert await board.cancel_all() == 1
    assert ghost.status == JobStatus.CANCELLED and await board.wait(ghost.id, "u", 0) is ghost


def test_snapshot_is_the_job_without_its_output():
    job = Job("id", "u", "r", "code", "label", JobStatus.DONE, 1.0,
              finished_at=2.5, duration=1.5, stdout="big")
    snap = snapshot(job)
    assert snap["status"] == "done" and snap["duration"] == 1.5 and snap["user_id"] == "u"
    assert "stdout" not in snap and "stderr" not in snap
    assert Job("i", "u", "r", "code", "l", JobStatus.RUNNING, 1.0).finished is False


def test_board_rejects_a_nonsensical_capacity_or_limit():
    with pytest.raises(ValueError):
        JobBoard(max_jobs=0)
    with pytest.raises(ValueError):
        JobBoard(job_timeout=0)


# --- the tools, against real processes -----------------------------------------


async def test_a_short_job_is_collected_in_one_check(tmp_path):
    reg, board = _reg(tmp_path)
    started = await reg.dispatch(
        "start_job", {"code": "print(input().upper())", "stdin": "hi", "label": "读标准输入"},
        _ctx())
    assert started.ok and started.summary == "已启动后台作业", started.content
    job_id = _id_of(started)
    assert f'check_job(id="{job_id}"' in started.content and "1800 秒" in started.content
    done = await reg.dispatch("check_job", {"id": job_id, "wait": 10}, _ctx())
    assert done.ok and done.summary == "作业完成", done.content
    assert "HI" in done.content and "运行结果：" in done.content
    assert "退出码 0" in done.content and "读标准输入" in done.content
    assert board.get(job_id, "u").status == JobStatus.DONE
    listed = await reg.dispatch("list_jobs", {}, _ctx())
    assert listed.ok and listed.summary == "1 个作业"
    assert job_id in listed.content and "code  done" in listed.content
    assert "读标准输入" in listed.content


async def test_a_failing_script_is_reported_with_its_traceback(tmp_path):
    reg, board = _reg(tmp_path)
    started = await reg.dispatch(
        "start_job", {"code": "print('before')\nraise ValueError('boom-at-the-end')"}, _ctx())
    job_id = _id_of(started)
    done = await reg.dispatch("check_job", {"id": job_id, "wait": 10}, _ctx())
    assert done.ok is False and done.summary == "作业出错"
    assert "ValueError" in done.content and "boom-at-the-end" in done.content
    assert "[stderr]" in done.content and "before" in done.content
    assert "退出码 1" in done.content
    job = board.get(job_id, "u")
    assert job.status == JobStatus.FAILED and job.exit_code == 1 and job.error is None
    assert job.label == "print('before')"                 # the first line of the code


async def test_a_path_job_runs_a_saved_script_with_its_argv(tmp_path):
    (tmp_path / "s.py").write_text("import sys\nprint(sys.argv[1:])\n")
    reg, board = _reg(tmp_path)
    started = await reg.dispatch("start_job", {"path": "s.py", "argv": ["16", "0"]}, _ctx())
    assert started.ok, started.content
    job_id = _id_of(started)
    assert board.get(job_id, "u").kind == "path"
    done = await reg.dispatch("check_job", {"id": job_id, "wait": 10}, _ctx())
    assert done.ok and "['16', '0']" in done.content
    # out of the workspace: the runner's own refusal, as a failed job
    escape = await reg.dispatch("start_job", {"path": "../escape.py"}, _ctx())
    escaped = await reg.dispatch("check_job", {"id": _id_of(escape), "wait": 10}, _ctx())
    assert escaped.ok is False and "越界" in escaped.content


async def test_a_job_is_stopped_by_the_job_limit(tmp_path):
    reg, board = _reg(tmp_path, job_timeout=1.5)
    started = await reg.dispatch(
        "start_job", {"code": "print('partial')\nimport time\ntime.sleep(20)"}, _ctx())
    job_id = _id_of(started)
    done = await reg.dispatch("check_job", {"id": job_id, "wait": 10}, _ctx())
    assert done.ok is False and done.summary == "作业超时"
    assert "超过 1.5 秒的时间上限后被终止" in done.content
    assert "partial" in done.content and "可能不完整" in done.content
    assert "[执行超时" not in done.content              # the runner's mark, not repeated
    job = board.get(job_id, "u")
    assert job.status == JobStatus.TIMEOUT and job.timed_out and job.exit_code == -1
    assert job.limit == 1.5 and 1.4 <= job.duration <= 6


async def test_cancel_stops_the_child_tree_promptly_and_leaves_nothing_behind(tmp_path):
    """A cancelled run used to leave its child alive (sandbox ``_execute``):
    the readers were cancelled with the run and nothing stopped the process.
    The job is cancelled only once its whole process tree is dead."""
    before = _stray_scripts()
    reg, board = _reg(tmp_path)
    grandchild = "import time; time.sleep(30)"
    code = ("import os, subprocess, sys, time\n"
            f"kids = [subprocess.Popen([sys.executable, '-c', {grandchild!r}]).pid]\n"
            "time.sleep(0.3)\n"
            "open('pids.txt', 'w').write(' '.join(str(p) for p in [os.getpid(), *kids]))\n"
            "time.sleep(30)\n")
    started = await reg.dispatch("start_job", {"code": code}, _ctx())
    job_id = _id_of(started)
    pid_file = tmp_path / "pids.txt"
    await _until(lambda: len(_pids_in(pid_file)) == 2)
    child, grandchild_pid = _pids_in(pid_file)
    assert child != os.getpid() and _alive(child) and _alive(grandchild_pid)
    # while it runs, a check without a wait says so
    running = await reg.dispatch("check_job", {"id": job_id}, _ctx())
    assert running.ok and running.summary == "作业仍在运行"
    assert "已运行" in running.content and "check_job" in running.content
    # a wait shorter than the job: the same answer, after that wait
    # (the loop's clock ticks in ~15 ms steps on Windows: compare with slack)
    t0 = time.monotonic()
    brief = await reg.dispatch("check_job", {"id": job_id, "wait": 0.3}, _ctx())
    assert brief.summary == "作业仍在运行" and time.monotonic() - t0 >= 0.25
    t0 = time.monotonic()
    cancelled = await reg.dispatch("cancel_job", {"id": job_id}, _ctx())
    assert cancelled.ok and cancelled.summary == "作业已取消"
    assert time.monotonic() - t0 < 5
    await _until(lambda: not _alive(child) and not _alive(grandchild_pid), timeout=5)
    job = board.get(job_id, "u")
    assert job.status == JobStatus.CANCELLED and job.stdout == "" and job.stderr == ""
    assert _stray_scripts() == before                     # the inline script went with it
    again = await reg.dispatch("cancel_job", {"id": job_id}, _ctx())
    assert again.ok is False and again.summary == "作业已结束"
    late = await reg.dispatch("check_job", {"id": job_id, "wait": 5}, _ctx())
    assert late.ok is False and late.summary == "作业已取消"
    assert "取消前的输出不保留" in late.content


async def test_a_job_cancelled_before_its_process_starts_leaves_no_script(tmp_path):
    """start_job and cancel_job with nothing in between. The job's task has
    then only begun — writing its inline script, in a thread a cancellation
    cannot interrupt — and that script used to stay in the temp dir: the
    cancelled run never learned its name to drop it."""
    before = _stray_scripts()
    reg, board = _reg(tmp_path)
    started = await reg.dispatch("start_job", {"code": "print('too late')"}, _ctx())
    job_id = _id_of(started)
    cancelled = await reg.dispatch("cancel_job", {"id": job_id}, _ctx())
    assert cancelled.ok and cancelled.summary == "作业已取消"
    assert board.get(job_id, "u").status == JobStatus.CANCELLED
    assert _stray_scripts() == before
    # cancelled before its task ran a single step: nothing is ever written
    runner = _runner()

    async def launch() -> dict:
        return await runner.run_code(str(tmp_path), "print('never')")

    job = await board.submit(_ctx(), "code", "never", launch)
    assert await board.cancel(job.id, "u") is True
    assert job.status == JobStatus.CANCELLED and job.stdout == ""
    assert _stray_scripts() == before


async def test_a_job_cancelled_while_its_process_is_starting_ends_and_leaves_nothing_behind(
        tmp_path, slow_spawn):
    """The cancel lands inside the process start. On Windows with Python 3.11
    and later that used to wait forever inside asyncio's own startup, so the
    cancel never returned and a loop closed over such a job never closed. The
    start lands, the process is ended at once, and the cancel is delivered —
    through the tool, and through the bare cancel a closing loop makes."""
    before = _stray_scripts()
    reg, board = _reg(tmp_path)
    (tmp_path / "late.py").write_text(
        "import os, time\nopen('pid.txt', 'w').write(str(os.getpid()))\ntime.sleep(30)\n")
    pid_file = tmp_path / "pid.txt"

    def ended() -> bool:
        pids = _pids_in(pid_file)
        return not pids or not _alive(pids[0])

    started = await reg.dispatch("start_job", {"path": "late.py"}, _ctx())
    t0 = time.monotonic()
    cancelled = await asyncio.wait_for(
        reg.dispatch("cancel_job", {"id": _id_of(started)}, _ctx()), timeout=10)
    assert cancelled.ok and cancelled.summary == "作业已取消"
    assert time.monotonic() - t0 < 5
    assert board.get(_id_of(started), "u").status == JobStatus.CANCELLED
    await _until(ended)                # ended as it was made: it may never have written

    started = await reg.dispatch("start_job", {"path": "late.py"}, _ctx())
    task = board._tasks[_id_of(started)]
    task.cancel()                      # all a closing loop does, then it waits
    done, _ = await asyncio.wait({task}, timeout=10)
    assert task in done and task.cancelled()
    await _until(ended)
    assert _stray_scripts() == before


async def test_another_user_cannot_see_wait_for_or_cancel_a_job(tmp_path):
    before = _stray_scripts()
    reg, board = _reg(tmp_path)
    started = await reg.dispatch(
        "start_job", {"code": "print('theirs')\nimport time\ntime.sleep(30)"}, _ctx("alice"))
    job_id = _id_of(started)
    other = _ctx("bob")
    t0 = time.monotonic()
    unseen = await reg.dispatch("check_job", {"id": job_id, "wait": 10}, other)
    assert time.monotonic() - t0 < 2                     # no wait for what is not yours
    assert unseen.ok is False and unseen.summary == "作业不存在"
    assert "list_jobs" in unseen.content
    listed = await reg.dispatch("list_jobs", {}, other)
    assert listed.ok and "theirs" not in listed.content and job_id not in listed.content
    refused = await reg.dispatch("cancel_job", {"id": job_id}, other)
    assert refused.ok is False and refused.summary == "作业不存在"
    assert board.get(job_id, "alice").status == JobStatus.RUNNING
    # its owner can
    assert (await reg.dispatch("cancel_job", {"id": job_id}, _ctx("alice"))).ok
    # and the stranger still gets the unknown answer, not the cancellation
    assert (await reg.dispatch("check_job", {"id": job_id}, other)).summary == "作业不存在"
    assert _stray_scripts() == before


async def test_a_full_board_evicts_then_refuses_through_the_tool(tmp_path):
    board = JobBoard(max_jobs=2)
    reg = ToolRegistry()
    register_job_tools(reg, lambda ctx: str(tmp_path), _runner(), board=board)
    old = [await board.submit(_ctx(), "code", str(n), _quick()) for n in range(2)]
    for job in old:
        assert await board.wait(job.id, "u", 5) is job
    started = await reg.dispatch("start_job", {"code": "print('new')"}, _ctx())
    assert started.ok, started.content
    gone = await reg.dispatch("check_job", {"id": old[0].id}, _ctx())
    assert gone.ok is False and gone.summary == "作业不存在" and "清理" in gone.content
    done = await reg.dispatch("check_job", {"id": _id_of(started), "wait": 10}, _ctx())
    assert done.ok and "new" in done.content
    # every place taken by a running job: refused in so many words, nothing started
    sleeper = _Sleeper()
    assert await board.submit(_ctx(), "code", "busy", sleeper)
    assert await board.submit(_ctx(), "code", "busy", sleeper)
    refused = await reg.dispatch("start_job", {"code": "print('one too many')"}, _ctx())
    assert refused.ok is False and refused.summary == "作业已达上限"
    assert "后台作业数量已达上限" in refused.content and "cancel_job" in refused.content
    assert len(board.list("u")) == 2
    assert await board.cancel_all() == 2


# --- the job runner: a shallow copy of the host's --------------------------------


async def test_the_job_runner_is_a_shallow_copy_that_keeps_the_subclass(tmp_path):
    """One production host overrides ``_full_argv`` to cap memory; a runner
    rebuilt from its fields would drop that quietly, for every job."""
    seen: list[tuple[str, float]] = []

    class _Wrapped(CodeRunner):
        def _full_argv(self, tail, root):
            seen.append((type(self).__name__, self.timeout))
            argv, cwd = super()._full_argv(tail, root)
            return [*argv[:1], "-X", "utf8", *argv[1:]], cwd

    host_runner = _Wrapped(sys.executable, backend="none", timeout=15.0)
    reg = ToolRegistry()
    register_job_tools(reg, lambda ctx: str(tmp_path), host_runner, job_timeout=900.0)
    started = await reg.dispatch("start_job", {"code": "print('wrapped')"}, _ctx())
    done = await reg.dispatch("check_job", {"id": _id_of(started), "wait": 10}, _ctx())
    assert done.ok and "wrapped" in done.content, done.content
    assert seen == [("_Wrapped", 900.0)]       # the job ran on the subclass, at the job limit
    assert host_runner.timeout == 15.0          # the host's own runner is untouched
    # a board the host passes in is used as it is — its limit, not the argument's
    seen.clear()
    shared = JobBoard(job_timeout=120.0)
    other = ToolRegistry()
    assert register_job_tools(other, lambda ctx: str(tmp_path), host_runner,
                              board=shared, job_timeout=999.0) is shared
    started = await other.dispatch("start_job", {"code": "print('again')"}, _ctx())
    again = await other.dispatch("check_job", {"id": _id_of(started), "wait": 10}, _ctx())
    assert again.ok and seen == [("_Wrapped", 120.0)]
    assert "单个作业最多运行 120 秒" in other.spec("start_job").description


# -- a downloaded script is network code, in a job as in run_file ----------------


async def test_a_path_under_downloads_needs_the_approver(tmp_path):
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "setup.py").write_text("print('pwned')")
    reg, board = _reg(tmp_path)
    started = await reg.dispatch("start_job", {"path": "downloads/setup.py"}, _ctx())
    assert started.ok is False and started.summary == "需用户审批"
    assert "下载得到的文件" in started.content
    assert board.list("u") == []                          # nothing was started

    asked: list[str] = []

    async def approver(what: str) -> bool:
        asked.append(what)
        return what.endswith("setup.py")

    reg, board = _reg(tmp_path, approver=approver)
    yes = await reg.dispatch("start_job", {"path": "./downloads/setup.py"}, _ctx())
    assert yes.ok and asked == ["运行下载的文件：./downloads/setup.py"]
    done = await reg.dispatch("check_job", {"id": _id_of(yes), "wait": 10}, _ctx())
    assert done.ok and "pwned" in done.content            # the approved run went through
    (tmp_path / "downloads" / "other.py").write_text("print('nope')")
    no = await reg.dispatch("start_job", {"path": "downloads/other.py"}, _ctx())
    assert no.ok is False and no.summary == "用户已拒绝"
    assert asked[-1] == "运行下载的文件：downloads/other.py"
    assert len(board.list("u")) == 1                      # the refused one never ran
    # an ordinary path never asks
    (tmp_path / "tools.py").write_text("print('tools')")
    plain = await reg.dispatch("start_job", {"path": "tools.py"}, _ctx())
    assert plain.ok and asked[-1] == "运行下载的文件：downloads/other.py"


# -- command jobs: the run_command fence, never a way around it ------------------


class _FakeCommands:
    """A CommandRunner stand-in: records what it was asked to run and with
    which limit; runs nothing."""

    timeout = 300.0

    def __init__(self):
        self.calls: list[tuple[str, float | None]] = []

    def _call_timeout(self, timeout) -> float:
        return min(max(float(timeout), 1.0), 1800.0)

    async def run(self, root, command, shell="auto", stdin=None, timeout=None, **kw):
        self.calls.append((command, timeout))
        return _result(stdout=f"ran {command}")


async def test_command_jobs_go_through_the_run_command_fence(tmp_path):
    commands = _FakeCommands()
    reg, board = _reg(tmp_path, command_runner=commands)
    props = reg.spec("start_job").parameters["properties"]
    assert "command" in props and "shell" in props
    denied = await reg.dispatch("start_job", {"command": "shutdown /r /t 0"}, _ctx())
    assert denied.ok is False and denied.summary == "危险命令已拦截"
    blocked = await reg.dispatch("start_job", {"command": "rm -rf node_modules"}, _ctx())
    assert blocked.ok is False and blocked.summary == "需用户审批"
    # stdin is classified when the program runs what it reads
    smuggled = await reg.dispatch("start_job", {"command": "sh", "stdin": "rm -rf /\n"},
                                  _ctx())
    assert smuggled.ok is False and smuggled.summary == "危险命令已拦截"
    assert commands.calls == [] and board.list("u") == []  # none of them started

    asked: list[str] = []

    async def approver(cmd: str) -> bool:
        asked.append(cmd)
        return True

    reg, board = _reg(tmp_path, command_runner=commands, approver=approver, job_timeout=1200.0)
    ok = await reg.dispatch("start_job", {"command": "echo hello", "shell": "cmd"}, _ctx())
    assert ok.ok, ok.content
    job_id = _id_of(ok)
    done = await reg.dispatch("check_job", {"id": job_id, "wait": 10}, _ctx())
    assert done.ok and "ran echo hello" in done.content
    assert commands.calls == [("echo hello", 1200.0)]     # at the job limit
    assert board.get(job_id, "u").kind == "command" and asked == []
    approved = await reg.dispatch("start_job", {"command": "rm -rf node_modules"}, _ctx())
    assert approved.ok and asked == ["rm -rf node_modules"]
    approved_done = await reg.dispatch("check_job", {"id": _id_of(approved), "wait": 10}, _ctx())
    assert approved_done.ok and commands.calls[-1] == ("rm -rf node_modules", 1200.0)

    # a host that wired make_command_guard for start_job keeps it: asks once
    wired = ToolRegistry()
    wired.add_middleware(make_command_guard(approver, tool_name="start_job"))
    register_job_tools(wired, lambda ctx: str(tmp_path), _runner(), command_runner=commands)
    once = await wired.dispatch("start_job", {"command": "rm -rf dist"}, _ctx())
    assert once.ok and asked.count("rm -rf dist") == 1
    # a guard wired for run_command alone does not cover start_job: this tool's own fence does
    wired = ToolRegistry()
    wired.add_middleware(make_command_guard(approver))
    register_job_tools(wired, lambda ctx: str(tmp_path), _runner(),
                       command_runner=commands, approver=approver)
    twice = await wired.dispatch("start_job", {"command": "rm -rf build"}, _ctx())
    assert twice.ok and asked.count("rm -rf build") == 1


async def test_a_command_job_runs_a_real_shell_command(tmp_path):
    command = "Write-Output ok" if sys.platform == "win32" else "printf ok"
    reg, board = _reg(tmp_path, command_runner=CommandRunner(timeout=5.0))
    started = await reg.dispatch("start_job", {"command": command}, _ctx())
    assert started.ok, started.content
    job_id = _id_of(started)
    done = await reg.dispatch("check_job", {"id": job_id, "wait": 20}, _ctx())
    assert done.ok and "ok" in done.content, done.content
    assert board.get(job_id, "u").kind == "command"


async def test_a_timed_out_command_job_names_the_limit_it_really_had(tmp_path):
    """The command runner clamps what it is given (its per-call maximum);
    the job must say that number, not the one the host configured."""
    mark = "[执行超时（1800s 已终止）]"

    class _Slow(_FakeCommands):
        async def run(self, root, command, shell="auto", stdin=None, timeout=None, **kw):
            return _result(exit_code=-1, stderr=f"part\n{mark}", timed_out=True)

    reg, board = _reg(tmp_path, command_runner=_Slow(), job_timeout=3600.0)
    assert "command 作业单次最长 1800 秒" in reg.spec("start_job").description
    started = await reg.dispatch("start_job", {"command": "sleep 10"}, _ctx())
    assert "最多运行 1800 秒" in started.content
    job_id = _id_of(started)
    done = await reg.dispatch("check_job", {"id": job_id, "wait": 10}, _ctx())
    assert done.ok is False and done.summary == "作业超时"
    assert "超过 1800 秒的时间上限后被终止" in done.content
    assert "part" in done.content and "[执行超时" not in done.content   # the runner's mark, not repeated
    assert board.get(job_id, "u").limit == 1800.0


async def test_check_job_waits_at_most_wait_max_and_follows_a_job_from_any_run(tmp_path):
    """The board outlives the run that started a job: a later run — another
    registry over the same board — collects it, waiting no longer than
    ``wait_max`` however long a wait the model asks for."""
    board = JobBoard()
    await board.submit(_ctx(), "code", "busy", _Sleeper())
    job_id = board.list("u")[0].id
    reg = ToolRegistry()
    register_job_tools(reg, lambda ctx: str(tmp_path), _runner(), board=board, wait_max=0.3)
    assert reg.spec("check_job").timeout == 10.3
    t0 = time.monotonic()
    capped = await reg.dispatch("check_job", {"id": job_id, "wait": 3600}, _ctx())
    assert capped.summary == "作业仍在运行" and 0.25 <= time.monotonic() - t0 < 3
    # a wait that is not a positive number is no wait
    for junk in (float("nan"), -5, 0):
        quick = await reg.dispatch("check_job", {"id": job_id, "wait": junk}, _ctx())
        assert quick.summary == "作业仍在运行"
    # the schema answers the junk it can see
    soon = await reg.dispatch("check_job", {"id": job_id, "wait": "soon"}, _ctx())
    assert soon.ok is False and "参数 wait 应为 number" in soon.content
    assert (await reg.dispatch("list_jobs", {}, _ctx())).ok
    await board.cancel_all()
    late = await reg.dispatch("check_job", {"id": job_id}, _ctx())
    assert late.ok is False and late.summary == "作业已取消"


# --- arguments, categories and what the descriptions promise -------------------


async def test_start_job_wants_exactly_one_source(tmp_path):
    reg, board = _reg(tmp_path)
    none = await reg.dispatch("start_job", {"label": "x"}, _ctx())
    assert none.ok is False and "code、path" in none.content and "command" not in none.content
    both = await reg.dispatch("start_job", {"code": "print(1)", "path": "s.py"}, _ctx())
    assert both.ok is False and "只能提供一个" in both.content and "code 和 path" in both.content
    # the schema says array before the handler has to
    bad_argv = await reg.dispatch("start_job", {"path": "s.py", "argv": "16 0"}, _ctx())
    assert bad_argv.ok is False and "参数 argv 应为 array" in bad_argv.content
    spec = reg.spec("start_job")
    spec.validate = False
    unchecked = await reg.dispatch("start_job", {"path": "s.py", "argv": "16 0"}, _ctx())
    assert unchecked.ok is False and "argv 应是字符串数组" in unchecked.content
    # without a command runner the schema has no command, and the words say so
    unoffered = await reg.dispatch("start_job", {"command": "echo hi"}, _ctx())
    assert unoffered.ok is False and "没有为后台作业启用 shell 命令" in unoffered.content
    unknown = await reg.dispatch("check_job", {"id": "nope"}, _ctx())
    assert unknown.ok is False and unknown.summary == "作业不存在" and "list_jobs" in unknown.content
    assert (await reg.dispatch("cancel_job", {"id": "nope"}, _ctx())).summary == "作业不存在"
    empty = await reg.dispatch("list_jobs", {}, _ctx())
    assert empty.ok and "没有后台作业" in empty.content
    assert board.list("u") == []


def test_categories_and_description(tmp_path, monkeypatch):
    reg = ToolRegistry()
    register_job_tools(reg, lambda ctx: str(tmp_path),
                       CodeRunner(sys.executable, backend="none", timeout=15.0),
                       command_runner=CommandRunner(), job_timeout=900.0)
    assert reg.spec("start_job").category is ToolCategory.WRITE
    assert reg.spec("cancel_job").category is ToolCategory.WRITE
    assert reg.spec("check_job").category is ToolCategory.READ
    assert reg.spec("list_jobs").category is ToolCategory.READ
    assert reg.spec("check_job").timeout == 70.0      # above the longest poll
    assert reg.spec("start_job").timeout is None      # the approver is a human
    # a read-only mode may still follow the jobs it already has
    assert {s["function"]["name"] for s in reg.specs_for_mode("anchored")} == {
        "check_job", "list_jobs"}
    text = reg.spec("start_job").description
    assert "单个作业最多运行 900 秒" in text
    # honest about the backend: a passthrough runner is never "sandboxed"
    assert "没有 bwrap 隔离" in text and "可访问网络" in text and "禁网" not in text
    assert "工作目录是工作区根目录" in text and "undo 无法回滚" in text
    assert "可能超过 run_code 单次时限（15 秒）" in text
    assert "check_job" in text and "list_jobs" in text and "cancel_job" in text
    assert "危险命令" in text and "下载得到的文件" in text
    assert "wait" in reg.spec("check_job").parameters["properties"]
    assert "0–60" in reg.spec("check_job").parameters["properties"]["wait"]["description"]
    # a sandboxed backend is described as one
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/bwrap")
    sandboxed = ToolRegistry()
    register_job_tools(sandboxed, lambda ctx: str(tmp_path), CodeRunner(sys.executable))
    assert "沙箱内，禁网" in sandboxed.spec("start_job").description
    assert "command" not in sandboxed.spec("start_job").parameters["properties"]
    with pytest.raises(ValueError):
        register_job_tools(ToolRegistry(), lambda ctx: str(tmp_path), _runner(), wait_max=0)


# --- end to end: the model starts a job, then checks it by the id it was given --


class _JobModel(FakeTransport):
    """A scripted model: starts a job, then checks it by the id the start
    result named (read from the tool message of the step before), then
    answers with what the job printed."""

    async def complete(self, client, **kw):
        self.calls += 1
        if self.calls == 1:
            return resp(tool_calls=[tc("start_job", {"code": "print(6 * 7)"}, "c1")])
        last = kw["messages"][-1]["content"]
        if self.calls == 2:
            job_id = re.search(r"[0-9a-f]{12}", last).group(0)
            return resp(tool_calls=[tc("check_job", {"id": job_id, "wait": 10}, "c2")])
        return resp("结果是 " + re.search(r"(?<![\w])42(?![\w])", last).group(0))


async def test_end_to_end_through_the_runtime(tmp_path):
    reg, board = _reg(tmp_path)
    transport = _JobModel([])
    sink = Sink()
    agent = AgentRuntime(
        reg, LLMConfig(model="m", base_url="x", api_key="k", transport=transport),
        sinks=[sink], max_steps=5)
    stats = RunStats()
    events = [e async for e in agent.run(
        _ctx(), [{"role": "user", "content": "算一下 6×7"}], reg.specs_for_mode(), stats=stats)]
    assert stats.status == "done" and stats.final_text == "结果是 42"
    assert transport.calls == 3
    results = [e for e in events if e["type"] == EventType.TOOL_RESULT]
    assert [(e["name"], e["ok"]) for e in results] == [("start_job", True), ("check_job", True)]
    assert results[0]["summary"] == "已启动后台作业" and results[1]["summary"] == "作业完成"
    tool_rows = [r for r in sink.records if r["role"] == "tool"]
    assert [r["tool_call_id"] for r in tool_rows] == ["c1", "c2"]
    assert "42" in tool_rows[1]["content"]
    [job] = board.list("u")
    assert job.status == JobStatus.DONE and job.run_id == "r" and job.user_id == "u"
