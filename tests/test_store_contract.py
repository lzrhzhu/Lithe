"""Both storage backends through the one store contract.

``_store_contract.StoreContract`` is what a host may rely on a store for; the
two concrete classes here each supply a store and inherit every test, so the
JSONL reference and the SQLite backend are held to the same behaviour by the
same assertions. A failure names the backend — that is the point: the SQLite
store must be a drop-in for the JSONL one, and the contract is what says so.

The two tests at the end are SQLite's alone: the things that follow from
being one database file rather than a directory of streams.
"""
from __future__ import annotations

import pytest

from _store_contract import StoreContract
from lithe.bundles import StoredMessage
from lithe.bundles.store.jsonl import JsonlRunStore
from lithe.bundles.store.sqlite import SqliteRunStore


class TestJsonlRunStore(StoreContract):
    """The reference implementation: the contract is its behaviour, written down."""

    @pytest.fixture
    def store(self, tmp_path):
        return JsonlRunStore(tmp_path / "runs")

    def reopen(self, store):
        return JsonlRunStore(store.root)

    def corrupt_blob(self, store, ref):
        (store.root / "blobs" / ref.split(":", 1)[1]).write_bytes(b"trunc")


class TestSqliteRunStore(StoreContract):
    @pytest.fixture
    def store(self, tmp_path):
        store = SqliteRunStore(tmp_path / "lithe.sqlite")
        yield store
        store.close()

    def reopen(self, store):
        return SqliteRunStore(store.path)

    def corrupt_blob(self, store, ref):
        with store._locked() as conn:
            conn.execute("UPDATE blobs SET data = ? WHERE digest = ?",
                         (b"trunc", ref.split(":", 1)[1]))


def test_sqlite_in_memory_database():
    """:memory: is a whole store that lives and dies with the instance. What
    another backend keeps in a directory — spilled blobs included — is in the
    database itself, and no other instance sees any of it."""
    with SqliteRunStore(":memory:", spill_threshold=16) as store:
        assert store.path == ":memory:"
        store.create_run("r", "u", "t")
        store.log_action("r", "u", "file_write", "a.txt", None, "x" * 40)
        store.finish_run("r", "done", 1, 0.0, "ok", total_tokens=0)
        conv = store.create_conversation("u", "c")
        assert store.get_run("r", "u").status == "done"
        assert store.get_action(1, "u").new_value == "x" * 40
        assert store.get_conversation(conv["id"], "u")["title"] == "c"
    assert SqliteRunStore(":memory:").get_run("r", "u") is None


def test_sqlite_two_instances_on_one_file_see_each_other(tmp_path):
    """Two instances over one path — two workers, two processes — read each
    other's writes at once: each statement sees the other's last commit, ids
    come from the tables' own counters so they never collide, and the
    duplicate-run guard holds across instances."""
    path = tmp_path / "lithe.sqlite"
    a = SqliteRunStore(path)
    b = SqliteRunStore(path, timeout=1.5)
    try:
        assert path.is_file()
        assert b._conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert b._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 1500

        a.create_run("r1", "u", "one")
        b.create_run("r2", "u", "two")
        with pytest.raises(ValueError, match="globally unique"):
            b.create_run("r1", "u", "again")
        assert [r.run_id for r in b.list_runs("u")] == ["r1", "r2"]

        ids = [a.log_action("r1", "u", "k", "a", None, "x" * 9000),
               b.log_action("r2", "u", "k", "b", None, "y" * 9000),
               a.log_action("r1", "u", "k", "c", None, None)]
        assert len(set(ids)) == 3
        assert [x.target for x in b.actions_for_runs(["r1", "r2"], "u")] == ["a", "b", "c"]
        # a blob spilled through one connection loads through the other
        assert b.get_action(ids[0], "u").new_value == "x" * 9000

        a.add_message(StoredMessage(role="user", content="hi", run_id="r1", user_id="u"))
        assert [m["content"] for m in b.messages_for_run("r1", "u")] == ["hi"]
        conv = a.create_conversation("u", "c")
        b.rename_conversation(conv["id"], "u", "renamed")
        assert a.get_conversation(conv["id"], "u")["title"] == "renamed"
        a.update_conversation_meta(conv["id"], "u", {"k": 1})
        b.update_conversation_meta(conv["id"], "u", {"k2": 2})
        assert a.get_conversation(conv["id"], "u")["meta"] == {"k": 1, "k2": 2}
        a.finish_run("r1", "done", 1, 0.0, "ok")
        assert b.get_run("r1", "u").status == "done"
    finally:
        a.close()
        b.close()

    # and a later instance over the same file finds all of it, ids continuing
    with SqliteRunStore(path) as later:
        assert later.get_run("r1", "u").status == "done"
        assert later.get_action(ids[0], "u").new_value == "x" * 9000
        assert later.log_action("r1", "u", "k", "d", None, None) == ids[2] + 1
