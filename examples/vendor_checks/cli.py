"""The command line: which vendors can be checked, and which checks run."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from lithe.bundles.providers import PRESETS

from .common import OPENCODE_ENV, OPENCODE_GO, Report
from .opencode_go import OC_FACT_MODELS, OC_GATE_MODELS, verify_opencode_go, CHECK_NAMES
from .recorders import (
    record_pack, record_deepseek_pack, record_dashscope_beijing_pack, record_moonshot_cn_pack,
)
from .deepseek import (
    DS_ENV, DS_ROOT, DS_FACT_MODELS, DS_RECORD_MODELS, DS_CHECK_NAMES, verify_deepseek,
)
from .dashscope_beijing import (
    DASHSCOPE_ENV, DASHSCOPE_BEIJING, DASH_RULE_MODELS, DASH_OPEN_SOURCE, DASH_CHECK_NAMES,
    verify_dashscope_beijing,
)
from .moonshot_cn import (
    MS_ENV, MS_ROOT, MS_MODELS, MS_RECORD_MODELS, MS_RPM, MS_CHECK_NAMES, verify_moonshot_cn,
)
from .presets import (
    NANOGPT_ENV, NANOGPT_ROOT, HOST_VENDOR, HOST_KEY_ENV, HOST_CHECK_NAMES, load_preset_module,
    host_root, verify_host_preset, NANOGPT_GATE_MODELS, NANOGPT_ROW_MODELS,
    NANOGPT_CHECK_NAMES, verify_nanogpt,
)

__all__ = [
    "PENDING", "PRESET_ONLY", "UNASKED", "_write_pack", "main",
]


# Vendors with no frontend yet: what has to be checked before one is written,
# and the key it takes. Nothing about them is asserted until then.
PENDING = {
    "zai": ("ZAI_API_KEY", "V9 do the GLM thinking models require reasoning replay"),
    "openrouter": ("OPENROUTER_API_KEY", "V10 must reasoning_details be replayed as sent"),
}


# Vendors with a preset and no frontend: the generic checks of a preset —
# its entries, its rows, a tool loop — and whatever the documentation says
# of the endpoint, each in its own module, presets.py. Name → the key it
# takes and the root it is asked of.
PRESET_ONLY = {
    "nanogpt": (NANOGPT_ENV, NANOGPT_ROOT),
}

# A frontend that is registered though no endpoint was asked of: read of its
# documentation, because the subscription it is served under is for
# interactive use and rules out the scripted calls a check is. Its check is
# a tool loop by hand, with a key set to the named variable; what the
# endpoint answers goes back into the frontend's file.
UNASKED = {
    "kimi_code_cn": "KIMI_CODE_API_KEY",
}


def _write_pack(pack: dict, path: str) -> None:
    # written by Python: a shell's redirection may re-encode it
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(pack, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(
        description="Online verification for vendor frontends (spends real tokens).")
    parser.add_argument("vendor", nargs="?",
                        choices=["opencode_go", "deepseek", "dashscope_beijing", "moonshot_cn",
                                 HOST_VENDOR, *PENDING, *UNASKED, *PRESET_ONLY])
    parser.add_argument("--skip", action="append", default=[], metavar="CHECK",
                        help=f"leave a check out (OpenCode Go: {', '.join(CHECK_NAMES)}; "
                             f"deepseek: {', '.join(DS_CHECK_NAMES)}; "
                             f"dashscope_beijing: {', '.join(DASH_CHECK_NAMES)}; "
                             f"moonshot_cn: {', '.join(MS_CHECK_NAMES)}; "
                             f"nanogpt: {', '.join(NANOGPT_CHECK_NAMES)}; "
                             f"{HOST_VENDOR}: {', '.join(HOST_CHECK_NAMES)}); a cache check "
                             "sends a long prefix more than once")
    parser.add_argument("--only", action="append", default=[], metavar="CHECK",
                        help="run just these checks")
    parser.add_argument("--record", metavar="PATH",
                        help="record the conformance sample pack to PATH instead of checking")
    parser.add_argument("--model", action="append", default=[], metavar="MODEL",
                        help="deepseek, moonshot_cn, host_preset, nanogpt: ask of these models "
                             "(default: the ones each lists)")
    parser.add_argument("--preset-module", metavar="PATH",
                        help="host_preset: a Python file that registers the preset "
                             "(lithe.bundles.providers.register_preset)")
    parser.add_argument("--provider", metavar="NAME",
                        help="host_preset: the name that file registered")
    parser.add_argument("--key-env", metavar="NAME", default=HOST_KEY_ENV,
                        help=f"host_preset: the environment variable holding the key "
                             f"(default: {HOST_KEY_ENV})")
    parser.add_argument("--root", metavar="URL",
                        help="host_preset: the endpoint's root to ask "
                             "(default: the preset's own address)")
    args = parser.parse_args()

    if args.vendor is None:
        oc_key, ds_key = os.environ.get(OPENCODE_ENV), os.environ.get(DS_ENV)
        print(f"usage: {Path(sys.argv[0]).name} <vendor> [--skip CHECK] [--only CHECK] [--record PATH]")
        print(f"  opencode_go {'OPENCODE_API_KEY is set' if oc_key else 'set OPENCODE_API_KEY to check it'}"
              f" (root: {os.environ.get('OPENCODE_ROOT') or OPENCODE_GO})")
        print(f"  deepseek   {'DEEPSEEK_API_KEY is set' if ds_key else 'set DEEPSEEK_API_KEY to check it'}"
              f" (root: {os.environ.get('DEEPSEEK_ROOT') or DS_ROOT})")
        dash_key = os.environ.get(DASHSCOPE_ENV)
        print(f"  dashscope_beijing {'DASHSCOPE_API_KEY is set' if dash_key else 'set DASHSCOPE_API_KEY to check it'}"
              f" (root: {os.environ.get('DASHSCOPE_ROOT') or DASHSCOPE_BEIJING})")
        ms_key = os.environ.get(MS_ENV)
        print(f"  moonshot_cn {'MOONSHOT_API_KEY is set' if ms_key else 'set MOONSHOT_API_KEY to check it'}"
              f" (root: {os.environ.get('MOONSHOT_ROOT') or MS_ROOT})")
        host_key = os.environ.get(HOST_KEY_ENV)
        print(f"  {HOST_VENDOR} a preset of the host's own, from --preset-module; "
              f"{'LITHE_VERIFY_KEY is set' if host_key else 'set LITHE_VERIFY_KEY, or pass --key-env, to check it'}")
        for name, (env, _) in PENDING.items():
            print(f"  {name:10}  no frontend yet; its checks wait for {env}")
        for name, (env, root) in PRESET_ONLY.items():
            print(f"  {name:10}  a preset with no frontend, checked as a preset; "
                  f"{'its key is set' if os.environ.get(env) else f'set {env} to check it'} "
                  f"(root: {root})")
        for name, env in UNASKED.items():
            print(f"  {name:10}  a frontend read of its documentation, asked of no endpoint;"
                  f" no check is scripted (it takes a tool loop by hand, with {env})")
        preset_key = any(os.environ.get(env) for env, _ in PRESET_ONLY.values())
        return 0 if oc_key or ds_key or dash_key or ms_key or host_key or preset_key else 2
    if args.vendor in PENDING:
        env, items = PENDING[args.vendor]
        sys.exit(f"{args.vendor}: no checks are written yet — nothing about this endpoint has been "
                 f"verified, so it has no frontend. Set {env} and check, against the endpoint: {items}")
    if args.vendor in UNASKED:
        sys.exit(
            f"{args.vendor}: no check is scripted. Its frontend was read of the endpoint's "
            f"documentation and asked of no endpoint, and the subscription it is served under "
            f"is for interactive use, which rules out scripted calls. Check it by hand: set "
            f"{UNASKED[args.vendor]} and run one tool loop through it — a tool call answered, "
            f"then the reply to the tool's result, which is the request that must carry the "
                   f"chain — and put what the endpoint answered into the frontend's file.")

    if args.vendor in PRESET_ONLY:
        unknown = sorted((set(args.skip) | set(args.only)) - set(NANOGPT_CHECK_NAMES))
        if unknown:
            parser.error(f"no {args.vendor} check named {unknown}; "
                         f"the checks are {list(NANOGPT_CHECK_NAMES)}")
        env, root = PRESET_ONLY[args.vendor]
        key = os.environ.get(env)
        if not key:
            sys.exit(f"set {env} (the key is read from the environment and never written anywhere)")
        entered = list(PRESETS[args.vendor]["models"])
        models = args.model or entered
        unknown = sorted(set(models) - set(entered))
        if unknown:
            parser.error(f"no model named {unknown}; the preset enters {entered}")
        print(f"== NanoGPT: root {root}")
        print(f"   the catalog the entries were read of, and the documentation's facts; each entry "
              f"of {models} a runnable configuration; every tier of the models standing for the "
              f"rows ({', '.join(NANOGPT_ROW_MODELS)}); a tool loop, plain and streamed, on "
              f"{', '.join(NANOGPT_GATE_MODELS)}")
        return asyncio.run(verify_nanogpt(key, models, skip=frozenset(args.skip),
                                          only=frozenset(args.only), rep=Report()))

    if args.vendor == HOST_VENDOR:
        if not args.preset_module or not args.provider:
            parser.error(f"{HOST_VENDOR} takes --preset-module PATH and --provider NAME")
        unknown = sorted((set(args.skip) | set(args.only)) - set(HOST_CHECK_NAMES))
        if unknown:
            parser.error(f"no {HOST_VENDOR} check named {unknown}; the checks are {list(HOST_CHECK_NAMES)}")
        key = os.environ.get(args.key_env)
        if not key:
            sys.exit(f"set {args.key_env} (the key is read from the environment and never written anywhere)")
        load_preset_module(args.preset_module)
        provider = args.provider.strip().lower()
        if provider not in PRESETS:
            sys.exit(f"{args.preset_module} registered no preset named {args.provider!r}: "
                     f"it is not among the presets once that file is imported")
        root = args.root or host_root(provider)
        entered = list(PRESETS[provider]["models"])
        models = args.model or entered
        unknown = sorted(set(models) - set(entered))
        if unknown:
            parser.error(f"no model named {unknown}; the preset enters {entered}")
        print(f"== a preset of the host's own ({provider}), from {args.preset_module}: root {root}")
        print(f"   each entry a runnable configuration, every tier a host may ask for, and a tool "
              f"loop plain and streamed, asked of {models}")
        return asyncio.run(verify_host_preset(root, key, provider, models, skip=frozenset(args.skip),
                                              only=frozenset(args.only), rep=Report()))

    if args.vendor == "moonshot_cn":
        unknown = sorted((set(args.skip) | set(args.only)) - set(MS_CHECK_NAMES))
        if unknown:
            parser.error(f"no moonshot_cn check named {unknown}; the checks are {list(MS_CHECK_NAMES)}")
        key = os.environ.get(MS_ENV)
        if not key:
            sys.exit(f"set {MS_ENV} (the key is read from the environment and never written anywhere)")
        root = os.environ.get("MOONSHOT_ROOT") or MS_ROOT
        models = args.model or list(MS_MODELS)
        unknown = sorted(set(models) - set(MS_MODELS))
        if unknown:
            parser.error(f"no model named {unknown}; the K3 series is {list(MS_MODELS)}")
        if args.record:
            pack = asyncio.run(record_moonshot_cn_pack(root, key, MS_RECORD_MODELS["chat"]))
            _write_pack(pack, args.record)
            print(f"recorded the chat route's replies from {root} into {args.record}")
            return 0
        print(f"== Moonshot's Kimi open platform, mainland China: root {root}")
        print(f"   thinking, tool_choice, replay, the stream and the gate asked of {models}; "
              f"the preset's entries of every entered model the catalog lists; "
              f"auth, the catalog, the cache and the fallback contrast of {models[0]}; "
              f"the request fields, the token limit and usage of {models[-1]}")
        print(f"   paced at {MS_RPM:g} requests a minute per model (MOONSHOT_RPM)")
        return asyncio.run(verify_moonshot_cn(root, key, models, skip=frozenset(args.skip),
                                              only=frozenset(args.only), rep=Report()))

    if args.vendor == "dashscope_beijing":
        unknown = sorted((set(args.skip) | set(args.only)) - set(DASH_CHECK_NAMES))
        if unknown:
            parser.error(f"no dashscope_beijing check named {unknown}; the checks are {list(DASH_CHECK_NAMES)}")
        key = os.environ.get(DASHSCOPE_ENV)
        if not key:
            sys.exit(f"set {DASHSCOPE_ENV} (the key is read from the environment and never written anywhere)")
        root = os.environ.get("DASHSCOPE_ROOT") or DASHSCOPE_BEIJING
        if args.record:
            pack = asyncio.run(record_dashscope_beijing_pack(root, key))
            _write_pack(pack, args.record)
            print(f"recorded two routes' replies from {root} into {args.record}")
            return 0
        print(f"== DashScope, Beijing: root {root}")
        print(f"   one model per rule of the frontend's table: {DASH_RULE_MODELS}; the thinking switch "
              f"asked of those and {DASH_OPEN_SOURCE}; the rest of {DASH_RULE_MODELS['strip']}")
        return asyncio.run(verify_dashscope_beijing(root, key, skip=frozenset(args.skip),
                                                    only=frozenset(args.only), rep=Report()))

    if args.vendor == "deepseek":
        unknown = sorted((set(args.skip) | set(args.only)) - set(DS_CHECK_NAMES))
        if unknown:
            parser.error(f"no deepseek check named {unknown}; the checks are {list(DS_CHECK_NAMES)}")
        key = os.environ.get(DS_ENV)
        if not key:
            sys.exit(f"set {DS_ENV} (the key is read from the environment and never written anywhere)")
        root = os.environ.get("DEEPSEEK_ROOT") or DS_ROOT
        models = args.model or list(DS_FACT_MODELS)
        unknown = sorted(set(models) - set(DS_FACT_MODELS))
        if unknown:
            parser.error(f"no model named {unknown}; the catalog lists {list(DS_FACT_MODELS)}")
        if args.record:
            pack = asyncio.run(record_deepseek_pack(root, key, DS_RECORD_MODELS["chat"]))
            _write_pack(pack, args.record)
            print(f"recorded the chat route's replies from {root} into {args.record}")
            return 0
        print(f"== DeepSeek: root {root}")
        print(f"   thinking, replay, tool_choice, the gate and the preset's entries asked of {models}; "
              f"the rest of {models[0]}")
        return asyncio.run(verify_deepseek(root, key, models, skip=frozenset(args.skip),
                                           only=frozenset(args.only), rep=Report()))

    unknown = sorted((set(args.skip) | set(args.only)) - set(CHECK_NAMES))
    if unknown:
        parser.error(f"no OpenCode check named {unknown}; the checks are {list(CHECK_NAMES)}")
    key = os.environ.get(OPENCODE_ENV)
    if not key:
        sys.exit(f"set {OPENCODE_ENV} (the key is read from the environment and never written anywhere)")
    root = os.environ.get("OPENCODE_ROOT") or OPENCODE_GO
    if args.record:
        pack = asyncio.run(record_pack(root, key))
        _write_pack(pack, args.record)
        print(f"recorded three routes' replies from {root} into {args.record}")
        return 0
    print(f"== OpenCode Go: root {root}")
    print(f"   facts asked of {OC_FACT_MODELS}; the gate runs {OC_GATE_MODELS}")
    return asyncio.run(verify_opencode_go(root, key, skip=frozenset(args.skip),
                                          only=frozenset(args.only), rep=Report()))
