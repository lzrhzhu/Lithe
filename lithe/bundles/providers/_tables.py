"""The two readers a catalog table goes through: :func:`_copied`, a value
sharing no dict with the table it was read from, and :func:`_entries`, the
model entries of a platform out of its two tables read side by side."""
from __future__ import annotations

from typing import Any


def _copied(value: Any) -> Any:
    """The value, sharing no dict with the preset it was read from."""
    if isinstance(value, dict):
        return {key: _copied(item) for key, item in value.items()}
    return value


def _entries(catalog: dict[str, tuple], checked: dict[str, dict]) -> dict[str, dict]:
    """``{model: entry}`` for a platform, out of two tables read side by
    side.

    A line of *catalog* is what is known of a model before anything is
    asked of the endpoint for it: ``(protocol, context window, output
    limit, input modalities)`` on a gateway that serves several
    protocols, ``(context window, output limit, input modalities)`` on an
    endpoint that serves one. ``None`` where a limit would be is one no
    source states, and names no field. A line of *checked* names, for a
    model, what was asked of the endpoint beyond that: the effort rows
    (``thinking``) and the document dialect a PDF was read through
    (``document_format``). A model only one table names gets that table's
    fields alone.
    """
    out: dict[str, dict] = {}
    for model, line in catalog.items():
        protocol, window, output, modalities = line if len(line) == 4 else (None, *line)
        entry = {"context_window": window, "max_tokens": output, "input": modalities}
        if protocol is not None:
            entry = {"protocol": protocol, **entry}
        out[model] = {**{k: v for k, v in entry.items() if v is not None},
                      **_copied(checked.get(model) or {})}
    return out
