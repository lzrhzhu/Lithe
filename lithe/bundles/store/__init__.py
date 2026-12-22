"""Storage bundle: the persistence Protocols and two ready-made backends.

Core lithe is storage-free; this optional bundle gives hosts a conversation
store. ``RunStore`` / ``ConversationStore`` / ``BlobStore`` are the
contracts; :class:`JsonlRunStore` implements all three with plain files + blob
spillover — no database, and every read scans a file; :class:`SqliteRunStore`
implements them on the standard library's ``sqlite3`` — one database file,
indexed — for the volume at which a scan per read is too slow. The two keep
the same semantics, and one behavioural contract in the tests holds both to
it. A host wanting another database implements the Protocols itself.
"""
from lithe.bundles.store.jsonl import JsonlRunStore, revertible_actions  # noqa: F401
from lithe.bundles.store.protocol import (  # noqa: F401
    BlobStore, ConversationStore, RunStore, StoredAction, StoredMessage,
    StoredRun, action_to_row, message_to_row,
)
from lithe.bundles.store.sqlite import SqliteRunStore  # noqa: F401

__all__ = [
    "BlobStore", "ConversationStore", "JsonlRunStore", "RunStore",
    "SqliteRunStore",
    "StoredAction", "StoredMessage", "StoredRun", "action_to_row",
    "message_to_row", "revertible_actions",
]
