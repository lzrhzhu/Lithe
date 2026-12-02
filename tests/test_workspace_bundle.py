"""lithe.bundles.workspace: sandboxed file I/O + the read/write/edit/list
tools every agent needs, with file undo reverters. Pinning the sandbox safety
(traversal), the tool round-trips, the file_change UI contract and the undo
reverters — all with no host application and no DB."""
from __future__ import annotations

from pathlib import Path

import pytest

from lithe import Action, AgentContext, ToolRegistry, UndoEngine
from lithe.bundles.workspace import Workspace, register_file_tools


# --- Workspace: sandboxed file I/O ---

def test_safe_path_rejects_traversal(tmp_path):
    ws = Workspace(tmp_path)
    ws.write("a/b.txt", "x")
    assert ws.safe_path("a/b.txt") == (tmp_path / "a" / "b.txt").resolve()
    for evil in ("../escape", "../../etc/passwd", "a/../../escape"):
        with pytest.raises(PermissionError):
            ws.safe_path(evil)


def test_read_write_delete_roundtrip(tmp_path):
    ws = Workspace(tmp_path)
    ws.write("code/x.py", "print(1)")
    assert ws.read("code/x.py") == "print(1)"
    assert ws.exists("code/x.py")
    ws.delete("code/x.py")
    assert not ws.exists("code/x.py")


def test_protected_dirs_not_deletable(tmp_path):
    ws = Workspace(tmp_path, protected_dirs=frozenset({"code"}))
    ws.new_folder("code")
    with pytest.raises(PermissionError):
        ws.delete("code")
    # but a file inside the protected dir is deletable
    ws.write("code/a.py", "1")
    ws.delete("code/a.py")
    assert not ws.exists("code/a.py")


def test_ignored_dirs_cover_venv_git_node_modules(tmp_path):
    """依赖/VCS 目录对工具不可见，也不计入 _count（回归：带 venv 的项目
    工作区曾被 list_files 吐出 3824 项、写入被总量守卫拒绝）。"""
    ws = Workspace(tmp_path, max_files=2)
    for d in ("venv", ".venv", "node_modules", ".git"):
        d_ = tmp_path / d
        d_.mkdir()
        (d_ / "f.py").write_text("x", encoding="utf-8")
    ws.write("real.txt", "x")
    assert {p for p, _ in ws.walk()} == {"real.txt"}
    assert ws._count() == 1


def test_workspace_write_ignores_pre_existing_file_count(tmp_path):
    """Workspace.write 不再看目录总量：大项目里新建/覆盖/undo 恢复都不受
    max_files 影响（限流职责移交工具层，见下）。"""
    ws = Workspace(tmp_path, max_files=1)
    for i in range(5):
        ws.write(f"project{i}.py", "x")     # direct I/O: never refused
    ws.write("project0.py", "overwritten")  # overwrite fine
    assert ws.read("project0.py") == "overwritten"


async def test_write_file_works_in_project_workspace_with_venv(tmp_path):
    ws = Workspace(tmp_path, max_files=3)
    venv = tmp_path / "venv" / "lib"
    venv.mkdir(parents=True)
    for i in range(20):
        (venv / f"m{i}.py").write_text("x", encoding="utf-8")
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    r = await reg.dispatch("write_file",
                           {"path": "projectile.py", "content": "print(1)"}, ctx)
    assert r.ok, r.content


async def test_run_creation_cap_brakes_runaway_loops(tmp_path):
    """max_files 现在限的是“本次运行通过工具新建的文件数”。"""
    ws = Workspace(tmp_path, max_files=2)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    assert (await reg.dispatch("write_file", {"path": "a", "content": "1"}, ctx)).ok
    assert (await reg.dispatch("write_file", {"path": "b", "content": "1"}, ctx)).ok
    cap = await reg.dispatch("write_file", {"path": "c", "content": "1"}, ctx)
    assert cap.ok is False and "上限" in cap.content
    # overwrite of an existing file never counts (no growth)
    assert (await reg.dispatch("write_file", {"path": "a", "content": "2"}, ctx)).ok
    # subagent contexts share the budget (ctx.shared by reference)
    sub = AgentContext(run_id="r", user_id="u", subagent="w", shared=ctx.shared)
    assert (await reg.dispatch("write_file", {"path": "d", "content": "1"}, sub)).ok is False


async def test_undo_restore_not_blocked_by_file_count(tmp_path):
    """undo 的恢复写入不再被总量守卫拒绝（旧守卫的第二个受害者）。"""
    ws = Workspace(tmp_path, max_files=1)
    reg, reverters = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("many1", "x")
    ws.write("many2", "x")                     # total already > max_files
    ws.write("g.txt", "old")
    await reg.dispatch("edit_file",
                       {"path": "g.txt", "old_text": "old", "new_text": "new"}, ctx)
    ws.delete("g.txt")
    report = await UndoEngine(reverters).undo(
        [Action(kind="file_edit", target="g.txt", old_value="old",
                status="applied")], ctx)
    assert report.ok and ws.read("g.txt") == "old"


def test_list_scoped_to_subdirs_and_walk(tmp_path):
    ws = Workspace(tmp_path)
    ws.write("code/a.py", "1")
    ws.write("thesis/intro.md", "2")
    walked = {p for p, _ in ws.walk()}
    assert walked == {"code/a.py", "thesis/intro.md"}
    only_code = {e["path"] for e in ws.list(("code",))}
    assert only_code == {"code", "code/a.py"}   # includes the folder itself


def test_rename(tmp_path):
    ws = Workspace(tmp_path)
    ws.write("old.txt", "x")
    ws.rename("old.txt", "new.txt")
    assert ws.exists("new.txt") and not ws.exists("old.txt")


# --- file tools + undo reverters ---

def _registry_with(ws):
    reg = ToolRegistry()
    reverters = register_file_tools(reg, lambda ctx: ws)
    return reg, reverters


async def test_file_tools_roundtrip_and_ui_contract(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")

    w = await reg.dispatch("write_file", {"path": "code/a.py", "content": "hi"}, ctx)
    assert w.ok and w.ui[0]["action"] == "write" and w.ui[0]["created"] is True
    assert w.ui[0]["old"] is None and w.ui[0]["new"] == "hi"

    r = await reg.dispatch("read_file", {"path": "code/a.py"}, ctx)
    assert r.ok and "hi" in r.content

    e = await reg.dispatch("edit_file",
                           {"path": "code/a.py", "old_text": "hi", "new_text": "hello"}, ctx)
    assert e.ok and ws.read("code/a.py") == "hello"
    assert e.ui[0]["old"] == "hi" and e.ui[0]["new"] == "hello"

    lst = await reg.dispatch("list_files", {"dirs": ["code"]}, ctx)
    assert lst.ok and "code/a.py" in lst.content


async def test_read_file_line_window_pagination(tmp_path):
    """大文件按行分页：offset/limit 读取任意窗口，不再只能读头部。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("long.txt", "\n".join(f"line{i}" for i in range(1, 11)))

    page = await reg.dispatch("read_file",
                              {"path": "long.txt", "offset": 3, "limit": 4}, ctx)
    assert page.ok
    assert "line3" in page.content and "line6" in page.content
    assert "line2" not in page.content and "line7" not in page.content
    assert "3–6 行，共 10 行" in page.content

    tail = await reg.dispatch("read_file", {"path": "long.txt", "offset": 8}, ctx)
    assert "line8" in tail.content and "line10" in tail.content \
        and "line7" not in tail.content

    limit_only = await reg.dispatch("read_file", {"path": "long.txt", "limit": 2}, ctx)
    assert "line1" in limit_only.content and "line3" not in limit_only.content

    beyond = await reg.dispatch("read_file", {"path": "long.txt", "offset": 99}, ctx)
    assert beyond.ok and "超出" in beyond.content

    # 无分页参数：行为与之前完全一致
    whole = await reg.dispatch("read_file", {"path": "long.txt"}, ctx)
    assert "line1" in whole.content and "共 10 行" not in whole.content


async def test_edit_rejects_missing_old_text(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    await reg.dispatch("write_file", {"path": "f", "content": "abc"}, ctx)
    r = await reg.dispatch("edit_file", {"path": "f", "old_text": "zzz", "new_text": "y"}, ctx)
    assert r.ok is False


async def test_edit_ambiguous_old_text_rejected_with_line_hints(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    await reg.dispatch("write_file",
                       {"path": "f.md", "content": "头\n重复段\n中\n重复段\n尾\n重复段"}, ctx)
    r = await reg.dispatch("edit_file",
                           {"path": "f.md", "old_text": "重复段", "new_text": "X"}, ctx)
    assert r.ok is False and "3 次" in r.content and "replace_all" in r.content
    assert "2" in r.content and "4" in r.content   # 行号线索
    assert ws.read("f.md").startswith("头\n重复段"), "多处匹配时不得改动文件"


async def test_edit_replace_all_and_diff(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    await reg.dispatch("write_file",
                       {"path": "f.md", "content": "a\nb\na\na"}, ctx)
    r = await reg.dispatch("edit_file",
                           {"path": "f.md", "old_text": "a", "new_text": "z",
                            "replace_all": True}, ctx)
    assert r.ok and ws.read("f.md") == "z\nb\nz\nz"
    assert "3 处" in r.content and "-a" in r.content and "+z" in r.content
    # 单处替换的结果也带 diff，且 ui 契约不变（旧/新全文供 undo）
    r1 = await reg.dispatch("edit_file",
                            {"path": "f.md", "old_text": "z\nb", "new_text": "y"}, ctx)
    assert r1.ok and r1.ui[0]["old"] == "z\nb\nz\nz" and r1.ui[0]["new"] == "y\nz\nz"


async def test_search_files_regex_dir_and_glob(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("code/a.py", "alpha = 1\nbeta = 2\n")
    ws.write("code/b.py", "gamma\n")
    ws.write("notes/a.txt", "alpha note\n")

    hit = await reg.dispatch("search_files", {"pattern": "alpha"}, ctx)
    assert hit.ok
    assert "code/a.py:1: alpha = 1" in hit.content
    assert "notes/a.txt:1: alpha note" in hit.content
    assert "code/b.py" not in hit.content

    scoped = await reg.dispatch("search_files",
                                {"pattern": "alpha", "dir": "code"}, ctx)
    assert scoped.ok and "notes/" not in scoped.content

    only_py = await reg.dispatch("search_files",
                                 {"pattern": "gamma", "glob": "*.py"}, ctx)
    assert only_py.ok and "code/b.py:1" in only_py.content

    none = await reg.dispatch("search_files", {"pattern": "nothing_here"}, ctx)
    assert none.ok and "未找到匹配" in none.content

    bad = await reg.dispatch("search_files", {"pattern": "a("}, ctx)
    assert bad.ok is False and "正则" in bad.content

    # dir= 指向一个已存在的文件：等价于“只 grep 这个文件”，而不是报
    # “目录不存在”（路径明明存在——那条假错误会把模型逼进改目录的
    # 重试循环）。glob 在单文件模式下被忽略。
    as_file = await reg.dispatch("search_files",
                                 {"pattern": "beta", "dir": "code/a.py",
                                  "glob": "*.md"}, ctx)
    assert as_file.ok and "code/a.py:2: beta = 2" in as_file.content
    assert "alpha" not in as_file.content  # 只搜该文件，不含同文件其它行以外的输出
    assert "notes/" not in as_file.content and "b.py" not in as_file.content

    miss = await reg.dispatch("search_files",
                              {"pattern": "beta", "dir": "code/nope.py"}, ctx)
    assert miss.ok is False and "目录不存在" in miss.content


async def test_search_files_ignore_case_literal_context_limit(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")

    # ignore_case：命中大小写混合文本；缺省仍区分大小写
    ws.write("case.txt", "Hello world\nhello again\nhallo\n")
    ci = await reg.dispatch("search_files",
                            {"pattern": "HELLO", "ignore_case": True}, ctx)
    assert ci.ok and "case.txt:1: Hello world" in ci.content
    assert "case.txt:2: hello again" in ci.content and "2 处匹配" in ci.summary
    cs = await reg.dispatch("search_files", {"pattern": "HELLO"}, ctx)
    assert cs.ok and "未找到匹配" in cs.content

    # literal：元字符按字面匹配，"f(" 这类非法正则也能搜
    ws.write("lit.txt", "xa.b*cy\nplain\n")
    lit = await reg.dispatch("search_files",
                             {"pattern": "a.b*c", "literal": True}, ctx)
    assert lit.ok and "lit.txt:1: xa.b*cy" in lit.content
    raw_paren = await reg.dispatch("search_files",
                                   {"pattern": "f(", "literal": True}, ctx)
    assert raw_paren.ok, "literal 模式不应走正则编译"
    re_bad = await reg.dispatch("search_files", {"pattern": "f("}, ctx)
    assert re_bad.ok is False and "正则" in re_bad.content

    # context=1：邻近命中合并为一个块，非邻接块以 -- 分隔，块外行不出现
    ws.write("blk.txt", "l1\nhit l2\nl3\nl4\nl5\nhit l6\nl7\n")
    withctx = await reg.dispatch("search_files",
                                 {"pattern": "hit", "context": 1}, ctx)
    assert withctx.ok
    for frag in ("blk.txt:1: l1", "blk.txt:2: hit l2", "blk.txt:3: l3",
                 "blk.txt:5: l5", "blk.txt:6: hit l6", "blk.txt:7: l7"):
        assert frag in withctx.content
    assert "blk.txt:4" not in withctx.content
    assert "\n--\n" in withctx.content
    # 相邻命中（2、3 行）合并：无 -- 分隔
    ws.write("near.txt", "x\nm1\nm2\ny\n")
    merged = await reg.dispatch("search_files",
                                {"pattern": "m", "context": 1}, ctx)
    assert merged.ok and "\n--\n" not in merged.content

    # limit：截断并如实提示；负数 limit 拒绝
    ws.write("many.txt", "\n".join(f"term {i}" for i in range(5)) + "\n")
    lim = await reg.dispatch("search_files",
                             {"pattern": "term", "limit": 2}, ctx)
    assert lim.ok and "2 处匹配" in lim.summary
    assert "仅显示前 2 条" in lim.content
    assert "term 2" not in lim.content and "term 3" not in lim.content
    neg = await reg.dispatch("search_files",
                             {"pattern": "term", "limit": -1}, ctx)
    assert neg.ok is False and "limit" in neg.content


async def test_read_file_directory_listing(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("a.txt", "1")
    ws.write("code/b.py", "2")
    ws.new_folder("empty")

    root = await reg.dispatch("read_file", {"path": "."}, ctx)
    assert root.ok
    assert "a.txt" in root.content and "code/" in root.content
    assert "empty/" in root.content and "共 3 项" in root.content

    page = await reg.dispatch("read_file", {"path": ".", "offset": 2, "limit": 1}, ctx)
    assert page.ok and "2: code/" in page.content
    assert "1: a.txt" not in page.content and "第 2–2 项" in page.content

    sub = await reg.dispatch("read_file", {"path": "code"}, ctx)
    assert sub.ok and "b.py" in sub.content

    empty = await reg.dispatch("read_file", {"path": "empty"}, ctx)
    assert empty.ok and "空目录" in empty.content

    beyond = await reg.dispatch("read_file", {"path": ".", "offset": 9}, ctx)
    assert beyond.ok and "超出" in beyond.content


async def test_read_file_refuses_images_docs_binary(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")

    # PNG 魔数：拒绝文本读入（不产生替换字符垃圾），指向图像侧信道
    ws.write_bytes("img.png", b"\x89PNG\r\n\x1a\n" + b"\x00\x10\x20" * 64)
    img = await reg.dispatch("read_file", {"path": "img.png"}, ctx)
    assert img.ok is False and img.summary == "图片文件"
    assert "analyze_image" in img.content
    assert "\ufffd" not in img.content and len(img.content) < 400  # 无 token 浪费

    # PDF 魔数 / 仅扩展名的 OOXML：指向文档侧信道
    ws.write_bytes("doc.pdf", b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n" + b"x" * 64)
    pdf = await reg.dispatch("read_file", {"path": "doc.pdf"}, ctx)
    assert pdf.ok is False and pdf.summary == "文档文件"
    assert "analyze_document" in pdf.content
    ws.write_bytes("sheet.docx", b"PK\x03\x04not-really")
    ext = await reg.dispatch("read_file", {"path": "sheet.docx"}, ctx)
    assert ext.ok is False and ext.summary == "文档文件"

    # 其它二进制：直接拒绝
    ws.write_bytes("f.zip", b"PK\x05\x06" + bytes(range(64)))
    binf = await reg.dispatch("read_file", {"path": "f.zip"}, ctx)
    assert binf.ok is False and binf.summary == "二进制文件"

    # UTF-16 BOM：报编码问题而不是 mojibake
    ws.write_bytes("u16.txt", "ÿþH\x00i\x00".encode("latin-1"))
    u16 = await reg.dispatch("read_file", {"path": "u16.txt"}, ctx)
    assert u16.ok is False and u16.summary == "编码不支持"
    assert "UTF-16" in u16.content

    # 魔数优先于扩展名：文本内容顶着 .png 名字照常读
    ws.write("notes.png", "其实我是文本")
    plain = await reg.dispatch("read_file", {"path": "notes.png"}, ctx)
    assert plain.ok and "其实我是文本" in plain.content


async def test_glob_files_matches_nested_names(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("code/a.py", "1")
    ws.write("deep/nested/b.py", "2")
    ws.write("notes/c.md", "3")

    py = await reg.dispatch("glob_files", {"pattern": "*.py"}, ctx)
    assert py.ok and "code/a.py" in py.content and "deep/nested/b.py" in py.content
    assert "notes/c.md" not in py.content

    scoped = await reg.dispatch("glob_files", {"pattern": "notes/*.md"}, ctx)
    assert scoped.ok and "notes/c.md" in scoped.content and "a.py" not in scoped.content

    none = await reg.dispatch("glob_files", {"pattern": "*.rs"}, ctx)
    assert none.ok and "没有匹配" in none.content


async def test_undo_reverters_reverse_in_order(tmp_path):
    ws = Workspace(tmp_path)
    reg, reverters = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    # forward: create v1, then edit v1->v2
    await reg.dispatch("write_file", {"path": "f.txt", "content": "v1"}, ctx)
    await reg.dispatch("edit_file", {"path": "f.txt", "old_text": "v1", "new_text": "v2"}, ctx)
    assert ws.read("f.txt") == "v2"
    # undo newest-first: actions listed oldest->newest; UndoEngine reverses them
    engine = UndoEngine(reverters)
    report = await engine.undo([
        Action(kind="file_write", target="f.txt", old_value=None, status="applied"),
        Action(kind="file_edit", target="f.txt", old_value="v1", status="applied"),
    ], ctx)
    assert report.reverted == 2 and report.ok is True
    assert not ws.exists("f.txt")   # edit restored v1, then write deleted the file


async def test_file_tools_filtered_by_mode(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    names = {s["function"]["name"] for s in reg.specs_for_mode("autonomous")}
    assert names == {"read_file", "write_file", "edit_file", "list_files",
                     "search_files", "glob_files"}
    # anchored (read-only) mode hides the write tools but keeps the search ones
    anchored = {s["function"]["name"] for s in reg.specs_for_mode("anchored")}
    assert anchored == {"read_file", "list_files", "search_files", "glob_files"}


# --- read_file line-number prefixes ------------------------------------------


async def test_read_file_numbers_every_line(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("n.txt", "alpha\nbeta\n")

    whole = await reg.dispatch("read_file", {"path": "n.txt"}, ctx)
    assert whole.ok
    assert whole.content.splitlines() == ["1: alpha", "2: beta"]

    page = await reg.dispatch("read_file",
                              {"path": "n.txt", "offset": 2, "limit": 1}, ctx)
    assert page.ok and page.content.splitlines()[0] == "2: beta"


# --- edit_file: identical guard + strict exact matching -----------------------
#
# Kilo-style semantics: edit_file matches old_text EXACTLY — character for
# character, whitespace and indentation included. A miss is a hard error
# that teaches the exactness discipline and shows the nearest real block
# (read-only diagnostics); it never fuzzy-guesses a replacement location.
# The one thing it undoes rather than tolerates is read_file's own "N: "
# prefix on every line (strip_line_numbers): the tool's decoration, not a
# divergence in the file's content. The tolerant whole-line ladder still
# lives in apply_patch, which anchors edits with @@ context lines instead
# of a bare old/new pair.


async def test_file_tool_summaries_carry_line_delta(tmp_path):
    """write_file/edit_file summaries carry coding-agent style +N -M counts."""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")

    w = await reg.dispatch("write_file", {"path": "f.py", "content": "a\nb\n"}, ctx)
    assert w.ok and w.summary == "写入 f.py（+2 行，新建）"
    assert w.ui[0]["added"] == 2 and w.ui[0]["removed"] == 0

    e = await reg.dispatch("edit_file",
                           {"path": "f.py", "old_text": "b", "new_text": "c\nd"}, ctx)
    assert e.ok and e.summary == "编辑 f.py（+2 -1 行）"
    assert e.ui[0]["added"] == 2 and e.ui[0]["removed"] == 1

    same = await reg.dispatch("write_file", {"path": "f.py", "content": "a\nc\nd\n"}, ctx)
    assert same.ok and same.summary == "写入 f.py"  # identical rewrite: no delta note


async def test_edit_identical_old_new_rejected(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f", "abc")
    r = await reg.dispatch("edit_file",
                           {"path": "f", "old_text": "abc", "new_text": "abc"}, ctx)
    assert r.ok is False and "相同" in r.content


async def test_edit_strict_trailing_whitespace_rejected(tmp_path):
    """Whitespace divergence is a hard miss: the fuzzy ladder that silently
    tolerated it could anchor the wrong span; the model re-edits with the
    exact bytes after seeing the real content."""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f.py", "x = 1\ny = 2\n")
    r = await reg.dispatch("edit_file",
                           {"path": "f.py", "old_text": "x = 1   ",
                            "new_text": "x = 10"}, ctx)
    assert r.ok is False and "未找到 old_text" in r.content
    assert "行尾空格" in r.content
    assert ws.read("f.py") == "x = 1\ny = 2\n"          # untouched
    ok = await reg.dispatch("edit_file",
                            {"path": "f.py", "old_text": "x = 1",
                             "new_text": "x = 10"}, ctx)
    assert ok.ok, ok.content
    assert ws.read("f.py") == "x = 10\ny = 2\n"


async def test_edit_strict_over_indented_old_text_rejected(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f.py", "def a():\n    return 1\n")
    r = await reg.dispatch("edit_file",
                           {"path": "f.py", "old_text": "        return 1",
                            "new_text": "    return 2"}, ctx)
    assert r.ok is False and "缩进" in r.content
    assert ws.read("f.py") == "def a():\n    return 1\n"
    ok = await reg.dispatch("edit_file",
                            {"path": "f.py", "old_text": "    return 1",
                             "new_text": "    return 2"}, ctx)
    assert ok.ok and ws.read("f.py") == "def a():\n    return 2\n"


async def test_edit_strict_unicode_punctuation_rejected(tmp_path):
    """半角/全角标点差异不再被静默容忍——精确匹配要求逐字符一致。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f.md", "结果 – 完成\n")
    r = await reg.dispatch("edit_file",
                           {"path": "f.md", "old_text": "结果 - 完成",
                            "new_text": "done"}, ctx)
    assert r.ok is False and "全角" in r.content
    assert ws.read("f.md") == "结果 – 完成\n"
    ok = await reg.dispatch("edit_file",
                            {"path": "f.md", "old_text": "结果 – 完成",
                             "new_text": "done"}, ctx)
    assert ok.ok and ws.read("f.md") == "done\n"


async def test_edit_undoes_copied_line_number_prefix(tmp_path):
    """old_text 照抄 read_file 的行号前缀时：前缀是工具自己的装饰而非文件内容，
    去掉后仍按真实内容精确匹配——定位靠的是精确命中，不是模糊猜测。结果里
    说明已去前缀。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f.txt", "keep\nchange me\n")
    r = await reg.dispatch("edit_file",
                           {"path": "f.txt", "old_text": "2: change me",
                            "new_text": "changed"}, ctx)
    assert r.ok, r.content
    assert ws.read("f.txt") == "keep\nchanged\n"
    assert "行号前缀" in r.content
    # 多行：只去 "N: "，原缩进保留；空行丢了编号也认
    ws.write("g.py", "def a():\n    return 1\n\ndef b():\n    pass\n")
    r = await reg.dispatch("edit_file",
                           {"path": "g.py",
                            "old_text": "1: def a():\n2:     return 1\n\n4: def b():",
                            "new_text": "X"}, ctx)
    assert r.ok, r.content
    assert ws.read("g.py") == "X\n    pass\n"


async def test_edit_line_number_lookalike_keeps_the_strict_path(tmp_path):
    """缩进的 "1: x"（代码里的字面量）、不连续的编号都不是 read_file 的装饰：
    照旧精确匹配、零命中报错；去前缀后多处命中也照旧按多处处理，不猜位置。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("n.txt", "alpha\nbeta\n")
    r = await reg.dispatch("edit_file",
                           {"path": "n.txt",
                            "old_text": "    1: alpha\n    2: beta",
                            "new_text": "x"}, ctx)
    assert r.ok is False and ws.read("n.txt") == "alpha\nbeta\n"
    r = await reg.dispatch("edit_file",
                           {"path": "n.txt", "old_text": "1: alpha\n5: beta",
                            "new_text": "x"}, ctx)
    assert r.ok is False and ws.read("n.txt") == "alpha\nbeta\n"
    ws.write("m.txt", "a\nb\na\n")
    r = await reg.dispatch("edit_file",
                           {"path": "m.txt", "old_text": "1: a", "new_text": "z"}, ctx)
    assert r.ok is False and r.summary == "匹配多处"
    assert ws.read("m.txt") == "a\nb\na\n"


# --- listing bounds: never cut through the middle of a sorted tree ------------


async def test_list_files_is_bounded_with_a_hint(tmp_path):
    """list_files 有上限：超出时在边界处截断并说明总数与缩小范围的办法，
    而不是让内核的保首尾截断把排序树中间的目录整段吞掉。"""
    from lithe.bundles.workspace import _LIST_MAX_ENTRIES

    ws = Workspace(tmp_path)
    for i in range(_LIST_MAX_ENTRIES + 5):
        ws.write(f"d{i % 7}/f{i:04d}.txt", "x")
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    total = _LIST_MAX_ENTRIES + 5 + 7  # the files plus their seven directories

    r = await reg.dispatch("list_files", {}, ctx)
    assert r.ok
    lines = [line for line in r.content.splitlines() if line.startswith("- [")]
    assert len(lines) == _LIST_MAX_ENTRIES  # the seven directories sort before their files
    assert r.content.count("- [f]") == _LIST_MAX_ENTRIES - 7
    assert f"共 {total} 项" in r.content
    assert "dirs" in r.content and "glob_files" in r.content

    narrow = await reg.dispatch("list_files", {"dirs": ["d0"]}, ctx)
    assert narrow.ok and "仅显示前" not in narrow.content


async def test_read_file_on_a_big_directory_is_paged_by_default(tmp_path):
    """目录读取没有 limit 时也有默认页大小：条目再多也分页，并说明怎样续读。"""
    from lithe.bundles.workspace import _DIR_PAGE

    ws = Workspace(tmp_path)
    for i in range(_DIR_PAGE + 3):
        ws.write(f"big/f{i:04d}.txt", "x")
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")

    first = await reg.dispatch("read_file", {"path": "big"}, ctx)
    assert first.ok
    assert f"第 1–{_DIR_PAGE} 项，共 {_DIR_PAGE + 3} 项" in first.content
    assert f"继续读用 offset={_DIR_PAGE + 1}" in first.content
    assert "f0499.txt" in first.content and "f0500.txt" not in first.content
    rest = await reg.dispatch("read_file", {"path": "big", "offset": _DIR_PAGE + 1}, ctx)
    assert rest.ok and "f0500.txt" in rest.content and "f0502.txt" in rest.content


async def test_read_file_truncates_at_a_line_boundary_and_says_how_to_continue(tmp_path):
    """超过单次读取上限时在行边界截断（半行会被当成整行去构造 old_text），
    并告诉模型显示到第几行、怎样续读。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("n.txt", "\n".join(f"{i:04d} " + "x" * 90 for i in range(400)) + "\n")

    r = await reg.dispatch("read_file", {"path": "n.txt"}, ctx)
    assert r.ok
    body, sep, note = r.content.partition("\n\n（已截断")
    assert sep, "400 lines of ~100 chars exceed the per-read cap"
    shown = body.splitlines()
    assert len(shown) < 400 and all(s.endswith("x") for s in shown)  # whole lines only
    assert f"只显示第 1–{len(shown)} 行" in note and "共 400 行" in note
    assert f"继续读用 offset={len(shown) + 1}" in note

    rest = await reg.dispatch("read_file", {"path": "n.txt", "offset": len(shown) + 1}, ctx)
    assert rest.ok
    assert rest.content.splitlines()[0].startswith(f"{len(shown) + 1}: ")


async def test_edit_strict_whitespace_divergence_is_zero_hit_not_multi(tmp_path):
    """带尾随空格的重复段：精确计数为 0（不再是模糊多处命中）；剥掉差异后
    用 replace_all 显式解决歧义。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f.md", "头\n重复段\n中\n重复段\n")
    r = await reg.dispatch("edit_file",
                           {"path": "f.md", "old_text": "重复段 ",
                            "new_text": "X"}, ctx)
    assert r.ok is False and "未找到 old_text" in r.content
    assert ws.read("f.md") == "头\n重复段\n中\n重复段\n"
    r2 = await reg.dispatch("edit_file",
                            {"path": "f.md", "old_text": "重复段",
                             "new_text": "X", "replace_all": True}, ctx)
    assert r2.ok and ws.read("f.md") == "头\nX\n中\nX\n"


async def test_edit_strict_backslash_double_escaping_rejected(tmp_path):
    """JSON 双重转义的 LaTeX 定界符（\\\\( vs \\(）不再折叠命中——必须按
    文件里的实际转义层数构造 old_text。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f.md", "常用 \\(p:q\\) 表示频率比\n")
    r = await reg.dispatch(
        "edit_file",
        {"path": "f.md", "old_text": "常用 \\\\(p:q\\\\) 表示频率比",
         "new_text": "共振"}, ctx)
    assert r.ok is False and "转义" in r.content
    assert ws.read("f.md") == "常用 \\(p:q\\) 表示频率比\n"
    ok = await reg.dispatch(
        "edit_file",
        {"path": "f.md", "old_text": "常用 \\(p:q\\) 表示频率比",
         "new_text": "共振"}, ctx)
    assert ok.ok, ok.content
    assert ws.read("f.md") == "共振\n"


async def test_edit_zero_hit_shows_nearest_block_hint(tmp_path):
    """零命中时报错展示最相似的实际块（带 read_file 风格行号），模型可照抄
    实际内容重试——真实事故里 docstring 尾部记错曾导致连续 5 次失败。
    诊断是只读的：绝不用猜测的跨度做替换。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    actual = ('async def undo(cfg):\n'
              '    """Revert a run\'s mutations; returns how many actions'
              ' were reverted."""\n'
              '    reg = build_registry(cfg)\n')
    ws.write("agent.py", actual)
    # 模型凭记忆重构：首行一致、docstring 尾部不同
    r = await reg.dispatch(
        "edit_file",
        {"path": "agent.py",
         "old_text": ('async def undo(cfg):\n'
                      '    """Revert a run\'s mutations; returns the'
                      ' reverted count."""\n'
                      '    reg = build_registry(cfg)\n'),
         "new_text": "X"}, ctx)
    assert r.ok is False
    assert "未找到 old_text" in r.content
    assert "最接近的候选" in r.content
    assert "how many actions were reverted" in r.content  # 实际内容被展示
    assert "2: " in r.content  # read_file 风格行号，便于照抄去前缀重试
    assert "read_file" in r.content
    assert ws.read("agent.py") == actual  # 未改动


async def test_edit_zero_hit_without_similar_line_advises_re_read(tmp_path):
    """完全无相似内容时不展示候选，只引导重新 read_file。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f.txt", "alpha\nbeta\n")
    r = await reg.dispatch(
        "edit_file", {"path": "f.txt", "old_text": "zzz qqq",
                      "new_text": "x"}, ctx)
    assert r.ok is False
    assert "未找到 old_text" in r.content and "read_file" in r.content
    assert "最接近的候选" not in r.content


# --- stale-content guard (optimistic concurrency) -----------------------------


async def test_write_file_refuses_stale_snapshot_then_re_read(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    await reg.dispatch("write_file", {"path": "f", "content": "v1"}, ctx)
    await reg.dispatch("read_file", {"path": "f"}, ctx)
    ws.write("f", "externally changed")          # out-of-band mutation

    stale = await reg.dispatch("write_file", {"path": "f", "content": "v2"}, ctx)
    assert stale.ok is False and "重新 read_file" in stale.content
    assert ws.read("f") == "externally changed"  # not clobbered

    await reg.dispatch("read_file", {"path": "f"}, ctx)
    ok = await reg.dispatch("write_file", {"path": "f", "content": "v2"}, ctx)
    assert ok.ok and ws.read("f") == "v2"


async def test_edit_file_refuses_stale_snapshot(tmp_path):
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    ws.write("f", "old line\n")
    await reg.dispatch("read_file", {"path": "f"}, ctx)
    ws.write("f", "rewritten elsewhere\n")

    r = await reg.dispatch("edit_file",
                           {"path": "f", "old_text": "old line",
                            "new_text": "new line"}, ctx)
    assert r.ok is False and "重新 read_file" in r.content


async def test_successful_writes_refresh_snapshot_no_false_alarm(tmp_path):
    """Chained write→edit→edit on one context must never trip the guard."""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    ctx = AgentContext(run_id="r", user_id="u")
    await reg.dispatch("write_file", {"path": "f", "content": "a\n"}, ctx)
    await reg.dispatch("read_file", {"path": "f"}, ctx)
    e1 = await reg.dispatch("edit_file",
                            {"path": "f", "old_text": "a", "new_text": "b"}, ctx)
    e2 = await reg.dispatch("edit_file",
                            {"path": "f", "old_text": "b", "new_text": "c"}, ctx)
    w = await reg.dispatch("write_file", {"path": "f", "content": "d"}, ctx)
    assert e1.ok and e2.ok and w.ok
    assert ws.read("f") == "d"


async def test_stale_guard_spans_subagent_contexts(tmp_path):
    """陈旧检查按 ctx.shared 共享：编排者读过、外部改动的文件，一个共享
    shared 的子代理 ctx 写它同样被拒（否则并行子代理可互相覆盖）。"""
    ws = Workspace(tmp_path)
    reg, _ = _registry_with(ws)
    parent = AgentContext(run_id="r", user_id="u")
    sub = AgentContext(run_id="r", user_id="u", subagent="w",
                       shared=parent.shared)   # 引用同一 map

    await reg.dispatch("write_file", {"path": "f", "content": "v1"}, parent)
    await reg.dispatch("read_file", {"path": "f"}, parent)
    ws.write("f", "externally changed")          # out-of-band mutation

    r = await reg.dispatch("write_file", {"path": "f", "content": "v2"}, sub)
    assert r.ok is False and "重新 read_file" in r.content
    assert ws.read("f") == "externally changed"  # not clobbered


# --- symlink containment: the walk family must never leave the root ------

async def test_walk_and_search_skip_symlinks(tmp_path):
    """模型代码可在沙箱内种符号链接指向宿主文件（run_code 把工作区以读写
    bind 进去）；walk/search/glob/list 不得跟随，否则绕过 safe_path 读宿主
    内容。"""
    import os

    root = tmp_path / "ws"
    root.mkdir()
    (root / "note.txt").write_text("inside secret", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("HOST SECRET should-not-leak", encoding="utf-8")
    try:
        os.symlink(outside, root / "leak.txt")
        os.symlink(tmp_path / "nope-missing", root / "dangling")
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            import pytest

            pytest.skip("creating symlinks requires Windows Developer Mode or privileges")
        raise

    ws = Workspace(root)
    walked = [rel for rel, _p in ws.walk()]
    assert "leak.txt" not in walked and "dangling" not in walked
    assert "note.txt" in walked

    # list_files marks symlinks opaque instead of following
    entries = {e["path"]: e["type"] for e in ws.list()}
    assert entries["leak.txt"] == "symlink"

    reg = ToolRegistry()
    register_file_tools(reg, lambda ctx: ws)
    ctx = AgentContext(run_id="r", user_id="u")

    res = await reg.dispatch("search_files", {"pattern": "HOST SECRET"}, ctx)
    assert res.ok and "should-not-leak" not in res.content

    res = await reg.dispatch("glob_files", {"pattern": "leak*"}, ctx)
    assert res.ok and "leak.txt" not in res.content

    # direct read of a symlinked path is still refused by safe_path
    res = await reg.dispatch("read_file", {"path": "leak.txt"}, ctx)
    assert res.ok is False


def _ctx():
    return AgentContext(run_id="r", user_id="u")


# --------------------------------------------------------------------------- #
# workspace: edit_file trailing blanks / search hardening / list subdirs
# --------------------------------------------------------------------------- #

def _ws_reg(tmp_path):
    from lithe.bundles.workspace import Workspace, register_file_tools
    ws = Workspace(tmp_path)
    reg = ToolRegistry()
    register_file_tools(reg, lambda ctx: ws)
    return ws, reg


async def test_edit_file_strict_trailing_blank_alignment(tmp_path):
    """严格匹配下，行尾空白使精确子串 "a\n" 无法命中——硬错误而非模糊对齐；
    按实际内容（含行尾空白）重试后精确落地，也不会多插空行。"""
    ws, reg = _ws_reg(tmp_path)
    ws.write("f.txt", "a  \nb\n")  # 行尾空白使精确子串 "a\n" 无法命中
    res = await reg.dispatch("edit_file", {
        "path": "f.txt", "old_text": "a\n", "new_text": "X\n"}, _ctx())
    assert res.ok is False and "未找到 old_text" in res.content
    assert ws.read("f.txt") == "a  \nb\n"
    exact = await reg.dispatch("edit_file", {
        "path": "f.txt", "old_text": "a  \n", "new_text": "X\n"}, _ctx())
    assert exact.ok, exact.content
    assert ws.read("f.txt") == "X\nb\n"


async def test_search_files_skips_overlong_lines(tmp_path):
    ws, reg = _ws_reg(tmp_path)
    ws.write("big.txt", "needle" + "x" * 20000 + "\n")  # needle 在超长行上
    ws.write("small.txt", "needle here\n")
    res = await reg.dispatch("search_files", {"pattern": "needle"}, _ctx())
    assert res.ok
    assert "small.txt:1" in res.content
    assert "big.txt:1" not in res.content, "超长行必须跳过"
    assert "超长行" in res.content


def test_search_files_has_timeout_spec(tmp_path):
    _, reg = _ws_reg(tmp_path)
    assert reg.spec("search_files").timeout == 30.0


def test_workspace_list_subdirs_go_through_guard(tmp_path):
    from lithe.bundles.workspace import Workspace
    ws = Workspace(tmp_path)
    outside = tmp_path.parent / "outside-target"
    outside.mkdir(exist_ok=True)
    with pytest.raises(PermissionError):
        ws.list(("../outside-target",))


# --------------------------------------------------------------------------- #
# containment round: junctions, root-relative ignore, byte-faithful I/O,
# denied paths
# --------------------------------------------------------------------------- #

def _make_junction(link: Path, target: Path) -> bool:
    """``mklink /J`` needs no privilege; False where it is unavailable."""
    import os
    import subprocess

    if os.name != "nt":
        return False
    proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True)
    return proc.returncode == 0


async def test_walk_and_search_skip_junctions(tmp_path):
    """Windows junctions are not symlinks (``is_symlink()`` is False) yet
    ``resolve()`` follows them, so an ``is_symlink``-only walk read host
    directories through one — while the direct read was refused."""
    import os

    root = tmp_path / "ws"
    root.mkdir()
    (root / "note.txt").write_text("inside", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "host_secret.txt").write_text(
        "HOST SECRET should-not-leak", encoding="utf-8")
    link = root / "jdir"
    if not _make_junction(link, outside):
        pytest.skip("directory junctions are a Windows feature")
    try:
        assert not link.is_symlink()  # the trap this test pins
        ws = Workspace(root)
        assert [rel for rel, _p in ws.walk()] == ["note.txt"]
        entries = {e["path"]: e["type"] for e in ws.list()}
        assert entries["jdir"] == "symlink" and "jdir/host_secret.txt" not in entries

        reg = ToolRegistry()
        register_file_tools(reg, lambda ctx: ws)
        ctx = AgentContext(run_id="r", user_id="u")
        res = await reg.dispatch("search_files", {"pattern": "HOST SECRET"}, ctx)
        assert res.ok and "should-not-leak" not in res.content
        res = await reg.dispatch("glob_files", {"pattern": "jdir/*"}, ctx)
        assert res.ok and "host_secret" not in res.content
    finally:
        os.rmdir(link)  # remove the link itself, never its target


def test_ignored_names_are_relative_to_the_root(tmp_path):
    """回归：ignore 过滤曾匹配绝对路径的全部部分，工作区只要位于名为
    venv/ 或 .git/ 的目录之下，walk/list/_count 就全是空的。"""
    root = tmp_path / "venv" / "data"
    root.mkdir(parents=True)
    ws = Workspace(root)
    ws.write("a.txt", "x")
    ws.write("node_modules/pkg/index.js", "y")
    assert [rel for rel, _p in ws.walk()] == ["a.txt"]
    assert [e["path"] for e in ws.list()] == ["a.txt"]
    assert ws._count() == 1


def test_io_preserves_line_endings(tmp_path):
    """Byte-faithful I/O: a CRLF file stays CRLF and an LF file stays LF
    through write/edit/undo, on every OS (write_text(newline=None) used to
    rewrite the whole file to os.linesep on every edit)."""
    import os

    ws = Workspace(tmp_path)
    (tmp_path / "crlf.txt").write_bytes(b"a\r\nb\r\n")
    (tmp_path / "lf.txt").write_bytes(b"a\nb\n")
    assert ws.read("crlf.txt") == "a\nb\n" == ws.read("lf.txt")  # logical form

    ws.write("crlf.txt", "a\nc\n")
    ws.write("lf.txt", "a\nc\n")
    assert (tmp_path / "crlf.txt").read_bytes() == b"a\r\nc\r\n"
    assert (tmp_path / "lf.txt").read_bytes() == b"a\nc\n"
    # a brand-new file takes the platform default, exactly as before
    ws.write("new.txt", "x\n")
    assert (tmp_path / "new.txt").read_bytes() == b"x" + os.linesep.encode()


async def test_edit_and_undo_keep_the_files_line_ending(tmp_path):
    ws = Workspace(tmp_path)
    reg, reverters = _registry_with(ws)
    (tmp_path / "doc.md").write_bytes(b"# Title\r\n\r\nbody\r\n")
    res = await reg.dispatch("edit_file", {
        "path": "doc.md", "old_text": "body", "new_text": "BODY"}, _ctx())
    assert res.ok, res.content
    assert (tmp_path / "doc.md").read_bytes() == b"# Title\r\n\r\nBODY\r\n"
    # undo restores the exact bytes (the reverter goes through the same write)
    report = await UndoEngine(reverters).undo([
        Action(kind="file_edit", target="doc.md",
               old_value="# Title\n\nbody\n", status="applied")], _ctx())
    assert report.reverted == 1
    assert (tmp_path / "doc.md").read_bytes() == b"# Title\r\n\r\nbody\r\n"


async def test_non_utf8_files_are_refused_not_corrupted(tmp_path):
    """A GBK file used to read as replacement characters and the next write
    made that permanent (undo restored the mojibake too)."""
    raw = "中文内容\nsecond line\n".encode("gbk")
    (tmp_path / "gbk.txt").write_bytes(raw)
    ws, reg = _ws_reg(tmp_path)
    ctx = _ctx()
    res = await reg.dispatch("read_file", {"path": "gbk.txt"}, ctx)
    assert res.ok is False and res.summary == "编码不支持"
    assert "utf-8" in res.content.lower() or "utf" in res.content.lower()
    res = await reg.dispatch("edit_file", {
        "path": "gbk.txt", "old_text": "x", "new_text": "y"}, ctx)
    assert res.ok is False and res.summary == "编码不支持"
    res = await reg.dispatch("write_file", {"path": "gbk.txt", "content": "new"}, ctx)
    assert res.ok is False and res.summary == "编码不支持"
    assert (tmp_path / "gbk.txt").read_bytes() == raw  # untouched


async def test_sensitive_paths_are_denied_by_default(tmp_path):
    """.git/config (remote URLs with tokens), .env and key files were hidden
    from listings only — read_file/search_files reached them. They are now
    refused for every tool, read or write, unless the host opts out."""
    ws, reg = _ws_reg(tmp_path)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(
        "[remote] url = https://user:TOKEN@host/repo.git", encoding="utf-8")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-secret", encoding="utf-8")
    (tmp_path / ".env.example").write_text("OPENAI_API_KEY=", encoding="utf-8")
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / "server.pem").write_text("KEY", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("fine", encoding="utf-8")
    ctx = _ctx()
    for rel in (".git/config", ".env", "certs/server.pem"):
        res = await reg.dispatch("read_file", {"path": rel}, ctx)
        assert res.ok is False and res.summary == "非法路径", rel
        with pytest.raises(PermissionError):
            ws.safe_path(rel)
    for rel in (".env", ".git/hooks/x", "certs/server.pem"):
        res = await reg.dispatch("write_file", {"path": rel, "content": "x"}, ctx)
        assert res.ok is False and res.summary == "非法路径", rel
    # templates and ordinary files stay reachable; search sees nothing secret
    res = await reg.dispatch("read_file", {"path": ".env.example"}, ctx)
    assert res.ok, res.content
    res = await reg.dispatch("search_files", {"pattern": "TOKEN|sk-secret|^KEY$"}, ctx)
    assert res.ok and "TOKEN" not in res.content and "sk-secret" not in res.content
    assert "server.pem" not in res.content and ".env:" not in res.content
    res = await reg.dispatch("glob_files", {"pattern": "*.pem"}, ctx)
    assert res.ok and "server.pem" not in res.content
    # the host decides: an explicit empty set restores the old behavior
    open_ws = Workspace(tmp_path, deny=frozenset())
    assert "TOKEN" in open_ws.read(".git/config")
    default_ws = Workspace(tmp_path)
    assert not default_ws.is_denied(".env.example") and default_ws.is_denied("a/.env")
    assert default_ws.is_denied("x/id_ed25519") and not default_ws.is_denied("x/ENV")


def test_deny_check_runs_on_the_typed_components_too(tmp_path):
    """For a path that does not exist yet ``resolve()`` keeps the string as
    typed, so the deny check must not depend on what the filesystem says."""
    ws = Workspace(tmp_path)
    for rel in ("docs/../.env", "x/.git/config", "newdir/id_rsa"):
        with pytest.raises(PermissionError):
            ws.safe_path(rel)
    # `..` that stays inside the root is still an ordinary component
    (tmp_path / "a").mkdir()
    assert ws.safe_path("a/../notes.txt") == (tmp_path / "notes.txt").resolve()


def test_windows_component_spellings_cannot_create_denied_paths(tmp_path):
    """Win32 drops a trailing dot or space from every component and treats
    ``::$DATA`` as the file itself: ``.git./hooks/pre-commit`` lands under
    ``.git`` and ``.env::$DATA`` is ``.env`` — each used to be created on
    demand by a workspace whose deny list forbids the real name."""
    import os

    if os.name != "nt":
        pytest.skip("Win32 path rewriting")
    ws = Workspace(tmp_path)
    for rel in (".git./hooks/pre-commit", ".ssh./authorized_keys",
                ".env::$DATA", ".env:stream"):
        with pytest.raises(PermissionError):
            ws.write(rel, "x")
    for name in (".env", ".git", ".ssh"):
        assert not (tmp_path / name).exists(), name


# -- search_files: the pattern is model-supplied, so the scan must be bounded --


async def test_search_refuses_exponential_patterns(tmp_path):
    """``(a+)+$`` against one line of ``a`` never returns, and a single re
    call cannot be interrupted — no line cap or time budget reaches it."""
    ws, reg = _ws_reg(tmp_path)
    (tmp_path / "a.txt").write_text("aaaa\n", encoding="utf-8")
    ctx = _ctx()
    for pattern in ("(a+)+$", r"(\w+\.)*\d+", "(a|a)+b", "(a|ab)+c", "(a|)+b"):
        res = await reg.dispatch("search_files", {"pattern": pattern}, ctx)
        assert res.ok is False and res.summary == "正则过于复杂", pattern
    # bounded repetitions and plain alternations are ordinary patterns
    for pattern in (r"(?:\d{1,3}\.){3}\d{1,3}", "(abc|abd)+x", r"^(#+)\s+",
                    r"\d{4}-\d{2}", "(a+)?b"):
        res = await reg.dispatch("search_files", {"pattern": pattern}, ctx)
        assert res.ok is True, (pattern, res.content)
    # a literal search never goes through the regex engine at all
    res = await reg.dispatch("search_files", {"pattern": "(a+)+$", "literal": True}, ctx)
    assert res.ok is True


async def test_search_skips_lines_past_the_cap_and_says_so(tmp_path):
    ws, reg = _ws_reg(tmp_path)
    long_line = "x" * 2500 + " needle " + "y" * 500
    (tmp_path / "big.txt").write_text(f"{long_line}\nhas needle here\n", encoding="utf-8")
    res = await reg.dispatch("search_files", {"pattern": "needle"}, _ctx())
    assert res.ok and "big.txt:2: has needle here" in res.content
    assert "big.txt:1:" not in res.content
    assert "超长行" in res.content


async def test_search_time_budget_is_checked_per_file(tmp_path, monkeypatch):
    """A workspace of small files never reaches a per-N-lines check, so an
    exhausted budget used to go unnoticed until the tool timeout."""
    from lithe.bundles import workspace

    ws, reg = _ws_reg(tmp_path)
    for i in range(40):
        (tmp_path / f"f{i:02d}.txt").write_text("needle\n" * 10, encoding="utf-8")
    monkeypatch.setattr(workspace, "_SEARCH_TIME_BUDGET", 0.0)
    res = await reg.dispatch("search_files", {"pattern": "needle"}, _ctx())
    assert res.ok and res.summary == "未扫完"
    assert "时间上限" in res.content


def test_tree_does_not_descend_into_symlinked_dirs(tmp_path):
    import os

    root = tmp_path / "ws"
    root.mkdir()
    (root / "inside.txt").write_text("in", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "leak.txt").write_text("out", encoding="utf-8")
    try:
        os.symlink(outside, root / "linkdir")
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("creating symlinks requires Windows Developer Mode or privileges")
        raise
    ws = Workspace(root)
    assert [rel for rel, _p in ws.walk()] == ["inside.txt"]
    assert {e["path"]: e["type"] for e in ws.list()}["linkdir"] == "symlink"
    assert ws._count() == 2  # inside.txt + the opaque link entry itself
