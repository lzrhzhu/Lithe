"""What every vendor's checks share: the endpoint and the report, the probe
set and what a reply is held to, the gate's registry and tap, the checks
of a preset's entries, and OpenCode Go's endpoint table, which the shared
machinery reads (the session header, a protocol's path)."""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Callable, Awaitable
from typing import Any

import httpx

from lithe import (
    LLMConfig, __version__, ToolSpec, AgentContext, ToolResult, ToolRegistry, ToolCategory,
    RunStats, AgentRuntime,
)
from lithe.bundles.providers import get_preset, apply_preset, PRESETS, effort_levels

__all__ = [
    "ASK", "Endpoint", "HI", "OC_PATHS", "OC_SESSION_HEADER", "OC_TEXT_APIS", "OC_VERSION",
    "OPENCODE_ENV", "OPENCODE_GO", "OPENCODE_PAYG", "PRESET_ASK", "Report", "TEXT_ASK",
    "THINK", "TIMEOUT", "TOOL_RESULT", "WEATHER", "_Tap", "_UsageTap", "_body", "_brief",
    "_frames", "_message", "_plain_shape", "_preset_against_catalog", "_preset_config",
    "_preset_facts", "_preset_path", "_preset_run", "_registry", "_run_on", "_sid",
    "_stream_shape", "_tool", "_user", "check_preset_entries", "check_preset_rows",
]


TIMEOUT = 180.0

# The probe set: the three requests a sample pack and the release gate are
# made of. tests/_conformance.py drives the same three offline.
ASK = "What's the weather in Paris right now? Use the tool."
TEXT_ASK = "What is 17*23? Answer with the number only."
TOOL_RESULT = '{"temp_c": 11, "sky": "cloudy"}'
WEATHER = {
    "description": "Get the current weather for a city",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                   "required": ["city"]},
}

HI = "Reply with exactly: hi"
THINK = "What is 17*23? Think it through briefly, then answer."


def _sid() -> str:
    """A session id the way the kernel sends one: any string, so a bare UUID."""
    return uuid.uuid4().hex


def _brief(text: str, size: int = 160) -> str:
    return " ".join(text.split())[:size]


def _frames(text: str) -> list[str]:
    return [frame for frame in text.split("\n\n") if frame.strip()]


def _tool(api: str) -> list[dict]:
    """``get_weather`` in each protocol's spelling."""
    if api == "chat":
        return [{"type": "function", "function": {"name": "get_weather", **WEATHER}}]
    if api == "responses":
        return [{"type": "function", "name": "get_weather", **WEATHER, "strict": False}]
    return [{"name": "get_weather", "description": WEATHER["description"],
             "input_schema": WEATHER["parameters"]}]


def _user(api: str, text: str) -> dict:
    """One user turn in each protocol's spelling."""
    if api == "responses":
        return {"role": "user", "content": [{"type": "input_text", "text": text}]}
    return {"role": "user", "content": text}


def _body(api: str, model: str, text: str = HI, **more: Any) -> dict:
    """The smallest request each path takes: one user turn."""
    if api == "chat":
        return {"model": model, "max_tokens": 64, "messages": [_user(api, text)], **more}
    if api == "responses":
        return {"model": model, "max_output_tokens": 256, "input": [_user(api, text)], **more}
    return {"model": model, "max_tokens": 64, "messages": [_user(api, text)], **more}


# -- OpenCode Go -------------------------------------------------------------------

OPENCODE_ENV = "OPENCODE_API_KEY"
OPENCODE_PAYG = "https://opencode.ai/inference"
OPENCODE_GO = OPENCODE_PAYG + "/go"

# The gateway's endpoint table: a protocol's path under either root.
OC_PATHS = {
    "chat": "/openai/v1/chat/completions",
    "responses": "/openai/v1/responses",
    "messages": "/anthropic/v1/messages",
}
OC_TEXT_APIS = {"chat-completions", "responses", "messages"}
OC_SESSION_HEADER = "x-opencode-session"
OC_VERSION = {"anthropic-version": "2023-06-01"}


class Report:
    """One line per check: what was observed. The key is never in it."""

    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    @staticmethod
    def _line(verdict: str, name: str, evidence: str) -> None:
        print(f"[{verdict}] {name}: {evidence}", flush=True)

    def ok(self, name: str, evidence: str = "") -> None:
        self.passed += 1
        self._line("  ok", name, evidence)

    def fail(self, name: str, evidence: str) -> None:
        self.failed += 1
        self._line("FAIL", name, evidence)

    def info(self, name: str, evidence: str) -> None:
        self._line("info", name, evidence)

    def expect(self, name: str, status: int, want: int, evidence: str = "") -> None:
        """One request whose status is the whole fact."""
        if status == want:
            self.ok(name, f"HTTP {status} {evidence}".rstrip())
        else:
            self.fail(name, f"expected HTTP {want}, got HTTP {status} {evidence}".rstrip())


class Endpoint:
    """One root and one key: every request goes out through here, a few at a
    time, and whatever comes back is read with the key struck out of it."""

    def __init__(self, root: str, key: str, *, concurrency: int = 4) -> None:
        self.root = root.rstrip("/")
        self.key = key
        self.slots = asyncio.Semaphore(concurrency)
        self._client = httpx.AsyncClient(timeout=TIMEOUT)

    def url(self, path: str) -> str:
        return self.root + path

    def bearer(self, wrong: bool = False) -> str:
        return f"Bearer {'oc_sk_invalid' if wrong else self.key}"

    def headers(self, *, session: str | None = None, auth: str | None = "bearer",
                extra: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json",
                   "User-Agent": f"lithe-verify/{__version__}"}
        if auth == "bearer":
            headers["Authorization"] = self.bearer()
        elif auth == "x-api-key":
            headers["x-api-key"] = self.key
        if session is not None:
            headers[OC_SESSION_HEADER] = session
        if extra:
            headers.update(extra)
        return headers

    def red(self, text: str) -> str:
        """The key, and an account's id should the gateway name one, struck out."""
        text = text.replace(self.key, "<KEY>") if self.key else text
        return re.sub(r"wrk_[A-Za-z0-9]+", "<workspace>", text)

    async def post(self, path: str, body: dict, *, root: str | None = None,
                   **kw: Any) -> tuple[int, Any, str]:
        """``(status, the JSON body or None, the body as text)``."""
        async with self.slots:
            response = await self._client.post((root or self.root) + path, json=body,
                                               headers=self.headers(**kw))
        try:
            data: Any = response.json()
        except ValueError:
            data = None
        return response.status_code, data, self.red(response.text)

    async def stream(self, path: str, body: dict, **kw: Any) -> tuple[int, str]:
        """``(status, the SSE text)`` of the same request with ``stream: true``."""
        async with self.slots:
            async with self._client.stream(
                "POST", self.url(path), json={**body, "stream": True},
                headers=self.headers(**kw),
            ) as response:
                text = (await response.aread()).decode("utf-8", "replace")
        return response.status_code, self.red(text)

    async def get(self, path: str, *, root: str | None = None,
                  auth: str | None = None) -> tuple[int, Any]:
        headers = {"User-Agent": f"lithe-verify/{__version__}"}
        if auth == "bearer":
            headers["Authorization"] = self.bearer()
        async with self.slots:
            response = await self._client.get(
                (root or self.root) + path, headers=headers)
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, None

    async def close(self) -> None:
        await self._client.aclose()


def _message(data: Any) -> dict:
    """A chat reply's assistant message, or nothing."""
    choices = (data.get("choices") if isinstance(data, dict) else None) or [{}]
    message = choices[0].get("message")
    return message if isinstance(message, dict) else {}


def _plain_shape(api: str, data: Any) -> str | None:
    """What a plain reply lacks of its protocol's shape, or nothing."""
    if not isinstance(data, dict):
        return "not a JSON object"
    if api == "chat":
        choices = data.get("choices")
        if not (isinstance(choices, list) and choices
                and isinstance(choices[0].get("message"), dict)):
            return "no choices[0].message"
    elif api == "responses":
        if not isinstance(data.get("output"), list):
            return "no output list"
    else:
        if not isinstance(data.get("content"), list):
            return "no content list"
        if "stop_reason" not in data:
            return "no stop_reason"
    return None if isinstance(data.get("usage"), dict) else "no usage"


def _stream_shape(api: str, text: str, *, usage: bool) -> str | None:
    """What a streamed reply lacks of its protocol's events, or nothing."""
    frames = _frames(text)
    if not frames:
        return "no SSE frames"
    if api == "responses":
        return None if any("event: response.completed" in f for f in frames) else "no response.completed"
    if api == "messages":
        settled = all(f"event: {name}" in text for name in ("message_start", "message_stop"))
        return None if settled else "no message_start/message_stop"
    chunks = [f for f in frames if f.startswith("data:") and '"choices"' in f]
    if len(chunks) < 2:
        return f"{len(chunks)} chunk frames"
    if usage and not any('"usage"' in f for f in frames):
        return "no usage in any frame (stream_options.include_usage was sent)"
    return None


# -- the release gate: a real tool loop through the runtime -------------------------


class _Tap(httpx.AsyncBaseTransport):
    """The network, with every request's path, session and auth written down
    — never a header value but the session's, never a body."""

    def __init__(self) -> None:
        self._inner = httpx.AsyncHTTPTransport()
        self.requests: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        headers = request.headers
        self.requests.append({
            "path": request.url.path,
            "session": headers.get(OC_SESSION_HEADER),
            "bearer": headers.get("authorization", "").startswith("Bearer "),
            "stream": bool(json.loads(request.content).get("stream")) if request.content else False,
        })
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def _registry() -> ToolRegistry:
    registry = ToolRegistry()

    async def get_weather(ctx, args):
        return ToolResult(True, "weather", TOOL_RESULT)

    registry.register(ToolSpec("get_weather", WEATHER["description"],
                               WEATHER["parameters"], ToolCategory.READ), get_weather)
    return registry


# What an entry is asked: small, so every entry and every row of it can be
# asked of every model for what one long request costs.
PRESET_ASK = "What is 17*23? Answer with the number only."


class _UsageTap(_Tap):
    """``_Tap``, and each plain reply read as well: the reasoning tokens a
    reply says it spent — the gateway's own count where it sends one
    (OpenCode Go: ``usage.opencode.tokens.reasoning``), else the protocol's
    field —, the chain as it came back in the body, and what the request
    took from the allowance. As ``_Tap``, it keeps no header value but the
    session's, and keeps no body."""

    def __init__(self) -> None:
        super().__init__()
        self.reasoning: list[int | None] = []
        self.chains: list[int] = []
        self.allowance = 0.0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await super().handle_async_request(request)
        if self.requests[-1]["stream"]:
            return response
        await response.aread()
        try:
            data = response.json()
        except ValueError:
            data = None
        usage: dict = {}
        chain = 0
        said: int | None = None
        path = request.url.path
        if isinstance(data, dict):
            usage = data.get("usage") or {}
            output = usage.get("output_tokens_details") or {}
            if path.endswith("/messages"):
                chain = sum(1 for b in data.get("content") or []
                            if isinstance(b, dict)
                            and b.get("type") in ("thinking", "redacted_thinking"))
                said = output.get("thinking_tokens")
            elif path.endswith("/responses"):
                chain = sum(1 for i in data.get("output") or []
                            if isinstance(i, dict) and i.get("type") == "reasoning")
                said = output.get("reasoning_tokens")
            else:
                chain = len(_message(data).get("reasoning_content") or "")
                said = ((usage.get("completion_tokens_details") or {})
                        .get("reasoning_tokens"))
        own = (usage.get("opencode") or {}) if isinstance(usage, dict) else {}
        gateway_count = (own.get("tokens") or {}).get("reasoning")
        self.reasoning.append(gateway_count if gateway_count is not None else said)
        self.chains.append(chain)
        self.allowance += float(own.get("allowance") or 0)
        return httpx.Response(
            response.status_code,
            headers={k: v for k, v in response.headers.items()
                     if k.lower() not in ("content-encoding", "content-length")},
            content=response.content)


def _preset_path(provider: str, entry: dict) -> str:
    """The path an entry's requests take under the vendor's root: its
    protocol's where the entry names one (a gateway that serves several);
    the ``responses`` endpoint for a preset on that transport; else the
    chat endpoint's."""
    if "protocol" in entry:
        return OC_PATHS[entry["protocol"]]
    return "/responses" if get_preset(provider)["transport"] == "responses" else "/chat/completions"


def _preset_config(e: Endpoint, provider: str, model: str, **more: Any) -> LLMConfig:
    """What a host gets from a provider preset for *model*, asked of the
    endpoint at *e*: a preset on the ``responses`` transport carries the
    full endpoint address, so the root asked stands in for it."""
    if "base_url" not in more and get_preset(provider)["transport"] == "responses":
        more["base_url"] = e.root + "/responses"
    return LLMConfig(**apply_preset(
        provider, model=model, api_key=e.key, timeout=TIMEOUT, attempts=2,
        sleep_429=5.0, sleep_err=1.0, **more))


async def _run_on(config: LLMConfig, tap: _UsageTap, e: Endpoint) -> tuple[RunStats, _UsageTap]:
    """One plain run through the runtime on *config*, the network read by
    *tap*: the run's stats, and the tap. :func:`_preset_run` is this on a
    preset's configuration; a vendor section whose platform spells its
    reply differently passes a tap of its own (NanoGPT's)."""
    stats = RunStats()
    async with e.slots:
        async with httpx.AsyncClient(transport=tap) as client:
            runtime = AgentRuntime(ToolRegistry(), config, http_client=client)
            context = AgentContext(run_id=f"verify-{uuid.uuid4().hex[:12]}", user_id="verify")
            async for _ in runtime.run(context, [_user("chat", PRESET_ASK)], [], stats=stats):
                pass
    return stats, tap


async def _preset_run(e: Endpoint, provider: str, model: str,
                      **more: Any) -> tuple[RunStats, _UsageTap]:
    """One plain run through the runtime on the preset's configuration for
    *model*: the entry's fields as the preset says them, the run's id in
    the session header where the frontend sends one. The run's stats, and
    the tap that read its requests and its reply."""
    return await _run_on(_preset_config(e, provider, model, **more), _UsageTap(), e)


def _preset_facts(provider: str, entry: dict) -> str:
    """What an entry has the run send, for a check's evidence line."""
    said = [f"via {entry['protocol']}"] if "protocol" in entry else []
    if entry.get("max_tokens"):
        said.append(f"max_tokens {entry['max_tokens']}")
    return ", ".join(said) or "the platform's fields alone"


def _preset_against_catalog(rep: Report, provider: str, listed: list[str]) -> None:
    """A preset's table and its endpoint's catalog name the same models: a
    listed model no entry names is one the table has not been asked of yet,
    and an entry naming a model the catalog no longer lists is stale."""
    entered = set(PRESETS[provider]["models"])
    nameless, stale = sorted(set(listed) - entered), sorted(entered - set(listed))
    (rep.fail if nameless or stale else rep.ok)(
        f"preset table against the catalog: {provider}",
        f"{len(listed)} listed, {len(entered)} entered"
        + (f"; listed with no entry: {nameless}" if nameless else "")
        + (f"; entered, no longer listed: {stale}" if stale else ""))


async def check_preset_entries(e: Endpoint, rep: Report, provider: str = "opencode_go", *,
                               run: Callable[..., Awaitable[tuple[RunStats, _UsageTap]]] | None = None,
                               models: Any = None) -> None:
    """Every entry of a vendor preset is a runnable configuration: asked
    through the runtime, the model answers on the path its entry takes —
    with the output limit as the request's limit where the entry names one
    — and, on a gateway that refuses a request without one, with the run's
    id in the session header.

    *run* is how one run is asked: :func:`_preset_run`, or a vendor
    section's own where the endpoint limits each model on its own (the
    Moonshot section's holds the model and paces the run's requests).
    *models*, where given, narrows the entries asked to those ids."""
    ask = run or _preset_run
    under = httpx.URL(e.root).path.rstrip("/")  # the root's own path, ahead of the protocol's
    spent = 0.0

    async def one(model: str, entry: dict) -> None:
        nonlocal spent
        stats, tap = await ask(e, provider, model)
        spent += tap.allowance
        paths = [r["path"] for r in tap.requests]
        sessions = {r["session"] for r in tap.requests}
        problems = []
        if stats.status != "done":
            problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
        if paths != [under + _preset_path(provider, entry)]:
            problems.append(f"requests went to {paths}")
        if provider == "opencode_go" and (len(sessions) != 1 or None in sessions):
            problems.append(f"session headers {sessions}")
        (rep.fail if problems else rep.ok)(
            f"preset entry: {model}", "; ".join(problems) or (
                f"done, {_preset_facts(provider, entry)}, "
                f"{tap.reasoning} reasoning tokens by the endpoint's count, "
                f"{tap.chains} chain as it came back, answer: {_brief(stats.final_text, 40)}"))

    wanted = PRESETS[provider]["models"]
    if models is not None:
        wanted = {model: entry for model, entry in wanted.items() if model in models}
    await asyncio.gather(*(one(model, entry) for model, entry in sorted(wanted.items())))
    if spent:
        rep.info("preset entries: the allowance they took", f"{spent:.4f} by the gateway's count")


async def check_preset_rows(e: Endpoint, rep: Report, provider: str = "opencode_go", *,
                            run: Callable[..., Awaitable[tuple[RunStats, _UsageTap]]] | None = None,
                            models: Any = None, empty: int = 0) -> None:
    """Every tier a host may ask for, of every entry of a vendor preset
    (:func:`effort_levels` names them): asked through the runtime in the
    model's own spelling, the tier is answered — and an ``off`` tier leaves
    no reasoning in the reply: none by the endpoint's count, and no chain
    in the body (the count is blind to some models' thinking, so both are
    looked at). An ``off`` the table marks ``OFF_NEVER`` is not asked: the
    endpoint has already refused every spelling. *empty* is what the
    endpoint counts for a chain that came back empty — none where it sends
    no count with one; Moonshot's mainland-China endpoint counts one on
    ``kimi-k2.6``, whichever field switches the thinking off
    (``MS_EMPTY_CHAIN``). *run* and *models* as in :func:`check_preset_entries`."""
    ask = run or _preset_run
    spent = 0.0

    async def one(model: str, entry: dict) -> None:
        nonlocal spent
        for level in effort_levels(provider, model):
            stats, tap = await ask(e, provider, model, reasoning_effort=level)
            spent += tap.allowance
            problems = []
            if stats.status != "done":
                problems.append(f"status {stats.status}: {e.red(str(stats.error))[:160]}")
            counted = any((n or 0) > empty for n in tap.reasoning)
            if level == "off" and (counted or any(tap.chains)):
                problems.append(f"reasoning still came back: {tap.reasoning}, chains {tap.chains}")
            priced = f"; an empty chain counts {empty} on this endpoint" if (
                level == "off" and empty and not counted
                and any(n == empty for n in tap.reasoning)) else ""
            (rep.fail if problems else rep.ok)(
                f"preset row: {model} {level}", "; ".join(problems) or (
                    f"done, {tap.reasoning} reasoning tokens by the endpoint's count, "
                    f"{tap.chains} chain as it came back, answer: {_brief(stats.final_text, 30)}"
                    f"{priced}"))

    wanted = PRESETS[provider]["models"]
    if models is not None:
        wanted = {model: entry for model, entry in wanted.items() if model in models}
    await asyncio.gather(*(one(model, entry) for model, entry in sorted(wanted.items())))
    if spent:
        rep.info("preset rows: the allowance they took", f"{spent:.4f} by the gateway's count")
