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

A minimal host: sandboxed file tools, a JSONL store, and a run.

```python
from lithe import AgentContext, LLMConfig, ToolRegistry
from lithe.bundles import AgentHost, JsonlRunStore
from lithe.bundles.workspace import Workspace, register_file_tools

registry = ToolRegistry()
# workspace_for(ctx) -> Workspace (a sandboxed root per user):
register_file_tools(registry, lambda ctx: Workspace(f"/data/{ctx.user_id}"))
store = JsonlRunStore("/var/lib/myapp/agent")                       # zero-DB default
host = AgentHost(registry,
                 LLMConfig(model=..., base_url=..., api_key=...),
                 store, build_system_prompt=my_prompt_builder)

ctx = AgentContext(run_id=rid, user_id=uid)
async for event in host.run(ctx, task, history=prior_turns):
    ...  # forward run_start / step / tool_call / tool_result / done to your frontend
```

A host supplies only its **tools**, **system prompt**, and (optionally) a
store backend — the engine, persistence, run envelope, undo, and (via
`subagents`) delegation are all reused.

## Architecture

### Core — `lithe` (zero I/O, zero business logic)

| Module | What you get |
| --- | --- |
| `runtime` | `AgentRuntime`, the ReAct loop as an async event stream: streaming deltas; cancellation checked between deltas; run budgets (`max_cost` / `max_total_tokens`) ending with `status="budget_exceeded"` (cost computed from `LLMConfig.pricing` when the gateway reports none; parallel delegations count their in-flight siblings' live spend against the same ceiling); a repeat-call nudge for stuck models (reset by intervening writes, so read-after-write cycles are never flagged); a forced toolless wrap-up when the step budget is hit; mid-run context trimming that escalates from shrinking old tool outputs to dropping whole old exchanges under an omission note; a steering inbox (`inbox=` queue of user texts injected at step boundaries); error-isolated sinks; an injectable `http_client` for connection pooling (a client still on httpx's 5s default is upgraded to `cfg.timeout` instead of silently failing long calls). Every event is stamped with `run_id` + a monotonic `seq`; runs report wall-clock `duration_s`, tool results carry `elapsed_ms`, and streaming calls report time-to-first-token. |
| `wire` | Protocol-neutral wire plumbing shared by every transport: retry with jittered backoff, `Retry-After`-aware 429 handling (the header is clamped), SSE framing helpers, and 400 diagnosis for `extra_body` fields. (The 0.1 `lithe.llm` alias was removed in 0.2.1.) |
| `transports` | Chat-completions, Responses, and Messages (Anthropic) transports with usage normalized to `prompt_tokens` / `completion_tokens` / `total_tokens`; reasoning items replayed within the tool loop where the protocol supports it (Responses reasoning items; Messages thinking blocks, verbatim with signatures); `image_url` blocks mapped to `input_image` (Responses) / base64-or-url `source` (Messages) — unmappable blocks raise instead of vanishing. `LLMConfig.extra_body` / `default_headers` carry vendor fields and gateway headers on every call (internal keys win — `model`, `messages`, and a Responses `include` is a union); `LLMConfig.reasoning_effort` maps to `reasoning_effort` (chat) / `reasoning.effort` (Responses) / thinking budgets (Messages, with the temperature/max_tokens shims the protocol requires), deep-merged with `extra_body` siblings. A stream that ends before its terminal event is marked `stream_cut`, never reported complete; a content filter is named, not retried as an empty response; an HTTP error carries the gateway's body and a query-free URL. Each transport is a *frontend* over the shared `codecs`, and `chat` doubles as the generic fallback for an endpoint nothing is known about. `LLMConfig.session_id` names the conversation a run belongs to — the run's id when the host sets none, and a host's cross-run value goes in `AgentContext.extra["session_id"]`; the kernel carries it to the frontend and puts it nowhere itself, and none of the built-in protocols sends one. |
| `codecs` | The pure, vendor-blind translation between the kernel's chat-shaped messages and each wire format — one module per protocol (`lithe.transports.codecs.chat_completions` / `responses` / `messages`), holding what the protocol's own specification says: request item shapes, response parsing, stream assembly. Dicts in, dicts out: no I/O, no configuration, and no policy switches (which turns replay their reasoning is decided by the calling transport and handed over as data). Every built-in transport and every vendor frontend shares them. |
| `vendors` | Vendor frontends (`lithe.transports.vendors`): one self-contained module per vendor endpoint implementing the same `LLMTransport` protocol — its address and auth, the body fields it adds, its outbound message rules, its reasoning decoding and its per-model rules, all in one file, built on the codecs and `wire`. A registry maps vendor names to frontends and `make_transport` consults it after the three protocol names, so `LLMConfig(transport="<vendor>")` reaches one. Two structure tests hold the line: a vendor module never imports another, and no vendor name appears in `codecs` or `wire`. A vendor joins only after its differences were verified against the live endpoint — until then that endpoint is served by the generic `chat` fallback, which probes; `examples/verify_vendors.py` runs that verification by hand (real endpoint, real tokens, key from the environment). A frontend's name is the endpoint that was checked, no wider. Three have joined. OpenCode Go (`transport="opencode_go"`), the gateway's Go root, which puts the three protocols behind one address and one key — Bearer on every path —, sends the session header the gateway keys its chat-path prompt cache by (`x-opencode-session`, the value of `LLMConfig.session_id`), and routes each model to the path it is native to (`claude-*` → Messages, `gpt-*` → Responses, everything else → chat-completions) unless the `base_url` already names a protocol's root. It composes the three protocol frontends — calls them, inherits nothing — so the same conformance suite covers it, on replies recorded from the gateway's Go root. DeepSeek's official endpoint (`transport="deepseek"`) adds one rule to chat-completions: a request that carries `tools` must carry the chain of thought back on every assistant turn of the tool loop, so the frontend sends each turn of the kernel's replay span with its chain as `reasoning_content` — an empty string where there is none — and nothing back without `tools`; it states the endpoint's spellings (`max_tokens`, `stream_options`) instead of probing for them, and builds its own body and outbound messages over the protocol module's client functions and the codec, because its one difference lies inside what the generic chat frontend fixes. The same conformance suite covers it, on replies recorded from the endpoint. DashScope's Beijing region (`transport="dashscope_beijing"`) — the OpenAI-compatible chat-completions endpoint of Alibaba Cloud Model Studio — adds one rule to chat-completions, and it is per model: whether a reasoning chain sent back on an assistant turn is read. Kimi K3 as Model Studio hosts it (`kimi-k3`, `kimi-k3.1-pro`) reads it, so the frontend sends the chain of each turn the kernel's replay policy names; Qwen, documented not to need it, and every model the table does not name are sent none, and a model outside the table gets the generic fallback's request byte for byte. It states the endpoint's spellings instead of probing for them, and builds its own body and outbound messages over the protocol module's client functions and the codec, as DeepSeek's does. The same conformance suite covers it once per rule, on replies recorded from the endpoint; the name says Beijing because a key belongs to its region and only that region was checked. |
| `tools` | `ToolRegistry`: register / unregister / dispatch, READ/WRITE/META category filtering, argument validation (required + top-level types + enums), pre-validation argument **transforms** (path canonicalization, defaults, redaction), per-tool timeouts, and pre-dispatch **middleware** for audit, quota, or human-in-the-loop confirmation of write tools. |
| `actions` | `Action` + `UndoEngine`: pure, storage-free undo; reverters may be sync or async. |
| `memory` | `replay_messages` / `recap_text` / `window_with_recap` / `run_timeline` + the `MemoryProvider` protocol; two-sided, window-safe replay reconciliation drops orphaned tool rows instead of sending API-rejected payloads. |
| `events` | `EventSink` with separate display + record channels, and SSE serialization (`to_sse`) that degrades non-JSON values instead of crashing. |
| `context` / `modes` | `AgentContext` plus host-defined modes via `register_mode(name, categories)`; `ctx.shared` is per-run state shared *by reference* with subagent contexts — the vehicle for cross-agent coordination. |

### Bundles — `lithe.bundles` (optional capabilities)

| Bundle | What you get |
| --- | --- |
| `host` | `AgentHost`: message assembly, the `run_start`/`done` envelope, error funneling, `StoreSink`, zero-config `undo_run`, and `DictToolAdapter` for wrapping dict-based tool systems. Forwards budgets, cancellation, and a shared HTTP client to every run, and gives a run the session id the host put on the context (`extra["session_id"]`) through a per-run copy of the LLM config — the host's object is never mutated. |
| `store` | `RunStore` / `ConversationStore` / `BlobStore` Protocols, plus `JsonlRunStore` — a zero-database JSONL store with content-addressed blob spillover for large action values, optional `fsync` crash durability, torn-line repair on append, and a cross-process lock around id allocation (two processes on one store never mint the same id). |
| `subagents` | `SubagentEngine` + `delegate` / `delegate_parallel` tools: isolated worker agents the orchestrator hands subtasks to — tagged for undo, bounded by `max_parallel`, per-delegation budgets, cancellation propagated from the parent run, live `subagent_progress` heartbeats. |
| `admin` | Admin-panel tools: `tool_categories`, `list_tools_admin`, `list_tool_packages_admin`, `check_packages`. |
| `patch` | `apply_patch`: line-oriented multi-file edits via the Codex `*** Begin Patch` envelope, a four-pass fuzzy matcher, and all-or-nothing application against an in-memory overlay. |
| `providers` | Vendor presets: known-good `LLMConfig` fields per endpoint (openai / anthropic / zai / deepseek / openrouter / qwen / moonshot / opencode_go / dashscope_beijing) as plain data — `get_preset` / `apply_preset` merge a preset under host overrides (dict fields per key). Defaults, never truth: credentials and model always come from the caller, model-specific switches stay in `notes`. Each preset names its `transport` — a protocol (`chat` / `responses` / `messages`) or a registered vendor frontend (`opencode_go`, `dashscope_beijing`) — and the family's `document_format` dialect (see the `documents` bundle). |
| `workspace` | Sandboxed file I/O: `read_file` / `write_file` / `edit_file` / `list_files` / `search_files` / `glob_files` with undo reverters, a stale-file guard that refuses to clobber externally changed files, symlink- and junction-safe directory walks, byte-faithful (EOL-preserving, strict UTF-8) reads/writes, and a default deny list for `.git` internals / `.env` / key files. |
| `todos` | A per-scope task list the agent plans against: `TodoStore` + atomic JSON persistence + `update_todos` / `list_todos` tools + a `todos_block` for the system prompt. |
| `images` | `image_info` (a stdlib-only header probe: dimensions, dpi, color mode) and `analyze_image` (one vision-model call, memoized per file hash + question) — image answers never enter the main conversation. |
| `documents` | `document_info` (a stdlib-only probe: PDF version, OOXML subtype, best-effort page count) and `analyze_document` (one model call with the document as a content block, memoized per file hash + question). The block dialect follows the endpoint family: `document_format` = `inline-file` (OpenRouter family, incl. self-built same-format routers) / `files-api` (strict OpenAI two-step upload) / `none` (probe only); `LLMConfig.document_format` carries it, provider presets default it, a 400 names the mismatch. |
| `sandbox` | `run_code` / `run_file`: Python execution with bubblewrap or passthrough backends, head+tail output truncation so tracebacks stay visible. WRITE-classified, so invisible in read-only modes. |
| `command` | `run_command`: opt-in native shell execution (bash/sh on Unix-like systems, PowerShell/cmd on Windows), bounded by timeout/output limits and started in the host-selected workspace. Commands run with the host user's permissions and are not sandboxed or undoable. The dangerous-command fence is part of the tool: catastrophic commands (recursive deletion of a filesystem anchor, disk formatting, shutdown) are refused outright; destructive-but-scoped ones (`rm -r <path>`, `git push --force`, `sudo`, piped downloads, PowerShell `iex (irm …)`) need the host's approver, and stdin is classified too when the program runs what it reads. Quote-aware, so a commit message naming a command is not one. A speed bump, not a sandbox. |
| `download` | `download_file`: streaming HTTP(S) ingress into the workspace — SSRF-guarded (every redirect hop re-validated, all resolved addresses must be globally routable), size-capped, time-budgeted, landed atomically. |
| `skills` | Markdown skill libraries: flat `SkillLibrary`, package-aware `SkillPackages` with remote registry mirrors, and the `load_skill` tool. |
| `mcp` | `MCPManager` + `MCPServerConfig`: bridge external MCP servers (stdio or streamable-http) into the registry — `tools/list` pagination followed, a safe env allow-list for spawned servers (never all of `os.environ`), self-healing sessions. |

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
- **Run budgets** — `max_cost` / `max_total_tokens` cut a runaway run
  short with no further tool execution or model calls. The ceiling is the
  run's: a delegation gets what is left after everything spent so far
  (orchestrator calls, finished delegations, a tool's own side call), and
  counts its in-flight siblings live.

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
