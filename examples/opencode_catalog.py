"""OpenCode Go's model catalog, read into the provider preset's table.

``lithe.bundles.providers`` keeps one line per model of the Go catalog
(``_GO_CATALOG``): the protocol it is native to, its context window, its
output limit and the modalities it takes. This reads the catalog — no key:
``GET {root}/v1/models`` — and prints those lines, or with ``--check`` says
where the catalog and the table have drifted apart. It writes nothing
itself: a line it prints is pasted over the table by hand, and what was
asked of the endpoint (``_GO_CHECKED``) is never touched.

A difference is read, not fixed. The table is what the endpoint confirmed,
so it is allowed to say less than the catalog: a model the account was
refused has no line, and a line may leave out an input the catalog lists
where the endpoint did not read it.

    python examples/opencode_catalog.py            # the lines, for pasting
    python examples/opencode_catalog.py --check    # drift against the table
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lithe.bundles.providers import _GO_CATALOG  # noqa: E402

DEFAULT_ROOT = "https://opencode.ai/inference/go"
API = {"chat-completions": "chat", "responses": "responses", "messages": "messages"}
KIND = {"image": "image", "video": "video", "audio": "audio"}

# A line of the table: (protocol, context window, output limit, modalities)
Line = tuple[str, Any, Any, tuple[str, ...]]


def catalog_line(item: dict) -> tuple[str, Line] | None:
    """``(model, line)`` for one catalog entry that is chat and native to
    one of the three protocols; nothing for the rest — the embeddings, the
    decision models, and a model native to another API (entered by hand,
    where it was found to answer)."""
    api = API.get(item.get("recommended_api"))
    if item.get("type") != "chat" or api is None:
        return None
    limit = item.get("limit") or {}
    modalities: list[str] = []
    for kind in (item.get("modalities") or {}).get("input") or []:
        name = ("text" if kind == "text" else "pdf" if kind == "application/pdf"
                else KIND.get(kind.split("/")[0]))
        if name and name not in modalities:
            modalities.append(name)
    return item.get("id"), (api, limit.get("context"), limit.get("output"), tuple(modalities))


def read(root: str) -> list[dict]:
    """The catalog's entries as the gateway lists them."""
    response = httpx.get(f"{root}/v1/models", timeout=60.0,
                         headers={"User-Agent": "lithe-catalog/0"})
    response.raise_for_status()
    return response.json()["data"]


def spelled(line: Line) -> str:
    protocol, window, output, modalities = line
    return (f'("{protocol}", {window}, {output}, ('
            + ", ".join(f'"{m}"' for m in modalities) + "))")


def print_lines(items: list[dict]) -> int:
    """The catalog's lines, in the table's own spelling, chat on the three
    protocols grouped by protocol; what is left is named."""
    lines = [line for line in map(catalog_line, items) if line]
    for api in ("messages", "responses", "chat"):
        for model, line in lines:
            if line[0] == api:
                print(f'    "{model}": {spelled(line)},')
    left = [item.get("id") for item in items if catalog_line(item) is None]
    print(f"\n# not chat on the three protocols: {', '.join(left)}")
    return 0


def check(items: list[dict]) -> int:
    """Where the catalog and the table differ: a model one has and the
    other has not, and a line that is not the same on both sides."""
    live = dict(filter(None, map(catalog_line, items)))
    chat_ids = {item.get("id") for item in items if item.get("type") == "chat"}
    differences = 0
    for model, line in live.items():
        if model not in _GO_CATALOG:
            print(f"in the catalog, no line in the table: {model} {spelled(line)}")
            differences += 1
        elif _GO_CATALOG[model] != line:
            print(f"differs: {model}\n  catalog: {spelled(line)}"
                  f"\n  table:   {spelled(_GO_CATALOG[model])}")
            differences += 1
    for model in sorted(set(_GO_CATALOG) - set(live)):
        if model in chat_ids:
            print(f"in the table, native to another API in the catalog: {model}")
        else:
            print(f"in the table, no longer in the catalog: {model}")
            differences += 1
    print(f"{len(live)} models chat on the three protocols in the catalog, "
          f"{len(_GO_CATALOG)} lines in the table, {differences} differences")
    return 1 if differences else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="OpenCode Go's model catalog as the lines of the provider preset's table.")
    parser.add_argument("--check", action="store_true",
                        help="say where the catalog and the table differ (exit 1 if they do)")
    parser.add_argument("--root", default=DEFAULT_ROOT, help=f"default: {DEFAULT_ROOT}")
    args = parser.parse_args()
    try:
        items = read(args.root)
    except httpx.HTTPError as exc:
        print(f"the catalog could not be read: {exc}", file=sys.stderr)
        return 2
    return check(items) if args.check else print_lines(items)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
