"""The store contract: one behavioural suite, every storage backend through it.

:class:`~lithe.bundles.store.jsonl.JsonlRunStore` is the reference backend and
:class:`~lithe.bundles.store.sqlite.SqliteRunStore` the second; a host picks
one in a constructor call and must get the same behaviour from either. So what
"a store does" is written down once, here, as behaviour a host can see — never
as a look at files or tables — and each backend's test class inherits it.
Every assertion was taken from JsonlRunStore's actual behaviour, not from what
the Protocol's text seemed to promise.

A concrete class supplies the ``store`` fixture and two hooks (``reopen``,
``corrupt_blob``): where the rows live is the one thing the contract
deliberately leaves open. A backend whose data does not outlive its instance
sets ``can_reopen = False``; the one test that needs a second instance skips.
"""
from __future__ import annotations

import hashlib
import re
import time

import pytest

from _fakes import FakeTransport, resp, tc
from lithe import (
    AgentContext, EventType, LLMConfig, ToolRegistry, replay_messages,
)
from lithe.bundles import AgentHost, StoredMessage, undo_run
from lithe.bundles.workspace import Workspace, register_file_tools

# What a message reader returns, and nothing else: the keys replay consumes.
MESSAGE_KEYS = {"role", "content", "tool_calls", "tool_name", "tool_call_id",
                "meta", "subagent"}
SUMMARY_KEYS = {"id", "title", "meta", "n_runs", "last_status", "last_task",
                "last_model", "updated_at", "total_cost", "prompt_tokens",
                "completion_tokens", "cached_tokens", "total_tokens"}


def _count_loads(store, monkeypatch) -> dict:
    """Wrap ``store.load`` so a test can count the blobs one read rehydrated."""
    loads = {"n": 0}
    real = store.load

    def counting(ref):
        loads["n"] += 1
        return real(ref)

    monkeypatch.setattr(store, "load", counting)
    return loads


def _msg(role, content, run_id, user_id="u1", **extra):
    return StoredMessage(role=role, content=content, run_id=run_id,
                         user_id=user_id, **extra)


class StoreContract:
    """Inherited by every backend's test class; never collected on its own."""

    can_reopen: bool = True

    @pytest.fixture
    def store(self):
        """A fresh, empty store. Each backend's test class supplies it."""
        raise NotImplementedError

    def reopen(self, store):
        """A second instance over the same durable location as *store*."""
        raise NotImplementedError

    def corrupt_blob(self, store, ref: str) -> None:
        """Replace the bytes kept under the valid *ref*, keeping its name."""
        raise NotImplementedError

    # -- runs -------------------------------------------------------------------
    def test_run_lifecycle_and_fields(self, store):
        store.create_run("r1", "u1", "do the task", conversation_id=7, model="m")
        run = store.get_run("r1", "u1")
        assert run is not None and (run.run_id, run.user_id) == ("r1", "u1")
        assert (run.task, run.status, run.model, run.conversation_id) == (
            "do the task", "running", "m", 7)
        assert (run.final, run.error, run.steps, run.cost) == (None, None, 0, 0.0)
        # stamped by the store, and nothing finished yet
        assert run.created_at is not None and run.finished_at is None
        assert (run.prompt_tokens, run.completion_tokens, run.cached_tokens,
                run.total_tokens) == (None,) * 4

        t0 = time.time()
        store.finish_run("r1", "done", 3, 0.25, "the answer", prompt_tokens=0,
                         cached_tokens=8, total_tokens=0)
        run = store.get_run("r1", "u1")
        assert (run.status, run.steps, run.cost, run.final) == (
            "done", 3, 0.25, "the answer")
        assert run.finished_at is not None and run.finished_at >= t0 - 1
        # a reported zero is a value: "zero tokens" never reads as "unknown"
        assert (run.prompt_tokens, run.completion_tokens, run.cached_tokens,
                run.total_tokens) == (0, None, 8, 0)

        # an explicit stamp is kept, never replaced by the clock; a failure keeps its diagnostic
        store.create_run("r2", "u1", "t2", created_at=123.5)
        store.finish_run("r2", "failed", 1, 0.0, None, finished_at=456.5,
                         error="ConnectError: down")
        r2 = store.get_run("r2", "u1")
        assert (r2.status, r2.created_at, r2.finished_at, r2.final, r2.error) == (
            "failed", 123.5, 456.5, None, "ConnectError: down")

        # closing a run the store never saw neither raises nor creates it
        store.finish_run("never-created", "done", 1, 0.0, "x")
        assert store.get_run("never-created", "u1") is None
        assert [r.run_id for r in store.list_runs("u1")] == ["r1", "r2"]

    def test_duplicate_run_id_refused(self, store):
        """One run id, one run: a second header under the same id folds into a
        chimera of the two, lists twice, and lets one user's finish overwrite
        the other's run — so the write side refuses it, whoever asks."""
        store.create_run("r1", "u1", "first")
        with pytest.raises(ValueError, match="globally unique"):
            store.create_run("r1", "u1", "again, same user")
        with pytest.raises(ValueError, match="globally unique"):
            store.create_run("r1", "u2", "another user wants the id")
        if self.can_reopen:
            with pytest.raises(ValueError, match="globally unique"):
                self.reopen(store).create_run("r1", "u1", "from a new instance")
        assert [r.task for r in store.list_runs("u1")] == ["first"]
        assert store.get_run("r1", "u2") is None

    def test_reads_are_user_scoped(self, store):
        """A multi-tenant host's one rule: no read of one user reaches
        another's rows, and no write of one user touches them."""
        store.create_run("r1", "u1", "t", conversation_id=3)
        store.add_message(_msg("user", "secret", "r1"))
        aid = store.log_action("r1", "u1", "file_write", "a.txt", None, "x")
        cid = store.create_conversation("u1", "private", meta={"k": "v"})["id"]

        assert store.get_run("r1", "u2") is None
        assert store.list_runs("u2") == []
        assert store.messages_for_run("r1", "u2") == []
        assert store.messages_for_runs(["r1"], "u2", exclude_subagent=False) == []
        assert store.list_actions("r1", "u2") == []
        assert store.actions_for_runs(["r1"], "u2") == []
        assert store.get_action(aid, "u2") is None
        assert store.get_conversation(cid, "u2") is None
        assert store.list_conversations("u2") == []
        assert store.runs_for_conversation(3, "u2") == []
        assert store.messages_for_conversation(3, "u2") == []
        assert store.conversation_summaries("u2") == []

        assert store.set_action_status(aid, "u2", "reverted") is None
        assert store.update_conversation_meta(cid, "u2", {"k": "hijacked"}) == 0
        assert store.delete_conversation(cid, "u2") == 0
        store.rename_conversation(cid, "u2", "hijacked")
        assert store.get_action(aid, "u1").status == "applied"
        assert store.get_conversation(cid, "u1") == {
            "id": cid, "user_id": "u1", "title": "private", "meta": {"k": "v"}}

        # the other user's rows are theirs alone — the ids are one sequence
        other = store.log_action("r2", "u2", "file_write", "b.txt", None, "y")
        assert other == aid + 1
        assert [a.target for a in store.list_actions("r2", "u2")] == ["b.txt"]
        assert store.get_action(other, "u1") is None

    def test_list_runs_order_and_limit(self, store):
        for i in range(1, 36):
            store.create_run(f"r{i}", "u1", f"t{i}")
        store.finish_run("r1", "done", 1, 0.0, None, finished_at=999.0)
        # creation order, oldest first — not the order the runs finished in
        ids = [r.run_id for r in store.list_runs("u1")]
        assert ids == [f"r{i}" for i in range(6, 36)]        # the default 30: the newest
        assert [r.run_id for r in store.list_runs("u1", limit=2)] == ["r34", "r35"]
        assert [r.run_id for r in store.list_runs("u1", limit=100)] == [
            f"r{i}" for i in range(1, 36)]

    # -- messages ---------------------------------------------------------------
    def test_messages_order_filters_and_reasoning(self, store):
        calls = [{"id": "c1", "type": "function",
                  "function": {"name": "f", "arguments": "{}"}}]
        think = [{"type": "thinking", "thinking": "先想", "signature": "sig"}]
        meta = {"ok": True, "summary": "s", "ui": [{"type": "file_change", "path": "a"}]}
        store.create_run("r1", "u1", "t")
        store.add_message(_msg("user", "问一下", "r1"))
        store.add_message(_msg("assistant", "", "r1", tool_calls=calls, reasoning=think))
        store.add_message(_msg("tool", "out", "r1", tool_name="f", tool_call_id="c1",
                               meta=meta))
        # a second run's row lands between the first run's: order is the order stored
        store.create_run("r2", "u1", "t2")
        store.add_message(_msg("user", "q2", "r2"))
        store.add_message(_msg("assistant", "delegated", "r1", subagent="w:1"))
        store.add_message(_msg("assistant", "own, empty tag", "r1", subagent=""))
        store.add_message(_msg("assistant", "plain", "r1"))

        rows = store.messages_for_run("r1", "u1")
        assert [r["content"] for r in rows] == ["问一下", "", "out", "delegated",
                                                "own, empty tag", "plain"]
        assert all(set(r) == MESSAGE_KEYS for r in rows if r is not rows[1])
        assert set(rows[1]) == MESSAGE_KEYS | {"reasoning"}
        assert rows[0] == {"role": "user", "content": "问一下", "tool_calls": None,
                           "tool_name": None, "tool_call_id": None, "meta": None,
                           "subagent": None}
        assert rows[1]["tool_calls"] == calls and rows[1]["reasoning"] == think
        assert rows[2] == {"role": "tool", "content": "out", "tool_calls": None,
                           "tool_name": "f", "tool_call_id": "c1", "meta": meta,
                           "subagent": None}
        # what the reader returns is what replay consumes, as it is
        replayed = replay_messages(rows)
        assert replayed[1]["tool_calls"][0]["id"] == "c1"
        assert replayed[1]["reasoning"] == think
        assert replayed[2] == {"role": "tool", "tool_call_id": "c1", "content": "out"}

        # a subagent row is excluded by default; None and "" are the orchestrator's own
        both = ["问一下", "", "out", "q2", "own, empty tag", "plain"]
        assert [r["content"] for r in store.messages_for_runs(["r1", "r2"], "u1")] == both
        assert [r["content"] for r in store.messages_for_runs(["r2", "r1"], "u1")] == both
        everything = store.messages_for_runs(["r1", "r2"], "u1", exclude_subagent=False)
        assert [r["content"] for r in everything] == both[:4] + ["delegated"] + both[4:]
        assert store.messages_for_runs([], "u1") == []

        # a tool_calls given as a JSON string stays that string; a None content stays None
        store.add_message(_msg("assistant", None, "r2", tool_calls='[{"id": "c9"}]',
                               meta="not a dict"))
        last = store.messages_for_run("r2", "u1")[-1]
        assert (last["content"], last["tool_calls"], last["meta"]) == (
            None, '[{"id": "c9"}]', "not a dict")

    # -- actions ----------------------------------------------------------------
    def test_actions_ids_and_status(self, store):
        # one increasing sequence from 1 across runs and users — and an action
        # may name a run the store never saw (tools record side effects)
        ids = [store.log_action("r1", "u1", "file_write", "a.txt", None, "data"),
               store.log_action("r2", "u1", "file_edit", "a.txt", "data", "data2",
                                status="approved", subagent="w1"),
               store.log_action("r9", "u2", "file_write", "b.txt",
                                {"k": [1, 2.5, None, True]}, [1, "x"], status="proposed")]
        assert ids == [1, 2, 3]
        second = store.get_action(2, "u1")
        assert (second.id, second.run_id, second.user_id, second.kind, second.target,
                second.old_value, second.new_value, second.status,
                second.subagent) == (2, "r2", "u1", "file_edit", "a.txt", "data",
                                     "data2", "approved", "w1")
        first = store.get_action(1, "u1")
        assert (first.status, first.subagent, first.old_value) == ("applied", None, None)
        # structured values come back as structures, not text
        third = store.get_action(3, "u2")
        assert (third.old_value, third.new_value) == ({"k": [1, 2.5, None, True]}, [1, "x"])

        # marking returns the updated row, and every read reflects it
        updated = store.set_action_status(1, "u1", "reverted")
        assert (updated.id, updated.status, updated.target) == (1, "reverted", "a.txt")
        assert store.get_action(1, "u1").status == "reverted"
        assert [a.id for a in store.list_actions("r1", "u1")] == [1]        # no status filter
        assert store.list_actions("r1", "u1", status_in=("applied",)) == []
        assert [a.id for a in store.list_actions("r1", "u1",
                                                 status_in=("applied", "reverted"))] == [1]
        # an unknown id is None and stays nothing
        assert store.get_action(999, "u1") is None
        assert store.set_action_status(999, "u1", "reverted") is None
        assert store.get_action(999, "u1") is None

    def test_actions_filters_and_user_scope(self, store, monkeypatch):
        big = "v" * (store.spill_threshold + 100)
        store.log_action("r1", "u1", "k", "own", None, "1")
        store.log_action("r1", "u1", "k", "own-pending", None, "2", status="pending",
                         subagent="")
        store.log_action("r1", "u1", "k", "w1", big, big, subagent="w1")
        store.log_action("r1", "u1", "k", "w2", big, big, subagent="w2",
                         status="approved")
        store.log_action("r2", "u1", "k", "other-run", None, "3")
        store.log_action("r1", "u2", "k", "other-user", None, "4")

        def targets(**filters):
            return [a.target for a in store.list_actions("r1", "u1", **filters)]

        assert targets() == ["own", "own-pending", "w1", "w2"]              # by id
        # the sentinel "" is the orchestrator's own rows: subagent None or ""
        assert targets(subagent="") == ["own", "own-pending"]
        assert targets(subagent="w1") == ["w1"]
        assert targets(subagent="w:missing") == []
        assert targets(status_in=("approved", "pending")) == ["own-pending", "w2"]
        assert targets(status_in=("approved",), subagent="w2") == ["w2"]
        assert targets(status_in=("approved",), subagent="") == []
        # actions_for_runs spans the runs given, whatever the status or subagent, by id
        both = store.actions_for_runs(["r2", "r1"], "u1")
        assert [a.target for a in both] == ["own", "own-pending", "w1", "w2", "other-run"]
        assert [a.target for a in store.actions_for_runs(["r1"], "u2")] == ["other-user"]
        assert store.actions_for_runs([], "u1") == []
        assert store.list_actions("no-such-run", "u1") == []

        # a filtered-out row is never rehydrated: a subagent's snapshot and a
        # run's undo do not pay for other rows' blobs
        loads = _count_loads(store, monkeypatch)
        rows = store.list_actions("r1", "u1", subagent="w2")
        assert [a.target for a in rows] == ["w2"]
        assert (rows[0].old_value, rows[0].new_value) == (big, big)
        assert loads["n"] == 2, "only the selected row's old and new are rehydrated"

    # -- blobs ------------------------------------------------------------------
    def test_blob_refs_are_validated_and_verified(self, store):
        payload = b"payload \x00\xff"
        ref = store.spill(payload)
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", ref)
        assert store.load(ref) == payload
        assert hashlib.sha256(payload).hexdigest() == ref.split(":", 1)[1]
        assert store.spill(payload) == ref          # content-addressed: idempotent
        assert store.load(store.spill("text")) == b"text"

        # validated before anything is looked up: a path planted where a tool's
        # value goes (an old_value) cannot be made to name another blob
        forged = ["sha256:../../secret.txt", "sha256:../..%2fsecret",
                  "sha256:" + "A" * 64,              # uppercase is not the digest
                  "sha256:" + "a" * 63, ""]
        for bad in forged + ["blob:" + ref]:         # the prefixed form is not a ref
            with pytest.raises(ValueError, match="invalid blob ref"):
                store.load(bad)
        # a well-formed ref to nothing raises; it is never served as empty bytes
        with pytest.raises((OSError, ValueError)):
            store.load("sha256:" + "0" * 64)
        # and bytes that no longer hash to their name are refused, not returned
        self.corrupt_blob(store, ref)
        with pytest.raises(ValueError, match="corrupt"):
            store.load(ref)

    def test_action_values_spill_and_rehydrate(self, store, monkeypatch):
        """A value over the threshold is kept out of the row and fetched back
        on read; the reader cannot tell, and a reverter sees the full value."""
        loads = _count_loads(store, monkeypatch)
        thr = store.spill_threshold
        assert thr > 0
        at_limit, over = "x" * thr, "y" * (thr + 1)
        row = store.get_action(
            store.log_action("r1", "u1", "file_write", "big.txt", at_limit, over), "u1")
        assert (row.old_value, row.new_value) == (at_limit, over)
        assert loads["n"] == 1, "only the value over the threshold went through a blob"

        # counted in characters, not bytes; only strings spill — a large
        # structure is kept whole
        wide = "é" * (thr + 1)
        structure = {"lines": ["z" * (thr + 1)] * 3}
        loads["n"] = 0
        row = store.get_action(
            store.log_action("r1", "u1", "k", "t", wide, structure), "u1")
        assert (row.old_value, row.new_value) == (wide, structure)
        assert loads["n"] == 1

        # a tool-supplied literal that merely looks like a ref — invalid, or
        # naming a blob that is not there — comes back as the string it is
        forged = "blob:sha256:../../secret.txt"
        dangling = "blob:sha256:" + "0" * 64
        row = store.get_action(
            store.log_action("r1", "u1", "k", "t", forged, dangling), "u1")
        assert (row.old_value, row.new_value) == (forged, dangling)

        # spill_threshold=0 keeps every value in the row
        store.spill_threshold = 0
        loads["n"] = 0
        huge = "w" * (thr * 3)
        row = store.get_action(store.log_action("r1", "u1", "k", "t", huge, None), "u1")
        assert row.old_value == huge and loads["n"] == 0

    # -- conversations ----------------------------------------------------------
    def test_conversations_lifecycle(self, store):
        meta = {"workspace": "/w", "profile": "zhipu"}
        first = store.create_conversation("u1", "first", meta=meta)
        meta["mutated"] = "after the call"            # the store kept its own copy
        assert first == {"id": 1, "user_id": "u1", "title": "first",
                         "meta": {"workspace": "/w", "profile": "zhipu"}}
        second = store.create_conversation("u1", "second")
        theirs = store.create_conversation("u2", "theirs")
        assert (second["id"], theirs["id"]) == (2, 3)  # ids are one sequence
        assert second["meta"] == {}
        assert store.get_conversation(1, "u1") == first
        assert store.get_conversation(1, "u2") is None
        assert store.get_conversation(999, "u1") is None

        # meta updates merge — never replace — and an unknown or foreign one is
        # a 0, not an error
        assert store.update_conversation_meta(1, "u1", {"model": "glm"}) == 1
        assert store.update_conversation_meta(1, "u1", {"profile": "other"}) == 1
        assert store.update_conversation_meta(1, "u1", None) == 1
        assert store.get_conversation(1, "u1")["meta"] == {
            "workspace": "/w", "profile": "other", "model": "glm"}
        assert store.update_conversation_meta(999, "u1", {"x": 1}) == 0
        assert store.update_conversation_meta(theirs["id"], "u1", {"x": 1}) == 0
        assert store.get_conversation(theirs["id"], "u2")["meta"] == {}

        store.rename_conversation(1, "u1", "renamed")
        store.rename_conversation(1, "u2", "hijacked")
        store.rename_conversation(999, "u1", "nothing")
        assert store.get_conversation(1, "u1")["title"] == "renamed"

        # a user's own, oldest first; the newest `limit` of them
        assert [c["id"] for c in store.list_conversations("u1")] == [1, 2]
        assert [c["id"] for c in store.list_conversations("u1", limit=1)] == [2]
        assert [c["id"] for c in store.list_conversations("u2")] == [3]
        assert store.list_conversations("nobody") == []

        # deleting removes it for good; again, or by another user, is a 0
        assert store.delete_conversation(2, "u1") == 1
        assert store.delete_conversation(2, "u1") == 0
        assert store.delete_conversation(1, "u2") == 0
        assert store.get_conversation(2, "u1") is None
        assert [c["id"] for c in store.list_conversations("u1")] == [1]
        # a deleted id is never handed to the next conversation created
        assert store.delete_conversation(theirs["id"], "u2") == 1
        assert store.create_conversation("u1", "third")["id"] == 4

    def test_conversation_summaries(self, store):
        older = store.create_conversation("u1", "older", meta={"workspace": "/w"})["id"]
        newer = store.create_conversation("u1", "newer")["id"]
        empty = store.create_conversation("u1", "no runs")["id"]
        theirs = store.create_conversation("u2", "theirs")["id"]
        store.create_run("a1", "u1", "task A1", conversation_id=older, model="m1",
                         created_at=100.0)
        store.finish_run("a1", "done", 1, 0.1, "a1 done", prompt_tokens=50,
                         completion_tokens=10, total_tokens=60, finished_at=101.0)
        store.create_run("b1", "u1", "task B1", conversation_id=newer, model="m2",
                         created_at=200.0)
        store.finish_run("b1", "done", 2, 0.25, "b1 done", prompt_tokens=70,
                         completion_tokens=30, total_tokens=100, finished_at=201.0)
        store.create_run("a2", "u1", "task A2", conversation_id=older, model="m1",
                         created_at=300.0)
        store.finish_run("a2", "failed", 1, 0.05, None, prompt_tokens=0,
                         total_tokens=15, finished_at=301.0)
        # never finished: it is still the last run, and its creation is the activity
        store.create_run("a3", "u1", "task A3", conversation_id=older, model="m1",
                         created_at=400.0)
        store.create_run("x1", "u2", "other user", conversation_id=theirs,
                         created_at=999.0)
        store.finish_run("x1", "done", 1, 5.0, "x", total_tokens=7, finished_at=999.0)
        # in no conversation of this user's: counted nowhere
        store.create_run("solo", "u1", "no conversation", created_at=1000.0)
        store.create_run("x2", "u2", "misfiled", conversation_id=older)

        assert store.conversation_summaries("nobody") == []
        rows = store.conversation_summaries("u1")
        # newest activity first; a conversation without activity lists last
        assert [r["id"] for r in rows] == [older, newer, empty]
        top = rows[0]
        assert set(top) == SUMMARY_KEYS
        assert (top["title"], top["meta"], top["n_runs"]) == ("older", {"workspace": "/w"}, 3)
        assert (top["last_status"], top["last_task"], top["last_model"],
                top["updated_at"]) == ("running", "task A3", "m1", 400.0)
        assert top["total_cost"] == pytest.approx(0.15)
        # token totals sum the runs that reported: a reported 0 is 0, a field no
        # run reported stays None ("unknown")
        assert (top["prompt_tokens"], top["completion_tokens"], top["cached_tokens"],
                top["total_tokens"]) == (50, 10, None, 75)
        assert rows[1] == {"id": newer, "title": "newer", "meta": {}, "n_runs": 1,
                           "last_status": "done", "last_task": "task B1",
                           "last_model": "m2", "updated_at": 201.0,
                           "total_cost": 0.25, "prompt_tokens": 70,
                           "completion_tokens": 30, "cached_tokens": None,
                           "total_tokens": 100}
        assert rows[2] == {"id": empty, "title": "no runs", "meta": {}, "n_runs": 0,
                           "last_status": None, "last_task": None, "last_model": None,
                           "updated_at": None, "total_cost": 0.0,
                           "prompt_tokens": None, "completion_tokens": None,
                           "cached_tokens": None, "total_tokens": None}
        assert [r["id"] for r in store.conversation_summaries("u1", limit=1)] == [older]
        # the other user's summary counts their run, and not the misfiled one
        theirs_rows = store.conversation_summaries("u2")
        assert [(r["id"], r["n_runs"], r["total_tokens"]) for r in theirs_rows] == [
            (theirs, 1, 7)]

    def test_messages_for_conversation(self, store):
        cid = store.create_conversation("u1", "c")["id"]
        store.create_run("r1", "u1", "t1", conversation_id=cid)
        store.add_message(_msg("user", "q1", "r1"))
        store.add_message(_msg("assistant", "a1", "r1"))
        store.create_run("r2", "u1", "t2", conversation_id=cid)
        store.add_message(_msg("user", "q2", "r2"))
        store.add_message(_msg("assistant", "a2", "r2", subagent="sub"))
        # a sessionless run is in no conversation ...
        store.create_run("solo", "u1", "solo task")
        store.add_message(_msg("user", "solo", "solo"))
        # ... and another user's run under the same conversation id is this user's business only
        store.create_run("z1", "u2", "t", conversation_id=cid)
        store.add_message(_msg("user", "other", "z1", user_id="u2"))

        assert [r.run_id for r in store.runs_for_conversation(cid, "u1")] == ["r1", "r2"]
        assert store.runs_for_conversation(999, "u1") == []
        assert [m["content"] for m in store.messages_for_conversation(cid, "u1")] == [
            "q1", "a1", "q2"]
        everything = store.messages_for_conversation(cid, "u1", exclude_subagent=False)
        assert [m["content"] for m in everything] == ["q1", "a1", "q2", "a2"]
        # the other user sees the conversation through their own run alone
        assert [r.run_id for r in store.runs_for_conversation(cid, "u2")] == ["z1"]
        assert [m["content"] for m in store.messages_for_conversation(cid, "u2")] == ["other"]

    # -- durability ---------------------------------------------------------------
    def test_persistence_across_instances(self, store):
        """Everything a first instance wrote is a second instance's to read —
        including the blobs and the marks — and ids continue rather than
        restart: a restarted process must not collide with what is stored."""
        if not self.can_reopen:
            pytest.skip("this backend's data does not outlive its instance")
        big = "v" * (store.spill_threshold + 10)
        cid = store.create_conversation("u1", "kept", meta={"k": "v"})["id"]
        store.create_run("r1", "u1", "t", conversation_id=cid, model="m", created_at=5.0)
        store.add_message(_msg("assistant", "hello", "r1", tool_calls=[{"id": "c1"}],
                               reasoning=[{"type": "thinking", "thinking": "x"}]))
        aid = store.log_action("r1", "u1", "file_write", "big.txt", None, big)
        store.set_action_status(aid, "u1", "reverted")
        store.rename_conversation(cid, "u1", "renamed")
        store.update_conversation_meta(cid, "u1", {"k2": 2})
        store.finish_run("r1", "done", 1, 0.5, "ok", prompt_tokens=3, finished_at=6.0)

        second = self.reopen(store)
        run = second.get_run("r1", "u1")
        assert (run.status, run.final, run.model, run.conversation_id,
                run.prompt_tokens, run.created_at, run.finished_at) == (
            "done", "ok", "m", cid, 3, 5.0, 6.0)
        rows = second.messages_for_run("r1", "u1")
        assert [(r["content"], r["tool_calls"], r["reasoning"]) for r in rows] == [
            ("hello", [{"id": "c1"}], [{"type": "thinking", "thinking": "x"}])]
        action = second.get_action(aid, "u1")        # the blob came along
        assert (action.status, action.new_value) == ("reverted", big)
        assert second.get_conversation(cid, "u1") == {
            "id": cid, "user_id": "u1", "title": "renamed", "meta": {"k": "v", "k2": 2}}
        assert second.log_action("r2", "u1", "k", "t", None, None) == aid + 1
        assert second.create_conversation("u1", "next")["id"] == cid + 1
        with pytest.raises(ValueError, match="globally unique"):
            second.create_run("r1", "u1", "again")

    # -- end to end ----------------------------------------------------------------
    async def test_host_run_persists_and_undo_reverts(self, store, tmp_path):
        """Through the host adapter, with no host-side persistence code: a
        scripted run writes a file and edits it; the store ends up with the
        run, its turns and the two actions the tools' ``file_change`` events
        produced; undo reverts both — newest first, through the registry's
        own reverters — and marks them, so a second undo finds nothing."""
        registry = ToolRegistry()
        workspace = Workspace(tmp_path / "ws")
        register_file_tools(registry, lambda ctx: workspace)
        transport = FakeTransport([
            resp("", [tc("write_file", {"path": "a.txt", "content": "first draft"})]),
            resp("", [tc("edit_file", {"path": "a.txt", "old_text": "first",
                                       "new_text": "second"}, cid="c2")]),
            resp("done"),
        ])
        host = AgentHost(
            registry, LLMConfig(model="m", base_url="x", api_key="k",
                                transport=transport), store, max_steps=5)

        events = [e async for e in host.run(AgentContext(run_id="r1", user_id="u1"),
                                            "write a.txt")]
        assert events[-1]["type"] == EventType.DONE and events[-1]["status"] == "done"
        assert workspace.read("a.txt") == "second draft"

        run = store.get_run("r1", "u1")
        assert (run.status, run.final, run.model, run.task) == ("done", "done", "m",
                                                                "write a.txt")
        rows = store.messages_for_run("r1", "u1")
        assert [r["role"] for r in rows] == ["user", "assistant", "tool", "assistant",
                                             "tool", "assistant"]
        # the stored turns replay into a valid request
        replayed = replay_messages(rows[1:])
        assert [m["tool_call_id"] for m in replayed if m["role"] == "tool"] == ["c1", "c2"]
        assert replayed[-1] == {"role": "assistant", "content": "done"}
        actions = store.list_actions("r1", "u1", status_in=("applied", "approved"))
        assert [(a.kind, a.target, a.old_value, a.new_value, a.status) for a in actions] == [
            ("file_write", "a.txt", None, "first draft", "applied"),
            ("file_edit", "a.txt", "first draft", "second draft", "applied")]

        # newest first: the edit puts the draft back, the write removes the file
        report = await undo_run(host, "r1", "u1")
        assert (report.reverted, report.ok, report.errors) == (2, True, [])
        assert not workspace.exists("a.txt")
        assert [a.status for a in store.list_actions("r1", "u1")] == ["reverted"] * 2
        assert store.list_actions("r1", "u1", status_in=("applied", "approved")) == []
        again = await undo_run(host, "r1", "u1")
        assert (again.reverted, again.ok) == (0, True)
        # and none of it is another user's to see
        assert store.get_run("r1", "u2") is None
        assert store.list_actions("r1", "u2") == []
