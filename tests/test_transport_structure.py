"""Structure guards for the vendor-frontend layout.

Two rules keep one vendor's differences from reaching another, and two
tests hold them:

1. A vendor module under ``lithe/transports/vendors/`` never imports
   another vendor module. The package ``__init__`` — the registry — is the
   one place allowed to name them.
2. The shared layers — ``lithe/transports/codecs/`` and ``lithe/wire.py``
   — name no vendor: a codec or wire helper that knows a vendor has started
   accumulating the conditional branches the layout exists to keep out.

Each scanner is proven able to fail first, on synthetic sources — a guard
that cannot fail guards nothing. The vendor list is read from the provider
preset table and the frontend registry, so a new vendor joins the guard
without touching this file.
"""
from __future__ import annotations

import ast
import re
from collections.abc import Collection
from pathlib import Path

import lithe.transports as transports_pkg
from lithe.bundles.providers import known_providers
from lithe.transports.vendors import frontend_names

_TRANSPORTS_DIR = Path(transports_pkg.__file__).resolve().parent
_VENDORS_DIR = _TRANSPORTS_DIR / "vendors"
_CODECS_DIR = _TRANSPORTS_DIR / "codecs"
_WIRE = _TRANSPORTS_DIR.parent / "wire.py"
_VENDOR_PKG = "lithe.transports.vendors"


def _vendor_names() -> list[str]:
    """Every vendor the kernel knows by name: preset table + frontend registry.

    A name may narrow a vendor to one of its endpoints (``opencode_go`` is
    OpenCode's Go subscription); the vendor on its own is then a name a
    shared layer may not use either, so the stem of such a name is added.
    """
    names = set(known_providers()) | set(frontend_names())
    return sorted(names | {name.split("_")[0] for name in names if "_" in name})


def _import_targets(source: str) -> set[str]:
    """Every dotted name an import statement in *source* may load.

    ``from X import a, b`` yields ``X`` and ``X.a`` / ``X.b`` — either name
    may be a submodule. A relative import is resolved against the vendors
    package, where the files this guard scans live.
    """
    out: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            parts = _VENDOR_PKG.split(".")
            base = parts[: len(parts) - (node.level - 1)] if node.level else []
            if node.module:
                base = [*base, *node.module.split(".")]
            if base:
                out.add(".".join(base))
            out.update(".".join([*base, alias.name]) for alias in node.names)
    return out


def _cross_vendor_imports(
    source: str, *, own: str, vendors: Collection[str]
) -> set[str]:
    """Vendor modules other than *own* that *source* imports."""
    prefix = _VENDOR_PKG + "."
    hits: set[str] = set()
    for target in _import_targets(source):
        if target.startswith(prefix):
            stem = target[len(prefix):].split(".", 1)[0]
            if stem in vendors and stem != own:
                hits.add(stem)
    return hits


def _vendor_mentions(source: str, names: Collection[str]) -> set[str]:
    """Vendors *source* names, as words and case-insensitively.

    ``openai`` inside ``openai_like`` counts (a vendor named in an
    identifier is still a vendor named); ``qwendian`` does not.
    """
    lowered = source.lower()
    return {
        name for name in names
        if re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", lowered)
    }


def _vendor_modules() -> dict[str, Path]:
    return {
        path.stem: path
        for path in sorted(_VENDORS_DIR.glob("*.py"))
        if path.name != "__init__.py"
    }


def test_vendor_files_never_import_each_other():
    modules = _vendor_modules()
    assert (_VENDORS_DIR / "__init__.py").is_file(), (
        "vendors/ must stay a package: the registry ships in the wheel")
    synthetic = {"me", "them"}

    # The scanner can fail: every spelling of reaching a sibling is caught,
    # relative or absolute, however deep.
    for source in (
        "from .them import ThemTransport",
        "from . import them",
        "import lithe.transports.vendors.them as t",
        "from lithe.transports.vendors import them",
        "from ..vendors.them import ThemTransport",
        "from lithe.transports.vendors.them.deepseek import x",
    ):
        assert _cross_vendor_imports(
            source, own="me", vendors=synthetic) == {"them"}, source

    # ...and does not cry wolf on what a vendor module may import: itself,
    # the registry, the shared layers.
    for source in (
        "from . import me",
        "from .me import shared_helper",
        "from lithe.transports.vendors import FRONTENDS",
        "from lithe.transports.base import LLMTransport",
        "from lithe.transports.codecs.chat_completions import parse_completion",
        "from lithe.wire import bearer_headers",
        "from ..base import x",
    ):
        assert not _cross_vendor_imports(
            source, own="me", vendors=synthetic), source

    # The real tree.
    for own, path in modules.items():
        hits = _cross_vendor_imports(
            path.read_text(encoding="utf-8"),
            own=own,
            vendors=modules,
        )
        assert not hits, (
            f"{path.name} imports {sorted(hits)}: a vendor module must not "
            f"import another (shared code belongs in the codecs or lithe.wire)")


def test_shared_layers_name_no_vendor():
    assert (_CODECS_DIR / "__init__.py").is_file(), (
        "codecs/ must stay a package: it ships in the wheel")
    names = _vendor_names()
    assert {"chat", "responses", "messages"}.isdisjoint(names), (
        "protocol names are not vendor names")
    # a narrowed name (``<vendor>_<endpoint>``) brings its vendor along: the
    # bare vendor is still a name a shared layer may not use
    assert all(name.split("_")[0] in names for name in names if "_" in name)

    # The scanner can fail, on every spelling a vendor name takes.
    flagged = _vendor_mentions(
        "see OpenRouter docs; x_openai_like; deepseek-flash; Anthropic's API;"
        "（OpenAI 官方端点）",
        ["openai", "anthropic", "deepseek", "openrouter", "qwen"],
    )
    assert flagged == {"openai", "anthropic", "deepseek", "openrouter"}

    # ...and a word that merely starts (or ends) like a vendor is not one.
    assert not _vendor_mentions("qwendian myqwen", ["qwen", "zai"])

    # The real tree: every codec, and the wire.
    shared = [*_CODECS_DIR.glob("*.py"), _WIRE]
    for path in shared:
        hits = _vendor_mentions(path.read_text(encoding="utf-8"), names)
        assert not hits, (
            f"{path.name} names {sorted(hits)}: a shared layer must not know "
            f"a vendor (move that rule into the vendor's frontend)")
        assert not _vendor_mentions(path.stem, names), path.name
