"""Workspace bundle: a sandboxed file root + the read/write/edit/list tools
every agent needs, with file undo reverters. Directory layout and persistence
stay with the host — this bundle only knows "a root path + safe file I/O".

This is an OPTIONAL capability bundle, not part of the zero-I/O core engine.
A host opts in by giving a ``workspace_for(ctx) -> Workspace`` callable (it
decides where each user's root is) and calling :func:`register_file_tools`.

The tools emit ``file_change`` UI events (old/new/created) so a host
:class:`~lithe.events.EventSink` can record undo actions; the bundle also
returns the matching reverters (keyed by mutation *kind*, not tool name) for the
host's :class:`~lithe.actions.UndoEngine`. The bundle itself stores nothing.
"""
from __future__ import annotations

import asyncio
import difflib
import fnmatch
import functools
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable, Iterator

from lithe.context import AgentContext
from lithe.bundles._revisions import (  # noqa: F401 — re-exported for callers
    _apply_revision, _check_fresh, _check_run_growth, _note_created,
    _record_revision, _stat, _ws_write_lock,
)
from lithe.bundles._textmatch import nearest_block, strip_line_numbers
from lithe.tools import ToolCategory, ToolRegistry, ToolResult, ToolSpec

_DEFAULT_IGNORED = frozenset({
    ".DS_Store", "__pycache__", ".ipynb_checkpoints", ".pytest_cache",
    ".venv", "venv", "node_modules", ".git", ".hg", ".svn", ".tox",
    ".mypy_cache", ".ruff_cache",
})

# Sensitive locations every bundled tool refuses to READ or WRITE unless the
# host narrows the set. ``ignored`` above is cosmetic — it hides names from
# listings only, and read_file/search_files reached them anyway: a workspace
# holding a repo exposed ``.git/config`` (remote URLs with embedded tokens)
# and a dotenv exposed every API key in it to the model. Patterns are
# fnmatch-ed (case-insensitively) against EACH path component, so they match
# at any depth (a nested repo's ``.git`` too); a component in ``allow`` is
# never denied (``.env.example`` is a template, not a secret).
_DEFAULT_DENY = frozenset({
    ".git", ".hg", ".svn",                       # VCS internals
    ".ssh", ".gnupg", ".aws", ".netrc",          # credential stores
    ".env", ".env.*",                            # dotenv secrets
    "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx",  # keys / certificates
    "id_rsa*", "id_ed25519*", "id_ecdsa*",       # SSH private keys
})
_DEFAULT_DENY_ALLOW = frozenset({
    ".env.example", ".env.sample", ".env.template", ".env.dist",
})


@functools.lru_cache(maxsize=16)
def _deny_tables(deny: frozenset[str]) -> tuple[frozenset[str], tuple[str, ...]]:
    """Split a deny set into literal (set lookup) and wildcard (fnmatch)
    names so the per-file check on a big tree stays cheap."""
    exact: set[str] = set()
    globs: list[str] = []
    for pat in deny:
        low = pat.casefold()
        if any(ch in low for ch in "*?["):
            globs.append(low)
        else:
            exact.add(low)
    return frozenset(exact), tuple(globs)

# Windows junctions (mount-point reparse points): ``is_symlink()`` is False
# for them on every Python version, yet ``resolve()`` follows them like a
# symlink — so a walk that only checks ``is_symlink()`` descends into host
# directories (``mklink /J`` needs no privilege at all).
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
# How much of an existing file to look at when picking its line terminator.
_EOL_SNIFF_BYTES = 65536


def _is_junction(entry) -> bool:
    """Is *entry* (a ``os.DirEntry`` or a path) a Windows junction?"""
    isjunction = getattr(os.path, "isjunction", None)        # Python 3.12+
    if isjunction is not None:
        try:
            return bool(isjunction(
                entry.path if isinstance(entry, os.DirEntry) else entry))
        except OSError:
            return False
    try:
        if isinstance(entry, os.DirEntry):
            # Windows: served from the scandir find data, no extra syscall.
            st = entry.stat(follow_symlinks=False)
        else:
            st = os.lstat(entry)
    except (OSError, ValueError):
        return False
    return getattr(st, "st_reparse_tag", 0) == _IO_REPARSE_TAG_MOUNT_POINT


def _is_link(entry) -> bool:
    """Symlink or junction: anything ``resolve()`` follows but a walk must not."""
    try:
        if isinstance(entry, os.DirEntry):
            if entry.is_symlink():
                return True
        elif os.path.islink(entry):
            return True
    except OSError:
        return False
    return _is_junction(entry)


def _sniff_eol(target: Path) -> str | None:
    """The line terminator *target* already uses (the first one found), or
    None when the file holds no newline to learn from."""
    try:
        with open(target, "rb") as fh:
            head = fh.read(_EOL_SNIFF_BYTES)
    except OSError:
        return None
    i = head.find(b"\n")
    if i == -1:
        return None
    return "\r\n" if i > 0 and head[i - 1:i] == b"\r" else "\n"


_SEARCH_MAX_MATCHES = 50
_SEARCH_MAX_FILE = 1_000_000     # skip regex-scanning files larger than 1MB
# Listing bounds. A listing is what the model plans its reads from, so it
# is cut at a boundary the note names — never through the middle of a
# sorted tree, where whole directories would vanish without a trace.
_DIR_PAGE = 500                  # read_file on a directory, per page
_LIST_MAX_ENTRIES = 800          # list_files, in total
# A line longer than this is skipped rather than regex-matched: a pattern
# with several overlapping alternations is polynomial in the subject, and
# the whole match runs inside one uninterruptible re call.
_SEARCH_MAX_LINE = 2_000
# Whole-scan wall budget; exceeded → honest partial result instead of a hang.
_SEARCH_TIME_BUDGET = 10.0
_SEARCH_CHECK_EVERY = 500        # lines between wall-clock checks (per file)
_SEARCH_READ_BATCH = 16          # files per asyncio.to_thread scan batch
_MATCH_LINE_CAP = 200
_GLOB_MAX_RESULTS = 200
_DIFF_CAP = 2000

_CLASS_RE = re.compile(r"\[(?:\\.|[^\]\\])*\]")
_GROUP_RE = re.compile(r"\(([^()]*)\)([*+?]|\{\d+(?:,\d*)?\})?")
_QUANT_RE = re.compile(r"[*+?]|\{\d+(?:,\d*)?\}")
# A repetition with no upper bound: the only kind under which a group's own
# ambiguity can compound. ``(ab){3}`` and ``(a+)?`` are bounded and safe.
_UNBOUNDED_RE = re.compile(r"[*+]|\{\d+,\}")


def _unsafe_pattern(source: str) -> bool:
    """A quantified group that can match one stretch of text in more than
    one way — ``(a+)+``, ``(.*)*``, ``(\\w+\\.)*``, ``(a|a)+b``,
    ``(a|ab)+c`` — the backtracking shapes that go exponential in the
    subject. Static and conservative: it flags some patterns that are
    merely polynomial, which costs the model one rewrite."""
    s = _CLASS_RE.sub("X", re.sub(r"\\.", "X", source))
    while True:
        m = _GROUP_RE.search(s)
        if m is None:
            return False
        body, outer = m.group(1), m.group(2)
        if outer and _UNBOUNDED_RE.fullmatch(outer):
            if _QUANT_RE.search(body):
                return True
            alts = [a.strip() for a in body.split("|")] if "|" in body else []
            alts = [a for a in alts if a]
            if len(alts) < len(body.split("|")):
                return True                        # an empty alternative
            if any(b.startswith(a)
                   for i, a in enumerate(alts) for b in alts[i + 1:]):
                return True                        # ``(a|a)``, ``(a|ab)``: one is the other's prefix
        if outer:
            s = s[:m.start()] + "X" + s[m.end():]
        else:
            s = s[:m.start()] + body + s[m.end():]


@dataclass
class Workspace:
    """A sandboxed file root: every path is resolved strictly inside it.

    Hosts create one per user (the root is wherever they decide); this class
    only enforces traversal safety and provides file I/O. ``protected_dirs`` are
    folder skeletons ``delete`` refuses to remove (a host passes its reserved
    layout names). ``max_files`` is the runaway-loop brake on the bundled write
    tools — how many NEW files one run may create through them — never a limit
    on the workspace's pre-existing content (a project workspace may hold any
    number of the user's own files; see ``_check_run_growth``). ``ignored``
    hides names from listings; ``deny`` (component patterns, see
    ``_DEFAULT_DENY``) is the enforced one — :meth:`safe_path` refuses those
    paths for every tool, read or write. Pass ``deny=frozenset()`` to opt out
    or your own set to narrow it.

    File I/O is byte-faithful: ``read`` decodes UTF-8 strictly (a non-UTF-8
    file raises instead of turning into replacement characters that a later
    write would persist) and hands back LF-normalized text; ``write`` restores
    the line terminator the file already had, so an edit never rewrites the
    whole file's EOLs (LF files stayed LF on Windows only by luck before).
    """
    root: Path
    max_files: int = 500
    protected_dirs: frozenset[str] = field(default_factory=frozenset)
    ignored: frozenset[str] = field(default_factory=lambda: _DEFAULT_IGNORED)
    deny: frozenset[str] = field(default_factory=lambda: _DEFAULT_DENY)

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()
        self.deny = frozenset(self.deny)

    def safe_path(self, rel: str) -> Path:
        rel = (rel or "").strip()
        if rel in ("", ".", "./"):
            return self.root
        rel = rel.lstrip("/\\")
        raw = rel.replace("\\", "/")
        # The deny check runs on the resolved path (so 8.3 names, existing
        # links and `..` cannot spell around it) AND on the components as
        # typed: for a path that does not exist yet, ``resolve()`` on Windows
        # keeps the string verbatim while Win32 later drops a trailing dot or
        # space from every component — ``.git./hooks/x`` is a new file under
        # ``.git`` once it lands, and ``.env::$DATA`` is ``.env``. Those
        # spellings are refused outright, on every platform, before anything
        # is created.
        if self.is_denied(raw):
            raise PermissionError(
                f"受保护路径：{rel} 属于工作区默认拒绝访问的敏感位置"
                f"（版本库内部 .git/.hg/.svn、.env、密钥与证书文件等）。"
                f"不要尝试读取或修改它；如确需处理，请向用户说明并由用户操作。")
        for part in raw.split("/"):
            if os.name == "nt" and part not in (".", "..") and (
                    part.endswith((".", " ")) or ":" in part):
                raise PermissionError(
                    f"路径被拒绝：{rel} 含有 Windows 会改写的分量（结尾为点或空格、"
                    f"或带冒号），落盘后指向的位置与字面不同。请改用常规名称。")
        target = (self.root / rel).resolve()
        if target != self.root and self.root not in target.parents:
            raise PermissionError(f"path escapes workspace: {rel}")
        if self.is_denied(target.relative_to(self.root).as_posix()):
            raise PermissionError(
                f"受保护路径：{rel} 属于工作区默认拒绝访问的敏感位置"
                f"（版本库内部 .git/.hg/.svn、.env、密钥与证书文件等）。"
                f"不要尝试读取或修改它；如确需处理，请向用户说明并由用户操作。")
        return target

    def is_denied(self, rel_posix: str) -> bool:
        """Does any component of *rel_posix* (a workspace-relative path) match
        a ``deny`` pattern and none of the allow-list names?"""
        if not self.deny:
            return False
        exact, globs = _deny_tables(self.deny)
        for part in rel_posix.split("/"):
            low = part.casefold()
            if low in _DEFAULT_DENY_ALLOW:
                continue
            if low in exact:
                return True
            if globs and any(fnmatch.fnmatchcase(low, g) for g in globs):
                return True
        return False

    def exists(self, rel: str) -> bool:
        return self.safe_path(rel).exists()

    def read(self, rel: str) -> str:
        """UTF-8 text with LF line endings (the logical form every tool works
        on). Raises ``UnicodeDecodeError`` (a ``ValueError``) for a file that
        is not UTF-8 — never mojibake, which a write-back would make
        permanent."""
        target = self.safe_path(rel)
        if not target.is_file():
            raise FileNotFoundError(rel)
        # newline="": no platform translation, so the physical EOLs are seen
        # (and normalized explicitly) rather than silently rewritten.
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read()
        return text.replace("\r\n", "\n")

    def write(self, rel: str, content: str) -> Path:
        self._check_rel(rel)
        target = self.safe_path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Keep the file's own line terminator; a brand-new file (or one with
        # no newline yet) takes the platform default, as before.
        eol = (_sniff_eol(target) if target.is_file() else None) or os.linesep
        data = content.replace("\r\n", "\n").replace("\n", eol)
        with open(target, "w", encoding="utf-8", newline="") as fh:
            fh.write(data)
        return target

    def write_bytes(self, rel: str, data: bytes) -> Path:
        self._check_rel(rel)
        target = self.safe_path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def delete(self, rel: str) -> None:
        rel_norm = (rel or "").lstrip("/\\").rstrip("/")
        if rel_norm in self.protected_dirs:
            raise PermissionError(f"目录 {rel} 是保留目录，不能删除")
        target = self.safe_path(rel)
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.is_file():
            target.unlink(missing_ok=True)

    def new_folder(self, rel: str) -> None:
        self.safe_path(rel).mkdir(parents=True, exist_ok=True)

    def rename(self, old: str, new: str) -> None:
        src = self.safe_path(old)
        dst = self.safe_path(new)
        if not src.exists():
            raise FileNotFoundError(old)
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)

    def _is_ignored(self, p: Path) -> bool:
        # Test the path RELATIVE to the root: rglob yields absolute paths, and
        # testing those tested the root's own ancestors too — a workspace
        # living under a directory named venv/ or .git/ listed as empty.
        try:
            parts = p.relative_to(self.root).parts
        except ValueError:
            parts = p.parts
        return any(part in self.ignored for part in parts)

    def _tree(self) -> list[Path]:
        """Every entry under the root, sorted like ``rglob("*")`` — but the
        scan never descends into a symlink OR a junction directory. pathlib's
        rglob skips symlinked dirs yet walks straight through junctions
        (``is_symlink()`` is False for them), reading host directories the
        containment check would refuse to serve directly."""
        out: list[Path] = []
        stack: list[Path] = [self.root]
        while stack:
            try:
                with os.scandir(stack.pop()) as it:
                    entries = list(it)
            except OSError:
                continue
            for entry in entries:
                p = Path(entry.path)
                out.append(p)
                if _is_link(entry):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(p)
                except OSError:
                    continue
        out.sort()
        return out

    def walk(self) -> Iterator[tuple[str, Path]]:
        # Never follow links (symlinks or junctions) out of the sandbox:
        # model-executed code (run_code binds the workspace read-write) can
        # plant one to a host file; walking it would read host content that
        # safe_path would refuse to serve directly.
        for p in self._tree():
            if self._is_ignored(p) or _is_link(p):
                continue
            if p.is_file():
                rel = p.relative_to(self.root).as_posix()
                # search/glob read these paths directly: denied names must
                # not even reach the reader.
                if self.is_denied(rel):
                    continue
                yield rel, p

    def list(self, subdirs: tuple[str, ...] = ()) -> list[dict]:
        """List entries; if *subdirs* is given, only those top-level folders are
        walked (each shown as an entry too, so empty folders stay visible);
        otherwise the whole tree."""
        roots: list[Path] = []
        for d in subdirs:
            try:
                base = self.safe_path(d)
            except PermissionError as exc:
                raise PermissionError(f"非法目录：{d}（{exc}）") from None
            if base == self.root:
                roots = [self.root]  # "." degenerates to the full walk
                break
            roots.append(base)
        if not subdirs:
            roots = [self.root]
        out: list[dict] = []
        tree = self._tree() if roots else []
        for base in roots:
            if not base.is_dir():
                continue
            if subdirs and base != self.root:
                rel = base.relative_to(self.root).as_posix()
                out.append({"path": rel, "type": "dir", "size": 0,
                            "modified": _mtime(base)})
            for p in tree:
                if base != self.root and base not in p.parents:
                    continue
                if self._is_ignored(p):
                    continue
                if _is_link(p):
                    # Same containment rule as walk(): a link (file or dir,
                    # symlink or junction) is listed as opaque, never
                    # followed. lstat — a dangling link must list, not raise.
                    rel = p.relative_to(self.root).as_posix()
                    out.append({"path": rel, "type": "symlink", "size": 0,
                                "modified": _mtime(p, follow=False)})
                    continue
                rel = p.relative_to(self.root).as_posix()
                out.append({"path": rel, "type": "dir" if p.is_dir() else "file",
                            "size": 0 if p.is_dir() else p.stat().st_size,
                            "modified": _mtime(p)})
        return out

    def _check_rel(self, rel: str) -> None:
        if rel.strip() == "" or rel.endswith("/"):
            raise ValueError("invalid file path")

    def _count(self) -> int:
        # Counts what the workspace itself sees (ignored dirs excluded), so
        # the number is consistent with walk()/list() instead of counting a
        # venv/node_modules the tools deliberately never look at.
        return sum(1 for p in self._tree() if not self._is_ignored(p))


def _mtime(p: Path, *, follow: bool = True) -> str:
    stat = p.stat() if follow else p.lstat()
    return datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()


def _line_delta(old, new) -> tuple[int, int]:
    """(added, removed) line counts between two file contents (None = empty)."""
    old_lines = old.splitlines() if old else []
    new_lines = new.splitlines() if new else []
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            removed += i2 - i1
            added += j2 - j1
    return added, removed


def _delta_note(added: int, removed: int, created: bool = False) -> str:
    """Coding-agent style line-count suffix, e.g. ``（+3 -1 行）``."""
    parts = []
    if added:
        parts.append(f"+{added}")
    if removed:
        parts.append(f"-{removed}")
    if not parts:
        return ""
    return "（" + " ".join(parts) + " 行" + ("，新建" if created else "") + "）"


def _file_change(action: str, path: str, old, new) -> dict:
    added, removed = _line_delta(old, new)
    return {"type": "file_change", "action": action, "path": path,
            "created": old is None, "old": old, "new": new,
            "added": added, "removed": removed}


def _compact_diff(rel: str, old: str, new: str) -> str:
    """Small unified diff of an edit for the model to verify its own change
    (capped; the tool result is model-facing context, not a storage record)."""
    diff = "".join(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile=rel, tofile=rel))
    diff = diff.rstrip("\n")
    if len(diff) > _DIFF_CAP:
        diff = diff[:_DIFF_CAP] + "\n…[diff 过长已截断]"
    return diff


# --- per-run file revisions (stale-content guard), per-run creation brake ---
#
# Both live in lithe.bundles._revisions (shared with the patch / download
# bundles); re-exported above so existing ``from lithe.bundles.workspace
# import _check_fresh`` calls keep working.


def _path_params() -> dict:
    return {"type": "object",
            "properties": {"path": {"type": "string",
                                    "description": "工作区内相对路径（文件或目录）"}},
            "required": ["path"]}


def _read_params() -> dict:
    p = _path_params()
    p["properties"]["offset"] = {
        "type": "integer", "description": "从第几行开始读（1 起）；省略则从文件头"}
    p["properties"]["limit"] = {
        "type": "integer", "description": "最多读取的行数；省略则读到文件尾"}
    return p


def _write_params() -> dict:
    p = _path_params()
    p["properties"]["content"] = {"type": "string", "description": "文件新内容"}
    p["required"].append("content")
    return p


def _edit_params() -> dict:
    p = _path_params()
    p["properties"]["old_text"] = {
        "type": "string",
        "description": ("要替换的精确文本：与文件内容逐字符一致，"
                        "包括空白、缩进与行尾空格；"
                        "照抄实际内容，去掉 read_file 输出的 \"N: \" 行号前缀")}
    p["properties"]["new_text"] = {"type": "string", "description": "替换后的文本"}
    p["properties"]["replace_all"] = {
        "type": "boolean",
        "description": "old_text 出现多处时是否全部替换；默认 false（多处匹配会报错，"
                       "需提供更长且唯一的 old_text）"}
    p["required"] += ["old_text", "new_text"]
    return p


def _list_params() -> dict:
    return {"type": "object",
            "properties": {"dirs": {"type": "array", "items": {"type": "string"},
                                    "description": "只列出这些顶层目录；省略则列全部"}}}


def _search_params() -> dict:
    return {"type": "object",
            "properties": {
                "pattern": {"type": "string",
                            "description": "正则表达式（Python re 语法）"},
                "dir": {"type": "string",
                        "description": "只搜索该子目录；省略则搜全部"},
                "glob": {"type": "string",
                         "description": "文件名过滤，如 *.py；省略不过滤"},
                "ignore_case": {"type": "boolean",
                                "description": "忽略大小写匹配；省略则区分大小写"},
                "literal": {"type": "boolean",
                            "description": "按纯文本匹配 pattern，不解释正则"
                                           "（含 . * ( ) 等元字符时用它）"},
                "context": {"type": "integer",
                            "description": "每个匹配行前后附带 N 行上下文"
                                           "（0-10）；省略则只返回匹配行"},
                "limit": {"type": "integer",
                          "description": "最多返回的匹配行数；省略用默认上限"},
            },
            "required": ["pattern"]}


def _glob_params() -> dict:
    return {"type": "object",
            "properties": {"pattern": {"type": "string",
                                       "description": "通配符模式（fnmatch 语法，"
                                                      "如 *.py、data/*.csv）"}},
            "required": ["pattern"]}


# --- read_file content sniffing: directory listing + attachment/binary refuse
#
# read_file is a TEXT tool. Binary formats must never flow through it as
# errors="replace" text: a multi-MB image would land in model context as
# tens of thousands of replacement-character tokens of pure noise. Images
# and documents get a refusal pointing at their dedicated side-channel
# tools (analyze_image / analyze_document — one memoized vision call, the
# answer as text); other binary content is refused outright. Magic bytes
# decide, extensions only break ties — a text file named notes.png still
# reads fine.

_SNIFF_BYTES = 4096

_IMAGE_MAGICS: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
_DOC_EXTS = frozenset({".pdf", ".docx", ".xlsx", ".pptx",
                       ".doc", ".xls", ".ppt", ".odt", ".ods", ".odp"})


def _probe_head(target: Path) -> bytes:
    with open(target, "rb") as fh:
        return fh.read(_SNIFF_BYTES)


def _sniff_attachment(head: bytes, ext: str) -> str | None:
    """``"image"`` / ``"document"`` for attachment-class files, else None."""
    if head.startswith(b"%PDF-"):
        return "document"
    for magic, _mime in _IMAGE_MAGICS:
        if head.startswith(magic):
            return "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image"
    if ext in _DOC_EXTS:
        return "document"
    return None


def _binary_reason(head: bytes) -> str | None:
    """None for plain text; a short reason otherwise. UTF-16/32 BOM text is
    reported as an encoding problem (read_file is UTF-8 only) instead of
    silently passing through ``errors="replace"`` mojibake."""
    if head.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "UTF-32"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "UTF-16"
    if b"\x00" in head:
        return "binary"
    if head:
        ctrl = sum(1 for b in head if b < 9 or 13 < b < 32)
        if ctrl / len(head) > 0.3:
            return "binary"
    return None


def _encoding_refusal(rel: str, exc: Exception, *, writing: bool = False) -> ToolResult:
    """A non-UTF-8 file reached a text tool: refuse, with the way forward.

    Before byte-faithful I/O the file was read as replacement characters and
    the next write made that permanent (undo restored the mojibake too)."""
    detail = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
    if writing:
        return ToolResult(
            False, "编码不支持",
            f"{rel} 不是 UTF-8 编码的文本（{detail}），写入或编辑会把它整个破坏成乱码，已拒绝。"
            f"write_file/edit_file/apply_patch 只处理 UTF-8 文本。"
            f"如确需替换该文件：先转码为 UTF-8（run_command/run_code），"
            f"或删除后用 write_file 重新创建。")
    return ToolResult(
        False, "编码不支持",
        f"{rel} 不是 UTF-8 编码的文本（{detail}），read_file 仅支持 UTF-8，"
        f"继续读取只会得到乱码。请先转码（如 run_command/run_code）后再读。")


def _cap_numbered(numbered: list[str], cap: int) -> tuple[str, int]:
    """The leading lines of a numbered listing that fit ``cap`` characters,
    as ``(text, lines_shown)``. Cut at a line boundary — a half-shown line
    reads as a whole one, and the model builds ``old_text`` off these lines.
    A first line longer than the cap itself is the one exception: cut, with
    an ellipsis that says so."""
    out: list[str] = []
    size = 0
    for line in numbered:
        if out and size + len(line) + 1 > cap:
            break
        if not out and len(line) > cap:
            out.append(line[:cap] + " …[本行过长，已截断]")
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out), len(out)


def _read_dir(ws: Workspace, target: Path, rel: str, args: dict) -> ToolResult:
    """ls-style ONE-LEVEL listing for read_file on a directory, with the same
    offset/limit paging as file reads. Symlinks list as opaque names (never
    followed), ignored names stay hidden — the containment rules of
    walk()/list() apply."""
    entries: list[str] = []
    for p in sorted(target.iterdir(), key=lambda q: q.name.lower()):
        if p.name in ws.ignored:
            continue
        if p.is_symlink():
            entries.append(p.name)
            continue
        entries.append(p.name + ("/" if p.is_dir() else ""))
    total = len(entries)
    label = rel if rel not in ("", ".", "./") else "."
    if not total:
        return ToolResult(True, f"读取目录 {label}", f"{label} 是空目录。")
    offset = args.get("offset")
    limit = args.get("limit")
    start = max(int(offset) - 1, 0) if offset is not None else 0
    if start >= total:
        return ToolResult(True, "超出范围",
                          f"{label} 共 {total} 项，第 {start + 1} 项起已超出末尾。")
    # A directory with thousands of entries is paged like a file: the note
    # below says how to continue, instead of one unbounded listing.
    page = int(limit) if limit is not None else _DIR_PAGE
    window = entries[start:start + page]
    shown = "\n".join(f"{start + j + 1}: {name}"
                      for j, name in enumerate(window))
    end = start + len(window)
    note = f"\n\n（{label} 第 {start + 1}–{end} 项，共 {total} 项）"
    if end < total:
        note += f"，继续读用 offset={end + 1}"
    return ToolResult(True, f"读取目录 {label}（{total} 项）", shown + note)


def register_file_tools(
    registry: ToolRegistry,
    workspace_for: Callable[[AgentContext], Workspace],
    *,
    max_read: int = 20000,
) -> dict[str, Callable]:
    """Register read_file/write_file/edit_file/list_files on *registry*.

    ``workspace_for(ctx) -> Workspace`` is host-supplied (it maps a context to
    that user's workspace root). The write/edit tools emit ``file_change`` UI
    events carrying old/new content so a host sink can persist undo actions.

    Returns a ``{kind: reverter}`` mapping (``file_write`` / ``file_edit``) for
    the host's UndoEngine — keyed by mutation *kind* (not tool name), since undo
    reverses domain actions, not tool calls. The bundle stores nothing itself.
    """

    async def read_file(ctx, args):
        rel = (args.get("path") or "").strip()
        if not rel:
            return ToolResult(False, "缺少 path", "缺少 path 参数。")
        ws = workspace_for(ctx)
        try:
            target = await asyncio.to_thread(ws.safe_path, rel)
        except PermissionError as exc:
            return ToolResult(False, "非法路径", str(exc))
        if await asyncio.to_thread(target.is_dir):
            try:
                return await asyncio.to_thread(_read_dir, ws, target, rel, args)
            except OSError as exc:
                return ToolResult(False, "读取目录失败", str(exc))
        # Sniff BEFORE the text read: an image/PDF/binary must never flow
        # through errors="replace" — that dumps tens of thousands of
        # replacement-char tokens of noise into model context.
        try:
            head = await asyncio.to_thread(_probe_head, target)
        except FileNotFoundError:
            return ToolResult(False, "文件不存在", f"文件不存在：{rel}")
        except OSError as exc:
            return ToolResult(False, "读取失败", str(exc))
        sniff = _sniff_attachment(head, target.suffix.lower())
        if sniff == "image":
            return ToolResult(
                False, "图片文件",
                f"{rel} 是图片（jpeg/png/gif/webp）。read_file 不读图片内容——"
                f"那会把二进制当文本灌进上下文，白白消耗大量 token。"
                f"看图请用 analyze_image（带 question，一次问答）；"
                f"要尺寸/分辨率等元数据用 image_info。")
        if sniff == "document":
            return ToolResult(
                False, "文档文件",
                f"{rel} 是文档（PDF/OOXML），read_file 不读文档内容。"
                f"内容问答用 analyze_document（带 question）；"
                f"页数/格式等元数据用 document_info。")
        reason = _binary_reason(head)
        if reason in ("UTF-16", "UTF-32"):
            return ToolResult(
                False, "编码不支持",
                f"{rel} 是 {reason} 编码文本，read_file 仅支持 UTF-8；"
                f"请先转码（如 run_command/run_code）后再读。")
        if reason == "binary":
            return ToolResult(
                False, "二进制文件",
                f"{rel} 是二进制文件，read_file 只读文本。"
                f"如确需处理，请用沙箱代码解析或向用户说明。")
        try:
            # Disk I/O runs off the event loop (asyncio.to_thread, the same
            # policy as the images/documents bundles): one slow read on a
            # cold/NFS workspace must not stall every concurrent agent run
            # in the process.
            def _read_snapshot():
                # Stat BEFORE reading, inside one worker-thread unit: a
                # concurrent write that lands between the two leaves the
                # recorded snapshot OLDER than the content we return, so
                # the model's next write is (conservatively) refused with
                # "re-read" — the reverse order would stamp a post-write
                # stat onto pre-write content and let a blind overwrite
                # through the stale guard.
                snap = _stat(ws, rel)
                return snap, ws.read(rel)

            snap, content = await asyncio.to_thread(_read_snapshot)
        except FileNotFoundError:
            return ToolResult(False, "文件不存在", f"文件不存在：{rel}")
        except PermissionError as exc:
            return ToolResult(False, "非法路径", str(exc))
        except ValueError as exc:
            # UnicodeDecodeError: the sniff above only recognizes BOMs and
            # control bytes, so a GBK/Latin-1 file lands here. Refuse rather
            # than feed the model mojibake it would later write back.
            return _encoding_refusal(rel, exc)
        _apply_revision(ctx, ws, rel, snap)
        offset = args.get("offset")
        limit = args.get("limit")
        if offset is not None or limit is not None:
            # line-window read: the model paginates long files instead of
            # paying for a head-only truncation of the interesting part.
            lines = content.splitlines()
            total = len(lines)
            start = max(int(offset) - 1, 0) if offset is not None else 0
            if start >= total:
                return ToolResult(True, "超出范围",
                                  f"{rel} 共 {total} 行，第 {start + 1} 行起已超出文件尾。")
            n = int(limit) if limit is not None else total - start
            window = lines[start:start + n]
            # every line carries its 1-based number — the model builds unique
            # old_text spans and patch @@ contexts off these numbers
            numbered = [f"{start + j + 1}: {line}" for j, line in enumerate(window)]
            shown, shown_n = _cap_numbered(numbered, max_read)
            end = start + shown_n
            note = f"\n\n（{rel} 第 {start + 1}–{end} 行，共 {total} 行）"
            if shown_n < len(window):
                note += f"；本次只显示到第 {end} 行（单次读取长度上限），继续读用 offset={end + 1}"
            elif end < total:
                note += f"，继续读用 offset={end + 1}"
            return ToolResult(True, f"读取 {rel} 第 {start + 1}–{end} 行", shown + note)
        numbered = [f"{i}: {line}" for i, line in enumerate(content.splitlines(), 1)]
        shown, shown_n = _cap_numbered(numbered, max_read)
        if shown_n < len(numbered):
            shown += (f"\n\n（已截断：只显示第 1–{shown_n} 行，文件共 {len(numbered)} 行、"
                      f"{len(content)} 字符；继续读用 offset={shown_n + 1}）")
        return ToolResult(True, f"读取 {rel}", shown)

    async def write_file(ctx, args):
        rel = (args.get("path") or "").strip()
        content = args.get("content", "")
        if not rel:
            return ToolResult(False, "缺少 path", "缺少 path 参数。")
        ws = workspace_for(ctx)
        try:
            ws.safe_path(rel)  # traversal / deny check up front
        except PermissionError as exc:
            return ToolResult(False, "非法路径", str(exc))

        def _read_old():
            return ws.read(rel) if ws.exists(rel) else None

        # Freshness is check-then-act and every await below is a suspension
        # point where a parallel subagent's write could land unseen; the
        # run-wide lock (shared with every subagent context) closes that
        # window: the second writer's check sees the first's refreshed
        # snapshot and refuses instead of silently clobbering.
        async with _ws_write_lock(ctx):
            stale = await asyncio.to_thread(_check_fresh, ctx, ws, rel)
            if stale is not None:
                return stale
            guard = await asyncio.to_thread(_check_run_growth, ctx, ws, [rel])
            if guard is not None:
                return guard
            try:
                old = await asyncio.to_thread(_read_old)
            except PermissionError as exc:
                return ToolResult(False, "非法路径", str(exc))
            except ValueError as exc:
                # Overwriting a non-UTF-8 file with UTF-8 text would destroy
                # it (and undo would restore mojibake): refuse instead.
                return _encoding_refusal(rel, exc, writing=True)
            try:
                await asyncio.to_thread(ws.write, rel, content)
            except (PermissionError, ValueError, RuntimeError) as exc:
                return ToolResult(False, "写入失败", str(exc))
            await asyncio.to_thread(_record_revision, ctx, ws, rel)
            if old is None:
                await asyncio.to_thread(_note_created, ctx, ws, rel)
        added, removed = await asyncio.to_thread(_line_delta, old, content)
        ui = await asyncio.to_thread(_file_change, "write", rel, old, content)
        return ToolResult(True, f"写入 {rel}{_delta_note(added, removed, created=old is None)}",
                          f"已写入 {rel}（{len(content)} 字符）。旧版本可撤销。",
                          ui=[ui])

    async def edit_file(ctx, args):
        rel = (args.get("path") or "").strip()
        old_text = args.get("old_text") or ""
        new_text = args.get("new_text") or ""
        replace_all = bool(args.get("replace_all"))
        if not rel:
            return ToolResult(False, "缺少 path", "缺少 path 参数。")
        if not old_text:
            return ToolResult(False, "缺少 old_text", "edit 需要精确的 old_text。")
        if old_text == new_text:
            return ToolResult(False, "无变化", "old_text 与 new_text 相同，无需编辑。")
        ws = workspace_for(ctx)
        # Same run-wide mutation lock as write_file: read-current, freshness
        # check, and the write it authorizes must be one unit against
        # parallel subagent writers, or the derived new_content can land on
        # top of a concurrent write the freshness check never saw.
        async with _ws_write_lock(ctx):
            try:
                content = await asyncio.to_thread(ws.read, rel)
            except FileNotFoundError:
                return ToolResult(False, "文件不存在", f"文件不存在：{rel}")
            except PermissionError as exc:
                return ToolResult(False, "非法路径", str(exc))
            except ValueError as exc:
                return _encoding_refusal(rel, exc, writing=True)
            stale = await asyncio.to_thread(_check_fresh, ctx, ws, rel)
            if stale is not None:
                return stale
            count = content.count(old_text)
            unnumbered = False
            if count == 0:
                # read_file's "N: " on every line is the tool's own
                # decoration, not the file's content: taken back off, the
                # span is still located by an exact match on the real lines
                # (strip_line_numbers refuses anything not provably so).
                stripped = strip_line_numbers(old_text)
                if stripped is not None:
                    count = content.count(stripped)
                    unnumbered = count > 0
                    if unnumbered:
                        old_text = stripped
            if count == 0:
                # Strict matching: a miss is a hard error, never a fuzzy
                # guess at "what the model probably meant" — a guessed span
                # risks editing the wrong location, which is strictly worse
                # than a failed round-trip. The error teaches the exactness
                # discipline and, as a read-only diagnostic, shows the most
                # look-alike block actually on disk so the model can rebuild
                # old_text from real content instead of mis-remembering it
                # a second time (the dominant retry-failure pattern).
                body = (f"在 {rel} 中未找到 old_text（精确匹配）。"
                        f"old_text 必须与文件内容逐字符一致，"
                        f"包括空白、缩进与行尾空格："
                        f"不能带 read_file 输出的 \"N: \" 行号前缀；"
                        f"注意全角/半角标点与反斜杠转义层数。")
                lines = content.split("\n")
                pattern = old_text.split("\n")
                near = nearest_block(lines, pattern) if pattern else None
                if near is not None:
                    start, score = near
                    n = min(len(pattern), len(lines) - start)
                    shown: list[str] = []
                    for j in range(min(n, 10)):
                        text = lines[start + j]
                        if len(text) > 160:
                            text = text[:160] + "…"
                        shown.append(f"{start + j + 1}: {text}")
                    more = "\n…" if n > 10 else ""
                    body += (f"最接近的候选在第 {start + 1}-"
                             f"{start + n} 行（相似度 {score:.0%}），"
                             f"实际内容：\n"
                             + "\n".join(shown) + more
                             + "\n请以实际内容为准重新构造 old_text"
                             "（可直接复制上面带行号的行并去掉 "
                             "'N: ' 前缀），或先 read_file 该区域。")
                else:
                    body += "请重新 read_file 该文件的相关区域，按实际内容构造 old_text。"
                return ToolResult(False, "未匹配", body)
            if count > 1 and not replace_all:
                # Refuse and show where the matches are so the model can
                # either widen old_text or pass replace_all explicitly — a
                # vague old_text silently replacing every occurrence could
                # clobber unrelated spots.
                rows: list[int] = []
                pos = content.find(old_text)
                while pos != -1 and len(rows) < 5:
                    rows.append(content[:pos].count("\n") + 1)
                    pos = content.find(old_text, pos + 1)
                more = "…" if count > len(rows) else ""
                return ToolResult(
                    False, "匹配多处",
                    f"old_text 在 {rel} 中出现 {count} 次（第 "
                    f"{','.join(map(str, rows))}{more} 行）。请提供更长且唯一的 "
                    f"old_text，或设置 replace_all=true。")
            new_content = (content.replace(old_text, new_text) if replace_all
                           else content.replace(old_text, new_text, 1))
            replaced = count if replace_all else 1
            try:
                await asyncio.to_thread(ws.write, rel, new_content)
            except (PermissionError, ValueError, RuntimeError) as exc:
                return ToolResult(False, "写入失败", str(exc))
            await asyncio.to_thread(_record_revision, ctx, ws, rel)
        diff = await asyncio.to_thread(_compact_diff, rel, content, new_content)
        body = f"已替换 {rel} 中的指定文本（{replaced} 处）。"
        if unnumbered:
            body += "\n（old_text 各行带有 read_file 的行号前缀，已去掉前缀后再匹配；"
            body += "以后构造 old_text 请直接照抄不带行号的文件内容。）"
        if diff:
            body += "\n\n" + diff
        added, removed = await asyncio.to_thread(_line_delta, content, new_content)
        ui = await asyncio.to_thread(_file_change, "edit", rel, content,
                                     new_content)
        return ToolResult(True, f"编辑 {rel}{_delta_note(added, removed)}", body,
                          ui=[ui])

    async def search_files(ctx, args):
        pattern = (args.get("pattern") or "").strip()
        if not pattern:
            return ToolResult(False, "缺少 pattern", "search_files 需要 pattern。")
        flags = re.IGNORECASE if args.get("ignore_case") else 0
        source = re.escape(pattern) if args.get("literal") else pattern
        try:
            rx = re.compile(source, flags)
        except re.error as exc:
            return ToolResult(False, "正则无效", f"pattern 不是合法正则：{exc}")
        if _unsafe_pattern(source):
            # Backtracking blow-up is exponential in the *pattern*, not the
            # line: ``(a+)+$`` against one line of ``a`` never returns, no
            # line cap or time budget can interrupt a single re call, and a
            # stuck match used to freeze every run in the process.
            return ToolResult(False, "正则过于复杂", (
                "pattern 含嵌套量词（形如 (a+)+ / (.*)*），最坏情况下回溯是指数级的，"
                "会卡住整个进程，已拒绝。请简化：用字符类或单个量词替代重复分组，"
                "例如 [\\w.]+ 代替 (\\w+\\.)*。"))
        context = args.get("context") or 0
        limit = args.get("limit") or 0
        try:
            context = min(max(int(context), 0), 10)
            limit = int(limit)
        except (TypeError, ValueError):
            return ToolResult(False, "参数错误", "context/limit 需要整数。")
        if limit < 0:
            return ToolResult(False, "参数错误", "limit 不能为负。")
        max_matches = min(limit, _SEARCH_MAX_MATCHES) if limit \
            else _SEARCH_MAX_MATCHES
        rel_dir = (args.get("dir") or "").strip()
        name_pat = (args.get("glob") or "").strip()
        ws = workspace_for(ctx)
        try:
            base = (await asyncio.to_thread(ws.safe_path, rel_dir)
                    if rel_dir else ws.root)
        except PermissionError as exc:
            return ToolResult(False, "非法路径", str(exc))
        # dir= naming an existing FILE means "grep just this file" — the
        # logs show models routinely pass one (search_files with
        # dir="pkg/module.py"), and answering "目录不存在" for a path
        # that exists sends them into wrong-directory retry loops.
        single_file = bool(rel_dir) and await asyncio.to_thread(base.is_file)
        if rel_dir and not single_file \
                and not await asyncio.to_thread(base.is_dir):
            return ToolResult(False, "目录不存在", f"目录不存在：{rel_dir}")
        prefix = (rel_dir.rstrip("/") + "/"
                  if rel_dir and not single_file else "")
        out: list[str] = []          # display lines (matches + context)
        hit_total = 0                # matching LINES (what limit caps)
        truncated = False
        # perf_counter, not monotonic: on Windows the latter ticks every ~15 ms,
        # so a just-set deadline can read as still in the future.
        deadline = time.perf_counter() + _SEARCH_TIME_BUDGET
        scanned = skipped_binary = skipped_big = skipped_long = 0
        out_of_time = False

        def _emit(rel: str, lines: list[str], hits: list[int]) -> None:
            """Append grep-style output for one file: each hit expanded to a
            [hit-context, hit+context] block, overlapping/adjacent blocks
            merged, ``--`` between the rest (context=0 → bare hit lines,
            byte-identical with the pre-context output format)."""
            nonlocal skipped_long
            n = len(lines)
            blocks: list[list[int]] = []
            for ln in hits:
                lo, hi = max(1, ln - context), min(n, ln + context)
                if blocks and lo <= blocks[-1][1] + 1:
                    blocks[-1][1] = max(hi, blocks[-1][1])
                else:
                    blocks.append([lo, hi])
            for bi, (lo, hi) in enumerate(blocks):
                if bi and context:
                    out.append("--")
                for ln in range(lo, hi + 1):
                    line = lines[ln - 1]
                    if len(line) > _SEARCH_MAX_LINE:
                        skipped_long += 1
                        continue
                    out.append(f"{rel}:{ln}: {line.strip()[:_MATCH_LINE_CAP]}")

        def _collect():
            if single_file:
                # glob 名单文件模式下无意义，直接忽略。
                return [(rel_dir, base)]
            # The walk itself is disk-bound (a full sorted rglob of the
            # tree); filtering is pure Python and rides along for free.
            return [(rel, p) for rel, p in ws.walk()
                    if (not prefix or rel.startswith(prefix))
                    and (not name_pat
                         or fnmatch.fnmatch(rel, name_pat)
                         or fnmatch.fnmatch(p.name, name_pat))]

        def _read_entry(p: Path):
            """(tag, text): 'big' / 'os' skip reasons, else file text."""
            try:
                if p.stat().st_size > _SEARCH_MAX_FILE:
                    return "big", None
                return "", p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return "os", None

        def _scan_entry(p: Path, rx: re.Pattern[str], cap: int):
            """One file, read AND matched here — off the event loop.

            ``re`` runs synchronously and a single call cannot be
            interrupted, so the match used to run on the loop thread and a
            slow pattern stalled every concurrent run (and the tool timeout
            could never fire). In a worker the worst case costs one thread.
            Returns ``(tag, lines, hits, out_of_time, long_lines)``: ``tag``
            is a skip reason (``big`` / ``os`` / ``bin``) or ``""``;
            ``hits`` carries at most ``cap + 1`` line numbers — one past
            the display cap, so "more matches than shown" is provable.
            """
            tag, text = _read_entry(p)
            if tag:
                return tag, [], [], False, 0
            if time.perf_counter() > deadline:
                return "", [], [], True, 0      # checked per file, not only per N lines
            if "\x00" in text[:1024]:
                return "bin", [], [], False, 0
            lines = text.splitlines()
            hits: list[int] = []
            long_lines = 0
            for lineno, line in enumerate(lines, 1):
                if len(line) > _SEARCH_MAX_LINE:
                    long_lines += 1
                    continue
                if lineno % _SEARCH_CHECK_EVERY == 0 and time.perf_counter() > deadline:
                    return "", lines, hits, True, long_lines
                if rx.search(line):
                    hits.append(lineno)
                    if len(hits) > cap:
                        break
            return "", lines, hits, False, long_lines

        # The tree walk materializes off the loop (walk() sorts the whole
        # rglob before yielding anything, so nothing is lost vs. lazy scan),
        # then files are read and matched in thread batches: a slow disk —
        # or an unlucky pattern — never stalls concurrent runs, and the
        # awaits between batches keep the tool timeout responsive.
        entries = await asyncio.to_thread(_collect)
        scanned = len(entries)
        for start in range(0, len(entries), _SEARCH_READ_BATCH):
            batch = entries[start:start + _SEARCH_READ_BATCH]
            scanned_files = await asyncio.gather(
                *[asyncio.to_thread(_scan_entry, p, rx, max_matches)
                  for _, p in batch])
            for (rel, _p), (tag, lines, hits, late, long_lines) in zip(
                    batch, scanned_files, strict=True):
                if tag == "big":
                    skipped_big += 1
                    continue
                if tag == "bin":
                    skipped_binary += 1
                    continue
                if tag == "os":
                    continue
                skipped_long += long_lines
                shown = hits[:max(0, max_matches - hit_total)]
                hit_total += len(shown)
                if len(shown) < len(hits):
                    truncated = True   # more matches than the display cap allows
                if shown:
                    _emit(rel, lines, shown)
                if late:
                    out_of_time = True
            if out_of_time or truncated:
                break
        if not out:
            notes = [f"扫描 {scanned} 个文件"]
            if skipped_binary:
                notes.append(f"跳过二进制 {skipped_binary}")
            if skipped_big:
                notes.append(f"跳过超大 {skipped_big}")
            if skipped_long:
                notes.append(f"跳过长行 {skipped_long}")
            if out_of_time:
                notes.append("已达时间上限，扫描未完成")
            return ToolResult(True, "无匹配" if not out_of_time else "未扫完",
                              f"未找到匹配（{'，'.join(notes)}）。")
        body = "\n".join(out)
        notes = []
        if truncated:
            notes.append(f"匹配过多，仅显示前 {max_matches} 条；"
                         f"请收窄 pattern、加 limit 或用 glob 过滤")
        if out_of_time:
            notes.append("已达扫描时间上限，结果可能不完整；请用 dir/glob 收窄范围")
        if skipped_long:
            notes.append(f"跳过 {skipped_long} 条超长行（>{_SEARCH_MAX_LINE // 1000}k 字符）")
        if notes:
            body += "\n…（" + "；".join(notes) + "）"
        return ToolResult(True, f"{hit_total} 处匹配", f"匹配结果：\n{body}")
    async def glob_files(ctx, args):
        pattern = (args.get("pattern") or "").strip()
        if not pattern:
            return ToolResult(False, "缺少 pattern", "glob_files 需要 pattern。")
        ws = workspace_for(ctx)

        def _scan():
            hits: list[str] = []
            truncated = False
            for rel, p in ws.walk():
                if not (fnmatch.fnmatch(rel, pattern)
                        or fnmatch.fnmatch(p.name, pattern)):
                    continue
                if len(hits) >= _GLOB_MAX_RESULTS:
                    truncated = True
                    break
                hits.append(f"- {rel} ({p.stat().st_size}B)")
            return hits, truncated

        hits, truncated = await asyncio.to_thread(_scan)
        if not hits:
            return ToolResult(True, "无匹配", f"没有匹配 {pattern} 的文件。")
        body = "\n".join(hits)
        if truncated:
            body += f"\n…（结果过多，仅显示前 {_GLOB_MAX_RESULTS} 条）"
        return ToolResult(True, f"{len(hits)} 个文件", body)

    async def list_files(ctx, args):
        subdirs = tuple(args.get("dirs") or ())
        ws = workspace_for(ctx)
        entries = await asyncio.to_thread(ws.list, subdirs)
        if not entries:
            return ToolResult(True, "空", "工作区无文件。")
        total = len(entries)
        entries = entries[:_LIST_MAX_ENTRIES]
        lines = [f"- [{e['type'][:1]}] {e['path']} ({e['size']}B)" for e in entries]
        body = "\n".join(lines)
        if total > len(entries):
            body += (f"\n…（结果过多，仅显示前 {_LIST_MAX_ENTRIES} 项，共 {total} 项；"
                     "请用 dirs 限定子目录，或用 glob_files 按模式查找）")
        return ToolResult(True, f"{total} 项" + (
            f"（显示 {len(entries)}）" if total > len(entries) else ""), body)

    def _revert_write(action, ctx):
        ws = workspace_for(ctx)
        if action.old_value is None:
            ws.delete(action.target)
        else:
            ws.write(action.target, action.old_value)

    def _revert_edit(action, ctx):
        ws = workspace_for(ctx)
        if action.old_value is not None:
            ws.write(action.target, action.old_value)

    registry.register(
        ToolSpec("read_file", "读取工作区内一个文件的内容，每行带 行号: 前缀"
                              "（大文件可用 offset/limit 分行阅读）；"
                              "path 为目录时列出一层条目（子目录带 / 后缀，"
                              "同样支持 offset/limit 分页）。"
                              "图片/PDF/二进制会被拒绝并提示改用 "
                              "analyze_image / analyze_document 等专用工具。",
                 _read_params(), ToolCategory.READ),
        read_file)
    registry.register(
        ToolSpec("write_file", "写入或覆盖工作区内一个文件（可撤销）。"
                              "若该文件本轮读取后又被外部修改，会拒绝写入并要求先重新读取。",
                 _write_params(), ToolCategory.WRITE),
        write_file, reverter=_revert_write, revert_kind="file_write")
    registry.register(
        ToolSpec("edit_file", "局部替换文件中的文本 old_text→new_text（可撤销）。"
                              "old_text 必须与文件内容精确逐字符匹配——"
                              "包括空白、缩进和行尾空格；"
                              "构造时照抄 read_file 输出的行并去掉开头的 \"N: \" 前缀，"
                              "注意全角/半角标点与反斜杠转义层数。"
                              "old_text 必须唯一；多处匹配时提供更长上下文或设置 "
                              "replace_all。未命中时不会模糊猜测替换位置，"
                              "会返回最相似的实际内容辅助重建 old_text。",
         _edit_params(), ToolCategory.WRITE),
        edit_file, reverter=_revert_edit, revert_kind="file_edit")
    registry.register(
        ToolSpec("list_files", "列出工作区文件。", _list_params(), ToolCategory.READ),
        list_files)
    registry.register(
        ToolSpec("search_files", "在工作区文件内容中按正则搜索，返回 path:行号: 行。"
                                 "可用 dir 限定子目录、glob 过滤文件名；"
                                 "ignore_case 忽略大小写，literal 按纯文本匹配，"
                                 "context=N 附带匹配行前后各 N 行（块间以 -- 分隔），"
                                 "limit 限制返回条数。"
                                 "超长行（>10k 字符）会被跳过。",
                 _search_params(), ToolCategory.READ,
                 timeout=30.0),
        search_files)
    registry.register(
        ToolSpec("glob_files", "按通配符模式查找工作区文件路径（如 *.py、data/*.csv）。",
                 _glob_params(), ToolCategory.READ),
        glob_files)

    return {"file_write": _revert_write, "file_edit": _revert_edit}
