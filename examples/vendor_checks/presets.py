"""Presets with no frontend of their own, checked the way a preset is: a host's
own, registered for the check, and NanoGPT's."""
from __future__ import annotations

import asyncio
import importlib.util
import uuid
from collections.abc import Callable, Awaitable
from typing import Any

import httpx

from lithe import AgentContext, RunStats, AgentRuntime
from lithe.bundles.providers import OFF_NEVER, get_preset, PRESETS

from .common import (
    ASK, HI, _brief, _user, Report, Endpoint, _message, _Tap, _registry, _UsageTap,
    _preset_path, _preset_config, _run_on, check_preset_entries, check_preset_rows,
)

__all__ = [
    "HOST_CHECK_NAMES", "HOST_KEY_ENV", "HOST_VENDOR", "NANOGPT_CHECK_NAMES", "NANOGPT_ENV",
    "NANOGPT_GATE_MODELS", "NANOGPT_ROOT", "NANOGPT_ROW_MODELS", "_NanoTap", "_host_loop",
    "_nanogpt_run", "check_nanogpt_catalog", "check_nanogpt_facts", "host_check_gate",
    "host_root", "load_preset_module", "verify_host_preset", "verify_nanogpt",
]


# NanoGPT's key and root: read by the command line's table of vendors (cli's
# PRESET_ONLY) and by the checks below.
NANOGPT_ENV = "NANOGPT_API_KEY"
NANOGPT_ROOT = "https://api.nano-gpt.com/api/v1"


# -- a host's own preset: the same checks, on an endpoint only the host knows ----


# A preset the host registered itself (``lithe.bundles.providers.register_preset``)
# is checked the way a built-in one is — its entries, every tier a host may
# ask for, a tool loop — without this script knowing anything about the
# endpoint: the preset's own module is handed in, and the root asked is
# derived from the preset's address unless one is given.
HOST_VENDOR = "host_preset"
HOST_KEY_ENV = "LITHE_VERIFY_KEY"
HOST_CHECK_NAMES = ("entries", "rows", "gate")


def load_preset_module(path: str) -> None:
    """Import the module at *path*: a host's own preset is registered there,
    and lands in ``PRESETS`` as the import runs."""
    spec = importlib.util.spec_from_file_location("lithe_host_preset", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot import a preset module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


def host_root(provider: str) -> str:
    """The root an endpoint's checks ask: the preset's address, less the
    endpoint its transport appends."""
    base = get_preset(provider)["base_url"]
    return base[: -len("/responses")] if base.endswith("/responses") else base


async def _host_loop(e: Endpoint, provider: str, model: str, *, stream: bool) -> tuple[RunStats, list[dict], list[str]]:
    """The probe set's tool loop through :class:`AgentRuntime`, on the
    preset's configuration for *model*: the stats, the requests, the event
    types."""
    tap, stats, types, registry = _Tap(), RunStats(), [], _registry()
    config = _preset_config(e, provider, model, stream=stream)
    async with httpx.AsyncClient(transport=tap) as client:
        runtime = AgentRuntime(registry, config, http_client=client)
        context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
        async for event in runtime.run(context, [_user("chat", ASK)], registry.specs_for_mode(),
                                       stats=stats):
            types.append(event["type"])
    return stats, tap.requests, types


async def host_check_gate(e: Endpoint, rep: Report, provider: str, models: list[str]) -> None:
    """A real tool loop through the runtime on the preset's configuration,
    plain and streamed, on every model asked: one tool call, two requests to
    the path its entry takes under the root, the stream flag right on both.
    Nothing is assumed of the endpoint beyond what the preset says of it."""
    under = httpx.URL(e.root).path.rstrip("/")
    entries = PRESETS[provider]["models"]

    async def one(model: str, stream: bool) -> None:
        stats, requests, types = await _host_loop(e, provider, model, stream=stream)
        expected = [under + _preset_path(provider, entries.get(model) or {})] * 2
        problems = []
        if stats.status != "done":
            problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
        if types.count("tool_call") != 1:
            problems.append(f"{types.count('tool_call')} tool calls")
        if not stats.final_text:
            problems.append("no final text")
        if [r["path"] for r in requests] != expected:
            problems.append(f"requests went to {[r['path'] for r in requests]}")
        if requests and any(r["stream"] != stream for r in requests):
            problems.append("the stream flag off")
        (rep.fail if problems else rep.ok)(
            f"host preset gate: {model}, {'stream' if stream else 'plain'}",
            "; ".join(problems) or (
                f"status=done, 1 tool call, 2 requests, answer: {_brief(stats.final_text, 60)}"))

    await asyncio.gather(*(one(model, stream) for model in models for stream in (False, True)))


async def verify_host_preset(root: str, key: str, provider: str, models: list[str], *,
                             skip: frozenset[str], only: frozenset[str], rep: Report) -> int:
    """A host's own preset, checked as a built-in one is: each entry a
    runnable configuration on its endpoint, every tier a host may ask for
    answered in the model's spelling, and a tool loop on each model asked."""
    e = Endpoint(root, key)

    async def entries(_: Endpoint) -> None:
        await check_preset_entries(e, rep, provider=provider, models=models)

    async def rows(_: Endpoint) -> None:
        await check_preset_rows(e, rep, provider=provider, models=models)

    checks: dict[str, Callable[[Endpoint], Awaitable[None]]] = {
        "entries": entries, "rows": rows,
        "gate": lambda _: host_check_gate(e, rep, provider, models),
    }
    try:
        async def guarded(name: str, check: Awaitable) -> None:
            try:
                await check
            except Exception as exc:  # noqa: BLE001 — one check's crash must not hide the rest
                rep.fail(name, f"{type(exc).__name__}: {e.red(str(exc))[:200]}")

        names = [name for name in HOST_CHECK_NAMES
                 if name not in skip and (not only or name in only)]
        await asyncio.gather(*(guarded(name, checks[name](e)) for name in names))
    finally:
        await e.close()
    print(f"\n{rep.passed} passed, {rep.failed} failed; root {e.root}", flush=True)
    return 1 if rep.failed else 0


# -- NanoGPT: a preset with no frontend, asked of the endpoint it names ------------

# Which models stand for each family where a check would otherwise ask all
# twenty entries: the gate a tool loop, plain and streamed; the rows every
# tier a host may ask for — asked of the ones that spell each table, Luna
# taking ``none`` to ``max``, Astra naming no ``none``, Argon no level
# past the four, Helium ``minimal`` and ``xhigh``.
NANOGPT_GATE_MODELS = ("openai/gpt-6-luna", "google/gemini-4-carbon")
NANOGPT_ROW_MODELS = ("openai/gpt-6-luna", "openai/gpt-6-astra",
                      "google/gemini-4-argon", "google/gemini-4-helium")
NANOGPT_CHECK_NAMES = ("catalog", "facts", "entries", "rows", "gate")


class _NanoTap(_UsageTap):
    """``_UsageTap``, and a chain counted where this platform sends it. The
    documentation puts the reasoning in ``message.reasoning`` — a string —
    with ``reasoning_details`` beside it where there are any; the chat
    protocol's relays spell it ``reasoning_content``, the field the base
    class reads."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await super().handle_async_request(request)
        if self.requests[-1]["stream"]:
            return response
        try:
            data = response.json()
        except ValueError:
            return response
        message = _message(data)
        reasoning, details = message.get("reasoning"), message.get("reasoning_details")
        if ((isinstance(reasoning, str) and reasoning.strip())
                or (isinstance(reasoning, list) and reasoning)
                or (isinstance(details, list) and details)):
            self.chains[-1] = max(self.chains[-1], 1)
        return response


async def _nanogpt_run(e: Endpoint, provider: str, model: str,
                       **more: Any) -> tuple[RunStats, _UsageTap]:
    """:func:`_preset_run`, its replies read by :class:`_NanoTap`."""
    return await _run_on(_preset_config(e, provider, model, **more), _NanoTap(), e)


async def check_nanogpt_catalog(e: Endpoint, rep: Report) -> None:
    """The catalog the entries were read of, asked again and for free: every
    entered id is still listed, and each entry's context window and effort
    words are what it says today (``context_length``, the efforts it
    supports) — a line that moved is one the preset has to follow."""
    status, data = await e.get("/models?detailed=true", auth="bearer")
    listed = ({m.get("id"): m for m in data.get("data") or []}
              if isinstance(data, dict) else {})
    entries = PRESETS["nanogpt"]["models"]
    gone = sorted(set(entries) - set(listed))

    def efforts(model: str) -> set:
        line = listed[model]
        said = (line.get("reasoning") or {}).get("supported_efforts") \
            or line.get("reasoning_efforts") or ()
        return set(said)

    moved = sorted(
        model for model, entry in entries.items() if model in listed and (
            listed[model].get("context_length") != entry["context_window"]
            or efforts(model) != {word for tier, word in entry["effort"].items()
                                  if tier != "knob" and word not in (None, OFF_NEVER)}))
    (rep.fail if status != 200 or gone or moved else rep.ok)(
        "the catalog lists every entered id as the entries read it",
        f"HTTP {status}, {len(listed)} listed, {len(entries)} entered"
        + (f"; entered, no longer listed: {gone}" if gone else "")
        + (f"; context window or efforts moved: {moved}" if moved else ""))


async def check_nanogpt_facts(e: Endpoint, rep: Report) -> None:
    """What the documentation says of the endpoint and the preset does not
    act on, each asked once and as small as can be. Held to what the
    endpoint answered on 2026-12-26: a stream ends with ``[DONE]`` and
    needs no ``Accept`` header, which leaves a plain request a JSON body; a
    GPT-6 model takes ``max_tokens: 128000`` and Helium the ``max_tokens``
    maximum it declares; ``none`` is refused on Helium by a 400 that names
    its efforts. Recorded where the answer may move: whether a limit past
    the declared one is taken (65536 was, on Helium), whether an id
    resolves without its vendor prefix (``gpt-6-luna`` did, answered as
    asked), and in which fields a reply carries its reasoning and its
    cost (``message.reasoning``, a string)."""
    luna, helium = "openai/gpt-6-luna", "google/gemini-4-helium"

    def ask(model: str, **fields: Any) -> dict:
        return {"model": model, "messages": [_user("chat", HI)], **fields}

    def said(status: int, raw: str) -> str:
        """The status, and the gateway's words where it refused."""
        return f"HTTP {status}" + (f" {e.red(raw)[:120]}" if status != 200 else "")

    def refused(status: int, raw: str) -> str:
        """What a refused request said (``expect`` names the status itself)."""
        return e.red(raw)[:120] if status != 200 else ""

    # a stream, asked the way the kernel asks it: no Accept header
    status, text = await e.stream("/chat/completions", ask(luna, max_tokens=64,
                                                           reasoning_effort="none"))
    frames = [line[len("data:"):].strip() for line in text.splitlines()
              if line.startswith("data:")]
    ended = bool(frames) and frames[-1] == "[DONE]"
    usage_in_stream = any('"usage"' in frame for frame in frames)
    (rep.ok if status == 200 and ended else rep.fail)(
        "a stream ends with [DONE], asked without an Accept header",
        f"HTTP {status}, {len(frames)} frames, the last {frames[-1][:24] if frames else None!r}, "
        f"a usage object in-stream: {usage_in_stream}")

    # the header on a plain request: the reply stays a JSON body
    async with e.slots:
        plain = await e._client.post(
            e.url("/chat/completions"),
            json=ask(luna, max_tokens=64, reasoning_effort="none"),
            headers=e.headers(extra={"Accept": "text/event-stream"}))
    ctype = plain.headers.get("content-type", "").split(";")[0]
    try:
        plain.json()
        body = "a JSON body"
    except ValueError:
        body = "not JSON: " + e.red(plain.text)[:60]
    (rep.ok if plain.status_code == 200 and "json" in ctype and body == "a JSON body"
     else rep.fail)(
        "Accept: text/event-stream leaves a plain request a JSON body",
        f"HTTP {plain.status_code}, content-type {ctype}, {body}")

    # the output limit's spelling, on a GPT-6 model — and where a reply
    # carries its reasoning and its cost, read off the same reply
    status, data, raw = await e.post("/chat/completions",
                                     ask(luna, max_tokens=128000, reasoning_effort="high"))
    rep.expect("max_tokens 128000 on a GPT-6 model, whose supported_parameters name none",
               status, 200, refused(status, raw))
    message, usage = _message(data), (data.get("usage") or {}) if isinstance(data, dict) else {}
    reasoning = message.get("reasoning")
    rep.info("where a reply carries its reasoning and its cost",
             f"message fields {sorted(message)}; reasoning a {type(reasoning).__name__} of "
             f"{len(reasoning) if reasoning is not None else 0}; usage fields {sorted(usage)}; "
             f"currency {usage.get('currency')!r}, cost {usage.get('cost')!r}, "
             f"reasoning tokens {usage.get('reasoning_tokens')}")
    # the two limits the catalog states for a Gemini 4 model: the maximum it
    # declares for max_tokens, and the max_output_tokens beside it
    status, _data, raw = await e.post("/chat/completions",
                                      ask(helium, max_tokens=32768, reasoning_effort="low"))
    rep.expect(f"max_tokens 32768 on {helium}, the maximum it declares", status, 200,
               refused(status, raw))
    status, _data, raw = await e.post("/chat/completions",
                                      ask(helium, max_tokens=65536, reasoning_effort="low"))
    rep.info(f"max_tokens 65536 on {helium} (it declares 32768; its max_output_tokens "
             "is 65536)", said(status, raw))

    status, data, raw = await e.post("/chat/completions",
                                      ask("gpt-6-luna", max_tokens=64, reasoning_effort="none"))
    answered = f"; answered as {(data or {}).get('model')!r}" if status == 200 else ""
    rep.info("an id without its vendor prefix", said(status, raw) + answered)

    stats, tap = await _nanogpt_run(e, "nanogpt", helium, reasoning_effort="none", max_tokens=64)
    refused = stats.status == "failed" and "HTTP 400" in str(stats.error)
    (rep.ok if refused else rep.fail)(
        "none is refused on a model whose efforts do not name it",
        f"status {stats.status}: {e.red(str(stats.error))[:200]}; {tap.reasoning} reasoning "
        f"tokens by the endpoint's count, {tap.chains} chain as it came back")


async def verify_nanogpt(key: str, models: list[str], *, skip: frozenset[str],
                         only: frozenset[str], rep: Report) -> int:
    """NanoGPT's preset, asked of the endpoint it names: the catalog it was
    read of, the documentation's facts, each entry a runnable
    configuration (of the models named), every tier of the models standing
    for the rows, and a tool loop on the ones standing for the gate."""
    e = Endpoint(NANOGPT_ROOT, key)

    def standing(defaults: tuple[str, ...]) -> list[str]:
        """The named models that stand for a check's own; the check's own
        where none of the named ones is among them."""
        return [model for model in models if model in defaults] or list(defaults)

    async def guarded(name: str, check: Awaitable) -> None:
        try:
            await check
        except Exception as exc:  # noqa: BLE001 — one check's crash must not hide the rest
            rep.fail(name, f"{type(exc).__name__}: {e.red(str(exc))[:200]}")

    checks: dict[str, Callable[[Endpoint], Awaitable[None]]] = {
        "catalog": lambda _: check_nanogpt_catalog(e, rep),
        "facts": lambda _: check_nanogpt_facts(e, rep),
        "entries": lambda _: check_preset_entries(e, rep, provider="nanogpt", run=_nanogpt_run,
                                                  models=models),
        "rows": lambda _: check_preset_rows(e, rep, provider="nanogpt", run=_nanogpt_run,
                                            models=standing(NANOGPT_ROW_MODELS)),
        "gate": lambda _: host_check_gate(e, rep, "nanogpt", standing(NANOGPT_GATE_MODELS)),
    }
    try:
        names = [name for name in NANOGPT_CHECK_NAMES
                 if name not in skip and (not only or name in only)]
        await asyncio.gather(*(guarded(name, checks[name](e)) for name in names))
    finally:
        await e.close()
    print(f"\n{rep.passed} passed, {rep.failed} failed; root {e.root}", flush=True)
    return 1 if rep.failed else 0
