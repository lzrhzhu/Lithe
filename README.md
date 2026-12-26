# lithe

[![PyPI](https://img.shields.io/pypi/v/lithe.svg)](https://pypi.org/project/lithe/)
[![Python](https://img.shields.io/pypi/pyversions/lithe.svg)](https://pypi.org/project/lithe/)
[![License: MIT](https://img.shields.io/pypi/l/lithe.svg)](https://pypi.org/project/lithe/)

**lithe** is a reusable, storage-free ReAct agent kernel for Python: the
engine, framework, and protocols that drive a tool-calling agent, plus
optional capability bundles. The kernel knows nothing about how runs are
stored — or even whether they are — so any application (a thesis-writing
platform, a coding agent, a support bot) supplies its own tools, system
prompt, and persistence, and reuses everything else: the loop, the event
stream, undo, and delegation.

## Highlights

- **Zero-I/O core.** `import lithe` performs no file or network I/O. Every
  module in the root package is pure engine + protocol; anything that
  touches a disk or a socket ships as an optional bundle.
- **Storage-free by design.** Persistence is a pair of host-supplied
  interfaces (an `EventSink` to write, a `MemoryProvider` to replay).
  Don't want storage? Pass nothing. Want storage? `JsonlRunStore` is the
  zero-database default.
- **An honest event stream.** Streaming `assistant_delta` events, a
  `usage` event per model call (tokens, cost, context fullness), tool
  calls announced *before* they execute, and cancellation that, on a
  streaming call, closes the in-flight model stream instead of paying for
  a response nobody wants (a non-streamed call is awaited to completion
  or timeout).
- **Undo built in.** Every bundled write tool registers a reverter; the
  `UndoEngine` is pure and storage-free like the rest of the core, and
  `AgentHost` exposes one-call `undo_run`.
- **Delegation without context bloat.** Subagents run isolated, are
  tagged so undo still reverts their work, fan out in parallel with
  per-delegation budgets, and fold their spend back into the parent run's
  stats.
- **Any OpenAI-compatible — or Anthropic Messages — endpoint.**
  Chat-completions, Responses, and Messages protocols behind one interface,
  with retries, jittered backoff, `Retry-After`-aware 429 handling, and SSE
  streaming; usage is normalized to one shape across all three.

## Install

```bash
pip install lithe
# local development (editable install + test/lint deps):
pip install -e ".[dev]"
```

Requires Python 3.10+. The only runtime dependency is `httpx`.

## Quickstart

Four things make a run: a **model** (an `LLMConfig`), some **tools**, a
**host** that ties them to a system prompt and a store, and a **run** that
you read as an event stream. A *provider preset* fills in the model part:
what is known about one platform's endpoint — its address, the protocol to
speak, and, on a platform that hosts many models, what is true of each one
there (its limits, the spelling of its thinking switch).

### 1. The model: take a preset

```python
import os
from lithe import LLMConfig
from lithe.bundles import apply_preset, known_providers

known_providers()
# ['anthropic', 'dashscope_beijing', 'deepseek', 'kimi_code_cn', 'moonshot',
#  'moonshot_cn', 'nanogpt', 'openai', 'opencode_go', 'openrouter', 'qwen',
#  'zai']

llm = LLMConfig(**apply_preset(
    "opencode_go",                                  # the platform
    model="qwen3.8-flash",                          # its model, in its own spelling
    api_key=os.environ["OPENCODE_API_KEY"],
))
```

`apply_preset` returns `LLMConfig` keyword arguments, laid in three layers:
the platform's fields, what its model table knows about that model, then
whatever you passed — yours always wins. For the call above, key left out:

```python
{'base_url': 'https://opencode.ai/inference/go', 'transport': 'opencode_go',
 'document_format': 'none', 'protocol': 'messages',
 'context_window': 1000000, 'max_tokens': 131072, 'model': 'qwen3.8-flash'}
```

That is what a preset is for on a platform that hosts many models: this
line sends `qwen3.8-flash` over the Messages protocol with a 1M-token
context and a 131,072-token output limit, while
`apply_preset("dashscope_beijing", model="qwen3.8-flash", ...)` sends the
same model over chat-completions — each as its own table says, checked
against that endpoint. A preset is defaults, never truth: pass
`protocol="chat"` or `max_tokens=8192` to override one of its fields. For
an endpoint no preset knows, skip the preset and name the three fields
yourself: `LLMConfig(model=..., base_url=..., api_key=...)` — or, for an
endpoint of your own that you will use again (a relay you run, a proxy),
write its preset and register it: `register_preset("my_relay", {...})`.
The built-in table names public vendors alone; yours stays with you.

To ask for more or less thinking, add `reasoning_effort="low"`;
`effort_levels(provider, model)` names the tiers a host may ask for on
that platform — the kernel's four (`off` / `low` / `medium` / `high`) and
the levels the platform carries past them, each sent in the model's own
spelling.

### 2. Tools, host, run

A host supplies **tools** and a **system prompt**; lithe supplies the loop
(retries, streaming, the tool round-trips), the event stream, and the
store wiring. A complete program — one tool call, then the answer:

```python
import asyncio
import os
import tempfile

from lithe import AgentContext, LLMConfig, ToolCategory, ToolRegistry, ToolResult, ToolSpec
from lithe.bundles import AgentHost, JsonlRunStore, apply_preset

# 1. A tool: a spec the model sees, and a handler lithe calls.
reg = ToolRegistry()

async def get_weather(ctx, args):
    return ToolResult(True, "weather", f'{args["city"]}: 11°C, cloudy')

reg.register(ToolSpec(
    "get_weather", "Get the current weather for a city",
    {"type": "object", "properties": {"city": {"type": "string"}},
     "required": ["city"]},
    ToolCategory.READ), get_weather)

# 2. The model: a preset says how to reach the platform and what is true
#    of the model there; the key and the model are always yours.
llm = LLMConfig(**apply_preset(
    "opencode_go", model="qwen3.8-flash", api_key=os.environ["OPENCODE_API_KEY"]))

# 3. The host: tools + model + a store (JSONL files here; bring your own).
host = AgentHost(reg, llm, JsonlRunStore(os.path.join(tempfile.mkdtemp(), "runs")),
                 max_steps=8,
                 build_system_prompt=lambda ctx, mode, anchor: "You are a terse assistant.")

# 4. A run is an async event stream: forward it to a UI, or just read it.
async def main():
    async for event in host.run(AgentContext(run_id="demo", user_id="u1"),
                                "What's the weather in Paris right now?"):
        if event["type"] == "tool_call":
            print(f"[tool] {event['name']}({event['args']})")
        elif event["type"] == "assistant":
            print(f"[assistant] {event['text']}")
        elif event["type"] == "done":
            print(f"[done] {event['status']} in {event['steps']} step(s), {event['tokens']} tokens")

asyncio.run(main())
```

```text
[tool] get_weather({'city': 'Paris'})
[assistant] It’s currently 11°C and cloudy in Paris.
[done] done in 2 step(s), 794 tokens
```

A run yields `run_start`, then per step an `assistant` text (or
`assistant_delta` when `LLMConfig(stream=True)`), `tool_call` *before* the
tool runs, `tool_result`, and a `usage` event per model call, and it ends
with `done` (`status`, `steps`, token counts) — forward them to a UI over
SSE, or read them as above. `host.run(..., history=prior_turns)` continues
a conversation.

### 3. From here

- **Storage.** `AgentHost` writes every turn to a store; `JsonlRunStore`
  is the zero-database default (a directory of JSONL files). The kernel
  underneath it, `AgentRuntime`, stores nothing.
- **Bundled tools are opt-in.** `register_file_tools(registry, lambda ctx:
  Workspace(f"/data/{ctx.user_id}"))` adds sandboxed read / write / edit /
  list tools with undo; `undo_run(host, run_id, user_id, reverters=...)`
  reverts a run's writes.
- **Examples.** `examples/minimal_host.py` runs this flow offline;
  `examples/live_host.py` runs it against any OpenAI-compatible endpoint.

## Architecture

### Core — `lithe` (zero I/O, zero business logic)

| Module | What you get |
| --- | --- |
| `runtime` | `AgentRuntime`, the ReAct loop as an async event stream: streaming deltas; cancellation checked between deltas; run budgets (`max_cost` / `max_total_tokens` / `max_duration`, the last wall-clock seconds) ending with `status="budget_exceeded"` and naming the cap in `RunStats.budget` (cost computed from `LLMConfig.pricing` when the gateway reports none; parallel delegations count their in-flight siblings' live spend against the same ceiling); a repeat-call nudge for stuck models (reset by intervening writes, so read-after-write cycles are never flagged); a step cap whose last step is a forced toolless wrap-up — `max_steps=None` is no cap; mid-run context trimming that escalates from shrinking old tool outputs to dropping whole old exchanges under an omission note — or, with `summarizer=`, under a recap of what was dropped written by the run's own model or a host callable — each trim announced by `context_trimmed`; a steering inbox (`inbox=` queue of user texts injected at step boundaries); error-isolated sinks; an injectable `http_client` for connection pooling (a client still on httpx's 5s default is upgraded to `cfg.timeout` instead of silently failing long calls). Hooks around every model call (`before_model_call` / `after_model_call`): each is shown what is about to go out — the messages, the tools, the sampling, the effort — and, after it, what came back, and may send another in its place (a hook that raises fails that call, like a transport error). A call that fails where the runtime falls back for it — a 404 / 408 / 429 / 5xx, a connection that failed or timed out — is made again on the next of `fallbacks=` and the run stays there, each move a `model_fallback` event and a name in `RunStats.fallbacks`. `ask_structured` asks for one answer of a given JSON shape outside the loop: the schema in the prompt, the answer read and checked with the tool-argument check, asked again when it fails. Every event is stamped with `run_id` + a monotonic `seq`; runs report wall-clock `duration_s`, tool results carry `elapsed_ms`, and streaming calls report time-to-first-token. |
| `wire` | Protocol-neutral wire plumbing shared by every transport: retry with jittered backoff, `Retry-After`-aware 429 handling (the header is clamped), SSE framing helpers, 400 diagnosis for `extra_body` fields, and the kernel's own `User-Agent` (`lithe/<version>`, `lithe.user_agent()`): put on every request to a model endpoint where nothing else names it, the host's `default_headers` winning, and a client the host configured to introduce itself left to it. (The 0.1 `lithe.llm` alias was removed in 0.2.1.) |
| `transports` | Chat-completions, Responses, and Messages (Anthropic) transports with usage normalized to `prompt_tokens` / `completion_tokens` / `total_tokens`; reasoning items replayed within the tool loop where the protocol supports it (Responses reasoning items; Messages thinking blocks, verbatim with signatures); `image_url` blocks mapped to `input_image` (Responses) / base64-or-url `source` (Messages), and the documents bundle's inline `file` block to `input_file` (Responses) / a base64 `document` (Messages) — unmappable blocks raise instead of vanishing. `LLMConfig.extra_body` / `default_headers` carry vendor fields and gateway headers on every call (internal keys win — `model`, `messages`, and a Responses `include` is a union), and every request names the kernel as its `User-Agent` unless the host names itself in `default_headers`; `LLMConfig.reasoning_effort` maps to `reasoning_effort` (chat) / `reasoning.effort` (Responses) / thinking budgets (Messages, with the temperature/max_tokens shims the protocol requires), deep-merged with `extra_body` siblings. A stream that ends before its terminal event is marked `stream_cut`, never reported complete; a content filter is named, not retried as an empty response; an HTTP error carries the gateway's body and a query-free URL. Each transport is a *frontend* over the shared `codecs`, and `chat` doubles as the generic fallback for an endpoint nothing is known about. `LLMConfig.session_id` names the conversation a run belongs to — the run's id when the host sets none, and a host's cross-run value goes in `AgentContext.extra["session_id"]`; the kernel carries it to the frontend and puts it nowhere itself, and none of the built-in protocols sends one. `LLMConfig.protocol` names which of a multi-protocol gateway's protocols a model is sent through — a provider preset's model entry states it, a host's value wins — carried to the frontend the same way and read only by one whose endpoint serves several (OpenCode Go); a host transport that predates either keyword is wrapped and never sees them. |
| `codecs` | The pure, vendor-blind translation between the kernel's chat-shaped messages and each wire format — one module per protocol (`lithe.transports.codecs.chat_completions` / `responses` / `messages`), holding what the protocol's own specification says: request item shapes, response parsing, stream assembly. Dicts in, dicts out: no I/O, no configuration, and no policy switches (which turns replay their reasoning is decided by the calling transport and handed over as data). Every built-in transport and every vendor frontend shares them. |
| `vendors` | Vendor frontends (`lithe.transports.vendors`): one self-contained module per vendor endpoint implementing the same `LLMTransport` protocol — its address and auth, the body fields it adds, its outbound message rules, its reasoning decoding and its per-model rules, all in one file, built on the codecs and `wire`. A registry maps vendor names to frontends and `make_transport` consults it after the three protocol names, so `LLMConfig(transport="<vendor>")` reaches one. Two structure tests hold the line: a vendor module never imports another, and no vendor name appears in `codecs` or `wire`. A vendor joins only after its differences were verified against the live endpoint — until then that endpoint is served by the generic `chat` fallback, which probes; `examples/verify_vendors.py` runs that verification by hand (real endpoint, real tokens, key from the environment). A frontend's name is the endpoint that was checked, no wider. Five have joined. OpenCode Go (`transport="opencode_go"`), the gateway's Go root, which puts the three protocols behind one address and one key — Bearer on every path —, sends the session header the gateway keys its chat-path prompt cache by (`x-opencode-session`, the value of `LLMConfig.session_id`), and routes each model to the path it is native to (`claude-*` → Messages, `gpt-*` → Responses, everything else → chat-completions) unless the `base_url` already names a protocol's root or the call names a protocol (`LLMConfig.protocol` — the preset's entries name each Go model's own native path, verified per model). It composes the three protocol frontends — calls them, inherits nothing — so the same conformance suite covers it, on replies recorded from the gateway's Go root. DeepSeek's official endpoint (`transport="deepseek"`) adds one rule to chat-completions: a request that carries `tools` must carry the chain of thought back on every assistant turn of the tool loop, so the frontend sends each turn of the kernel's replay span with its chain as `reasoning_content` — an empty string where there is none — and nothing back without `tools`; it states the endpoint's spellings (`max_tokens`, `stream_options`) instead of probing for them, and builds its own body and outbound messages over the protocol module's client functions and the codec, because its one difference lies inside what the generic chat frontend fixes. The same conformance suite covers it, on replies recorded from the endpoint. DashScope's Beijing region (`transport="dashscope_beijing"`) — the OpenAI-compatible chat-completions endpoint of Alibaba Cloud Model Studio — adds one rule to chat-completions, and it is per model: whether a reasoning chain sent back on an assistant turn is read. Kimi K3 as Model Studio hosts it (`kimi-k3`, `kimi-k3.1-pro`) reads it, so the frontend sends the chain of each turn the kernel's replay policy names; Qwen, documented not to need it, and every model the table does not name are sent none, and a model outside the table gets the generic fallback's request byte for byte. It states the endpoint's spellings instead of probing for them, and builds its own body and outbound messages over the protocol module's client functions and the codec, as DeepSeek's does. The same conformance suite covers it once per rule, on replies recorded from the endpoint; the name says Beijing because a key belongs to its region and only that region was checked. Moonshot's Kimi open platform on its mainland-China root (`transport="moonshot_cn"`) adds one rule to chat-completions, and it is the endpoint's rather than a model's: the chain of thought goes back on the assistant turns the kernel's replay policy names, where the turn has one, because every model the catalog lists reads a chain sent back (it is counted as input) and none requires it — so there is no model table. It states what the endpoint fixes (`temperature` at 1.0, `top_p`, `n` and the penalties: another value is a 400 in the endpoint's own words, which the host reads because the frontend forwards what the host set) and its spellings (`max_completion_tokens`, which counts the chain) instead of probing for them, and builds its own body and outbound messages over the protocol module's client functions and the codec, as the two before it do. The same conformance suite covers it, on replies recorded from the endpoint; the name says `cn` because a key belongs to its platform — the mainland-China key is 401 on the international platform's root — and only that one was checked. Kimi Code — the membership subscription's API on its mainland-China root (`transport="kimi_code_cn"`) — adds one rule to chat-completions, and a required one: with thinking on, the assistant turn that called a tool has to carry `reasoning_content` on the request that follows, so the frontend sends each turn of the kernel's replay span with its chain or an empty string, `tools` in the request or none. It is the one frontend read of a documentation and asked of no endpoint — no key was at hand, and the subscription is for interactive use — and its file says so at its head; the conformance suite runs it on the synthetic replies. |
| `tools` | `ToolRegistry`: register / unregister / dispatch, READ/WRITE/META category filtering, argument validation (required, types and enums — inside nested objects and arrays too, and `anyOf` / `oneOf` by their branches), pre-validation argument **transforms** (path canonicalization, defaults, redaction), per-tool timeouts, pre-dispatch **middleware** for audit, quota, or human-in-the-loop confirmation of write tools, and **after-middleware** over every result a call returns — the handler's as much as a validation failure, a refusal or a timeout — for redaction, caps and per-tool counts and timings. |
| `actions` | `Action` + `UndoEngine`: pure, storage-free undo; reverters may be sync or async. |
| `memory` | `replay_messages` / `recap_text` / `window_with_recap` / `run_timeline` + the `MemoryProvider` protocol; two-sided, window-safe replay reconciliation drops orphaned tool rows instead of sending API-rejected payloads. |
| `events` | `EventSink` with separate display + record channels; SSE serialization (`to_sse`) that degrades non-JSON values instead of crashing. Every event's shape is declared as a TypedDict (`RunEvent` is their union, `event_types()` maps tag → shape); the vocabulary is versioned — `EVENTS_VERSION`, announced on every `run_start` as `events_version` — and checkable at run time with `validate_event`. Within a version change is additive only. |
| `context` / `modes` | `AgentContext` plus host-defined modes via `register_mode(name, categories)`; `ctx.shared` is per-run state shared *by reference* with subagent contexts — the vehicle for cross-agent coordination. |

### Bundles — `lithe.bundles` (optional capabilities)

| Bundle | What you get |
| --- | --- |
| `host` | `AgentHost`: message assembly, the `run_start`/`done` envelope, error funneling, `StoreSink`, zero-config `undo_run`, and `DictToolAdapter` for wrapping dict-based tool systems. Forwards budgets, cancellation, the model-call hooks, the fallback chain, and a shared HTTP client to every run, and gives a run the session id the host put on the context (`extra["session_id"]`) through a per-run copy of the LLM config — the host's object is never mutated. `ask_structured` answers one question of a given JSON shape outside any run, on the host's model. |
| `store` | `RunStore` / `ConversationStore` / `BlobStore` Protocols, plus `JsonlRunStore` — a zero-database JSONL store with content-addressed blob spillover for large action values, optional `fsync` crash durability, torn-line repair on append, and a cross-process lock around id allocation (two processes on one store never mint the same id). `SqliteRunStore` is the same three Protocols on the standard library's `sqlite3` — one database file with indices on the user / run / conversation lookups, WAL, `":memory:"` for an instance-local store — with the JSONL store's semantics (run ids globally unique, every read scoped by `user_id`, the same message rows, the same blob spill), so a host swaps the class in a constructor call; one behavioural contract in the tests holds both backends to the same behaviour. |
| `subagents` | `SubagentEngine` + `delegate` / `delegate_parallel` tools: isolated worker agents the orchestrator hands subtasks to — tagged for undo, bounded by `max_parallel`, per-delegation budgets, cancellation propagated from the parent run, live `subagent_progress` heartbeats. |
| `admin` | Admin-panel tools: `tool_categories`, `list_tools_admin`, `list_tool_packages_admin`, `check_packages`. |
| `patch` | `apply_patch`: line-oriented multi-file edits via the Codex `*** Begin Patch` envelope, a four-pass fuzzy matcher, and all-or-nothing application against an in-memory overlay. |
| `providers` | Vendor presets: known-good `LLMConfig` fields per endpoint (openai / anthropic / zai / deepseek / openrouter / qwen / moonshot / opencode_go / dashscope_beijing / moonshot_cn / kimi_code_cn / nanogpt) as plain data — `get_preset` / `apply_preset` merge a preset under host overrides (dict fields key by key at every depth). Defaults, never truth: credentials and model always come from the caller. Each preset names its `transport` — a protocol (`chat` / `responses` / `messages`) or a registered vendor frontend (`opencode_go`, `dashscope_beijing`, `moonshot_cn`, `kimi_code_cn`) — and the family's `document_format` dialect (see the `documents` bundle). A preset may also carry a `models` table — one entry per model id, saying what is true of that model *on that platform*, where on an aggregator the models differ in protocol, limits and the shape of their thinking switch: `protocol` (which of a multi-protocol gateway's paths the model takes; becomes `LLMConfig.protocol`), its `context_window` / `max_tokens` / `document_format` / replay defaults, and its effort table — one layer: `knob`, the field the model's thinking controls are spelled in on that platform (`EFFORT_KNOBS`: a top-level `reasoning_effort` word; `reasoning.effort`; the Messages protocol's adaptive mode; a `thinking.type` word for `off` beside `reasoning_effort` words for the levels; or a bare `enable_thinking` switch), and one cell per kernel tier (`EFFORT_TIERS`: `off` / `low` / `medium` / `high`, with the `minimal` / `xhigh` / `max` a platform carries past them) holding the value the model takes for it — a fold included, a platform with no `medium` naming the word its `medium` asks for. A model no entry names takes its family's table (`effort_by_family`: `(family, table)` pairs, the longest family name matching an id first — Anthropic's) or the platform's own (`effort` — OpenRouter's one vocabulary for every model behind it). `apply_preset` writes the cell through the knob as `LLMConfig` fields; a `None` cell sends nothing, and `OFF_NEVER` in the `off` cell says the model cannot be switched off — asked for it, `apply_preset` raises, naming the model (`effort_levels` names the tiers a host may ask for). OpenCode Go's table is every text model an account could call (26 on 2026-12-10): the catalog's own line per model beside what was asked of the endpoint for it, checked by `examples/verify_vendors.py`. `dashscope_beijing` has an entry for every model of an account's catalog that answered chat (86 on 2026-12-10): the output limit as the endpoint itself names it when refusing one, a context window where models.dev states one, and the thinking controls verified on it. `deepseek` and `moonshot_cn` have an entry for every model their catalogs list (2 and 5 on 2026-12-09): the catalog's context window, DeepSeek's output limit too (Moonshot states none, so none is written), `off` in the model's own `reasoning_effort: "none"` where the model takes it, and the input modalities each platform's documentation states (`deepseek-flash` takes images and `deepseek-v4-pro` does not; every Kimi model listed takes images and video). `kimi_code_cn` has an entry for each of the five model IDs Kimi Code's documentation lists that are not retiring, read of that documentation on 2026-12-13 and, for `k3.2-flash`, on 2026-12-24, and asked of no endpoint: the context window every plan that can call the model has, `minimal` said as the model's own `low` (the endpoint takes `low` / `high` / `max`), and `off` where the documentation says what it does. The built-in table names public vendors alone — a test holds every built-in address to a vendor's own host. An endpoint of the host's own, such as a relay it runs, is the host's to write and register: `register_preset(name, preset)` holds it to the same checks as a built-in one, keeps a copy, and from then on `apply_preset` / `effort_levels` / `known_providers` read it as one (`python examples/verify_vendors.py host_preset --preset-module … --provider …` checks it on its endpoint). A model no entry names keeps the platform's fields alone; other model-specific switches stay in `notes`. |
| `workspace` | Sandboxed file I/O: `read_file` / `write_file` / `edit_file` / `list_files` / `search_files` / `glob_files` with undo reverters, a stale-file guard that refuses to clobber externally changed files, symlink- and junction-safe directory walks, byte-faithful (EOL-preserving, strict UTF-8) reads/writes, and a default deny list for `.git` internals / `.env` / key files. |
| `todos` | A per-scope task list the agent plans against: `TodoStore` + atomic JSON persistence + `update_todos` / `list_todos` tools + a `todos_block` for the system prompt. |
| `images` | `image_info` (a stdlib-only header probe: dimensions, dpi, color mode) and `analyze_image` (one vision-model call, memoized per file hash + question) — image answers never enter the main conversation. The call goes through the frontend the `LLMConfig` names — the one a loop call takes — with the run's session id, so a platform with a frontend of its own is asked the way it takes; the `image_url` block is translated for whichever protocol answers. |
| `documents` | `document_info` (a stdlib-only probe: PDF version, OOXML subtype, best-effort page count) and `analyze_document` (one model call with the document as a content block, memoized per file hash + question). The block dialect follows the endpoint family: `document_format` = `inline-file` (OpenRouter family, incl. self-built same-format routers) / `files-api` (strict OpenAI two-step upload) / `none` (probe only); `LLMConfig.document_format` carries it, provider presets default it, a 400 names the mismatch. The call goes through the config's frontend as the images bundle's does; the inline-file block is translated for whichever protocol answers (`input_file` on Responses, a `document` on Messages), while an uploaded file's id has no Messages block — there the tool reports the block it cannot translate rather than dropping it. Not every model reads documents: an entry names the dialect where a PDF was read. |
| `sandbox` | `run_code` / `run_file`: Python execution with bubblewrap or passthrough backends, head+tail output truncation so tracebacks stay visible. `run_code` runs its inline code as a script — a temp file outside the workspace, removed after the run — so a traceback prints the failing line; the workspace root stays the cwd and is on `sys.path`. `run_file` takes the script's command line in `argv`. Both descriptions state the time limit and the working directory, and a timed-out result keeps what printed so far and names what to use for a longer run (`long_runs=`). WRITE-classified, so invisible in read-only modes. A run that times out or is cancelled kills its child's whole process tree and leaves no inline script behind. |
| `jobs` | `register_job_tools`: `start_job` / `check_job` / `list_jobs` / `cancel_job` — a run that would outlast `run_code`'s limit. It is started through the host's own `CodeRunner` (inline code, a saved workspace file with `argv`, or a shell command when a `CommandRunner` is given) on a shallow copy whose timeout is the job limit, so a host's runner subclass still shapes the command; it runs in the same workspace, under the same isolation and behind the same fences as the synchronous tools (the approval for executing a downloaded file, the dangerous-command fence for a command), and its file changes are no more undoable. `JobBoard` keeps jobs in memory for the lifetime of the process, scoped to the user, under a capacity that evicts the oldest finished job before refusing; `check_job` long-polls up to a bounded wait; `cancel_all` is what a host calls before it stops. |
| `replay` | Offline replay evaluation. `RecordingTransport` wraps a host's transport and records each model call as a request fingerprint (message count, a digest of the last message and one of the whole list, the tool names, `tool_choice`) beside the response — counts and digests only, never the text — and saves it as JSON; `ReplayTransport` answers the same calls through the real `AgentHost`, runtime and tools, and raises `ReplayDrift` when a request differs from the recording or the recording runs out; `evaluate` / `evaluate_suite` score a `Case` against expectations on status, final text, tool calls in order (arguments matched as a subset), tool errors and cost. With the model's answers fixed this checks the kernel's behaviour — which tools ran, in what order, with what arguments, what the model was shown next — and says nothing about a live model's. |
| `command` | `run_command`: opt-in native shell execution (bash/sh on Unix-like systems, PowerShell/cmd on Windows), bounded by timeout/output limits and started in the host-selected workspace. Commands run with the host user's permissions and are not sandboxed or undoable. The dangerous-command fence is part of the tool: catastrophic commands (recursive deletion of a filesystem anchor, disk formatting, shutdown) are refused outright; destructive-but-scoped ones (`rm -r <path>`, `git push --force`, `sudo`, piped downloads, PowerShell `iex (irm …)`) need the host's approver, and stdin is classified too when the program runs what it reads. Quote-aware, so a commit message naming a command is not one. A speed bump, not a sandbox. |
| `download` | `download_file`: streaming HTTP(S) ingress into the workspace — SSRF-guarded (every redirect hop re-validated, all resolved addresses must be globally routable), size-capped, time-budgeted, landed atomically. |
| `skills` | Markdown skill libraries: flat `SkillLibrary`, package-aware `SkillPackages` with remote registry mirrors, and the `load_skill` tool. |
| `mcp` | `MCPManager` + `MCPServerConfig`: bridge external MCP servers (stdio or streamable-http) into the registry — `tools/list` pagination followed, a safe env allow-list for spawned servers (never all of `os.environ`), self-healing sessions. Opt-in on the config: `resources=True` / `prompts=True` bridge a server's resources and prompts as READ tools (`list_resources`, `read_resource`, `list_prompts`, `get_prompt`), only when its `initialize` result advertises the capability — an existing host's tool list never grows by itself; `oauth=True` on a streamable-http server runs the MCP authorization flow on a 401 — discovery of the authorization server, dynamic client registration (or a pre-registered client), authorization code with PKCE S256, refresh before asking again — under one lock per server, the code obtained by an `Authorizer` (the default `LoopbackAuthorizer` opens the browser and listens on `127.0.0.1`) and tokens kept in a `TokenStore` (in memory by default; a host persists its own); a failed authorization is not asked for again for a minute, so an unattended host does not wait out the authorizer's timeout on every call. Written from the specification and tested step by step against fakes, not against a live authorization server. |

```python
from lithe.bundles import MCPManager, MCPServerConfig

manager = MCPManager([MCPServerConfig(
    name="zai", command=["npx", "-y", "@z_ai/mcp-server"],
    env={"Z_AI_API_KEY": "...", "Z_AI_MODE": "ZHIPU"},
    default_category="read")])
await manager.attach(registry)   # registry gains zai__* tools
```

## Safety defaults

Long-lived autonomous loops need guardrails on by default:

- **Path sandboxing** — workspace tools resolve inside the sandbox root;
  directory walks never follow symlinks or Windows junctions, so code
  executed by `run_code` cannot plant a link to a host file and read it
  back. Sensitive locations (`.git` internals, `.env`, key and certificate
  files) are denied to every tool, read or write, unless the host narrows
  `Workspace(deny=...)`. File I/O is byte-faithful: UTF-8 strictly decoded
  (a non-UTF-8 file is refused, never rewritten as mojibake) and line
  endings preserved.
- **SSRF guard** — `download_file` accepts only globally routable
  http/https addresses, re-validating every redirect hop (cloud metadata
  endpoints included in the rejection set).
- **Secret hygiene** — spawned MCP servers get an env allow-list, never
  the parent environment; URLs log as `scheme://host` so credentials in
  query strings never reach a log line.
- **Shell execution is explicit** — `run_command` is an optional host bundle,
  not a default tool. When enabled, commands run with the host user's
  permissions; they are not sandboxed and their side effects cannot be undone.
  What stands between the model and that authority is the tool's own
  dangerous-command fence (refuse / ask / run), applied to the command line
  and to stdin — a speed bump, not a sandbox.
- **Write serialization** — READ tools run in parallel, every WRITE/META
  tool runs alone in model order: no write races.
- **Run budgets** — `max_cost` / `max_total_tokens` / `max_duration` cut a
  runaway run short with no further tool execution or model calls (the
  time budget lets the call and tool round in flight finish). The ceiling
  is the run's: a delegation gets what is left after everything spent so
  far (orchestrator calls, finished delegations, a tool's own side call),
  and counts its in-flight siblings live.

## Storage model

The kernel stores nothing. A host provides:

- an **`EventSink`** (write side) — persists message records however it
  likes (DB / file / nowhere);
- a **`MemoryProvider`** (read side, optional) — replays prior turns;
- an **`UndoEngine`** fed from wherever the host kept actions.

## More

- `examples/minimal_host.py` — a runnable, offline minimal host (tools →
  run → events → undo); runs in CI.
- `examples/live_host.py` — the same flow against a real OpenAI-compatible
  endpoint (set `LITHE_API_KEY` / `LITHE_BASE_URL` / `LITHE_MODEL`; no
  default endpoint, it never spends tokens by accident).
- `CHANGELOG.md` — what changed and when.

## License

MIT
