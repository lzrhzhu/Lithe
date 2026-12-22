"""SqliteRunStore — the indexed conversation store, on the standard library's sqlite3.

:class:`~lithe.bundles.store.jsonl.JsonlRunStore` is the zero-database default,
and it pays for that on every read: each call scans a whole JSONL file, so the
cost of ``messages_for_run`` on the newest run grows with every message ever
stored, and ``list_actions`` walks past every action the caller did not ask
for. That is fine for one user's sessions and a tax on a multi-tenant host,
which should not have to stand up a database server to stop paying it. SQLite
ships with Python; this module gives the same storage Protocol an index to
walk instead.

Same contract, so a host swaps the class in a constructor call and nothing else
changes: the store implements RunStore, ConversationStore and BlobStore with
JsonlRunStore's semantics — run ids globally unique, every read scoped by
``user_id``, integer action / conversation ids that only increase, message rows
in the shape :mod:`lithe.memory` replays, oversized action values spilled to
content-addressed blobs. ``tests/_store_contract.py`` holds both backends to
one behavioural contract for exactly that reason: a second backend that drifts
from the first is two behaviours a host has to know about.

The trade is explicit: the JSONL files can be ``grep``-ed and committed, this
database cannot. Nothing here needs a server, a driver or a migration tool —
the schema is created on first open.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import Any, cast
from collections.abc import Collection, Iterator

from lithe.bundles.store.protocol import (
    BlobStore, ConversationStore, RunStore, StoredAction, StoredMessage, StoredRun,
)

log = logging.getLogger("lithe.store")

_MEMORY = ":memory:"

# Every statement is IF NOT EXISTS, so opening a path is what lays the tables
# out: the first instance to arrive builds the schema, the next ones find it.
#
# runs.seq / messages.seq are rowids: insertion order, which is the order every
# reader returns (JsonlRunStore's file order). actions.id / conversations.id
# AUTOINCREMENT because they are public ids — a plain rowid would hand a
# deleted conversation's id to the next one created, and a host holding the
# old id would then address the new conversation.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    seq               INTEGER PRIMARY KEY,
    run_id            TEXT NOT NULL UNIQUE,
    user_id           TEXT NOT NULL,
    task              TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'running',
    final             TEXT,
    error             TEXT,
    conversation_id   INTEGER,
    model             TEXT,
    steps             INTEGER NOT NULL DEFAULT 0,
    cost              REAL NOT NULL DEFAULT 0,
    created_at        REAL,
    finished_at       REAL,
    prompt_tokens     INTEGER,
    completion_tokens INTEGER,
    cached_tokens     INTEGER,
    total_tokens      INTEGER
);
CREATE INDEX IF NOT EXISTS runs_by_user ON runs(user_id, seq);
CREATE INDEX IF NOT EXISTS runs_by_conversation ON runs(user_id, conversation_id, seq);

CREATE TABLE IF NOT EXISTS messages (
    seq          INTEGER PRIMARY KEY,
    run_id       TEXT NOT NULL,
    user_id      TEXT NOT NULL,
    role         TEXT NOT NULL,
    content      TEXT,
    tool_calls   TEXT,
    tool_name    TEXT,
    tool_call_id TEXT,
    meta         TEXT,
    subagent     TEXT,
    reasoning    TEXT
);
CREATE INDEX IF NOT EXISTS messages_by_run ON messages(run_id, user_id, seq);

CREATE TABLE IF NOT EXISTS actions (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id    TEXT NOT NULL,
    user_id   TEXT NOT NULL,
    kind      TEXT NOT NULL,
    target    TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    status    TEXT NOT NULL DEFAULT 'applied',
    subagent  TEXT
);
CREATE INDEX IF NOT EXISTS actions_by_run ON actions(run_id, user_id, id);

CREATE TABLE IF NOT EXISTS conversations (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    title   TEXT NOT NULL,
    meta    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS conversations_by_user ON conversations(user_id, id);

CREATE TABLE IF NOT EXISTS blobs (
    digest TEXT PRIMARY KEY,
    data   BLOB NOT NULL
);
"""

_INSERT_RUN = """
INSERT INTO runs (run_id, user_id, task, conversation_id, model, created_at)
VALUES (?, ?, ?, ?, ?, ?)
"""
# COALESCE on the optional fields is the fold's rule: a finish that carries no
# value for a field leaves what an earlier finish stamped, and a zero is a
# value (0 is not NULL) — "zero tokens" must never collapse into "unknown".
_FINISH_RUN = """
UPDATE runs SET
    status = ?, steps = ?, cost = ?, final = ?,
    finished_at = COALESCE(?, finished_at),
    error = COALESCE(?, error),
    prompt_tokens = COALESCE(?, prompt_tokens),
    completion_tokens = COALESCE(?, completion_tokens),
    cached_tokens = COALESCE(?, cached_tokens),
    total_tokens = COALESCE(?, total_tokens)
WHERE run_id = ?
"""
_INSERT_MESSAGE = """
INSERT INTO messages (run_id, user_id, role, content, tool_calls, tool_name,
                      tool_call_id, meta, subagent, reasoning)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""
_INSERT_ACTION = """
INSERT INTO actions (run_id, user_id, kind, target, old_value, new_value,
                     status, subagent)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""

# Honest refs are always "sha256:" + exactly 64 lowercase hex chars; the
# anchor makes forged refs (e.g. "sha256:../../.ssh/id_rsa" planted as a
# tool-visible old_value) fail validation instead of naming some other row.
_BLOB_DIGEST = re.compile(r"[0-9a-f]{64}")

# Run ids per IN (…) list. Every SQLite build bounds the host parameters of
# one statement (999 on old builds, 32766 on current ones) and a host handing
# over a whole user's history must not be the one to find the bound.
_CHUNK = 500


def _dumps(value: Any) -> str | None:
    """JSON text for a structured column; ``None`` stays SQL ``NULL``."""
    return None if value is None else json.dumps(value, ensure_ascii=False)


def _loads(text: str | None) -> Any:
    return None if text is None else json.loads(text)


def _chunks(values: Collection[str]) -> Iterator[list[str]]:
    """Deduplicated *values* in lists of at most ``_CHUNK``, for IN (…)."""
    unique = list(dict.fromkeys(values))
    for i in range(0, len(unique), _CHUNK):
        yield unique[i:i + _CHUNK]


def _marks(count: int) -> str:
    """``?, ?, ?`` placeholders for an IN (…) list of *count* values."""
    return ",".join("?" * count)


def _token_sum(runs: list[StoredRun], field: str) -> int | None:
    """Sum of the runs' *field* over those that reported one; ``None`` when
    none did — an unreported total is unknown, not zero."""
    vals = [getattr(r, field) for r in runs if getattr(r, field) is not None]
    return sum(vals) if vals else None


class SqliteRunStore(RunStore, ConversationStore, BlobStore):
    """Run / Conversation / Blob store in one SQLite database.

    The three Protocols are subclassed explicitly: mypy then proves every
    method's signature against the contract a host's code is typed on. A
    backend that drifted from it would otherwise surface as a ``TypeError``
    inside the host, on some path the store's own tests never take.

    ``spill_threshold`` is JsonlRunStore's, with the same default and the same
    meaning: an action ``old_value`` / ``new_value`` *string* longer than it is
    stored in the ``blobs`` table under its SHA-256 and the row keeps only a
    ``blob:sha256:<hex>`` ref, rehydrated on read; ``0`` disables spilling. The
    blobs are rows here instead of files, but a reverter is handed the same
    value by either store, and a value that merely looks like a ref still
    comes back as the string it is.

    ``timeout`` is the seconds a statement waits for a database file another
    connection is writing (SQLite's busy timeout) before it raises — the
    counterpart of the JSONL store's wait on its lock file.

    One connection and one re-entrant lock. The API is synchronous and
    blocking like the JSONL one — it is called from the event loop and
    possibly from other threads — so there is no pool to size: the lock
    serialises the calls. A file database runs in WAL mode, so a second
    instance (another worker, another process) reads what the first wrote
    without waiting for it, and its own writes are visible to the first at
    once.

    Durability follows JsonlRunStore's default rather than SQLite's: a commit
    reaches the operating system, not the platter (``synchronous=NORMAL``). A
    run is several commits per step and an fsync on each is the slowest thing
    a host would do here; what that costs is the last few commits after a
    power loss — an application crash loses nothing, and no committed row is
    ever half-written.

    Call :meth:`close` when done. Not for correctness — every call commits —
    but an open database keeps its ``-wal`` sidecar and, on Windows, keeps its
    directory from being removed. ``":memory:"`` gives a store that lives and
    dies with the instance.
    """

    def __init__(self, path: Path | str, *, spill_threshold: int = 8192,
                 timeout: float = 5.0) -> None:
        if str(path) == _MEMORY:
            self.path: Path | str = _MEMORY
        else:
            self.path = Path(path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.spill_threshold = spill_threshold
        self.timeout = timeout
        self._lock = threading.RLock()
        # check_same_thread=False hands the thread check to the lock: one
        # connection serves whichever thread calls the store.
        self._conn = sqlite3.connect(self.path, timeout=timeout,
                                     check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self.path != _MEMORY:
            mode = self._conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if mode != "wal":
                # A filesystem that cannot lock the WAL (some network shares)
                # is still usable, one writer or reader at a time.
                log.warning("SqliteRunStore: %s stays in %s journal mode; WAL "
                            "needs shared-memory locking the filesystem refused",
                            self.path, mode)
            self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        """Close the connection (the class docstring says when it matters)."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> SqliteRunStore:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    # -- connection discipline -------------------------------------------------
    @contextlib.contextmanager
    def _locked(self) -> Iterator[sqlite3.Connection]:
        """Hold the connection across one store call.

        Every method runs its statements in here. The connection is shared
        and opened with ``check_same_thread=False``, so this lock is what
        keeps two threads from interleaving statements on it. It is
        re-entrant because the calls nest: ``log_action`` spills through
        ``spill``, a read rehydrates through ``load``. A write commits on the
        way out, and a failed call rolls back — an action row and the blob it
        points at land together or not at all.
        """
        with self._lock:
            try:
                yield self._conn
            except BaseException:
                with contextlib.suppress(sqlite3.Error):
                    self._conn.rollback()
                raise
            self._conn.commit()

    @contextlib.contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """``_locked`` for a read-modify-write: ``BEGIN IMMEDIATE`` first.

        The default transaction is deferred, so a plain SELECT runs before any
        transaction opens; two processes merging into one conversation's meta
        would then each compute from the pre-merge value and the later write
        would drop the earlier one's keys. IMMEDIATE takes the write lock
        before the read, and the second process waits (up to ``timeout``) to
        read what the first committed.
        """
        with self._locked() as conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    # -- row → record ----------------------------------------------------------
    def _run_of(self, row: sqlite3.Row) -> StoredRun:
        return StoredRun(
            run_id=row["run_id"], user_id=row["user_id"], task=row["task"],
            status=row["status"], final=row["final"], error=row["error"],
            conversation_id=row["conversation_id"], model=row["model"],
            steps=row["steps"], cost=row["cost"],
            created_at=row["created_at"], finished_at=row["finished_at"],
            prompt_tokens=row["prompt_tokens"],
            completion_tokens=row["completion_tokens"],
            cached_tokens=row["cached_tokens"], total_tokens=row["total_tokens"])

    def _message_of(self, row: sqlite3.Row) -> dict:
        """Exactly JsonlRunStore's message row — its keys and no others, and
        ``reasoning`` only when the row carries any. Replay reads these rows
        as they are."""
        out: dict = {
            "role": row["role"], "content": row["content"],
            "tool_calls": _loads(row["tool_calls"]),
            "tool_name": row["tool_name"],
            "tool_call_id": row["tool_call_id"],
            "meta": _loads(row["meta"]), "subagent": row["subagent"]}
        if row["reasoning"] is not None:
            out["reasoning"] = _loads(row["reasoning"])
        return out

    def _action_of(self, row: sqlite3.Row) -> StoredAction:
        return StoredAction(
            run_id=row["run_id"], user_id=row["user_id"], kind=row["kind"],
            target=row["target"],
            old_value=self._unspill_value(_loads(row["old_value"])),
            new_value=self._unspill_value(_loads(row["new_value"])),
            status=row["status"], subagent=row["subagent"], id=row["id"])

    def _conversation_of(self, row: sqlite3.Row) -> dict:
        return {"id": row["id"], "user_id": row["user_id"],
                "title": row["title"], "meta": _loads(row["meta"]) or {}}

    # -- runs -----------------------------------------------------------------
    def create_run(
        self,
        run_id: str,
        user_id: str,
        task: str,
        *,
        conversation_id: int | None = None,
        model: str | None = None,
        created_at: float | None = None,
    ) -> None:
        """Record a run's header. A ``run_id`` the database already holds —
        under any user — is refused: a second run under the same id is one
        StoredRun chimera on every later read, and lets one user's finish
        overwrite another's run. The UNIQUE constraint is what makes that
        hold across processes, not only across this instance's calls."""
        try:
            with self._locked() as conn:
                conn.execute(_INSERT_RUN, (run_id, user_id, task, conversation_id,
                                           model, created_at or time.time()))
        except sqlite3.IntegrityError as exc:
            if "runs.run_id" not in str(exc):
                raise  # a NOT NULL violation is not a duplicate id
            raise ValueError(f"run_id already exists: {run_id!r} "
                             "(run ids must be globally unique)") from None

    def finish_run(
        self,
        run_id: str,
        status: str,
        steps: int,
        cost: float,
        final: str | None,
        *,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        cached_tokens: int | None = None,
        total_tokens: int | None = None,
        finished_at: float | None = None,
        error: str | None = None,
    ) -> None:
        """Close a run. An unknown ``run_id`` is neither an error nor a new
        run — the UPDATE matches nothing. A second finish overwrites the
        first's status / steps / cost / final and, like the JSONL fold,
        leaves every optional field an earlier finish stamped (the COALESCEs
        in ``_FINISH_RUN``); a reported ``0`` is a value, never "unknown"."""
        with self._locked() as conn:
            conn.execute(_FINISH_RUN, (
                status, steps, cost, final, finished_at or time.time(), error,
                prompt_tokens, completion_tokens, cached_tokens, total_tokens,
                run_id))

    def get_run(self, run_id: str, user_id: str) -> StoredRun | None:
        with self._locked() as conn:
            row = conn.execute(
                "SELECT * FROM runs WHERE run_id = ? AND user_id = ?",
                (run_id, user_id)).fetchone()
        return None if row is None else self._run_of(row)

    def list_runs(self, user_id: str, limit: int = 30) -> list[StoredRun]:
        """The user's newest ``limit`` runs, oldest first — the tail of the
        creation order, the way ``[-limit:]`` slices it."""
        with self._locked() as conn:
            rows = conn.execute(
                "SELECT * FROM runs WHERE user_id = ? ORDER BY seq DESC LIMIT ?",
                (user_id, limit)).fetchall()
        return [self._run_of(row) for row in reversed(rows)]

    # -- messages ---------------------------------------------------------------
    def add_message(self, msg: StoredMessage) -> None:
        """Append one message. ``reasoning`` is written only when there is
        any, so a reasoning-less model's row is what it was before the field
        existed."""
        with self._locked() as conn:
            conn.execute(_INSERT_MESSAGE, (
                msg.run_id, msg.user_id, msg.role, msg.content,
                _dumps(msg.tool_calls), msg.tool_name, msg.tool_call_id,
                _dumps(msg.meta), msg.subagent, _dumps(msg.reasoning)))

    def messages_for_run(self, run_id: str, user_id: str) -> list[dict]:
        return self.messages_for_runs([run_id], user_id, exclude_subagent=False)

    def messages_for_runs(
        self, run_ids: Collection[str], user_id: str, *, exclude_subagent: bool = True
    ) -> list[dict]:
        """Messages of *run_ids* for *user_id*, in the order they were
        stored — across the runs, not grouped by run (JsonlRunStore's file
        order)."""
        found: list[sqlite3.Row] = []
        with self._locked() as conn:
            for chunk in _chunks(run_ids):
                sql = (f"SELECT * FROM messages WHERE user_id = ? "
                       f"AND run_id IN ({_marks(len(chunk))})")
                if exclude_subagent:
                    # a falsy subagent (None, "") is the orchestrator's own row
                    sql += " AND (subagent IS NULL OR subagent = '')"
                found.extend(conn.execute(sql + " ORDER BY seq", (user_id, *chunk)))
        found.sort(key=lambda row: cast("int", row["seq"]))
        return [self._message_of(row) for row in found]

    # -- blob spill for large action values ------------------------------------
    def _spill_value(self, v: Any) -> Any:
        """A string over the threshold becomes its blob ref; anything else —
        a shorter string, a dict, bytes — is stored as it is. Decided on the
        value exactly as the JSONL store decides it, so the two spill the
        same rows."""
        if (self.spill_threshold and isinstance(v, str)
                and len(v) > self.spill_threshold):
            return "blob:" + self.spill(v.encode("utf-8"))
        return v

    def _unspill_value(self, v: Any) -> Any:
        if isinstance(v, str) and v.startswith("blob:"):
            try:
                return self.load(v[len("blob:"):]).decode("utf-8")
            except (OSError, UnicodeDecodeError, ValueError):
                # blob gone, or a tool-supplied literal that merely looks
                # like a ref: surface the original string rather than crash undo
                return v
        return v

    # -- actions --------------------------------------------------------------
    def log_action(
        self,
        run_id: str,
        user_id: str,
        kind: str,
        target: str,
        old_value: Any,
        new_value: Any,
        *,
        status: str = "applied",
        subagent: str | None = None,
    ) -> int:
        """Record one mutation and return its id. The row and the blobs its
        values spill to are written under one lock hold, so they commit
        together. The run need not exist: tools record side effects, and a
        missing run header must not cost an undo row."""
        with self._locked() as conn:
            cur = conn.execute(_INSERT_ACTION, (
                run_id, user_id, kind, target,
                _dumps(self._spill_value(old_value)),
                _dumps(self._spill_value(new_value)), status, subagent))
            return cast("int", cur.lastrowid)

    def list_actions(
        self,
        run_id: str,
        user_id: str,
        *,
        status_in: Collection[str] = (),
        subagent: str | None = None,
    ) -> list[StoredAction]:
        """Actions of one run by id, narrowed by status and subagent.

        ``subagent=None`` applies no filter, a string selects that
        subagent's rows, and the sentinel ``""`` the orchestrator's own (rows
        whose subagent is ``None`` or ``""``). The filters are the query's,
        so only the rows the caller asked for are read — and only those
        rehydrate a blob: the subagent engine's per-delegation snapshots and
        a run's undo do not pay for every earlier value."""
        sin = list(set(status_in))
        sql = "SELECT * FROM actions WHERE run_id = ? AND user_id = ?"
        params: list[Any] = [run_id, user_id]
        if sin:
            sql += f" AND status IN ({_marks(len(sin))})"
            params.extend(sin)
        if subagent == "":
            sql += " AND (subagent IS NULL OR subagent = '')"
        elif subagent is not None:
            sql += " AND subagent = ?"
            params.append(subagent)
        with self._locked() as conn:
            rows = conn.execute(sql + " ORDER BY id", params).fetchall()
        return [self._action_of(row) for row in rows]

    def actions_for_runs(
        self, run_ids: Collection[str], user_id: str
    ) -> list[StoredAction]:
        """Every action of the given runs, whatever its status or subagent,
        by id."""
        found: list[sqlite3.Row] = []
        with self._locked() as conn:
            for chunk in _chunks(run_ids):
                found.extend(conn.execute(
                    f"SELECT * FROM actions WHERE user_id = ? "
                    f"AND run_id IN ({_marks(len(chunk))})", (user_id, *chunk)))
        found.sort(key=lambda row: cast("int", row["id"]))
        return [self._action_of(row) for row in found]

    def get_action(self, action_id: int, user_id: str) -> StoredAction | None:
        with self._locked() as conn:
            row = conn.execute(
                "SELECT * FROM actions WHERE id = ? AND user_id = ?",
                (action_id, user_id)).fetchone()
        return None if row is None else self._action_of(row)

    def set_action_status(
        self, action_id: int, user_id: str, status: str
    ) -> StoredAction | None:
        """Mark an action (``reverted`` after an undo). ``None`` — and no
        change — for an id that does not exist or is another user's: a
        caller's next undo must not be told it reverted something."""
        with self._locked() as conn:
            cur = conn.execute(
                "UPDATE actions SET status = ? WHERE id = ? AND user_id = ?",
                (status, action_id, user_id))
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
        return self._action_of(row)

    # -- conversations --------------------------------------------------------
    def create_conversation(
        self, user_id: str, title: str, *, meta: dict | None = None
    ) -> dict:
        """A new conversation row ``{"id", "user_id", "title", "meta"}``. Ids
        come from the table's AUTOINCREMENT counter: unique across every
        user, and never reused after a delete. ``meta`` is copied — a host
        mutating the dict it passed must not rewrite what was stored."""
        own = dict(meta or {})
        with self._locked() as conn:
            cur = conn.execute(
                "INSERT INTO conversations (user_id, title, meta) VALUES (?, ?, ?)",
                (user_id, title, _dumps(own)))
            return {"id": cast("int", cur.lastrowid), "user_id": user_id,
                    "title": title, "meta": own}

    def get_conversation(
        self, conversation_id: int, user_id: str
    ) -> dict | None:
        with self._locked() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ? AND user_id = ?",
                (conversation_id, user_id)).fetchone()
        return None if row is None else self._conversation_of(row)

    def list_conversations(self, user_id: str, limit: int = 40) -> list[dict]:
        """The user's newest ``limit`` conversations, oldest first."""
        with self._locked() as conn:
            rows = conn.execute(
                "SELECT * FROM conversations WHERE user_id = ? "
                "ORDER BY id DESC LIMIT ?", (user_id, limit)).fetchall()
        return [self._conversation_of(row) for row in reversed(rows)]

    def rename_conversation(
        self, conversation_id: int, user_id: str, title: str
    ) -> None:
        with self._locked() as conn:
            conn.execute(
                "UPDATE conversations SET title = ? WHERE id = ? AND user_id = ?",
                (title, conversation_id, user_id))

    def update_conversation_meta(
        self, conversation_id: int, user_id: str, meta: dict
    ) -> int:
        """Merge *meta* into the conversation's meta — patch semantics, an
        update never drops keys it does not name. ``0`` for an unknown or
        foreign conversation, ``1`` otherwise."""
        patch = dict(meta or {})
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT meta FROM conversations WHERE id = ? AND user_id = ?",
                (conversation_id, user_id)).fetchone()
            if row is None:
                return 0
            merged = {**cast("dict", _loads(row["meta"]) or {}), **patch}
            conn.execute("UPDATE conversations SET meta = ? WHERE id = ?",
                         (_dumps(merged), conversation_id))
            return 1

    def delete_conversation(self, conversation_id: int, user_id: str) -> int:
        """Remove the conversation row: ``1`` if it was this user's, else
        ``0``. The runs keep their ``conversation_id`` — they are still the
        user's history and still revertible — as under the append-only
        store, where a delete is a tombstone and the runs stay."""
        with self._locked() as conn:
            cur = conn.execute(
                "DELETE FROM conversations WHERE id = ? AND user_id = ?",
                (conversation_id, user_id))
            return cur.rowcount

    def runs_for_conversation(
        self, conversation_id: int, user_id: str
    ) -> list[StoredRun]:
        """Every run of the conversation, in creation order, however many."""
        with self._locked() as conn:
            rows = conn.execute(
                "SELECT * FROM runs WHERE user_id = ? AND conversation_id = ? "
                "ORDER BY seq", (user_id, conversation_id)).fetchall()
        return [self._run_of(row) for row in rows]

    def conversation_summaries(
        self, user_id: str, limit: int = 40
    ) -> list[dict]:
        """One aggregated row per conversation of the user, newest activity
        first — JsonlRunStore's rows down to the field.

        Activity is the last run's ``finished_at`` or ``created_at``. Token
        totals sum the runs that reported them: a conversation whose runs
        never reported a field reads ``None`` there ("unknown"), while a run
        that reported ``0`` makes it ``0``. The aggregation is done over the
        user's runs in Python rather than GROUP BY — "sum of the reported
        values, else None" and "last run by creation order" are a line each
        here and a CASE expression each in SQL, and the indexed query already
        did the part that was a file scan."""
        with self._locked() as conn:
            convs = [self._conversation_of(row) for row in conn.execute(
                "SELECT * FROM conversations WHERE user_id = ? ORDER BY id",
                (user_id,))]
            by_conv: dict[int, list[StoredRun]] = {}
            for row in conn.execute(
                    "SELECT * FROM runs WHERE user_id = ? AND conversation_id "
                    "IS NOT NULL ORDER BY seq", (user_id,)):
                run = self._run_of(row)
                by_conv.setdefault(cast("int", run.conversation_id), []).append(run)
        summaries = []
        for conv in convs:
            rs = by_conv.get(conv["id"], [])
            last = rs[-1] if rs else None
            summaries.append({
                "id": conv["id"],
                "title": conv["title"],
                "meta": conv["meta"],
                "n_runs": len(rs),
                "last_status": last.status if last else None,
                "last_task": last.task if last else None,
                "last_model": last.model if last else None,
                "updated_at": (last.finished_at or last.created_at) if last
                              else None,
                "total_cost": sum(r.cost for r in rs) if rs else 0.0,
                "prompt_tokens": _token_sum(rs, "prompt_tokens"),
                "completion_tokens": _token_sum(rs, "completion_tokens"),
                "cached_tokens": _token_sum(rs, "cached_tokens"),
                "total_tokens": _token_sum(rs, "total_tokens"),
            })
        # Newest activity first; stamped rows by time, unstamped ones (a run
        # created without a timestamp) keep creation order after them.
        stamped = [s for s in summaries if s["updated_at"] is not None]
        unstamped = [s for s in summaries if s["updated_at"] is None]
        stamped.sort(key=lambda s: s["updated_at"], reverse=True)
        return (stamped + unstamped)[:limit]

    def messages_for_conversation(
        self, conversation_id: int, user_id: str, *, exclude_subagent: bool = True
    ) -> list[dict]:
        """The conversation's runs' messages, in stored order. The run ids
        are the user's own runs of that conversation, so another user's run
        tagged with the same id contributes nothing."""
        with self._locked() as conn:
            rids = [row[0] for row in conn.execute(
                "SELECT run_id FROM runs WHERE user_id = ? AND "
                "conversation_id = ? ORDER BY seq", (user_id, conversation_id))]
        return self.messages_for_runs(rids, user_id,
                                      exclude_subagent=exclude_subagent)

    # -- blobs ----------------------------------------------------------------
    def spill(self, blob: bytes) -> str:
        """Store *blob* under its SHA-256 and return the ``sha256:<hex>`` ref.
        Content-addressed: the same bytes always give the same ref, and a
        second spill of them writes nothing (INSERT OR IGNORE). Anything that
        is not bytes is stored as its ``str()`` in UTF-8 — JsonlRunStore's
        rule, kept so the two stores agree on what a ref names."""
        data = blob if isinstance(blob, (bytes, bytearray)) else str(blob).encode()
        digest = hashlib.sha256(data).hexdigest()
        with self._locked() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO blobs (digest, data) VALUES (?, ?)",
                (digest, bytes(data)))
        return f"sha256:{digest}"

    def load(self, ref: str) -> bytes:
        """The bytes behind *ref*. ``ValueError`` for a ref that is not
        ``sha256:`` + 64 lowercase hex chars — a forged path planted as a
        tool-visible value fails here instead of naming some other row — and
        for a blob whose bytes no longer hash to its name;
        ``FileNotFoundError`` for a well-formed ref whose blob is gone, the
        way the JSONL store's missing file does, so a host handles both
        stores the same way."""
        digest = ref.split(":", 1)[-1]
        if not _BLOB_DIGEST.fullmatch(digest):
            raise ValueError(f"invalid blob ref: {ref!r}")
        with self._locked() as conn:
            row = conn.execute(
                "SELECT data FROM blobs WHERE digest = ?", (digest,)).fetchone()
        if row is None:
            raise FileNotFoundError(f"blob {digest[:12]}… is missing")
        data = bytes(row["data"])
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"blob {digest[:12]}… is corrupt (digest mismatch)")
        return data


__all__ = ["SqliteRunStore"]
