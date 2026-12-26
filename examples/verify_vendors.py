"""Online verification for vendor frontends: what an endpoint does, checked
against the endpoint itself.

A vendor frontend states what its endpoint does — it does not probe — so
each statement is checked here, against the live endpoint, before the module
that makes it is released (the ``V`` list of the vendor-frontend plan). Run
by hand, never in CI: it spends real tokens. Secrets come from the
environment, are never printed and never written anywhere, and a vendor
whose key is not set is reported as not checked rather than passed over:

    export OPENCODE_API_KEY=oc_...                         # the Console key
    export OPENCODE_ROOT=https://opencode.ai/inference/go  # default: the Go root
    python examples/verify_vendors.py                      # what can be checked
    python examples/verify_vendors.py opencode_go        # every OpenCode Go check
    python examples/verify_vendors.py opencode --skip cache
    python examples/verify_vendors.py opencode --record tests/samples_opencode_go.json
    export DEEPSEEK_API_KEY=sk-...                         # the DeepSeek platform key
    python examples/verify_vendors.py deepseek              # every DeepSeek check
    python examples/verify_vendors.py deepseek --model deepseek-flash --skip cache
    python examples/verify_vendors.py deepseek --only presets   # the model entries, 4 runs
    python examples/verify_vendors.py deepseek --record tests/samples_deepseek.json
    export DASHSCOPE_API_KEY=sk-...                       # a key of the Beijing region
    python examples/verify_vendors.py dashscope_beijing    # every DashScope Beijing check
    python examples/verify_vendors.py dashscope_beijing --skip cache
    python examples/verify_vendors.py dashscope_beijing --record tests/samples_dashscope_beijing.json
    export MOONSHOT_API_KEY=sk-...                       # a key of the mainland-China platform
    python examples/verify_vendors.py moonshot_cn        # every Moonshot CN check, paced
    python examples/verify_vendors.py moonshot_cn --model kimi-k3 --skip cache
    python examples/verify_vendors.py moonshot_cn --only presets  # the entries, paced
    python examples/verify_vendors.py moonshot_cn --record tests/samples_moonshot_cn.json
    export LITHE_VERIFY_KEY=...                              # a preset of the host's own
    python examples/verify_vendors.py host_preset --preset-module my_relay.py --provider my_relay

Three kinds of check, per vendor:

- **facts** — the behavior the frontend's module states: the session header,
  auth on each path, the paths and their shapes, the reasoning controls,
  reasoning replay, the model catalog its routing table rests on (OpenCode
  Go); the thinking switch, the chain a tool loop has to carry back and
  what a missing one meets, tool_choice, streaming, address and auth, the
  catalog, the request fields, the context cache (DeepSeek); the region a
  key belongs to, the thinking switch and the ``reasoning_effort``
  vocabulary, tool_choice under thinking, which models read a replayed
  chain, the token-limit spelling, the request fields, usage, the implicit
  prompt cache (DashScope, Beijing); the platform a key belongs to, the two
  fields that switch thinking, tool_choice under thinking, that a chain sent
  back is read and required by none — on every model the catalog lists —,
  the token-limit spelling, the fixed sampling parameters, the request
   fields, usage, the prefix-keyed prompt cache (Moonshot, mainland China).

  For OpenCode Go, on 2026-12-10, the same was asked of every model the
  catalog lists and the account could call, and written into the preset's
  model entries (``lithe.bundles.providers``); the checks hold each entry
  and each tier of its effort table to it:

  - every entry is a runnable configuration — asked through the runtime,
    the model answers on the path its entry names, with the catalog's
    output limit as the request's limit;
  - every tier a host may ask for (``effort_levels``) is answered in the
    model's own spelling, and an ``off`` tier leaves no reasoning in the
    reply;
  - the release gate on each entry that sends a model down a path the
    frontend's own table would not (the catalog's native path);
  - a document and an image through the perception bundles on each path,
    and that the gateway has no files upload;
  - the contributor and free tiers the gateway refused: reported, since a
    refusal depends on the account.

  The same two entry checks serve any preset that carries a ``models``
  table, and run for DashScope's Beijing endpoint too, whose entries were
  asked of it on 2026-12-10 for every model of an account's catalog that
  answered chat (its catalog lists ids and nothing else, so the output
  limit is read from the range the endpoint names when it refuses one).
  They run for DeepSeek's official endpoint and for Moonshot's
  mainland-China one as well, whose entries are the two and the five models
  their catalogs listed on 2026-12-09: the catalog's limits per model
  (Moonshot states no output limit, so none is written) beside the ``off``
  row. Those entries' input modalities were read of each platform's
  documentation, no image having been sent to a model of either; each
  catalog states them too (``input_modalities`` there,
   ``supports_image_in`` / ``supports_video_in`` here), so each section's
   catalog check holds the entries to it, where the catalog states them —
   and both do: both sections' checks were run against the live endpoints
   on 2026-12-10, every entry answered through the runtime (DeepSeek's with
   the catalog's output limit on the wire), and an ``off`` row is judged
   against what the endpoint counts for an empty chain
   (``check_preset_rows``).
   There every check reads the catalog first and holds the table to it, and
   on Moonshot every run is one request, paced as the rest of that section
   is.
- **the release gate** — a real multi-turn tool loop through
  :class:`~lithe.AgentRuntime` with ``transport="<vendor>"``, on every path,
  streaming and plain;
- ``--record`` — the offline conformance suite's sample pack, recorded from
  the endpoint with the probe set this file carries (``tests/_conformance.py``
  drives the same three requests offline, and a test holds the two copies
  equal).

The offline suite (``tests/test_frontends_*.py``) replays what was recorded
and checked here; nothing in CI runs this file.
"""
from __future__ import annotations
import argparse  # noqa: F401
import asyncio  # noqa: F401
import base64  # noqa: F401
import importlib.util  # noqa: F401
import json  # noqa: F401
import logging  # noqa: F401
import os  # noqa: F401
import re  # noqa: F401
import sys  # noqa: F401
import tempfile  # noqa: F401
import time  # noqa: F401
import uuid  # noqa: F401
import zlib  # noqa: F401
from collections import Counter  # noqa: F401
from collections.abc import Awaitable, Callable  # noqa: F401
from datetime import date  # noqa: F401
from hashlib import sha1  # noqa: F401
from pathlib import Path  # noqa: F401
from typing import Any  # noqa: F401
import httpx  # noqa: F401
from lithe import (
    AgentContext, AgentRuntime, EventType, LLMConfig, RunStats, ToolCategory, ToolRegistry,  # noqa: F401
    ToolResult, ToolSpec, __version__,  # noqa: F401
)
from lithe.bundles.documents import register_document_tools  # noqa: F401
from lithe.bundles.images import register_image_tools  # noqa: F401
from lithe.bundles.providers import (
    OFF_NEVER, PRESETS, apply_preset, effort_levels, get_preset,  # noqa: F401
)
from lithe.bundles.workspace import Workspace  # noqa: F401

# The kernel (as this script always did), and the checks: one module per
# vendor in vendor_checks/ beside this file. Every name this script ever had
# — its imports, the probe set, the recorders, a check's name — is still
# read off it: the imports as they were, the rest from the module that holds it.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from vendor_checks.common import *  # noqa: E401,E402,F401,F403
from vendor_checks.opencode_go import *  # noqa: E401,E402,F401,F403
from vendor_checks.recorders import *  # noqa: E401,E402,F401,F403
from vendor_checks.deepseek import *  # noqa: E401,E402,F401,F403
from vendor_checks.dashscope_beijing import *  # noqa: E401,E402,F401,F403
from vendor_checks.moonshot_cn import *  # noqa: E401,E402,F401,F403
from vendor_checks.presets import *  # noqa: E401,E402,F401,F403
from vendor_checks.cli import *  # noqa: E401,E402,F401,F403

if __name__ == "__main__":
    raise SystemExit(main())  # noqa: F405
