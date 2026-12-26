# Changelog

## 0.4.9 (2026-12-26)

Two things: a preset for NanoGPT, read of its public catalog and its
documentation and then asked of the endpoint the same day; and two files
that had grown long split along their own seams, nothing changed but where
each statement lives. For a host that sets nothing, nothing changes.

- **A preset for NanoGPT (`nanogpt`): Gemini 4 and GPT-6.** NanoGPT
  (nano-gpt.com) is an OpenAI-compatible gateway, served by the generic
  `chat` frontend — no frontend of its own, and nothing in the transports
  moved. Its address is the one its documentation gives OpenAI-compatible
  clients, `https://api.nano-gpt.com/api/v1` (the website's
  `https://nano-gpt.com/api/v1` keeps working, under a smaller
  request-body limit), with a Bearer key. **Read of the platform's public
  catalog and its documentation on 2026-12-26, and the same day asked of
  the endpoint through the kernel**, on a key the maintainer supplied for
  it — each table saying what was read and what was asked:
  - Twenty entries under the catalog's vendor-prefixed ids: fifteen
    GPT-6 models (`openai/gpt-6-astra`, `-luna` and `-sol`, the 6.1
    `terra` and `sol`, the 6.2 `astra` and `sol`, `6.3-astra`, and seven
    `-pro` ids — a separate id each, the same model in Pro reasoning
    mode) and five Gemini 4 (`google/gemini-4-argon`, `-carbon`,
    `-helium`, `-hydrogen`, `-neon`). The context window and the input
    modalities are the catalog's, so the mid-run trim is token-calibrated
    there. Each entry was asked as a plain run and answered on the chat
    path; the tool loop — one tool call, the reply to its result, the
    chain left out of the second request as the chat frontend leaves it —
    ran plain and streamed on GPT-6 Luna and on Gemini 4 Carbon.
  - The output limit is written nowhere: the catalog's
    `max_output_tokens` is in no GPT-6 entry's `supported_parameters`,
    and Helium's and Neon's declare a `max_tokens` maximum of 32768 and
    of 8192 under it — a host that wants one sets `max_tokens` itself.
    Asked once: Luna took `max_tokens: 128000`, and Helium 32768, the
    maximum it declares, and 65536 alike (whether a route trims a value
    past its declared maximum was not measured).
  - The effort tables are the catalog's `supported_efforts`, the kernel's
    own words in the top-level `reasoning_effort`: `off` is the model's
    `none` on GPT-6 Luna, Sol and 6.1 Terra alone, and `OFF_NEVER` on the
    seventeen others, whose efforts do not name `none`;
    `effort_levels` names `xhigh` and `max` where the catalog lists them
    and `minimal` on Helium alone. Asked: every tier of Luna and of
    Helium answered, Luna's `none` with no reasoning token counted and no
    chain in the reply; and `none` on Helium is a 400 naming its efforts
    (`Invalid value for reasoning_effort … Supported values are:
    minimal, low, medium, high, xhigh`), so the tables write no level
    past the catalog's list. The tiers of the other eighteen models were
    not asked one by one.
  - The notes say what the documentation says and what was asked of the
    endpoint: a stream ends with `[DONE]` and needs no `Accept:
    text/event-stream` — which, sent on a plain request, leaves the reply
    a JSON body; an id resolves without its vendor prefix (`gpt-6-luna`
    answered), the entries keeping the catalog's spelling all the same;
    reasoning comes back in `message.reasoning`, a string, on Luna's
    `high` tier and not on its lower ones (the chat frontend shows it and
    replays nothing); no shape is given for a file block on
    chat-completions, so `document_format` is `none`; `usage` carries
    several vendors' spellings beside `cost` and `currency` (USD for the
    account asked; XNO is documented), and the kernel accounts the number
    without looking at the currency; and a request in flight holds its
    estimated cost against the balance, so a small balance spread over
    concurrent requests meets `402 Insufficient balance` — sent one at a
    time, the same requests answer.
  - `examples/verify_vendors.py` has a section for NanoGPT (`nanogpt`,
    key `NANOGPT_API_KEY`): the catalog the entries were read of, the
    documentation's facts, each entry a runnable configuration, the rows
    of the models standing for each table, and the gate. It was run
    against a stand-in endpoint before the key was used.

  Tests: `tests/test_providers_bundle.py` holds the entries to the
  catalog's line and the catalog's efforts;
  `tests/test_register_preset.py` runs the preset through the runtime to
  its address, plain and streamed, and lets the built-in table point at
  `api.nano-gpt.com`. lithe-cli needs nothing for it, reading the table
  through the kernel.

- **Two long files split along their own seams — nothing changed but
  where each statement lives.**
  - `lithe.bundles.providers` is a package. Its `__init__.py` keeps the
    module's docstring, the keys, the registry (`PRESETS`), the merge and
    the checks of a table; `_effort.py` holds the effort vocabulary and
    the tables several models share, `_tables.py` the two readers of a
    catalog, and one module per platform (`_openai`, `_anthropic`,
    `_zai`, `_deepseek`, `_openrouter`, `_dashscope` with `qwen`,
    `_moonshot` with `moonshot`, `_opencode_go`, `_kimi`, `_nanogpt`) its
    tables and its preset. `PRESETS` has the same entries in the same
    order, and every name the module exported is importable from the
    package as before, the private tables the tests and
    `examples/opencode_catalog.py` read included.
  - `examples/verify_vendors.py`, 4 675 lines, is a 151-line entry script
    over the new `examples/vendor_checks/` package: `common` (the
    endpoint and the report, the probe set, the gate's registry and tap,
    the checks of a preset's entries), one module per vendor
    (`opencode_go`, `deepseek`, `dashscope_beijing`, `moonshot_cn`),
    `recorders` (the sample packs), `presets` (a host's own and
    NanoGPT's) and `cli`. The command is unchanged, and the tests that
    load the script as a module still find every name on it.
  - Held to the files they came from: `PRESETS` equal and in the same
    order; `apply_preset` asked 2 592 times on both sides with the same
    answers; the script's 168 functions with the bytecode they had.

## 0.4.8 (2026-12-24)

- **Kimi Code: `k3.2-flash` has an entry in `kimi_code_cn`.** Kimi Code
  launched K3.2 Flash, its first Flash model, on 2026-12-21; the preset
  had the four model IDs its documentation listed on 2026-12-13. The
  entry was read of the model configuration page on 2026-12-24 and asked
  of no endpoint, as the four were: a context window of 1048576 — the one
  every plan that can call the model has, as with K2.8 Preview — no
  output limit, images and video in, and the K3.1 Pro pair's effort
  table: `low` / `high` / `max` (the default `high`), `minimal` said as
  `low`, and `off` `OFF_NEVER`, since thinking cannot be switched off
  there (400). `k3` and `k3-256k` still have no entry: the page on
  2026-12-24 still lists them, "retiring soon", where on 2026-12-13 it
  said they retire on 2026-12-18.

## 0.4.7 (2026-12-22)

Three rounds in one release: the effort tables completed from the
platforms' documentation, the brakes and the context of a long turn, and
the rest of the kernel's list — hooks around the model call, a typed and
versioned event vocabulary, a structured answer, a fallback chain, and
four bundles. Each is opt-in. For a host that sets nothing one thing
changes: `run_start` carries one more key, `events_version`. Nothing in
this release was asked of a live endpoint.

The effort tables completed from the platforms' documentation: every
model of every preset has one, six aside.

- **Read of each platform's documentation on 2026-12-16, and asked of no
  endpoint for it** — each table saying so where it stands:
  - Model Studio's Beijing endpoint: the 31 entries that had no table.
    `kimi-k2.5`, `kimi-k2.6` and `qwen3-vl-plus` read `reasoning_effort`
    none to max and think only when asked; `qwen3-omni-flash`,
    `gui-plus-2026-02-26` and the two `qwen3-coder-flash` are switched by
    `enable_thinking` alone; `deepseek-r1-distill-qwen-1.5b` thinks only;
    seventeen do not think and send nothing for any tier (the three
    `qwen-plus` snapshots among them: the endpoint saw no thinking from
    them even with `enable_thinking: true`, though the guide calls
    2025-04-28 and later hybrid). Six stay without a table, their pages
    saying nothing of a thinking mode: `qwen-doc-turbo`, `qwen-vl-ocr` and
    its 2025-11-20 snapshot, `qwen3.5-ocr`, `tongyi-intent-detect-v3`,
    `tongyi-xiaomi-analysis-flash`. The levels past the four are added to
    ten entries, from the endpoint's own list (the 400 an unknown value
    earns).
  - `zai`: eighteen GLM models. glm-5.4 and the 5.3 series think always
    and take `reasoning_effort` of low / high / max alone, so `medium`
    asks for `high`; glm-5.2 is switched off by `none` and maps low and
    medium to high; the rest are switched off by `thinking.type:
    disabled` alone.
  - `openai`: twelve reasoning models with their effort values alone —
    none to max on the luna and sol models, no max on gpt-5.5 and
    gpt-5.4-mini, no `none` on the astra ones.
  - `anthropic`: a table per model family (`effort_by_family`, which
    replaces `adaptive_thinking`). Claude 5 and later think by default
    and take adaptive only, so **`off` is `thinking.type: disabled` on
    Opus 5, Sonnet 5 and Haiku 5.5 — until now it sent nothing there and
    thinking stayed on** — and `OFF_NEVER` on Fable 5, Mythos 5, Opus 5.5,
    Sonnet 5.5 and Mythos Preview. Opus 4.5, Sonnet 4.5, Haiku 4.5 and
    the models before them get the manual-budget table: the kernel's
    words, `off` sending nothing.
  - `openrouter`: a platform table (`effort`) — the gateway's one
    vocabulary, `reasoning.effort` of none / minimal / low / medium /
    high / xhigh / max, for every model no entry names.
  - `qwen` and `moonshot`, the older presets of the endpoints
    `dashscope_beijing` and `moonshot_cn` name, carry those platforms'
    tables.
- **DeepSeek's `medium` asks for `high` now**: the API reference's enum is
  none / low / high / max, every other word an alias; the raw `medium` was
  sent until now, and taken.
- **Two more keys a preset may carry**: `effort_by_family` —
  `(family, table)` pairs, the longest family name matching an id first —
  and `effort`, the platform's table. `_effort_table` looks to the entry,
  then the family, then the platform; both are held, at import and by
  `register_preset`, to what every effort table is; `get_preset` strips
  them as it does `models`.
- No transport moved, and no numeric knob was added: the budgets the
  documentations describe are either a separate cap (Qwen's
  `thinking_budget`) or already the transport's (Claude's). What a
  documentation alone gave is yet to be asked of its endpoint.

The brakes and the context of a long turn — what lithe-cli's defaults
round (no step cap, the execution tools on) leaned on, and the kernel had
no native answer for. No transport moved and no preset changed. The time
budget and the recap are opt-in; two things change for every host: the
budget trim announces itself, and argument validation reaches nested
values. Verified offline: `pytest` 1586 passed, 0 failed, 2 skipped (1553
before); lithe-cli against this source 396 passed, 1 skipped, as against
PyPI's 0.4.6.

- **`max_steps=None` is no step cap** (`runtime`, `host`, `subagents`).
  The kernel took an int only, so a host that wanted no cap handed it a
  count no run reaches and read that count back off `run_start`. `None`
  ends a run by the model's answer, an error, the stop handle or a budget,
  never by a step count, so the forced toolless wrap-up never comes, and
  `run_start` reports `None`. A count keeps its meaning (its last step is
  the wrap-up; 0 and a negative take no step, as `range` did). A
  delegation inherits an uncapped host's `None` as it inherits a count —
  until now the `None` reached the worker's runtime and the delegation
  crashed on startup.
- **A time budget, `max_duration`** (`runtime`, `host`, `subagents`). The
  third run budget beside `max_cost` and `max_total_tokens`: wall-clock
  seconds from the run's first step, after which no further model call is
  made and the tools of the step that crossed it do not run — the run ends
  `budget_exceeded`. It is checked where the other budgets are (before a
  model call, and after the call before its tools), so a run may overrun by
  the one call and tool round in flight, never by a whole step; a model
  call is never cut mid-stream, where its tokens would be spent and go
  uncounted. A delegation gets what is left of the run's, counted from the
  start the orchestrator's runtime publishes on the run's shared state
  (`_runtime_started`), and one with nothing left does not start. The
  notice names the time budget, so the user raises the right one.
- **`RunStats.budget` and `done["budget"]` name the cap that cut** —
  `cost`, `tokens` or `duration` (`runtime`, `host`). A run ended
  `budget_exceeded` with the model's own text as its final answer read the
  same whichever cap had tripped. The type is `RunBudget`, exported.
- **The trim before a call says so** (`runtime`, `windowing`,
  `events`). `context_trimmed` was emitted for the recovery after a gateway
  refused a request alone; the budget trim that shrank the context before
  a call — silently, by whole exchanges at the worst — announced nothing.
  It emits `context_trimmed` with `reason="budget"` when it changed
  anything and never otherwise, and every `context_trimmed` carries
  `dropped_exchanges`.
- **A recap of what a trim drops — `AgentRuntime(summarizer=...)`**
  (`runtime`, `host`, `subagents`, `windowing`). The escalation dropped
  whole exchanges under one fixed sentence — their conclusions show in
  what follows — which a long turn does not always make true: the model
  forgot the file it had edited and edited it again. A `summarizer` writes
  the note in their place: `"model"` has the run's own model do it, in one
  call through the transport every loop call takes, with nothing only a
  loop needs (tools, streaming, reasoning and its replay, the output
  limit — the shape of a perception call), its usage folded into the run's
  accounting and announced under `usage` with `source="compaction"`; an
  async `(ctx, transcript) -> str | None` is a host's own. The transcript
  is the dropped exchanges as text — most of each item, the most recent
  24 000 chars — led by the recap an earlier trim left, so recaps carry
  forward instead of stacking: there is never more than one. The recap
  re-enters the context under a head saying it is a recap (`_RECAP_HEAD`),
  at most 4 000 chars. A summarizer that fails, answers nothing or is not
  set leaves the fixed note and the run goes on; a recap that itself
  spends a budget ends the run before the step's own call;
  `context_trimmed` says `summarized`. The default is unchanged.
- **Argument validation follows the structure** (`tools`). It checked the
  top level alone — required present, types, enums — so a wrong value one
  level in passed and surfaced as the handler's own `KeyError`. The same
  checks now run inside nested objects and arrays (`properties` /
  `required` / `items`, one schema per element or per position), and an
  `anyOf` / `oneOf` must be fit by at least one branch (`const` read, as
  the discriminator it usually is). Each problem names its spot
  (`filters[0].path`). A `oneOf` fitting several branches is let through:
  a schema written loosely must not disable a tool. Refs, formats and
  bounds check nothing, as before; descent stops at 32 levels. `true` is
  not `1` to `enum` and `const`, whatever Python says.

The rest of the kernel's list, in one round — what the 12-21 review put
after the brakes. One thing changes for every host, by exactly one key:
`run_start` now says which event vocabulary the stream speaks
(`events_version`). Everything else is a constructor argument away.
Verified offline: `pytest` 1801 passed, 0 failed, 2 skipped (1586 before);
lithe-cli against this source 396 passed, 1 skipped, as against PyPI's
0.4.6; `ruff check .`, `mypy` (53 source files), `python
examples/minimal_host.py` and `check_release.py` pass. Nothing here was
asked of a live endpoint: the OAuth flow was written from the MCP
authorization specification.

- **After-middleware** (`tools`). A pre-middleware could refuse or
  confirm a call before it ran; nothing could see what came back, and a
  tool that echoed a secret sent it to the model and the store as it was.
  `registry.add_after_middleware(async (ctx, name, args, result))` runs
  over every result a call returns — the handler's as much as a
  validation failure, a refusal or a timeout — and a returned
  `ToolResult` replaces it; a callable may take one more, keyword-only,
  `elapsed_ms`, the length of the handler phase. One that raises is
  logged and skipped: the call is over and paid for. A replacement carries
  the original's `usage`, so a side call's cost never leaves the budget.
  `after_middlewares` is the chain in run order.
- **Hooks around every model call** (`runtime`, `host`, `subagents`).
  `AgentRuntime(before_model_call=, after_model_call=)`. Each call the
  runtime makes — a step's own, the recap of dropped exchanges,
  `ask_structured` — is shown to the before-hook as it is about to go
  (`ModelCall`: `purpose`, `step`, `model`, `messages`, `tools`,
  `tool_choice`, `max_tokens`, `temperature`, `reasoning_effort`,
  `extra_body`) and its result to the after-hook. A hook returns `None`
  to let it pass, or another request in its place — those keys alone,
  never the step, the model or the purpose — or another result. A hook
  that raises fails that call the way a transport error does: a guard
  silently skipped guards nothing. A delegation gets the host's.
- **Background jobs** (`bundles.jobs`). `run_code` has a hard per-call
  timeout, and a timeout was the commonest failed `run_code` in one
  host's logs; one production host had written its own `start_job`.
  `register_job_tools` registers `start_job` / `check_job` / `list_jobs`
  / `cancel_job`: inline code, a saved workspace file with `argv`, or —
  when a `CommandRunner` is given — a shell command, started through a
  shallow copy of the host's runner whose timeout is the job limit, so a
  `CodeRunner` subclass of the host's still shapes the command. Behind
  the same fences as the synchronous tools (the approval for executing a
  downloaded file, the dangerous-command fence for a command), in the
  same workspace and isolation. `JobBoard` keeps jobs in memory for the
  lifetime of the process, scoped to the user, under a capacity that
  evicts the oldest finished job before refusing; `check_job` long-polls
  up to a bounded wait; `cancel_all` at shutdown is what ends their
  processes. A cancelled `run_code` now kills its child's process tree
  and leaves no inline script behind (it left both).
- **MCP resources, prompts and OAuth** (`bundles.mcp`). `resources=True`
  / `prompts=True` on `MCPServerConfig` bridge a server's resources and
  prompts as READ tools — `list_resources`, `read_resource`,
  `list_prompts`, `get_prompt` — only when its `initialize` result
  advertises the capability; off by default, so an existing host's tool
  list never grows because a server started offering resources.
  `oauth=True` on a streamable-http server follows the MCP authorization
  flow on a 401: discovery of the authorization server, dynamic client
  registration (or a pre-registered client), authorization code with PKCE
  S256, a refresh before asking the user again, one retry — under one
  lock per server, the code obtained by an `Authorizer` (the default
  `LoopbackAuthorizer` opens the browser and listens on `127.0.0.1`), the
  tokens kept in a `TokenStore` (in memory by default; a host persists
  its own). A failed authorization is not asked for again for a minute: the
  calls of that minute fail with its error instead of waiting out the
  authorizer's timeout each. No token, secret or `Authorization` header
  reaches a log line or an error. Written from the specification and
  tested step by step against fakes, not against a live authorization
  server.
- **A structured answer — `ask_structured`** (`runtime`, `host`).
  `AgentRuntime.ask_structured(ctx, task, schema)` and
  `AgentHost.ask_structured` make one toolless call with the JSON Schema
  in the prompt, read the first JSON value out of what came back (prose
  and code fences tolerated), check it with the tool-argument check —
  nested values included — and ask again, up to `repairs` times, each
  time saying what was wrong; `StructuredAnswer` has the value, the raw
  text, the error and how many repairs that took. Each call's usage is
  folded into `stats` and announced in a `usage` event with
  `source="structured"`. No wire field: a response format is each
  protocol's own spelling, and the kernel sends on the wire only what was
  asked of the endpoint that takes it; a host whose endpoint is known to
  take one puts it in `LLMConfig.extra_body`.
- **A fallback chain — `AgentRuntime(fallbacks=)`** (`runtime`, `host`,
  `subagents`, `events`). A call the primary endpoint cannot serve — it
  answered 404, 408, 429 or a 5xx (529 included), or the connection
  failed or timed out — is made again at once on the next endpoint of
  the chain, and the run stays there: a primary that is down would fail
  every later call the same way, each at the cost of its latency first.
  Each endpoint is priced, limited and spoken to by its own config, and
  its transport is built at construction, so an unknown name is refused
  there. Each move is a `model_fallback` event (`model`, `previous`,
  `error`) and a name in `RunStats.fallbacks` and `done["fallbacks"]`; a
  new run starts at the primary again. `fallback_on` adds statuses; a
  400, a context rejection (trimmed, then retried on the same endpoint)
  and a refused key do not qualify unless listed. Where the runtime owns
  the HTTP client it takes the fallback's timeout.
- **`SqliteRunStore`** (`bundles.store`). A second backend for the three
  storage Protocols, on the standard library's `sqlite3`: runs, messages,
  actions, conversations and blobs in one database file with indices on
  the user / run / conversation lookups, where the JSONL default scans a
  file on every read. It subclasses the Protocols explicitly and keeps
  `JsonlRunStore`'s semantics — run ids globally unique, every read
  scoped by `user_id`, increasing integer ids, the message rows replay
  consumes, the blob spill of oversized action values — so a host swaps
  the class in a constructor call; WAL for a file database, `":memory:"`
  for an instance-local store, `close()` releases the handle. One
  behavioural contract in the tests now holds both backends to the same
  behaviour (`tests/_store_contract.py`).
- **Typed, versioned events** (`events`). Every event the kernel emits
  has a declared shape — one TypedDict per tag, their union `RunEvent`,
  `event_types()` mapping tag to shape — and the vocabulary a version:
  `EVENTS_VERSION` (1), announced on every `run_start` as
  `events_version`. Within a version change is additive only — a new key,
  a new tag; a removed key, a renamed tag or a changed meaning raises it,
  and from 1.0 on that is a minor version of the package.
  `validate_event(event)` checks an event against its shape at run time —
  a required key gone, a key of another type — and lets a host's own
  tags and keys no shape declares through; a test runs it over every
  kind of event a run emits.
- **Replay evaluation** (`bundles.replay`). `RecordingTransport` wraps a
  host's transport and records each model call as a request fingerprint
  — the message count, a digest of the last message and one of the whole
  list, the tool names, `tool_choice`; counts and digests, never the text
  — beside the response, saved as JSON. `ReplayTransport` answers the
  same calls through the real `AgentHost`, runtime and tools and raises
  `ReplayDrift` when a request differs from the recording or the
  recording runs out; `evaluate` / `evaluate_suite` score a `Case`
  against expectations on status, final text, tool calls in order
  (arguments matched as a subset), tool errors and cost. With the model's
  answers fixed this checks the kernel's behaviour — which tools ran, in
  what order, with what arguments, what the model was shown next — and
  says nothing about a live model's.
- **The license in the build metadata is an SPDX expression**
  (`pyproject.toml`, in lithe-cli too). `license = "MIT"` with
  `license-files`, on setuptools 77 or later (PEP 639); the table form
  and the `License ::` classifier are deprecated for removal on
  2027-02-18 and warned at every build. The wheel and the sdist now carry
  `License-Expression: MIT` and the LICENSE file (metadata version 2.4);
  `check_release.py` passes and the wheel installs and imports from a
  clean directory.
- **A run cancelled while its process is starting ends the process**
  (`bundles.sandbox`, `bundles.command`, `bundles.mcp`; 12-22, found
  before the release by running the suite on Python 3.11, where it never
  finished). A cancel that arrives while a subprocess is being created used
  to land inside asyncio's own startup, and on Windows with Python 3.11 and
  later that wait never ends: the transport's waiters are woken only once
  every pipe has disconnected, and the task connecting the pipes was
  cancelled along with everything else. A job cancelled right after
  `start_job`, a run cancelled as its process starts, a second Ctrl+C while
  a timed-out run is being killed — each left the cancelling coroutine
  waiting for good, and a loop closed over such a job never closed. Python
  3.10 is not affected: there the waiters are woken by the process exit
  alone. Every process start now goes through `command._spawn`: the creation
  itself cannot be cancelled, so it lands; a cancel received meanwhile ends
  what it made — the tree, the process, its pipes — and is handed on. The
  taskkill a Windows kill starts is created the same way, and the process is
  killed outright even when that start is what a cancel hits. Four tests
  hold it, under a fixture that stretches every process start so a cancel
  can be made to land inside it: a job through `cancel_job` and through the
  bare cancel a closing loop makes, `run_file` and `run_code`, `run_command`,
  an MCP server starting. The suite is 1805 passed, 2 skipped on Python
  3.10, 3.11, 3.12 and 3.14 on Windows.

## 0.4.6 (2026-12-16)

0.4.5 withdrawn, and a host's own endpoint given a public way in.

- **0.4.5 is not to be used.** It added a preset for one private relay —
  an endpoint's address and model table in a public package — together
  with a section of the verification script written for it. A public
  package names public vendors alone. 0.4.6 takes both out: no private
  endpoint's name or address is in the table, the script, the tests or
  the docs, and a test holds the line
  (`test_the_built_in_table_names_public_vendors_alone`: every built-in
  preset's address is on a vendor's own host).
- **`register_preset(name, preset)`** (`bundles.providers`, re-exported by
  `lithe.bundles`): how a host's own endpoint becomes a preset. The table
  is the host's to write — a relay it runs, a proxy of its own — and is
  handed to the kernel, which holds it to what the built-in ones are held
  to (the keys this module reads, every effort table whole; a misspelt
  key is refused at registration), keeps it as a copy, and reads it from
  then on as it reads a built-in one: `apply_preset`, `effort_levels` and
  `known_providers` name it. A name of the host's own, registered again,
  replaces that preset; a built-in's name never is. Nothing registered
  here reaches a release but the host's.
- **`examples/verify_vendors.py host_preset`**: a host's preset checked
  the way a built-in one is, without the script knowing its endpoint —
  `--preset-module PATH` (a file that registers the preset when
  imported), `--provider NAME`, `--key-env NAME` (default
  `LITHE_VERIFY_KEY`), `--root URL` (default: the preset's own address),
  `--model` to narrow: each entry a runnable configuration, every tier a
  host may ask for, and a tool loop plain and streamed on each model
  asked. `_preset_path` and `_preset_config` read a preset on the
  `responses` transport.

The suite is offline and goes 1553 → 1549 passed, 2 skipped.

## 0.4.5 (2026-12-16)

Withdrawn by 0.4.6, and not to be used. It added a preset for one private
relay — an endpoint's address and model table in a public package — and a
section of the verification script for it; nothing else in the kernel
moved (the suite was 1553 passed, 2 skipped).

## 0.4.4 (2026-12-15)

The effort table of a model entry, made one layer. An entry's `thinking`
table used to map each effort level to the fields that ask for it — a dict
per level, spelled by hand — and named only the levels that had been asked
of the endpoint: of 0.4.3's 123 entries, 60 named `off` alone and 47 named
nothing, so `effort_levels`, the function a host's selector reads, offered
most models nothing but `off` and lithe-cli's selector could not be built
on it. A level the table did not name went out as given, with nothing said.
An entry now carries `effort` instead: `knob` — the field the model's
thinking controls are spelled in on its platform — and one cell per kernel
tier, `EFFORT_TIERS` = `off` / `low` / `medium` / `high` (with the
`minimal` / `xhigh` / `max` a platform carries past them), holding the
value the model takes for it. Every table names all four tiers
(`_table_problems` refuses one that does not, at import), a fold is data
(a platform with no `medium` writes the word its `medium` asks for), and
`effort_levels` returns what a host may ask for.

- **`EFFORT_KNOBS`** (`bundles.providers`): five shapes, each one a live
  endpoint answered with. `reasoning_effort` — the word, top-level (a
  Responses path's frontend spells it `reasoning.effort` itself), `off`
  being the model's own `none`; `reasoning` — `reasoning: {"effort": ...}`,
  OpenRouter's object (documented; asked of no endpoint by this module
  yet); `adaptive` — the Messages protocol's adaptive mode beside
  `output_config.effort`; `thinking` — `reasoning_effort` words for the
  levels and a `thinking.type` word for `off`; `enable_thinking` — the
  bare switch. `apply_preset` writes the cell through the knob as the
  `LLMConfig` fields it always wrote; no transport moved, and on the
  model's own route the wire is what 0.4.3 sent.
- **`OFF_NEVER`**: the `off` cell's third state, after a value and `None`
  (nothing to send — the model does not think unless asked). Written for
  the models that thought through every spelling asked of them: glm-5.4,
  minimax-m3.1-flash, minimax-m4, grok-4.7 and subq-savant-1.4-free on
  OpenCode Go; eight on Model Studio's Beijing endpoint (glm-5.3,
  glm-5.3-prime, glm-5.4, kimi-k2.7-code, qwen3.8-2.4t-a95b,
  qwen3.7-max-preview and its 2026-05-17 snapshot, MiniMax-M2.5); the
  `kimi-k2.7-code` pair on Moonshot and the K3.1 Pro pair on Kimi Code.
  `apply_preset` now raises there, naming the model, where 0.4.3 sent the
  host's `off` for the endpoint's 400 to explain; `effort_levels` leaves
  the tier out.
- **Folds, written from what each platform had already said.** Kimi K3 on
  Moonshot names `low` / `high` / `max` and no `medium` (a value it does
  not name is a 200 with thinking still on), so `medium` asks for `high`;
  glm-5.3 on Model Studio names the same three in its 400, the same fold.
  Kimi Code maps `minimal` to `low` and `xhigh` to `max` as its
  documentation does. `kimi-k2.6` and `kimi-for-coding-highspeed` take no
  intensity: every level of theirs sends nothing, and `effort_levels`
  leaves the levels out.
- **`lithe.bundles`** re-exports `EFFORT_KNOBS`, `EFFORT_TIERS` and
  `OFF_NEVER`. `examples/verify_vendors.py` asks every tier a host may ask
  for (`check_preset_rows` reads `effort_levels`), which is more requests
  than before where only `off` had been asked — the way to verify the
  rest, which this change did not do: on most models `low` / `medium` /
  `high` are still the kernel's own words, sent as given.

**For hosts.** `PRESETS[...]["models"][id]["thinking"]` is gone: read
`["effort"]` (`knob` and one cell per tier) or `effort_levels`. An `off`
asked of a model that cannot be switched off is a `ValueError` from
`apply_preset`, no longer a 400 from the endpoint. One entry is one route:
the same model through another path is another entry in the table, not a
second layer of this one. The suite is offline and goes 1536 → 1539
passed, 2 skipped.

## 0.4.3 (2026-12-14)

Four tests that could not pass everywhere CI runs, and nothing else. The
three bwrap command-line tests 0.4.2 added locate the inline script's bind
by the script's path — and on Linux the host's temp directory is `/tmp`,
the sandbox's own, so the host file and its sandbox path are the same
string and the helper stopped at the bind's source instead of its target.
The fourth asked for a line of carets under the failing expression and
found none: 3.11 and 3.13 write tildes beside the carets (`~~^^^` under
`rc[i]`), and only 3.12 happened to show bare ones where the test looked.
The kernel's code is untouched, and the bind itself was right (the
production sandbox it was first tried in is a Linux container). 0.4.2 was
published before its CI had finished and so went out with a red run —
`publish.yml` builds and uploads, it does not test — and the first commit
meant as 0.4.3 failed CI a second time on the fourth test; this release is
the first of the three whose tag has a green suite on both systems. The
tests now match the bind on its target, the command's last word, and
accept carets with or without tildes; the suite is 1536 passed, 2 skipped
on Windows with 3.10, 3.11 and 3.13 and on Linux with 3.12, and the tag
was pushed only after CI on `main` had gone green.

## 0.4.2 (2026-12-14)

The sandbox bundle, read against a host's run logs. `run_code` was the
most-called tool of one host (678 calls across five projects) and failed
one time in ten; `run_file` was the alternative and failed two times in
five. Reading every one of those calls said what the kernel was getting
wrong — not the inline channel itself (no SyntaxError, no mangled
arguments: not one unparsable call), but what the tools never told the
model and what a traceback never showed it. Four changes, all in
`lithe.bundles.sandbox`; nothing else in the kernel moved.

- **Inline code runs as a script, so a traceback shows the failing line**
  (`bundles.sandbox.CodeRunner.run_code`). `python -c` is the obvious way
  to run model-written code, and every frame of its tracebacks read
  `File "<string>", line 17` with no source line under it — there is no
  file for the traceback to read. Thirty-four of the host's 47 failed
  inline tracebacks looked like that, and the model had to count lines in
  code it had just written to find the one that raised. `run_code` now
  writes the code to a temp file outside every workspace and runs that:
  the traceback names the file and prints each frame's line with its
  caret, `__file__` is defined, and a warning quotes its line — what
  `run_file` always showed. What `-c` gave the code is kept: the
  workspace root is the cwd and sits on `sys.path` (through
  `PYTHONPATH`, since a script's own directory takes `sys.path[0]`), so
  `import helper` finds the root's module the way it did. The file is
  removed when the call returns, a timeout or a crash included, and is
  never a workspace file — no listing shows it, nothing has to undo it,
  and the model's own `os.listdir('.')` does not find it. Under bwrap it
  is bound read-only into the sandbox's `/tmp`, after the tmpfs that would
  otherwise cover it; the bind is placed in `CodeRunner._full_argv` right
  ahead of the command, so a host's override that wraps the tail (paper's
  memory-cap prelude does) still finds its own cut. The pending script
  reaches `_full_argv` through a ContextVar, because one runner serves
  every concurrent call of a run. Two things a host can see: `sys.argv[0]`
  is the script's path, no longer `-c`, and the command line of an inline
  run is `python -u <script>` rather than `python -u -c <code>`.
- **`run_file` takes the script's arguments** (`CodeRunner.run_file(...,
  argv=())`, the `argv` property of the `run_file` tool). A model whose
  script read `sys.argv` had nowhere to put the arguments: in the host's
  logs it wrote them into `stdin` — the same `IndexError` seven times in a
  row — or worked around it with `subprocess` inside `run_code` (34 calls,
  several of them launching a script). `argv` is a list of strings handed to
  the script as `sys.argv[1:]`; both tool descriptions now say that `stdin`
  is standard input and not the command line.
- **A timeout says what happened and what to do next**
  (`register_code_tools(..., long_runs=None)`). A timeout was the
  commonest failed `run_code` in the logs (23 of 69), its result said only
  that the run was terminated, and the model's next call was `run_code`
  again 14 times out of 23. The result now keeps what printed before the
  kill, says how long the limit is, that a file the code was writing may
  be incomplete, and what to use for a longer computation: `long_runs` is
  the host's own sentence for its background-job tool (paper would pass
  `start_job(...)`), and without one the advice is to run less per call or
  to save the code and use `run_file`. Its summary is `运行超时` instead of
  `运行出错`. The runner's mark stays in the dict it returns, where a
  host's own run button reads it.
- **Both descriptions state the limit and where the code runs**
  (`register_code_tools`). Told only "超时终止", a model planned a
  simulation for a 30 s tool — the timeouts above; never told the cwd, one
  assumed another platform's paths (`sys.path.insert(0, '/userdata/code')`)
  and could not import a module that sat in its own workspace. Both
  descriptions now name the limit in seconds, the workspace root as the
  working directory, and how a module is imported (`run_file`: the
  script's own directory; `run_code`: the root, a subfolder through
  `sys.path`).

Nothing else changed. `run_file`'s command line is `python -u <script>
<argv...>`, the shape paper's runner already reads for its jobs; the dict
a run returns carries one more key, `timeout` (the limit it ran under);
`CodeRunner`'s other attributes, the two backends and the secret-free env
are as they were. The suite is offline and goes 1525 → 1536 passed.

## 0.4.1 (2026-12-13)

A name on the wire and one more endpoint. Every request the kernel makes to
a model endpoint now says who sends it; Kimi Code, the membership
subscription's API, joins as the fifth vendor frontend — the first read of
a documentation and asked of no endpoint; and the two entry checks 0.4.0
shipped dry-run only were run against the live endpoints.

- **Every request to a model endpoint names the kernel** (`wire`,
  `transports`, `bundles.documents`). Through 0.4.0 only the OpenCode Go
  frontend sent a `User-Agent` of its own — OpenCode asks clients to
  identify themselves — and every other request went out under httpx's
  stock `python-httpx/<version>`. The name is the client's, not one
  gateway's: `lithe.wire.name_request` puts `lithe/<version>`
  (`lithe.user_agent()`) on where nothing else names the request, and the
  two header builders every frontend builds through call it, so all three
  protocol frontends plain and streamed — hence every vendor frontend, the
  OpenCode Go frontend now adding nothing of its own — the image and
  document tools' calls and the files upload carry it. The host's word
  wins: a `User-Agent` in `default_headers`, in any spelling of the name,
  and a client the host configured to introduce itself (one whose own
  headers carry a name that is not httpx's stock) are left alone; one
  header, never two. The wire fingerprint is untouched: it never held the
  header. The conformance suite holds every frontend's every request to
  the name (a seventh behaviour), and `tests/test_user_agent.py` to whose
  it is. `AgentContext`'s docstring said "the vendor frontend" sends it; it
  is every frontend's now.
- **Kimi Code is the fifth vendor in the registry**
  (`transports.vendors.kimi_code_cn`, `bundles.providers`). The API of
  Kimi's membership subscription (the coding plan) on its mainland-China
  root, `https://api.kimi.com/coding/v1`: OpenAI-compatible
  chat-completions, a Kimi Code console key in a Bearer — which the open
  platform's does not stand in for (401 `Invalid Authentication`) — and the
  overseas root a host's `base_url` away. *What its documentation says*,
  and the one rule the frontend states: with thinking on, the assistant
  turn that called a tool has to carry `reasoning_content` on the request
  that follows — one without it is 400 `thinking is enabled but
  reasoning_content is missing in assistant tool call message at index 2`
  — so the frontend sends each turn of the kernel's replay span with its
  chain or an empty string, `tools` in the request or none (the generic
  chat frontend never sends a chain back, so a tool loop through it is
  that 400). The preset `kimi_code_cn` takes four entries from the same
  pages — `k3.1-pro`, `k3.1-pro-highspeed`, `kimi-for-coding` and
  `kimi-for-coding-highspeed`; `k3` and `k3-256k` retire on 2026-12-18 —
  with the context window every plan that can call the model has (256K for
  the K3.1 Pro pair, 1M for K2.8 Preview), `minimal` said as the model's
  own `low` (the endpoint takes `low` / `high` / `max` and answers 400 to a
  value it does not know), and `off` on the two models the documentation
  says take it. *Asked of no endpoint*, and said in every file: no Kimi
  Code key was at hand, and the subscription is for interactive use — its
  guidelines rule out the scripted calls a check is — so the spellings are
  the protocol's own and `examples/verify_vendors.py` names the frontend
  under `UNASKED` instead of scripting a check; the first tool loop a key
  is used for is the check. Kimi Code also asks that a tool keep its real
  client identity, which is what the first bullet has the kernel doing.
  The conformance suite runs the frontend on synthetic replies, its
  tool-call turn given a chain so the rule has something to carry. The
  suite is offline and goes 1332 → 1525 passed.
- **DeepSeek's and Moonshot's entries hold against their endpoints**
  (`examples/verify_vendors.py`, the notes of two presets). `deepseek --only
  presets --only catalog`: 9 passed. The catalog lists the two entered
  models with the limits the entries carry, and states `input_modalities`
  as the documentation had printed it; each model answered through the
  runtime with `max_tokens: 393216` on the wire — until then a value the
  endpoint had named only when refusing a larger one, and that no request
  had carried. `moonshot_cn --only presets --only catalog`: 13 passed. The
  catalog lists the five entered models and no other
  (`kimi-k3.1-pro-highspeed` still absent, the K2 models still listed),
  `supports_image_in` and `supports_video_in` are true of all five, and
  the context lengths are as entered. No image was sent to a model of
  either platform.
- **An `off` row is judged against what the endpoint counts for an empty
  chain** (`examples/verify_vendors.py`). The first Moonshot run failed
  one check: with the thinking switched off on `kimi-k2.6`, the chain
  comes back empty and the endpoint counts one reasoning token for it —
  the same by `reasoning_effort: "none"`, the entry's row, as by
  `thinking: {"type": "disabled"}`; one on seven asks, the chain empty on
  every one — where the K3 models send no chain and no count at all. The
  row was right; the check was stricter than that accounting allows.
  `check_preset_rows` takes what an empty chain costs on an endpoint
  (`empty`: none by default, so every other section judges as it did) and
  the Moonshot section passes `MS_EMPTY_CHAIN`, with the evidence line
  saying so where that is what let a row pass. The two presets' notes say
  the modalities were held to the live catalogs, and what an `off` reply
  looks like on each Kimi model.

## 0.4.0 (2026-12-10)

The preset round and the fourth vendor frontend: per-model entries for four
platforms, a protocol field on the config, and the image and document tools
asking through the platform's frontend.

The fourth vendor frontend, and the first whose one rule is the endpoint's
rather than a model's. Moonshot's Kimi open platform — checked on its
mainland-China root, the platform the key at hand belonged to — documents the
chain of thought going back with the conversation; asked of the live
endpoint, every model the catalog lists read a chain sent back and none
required it, so the frontend keeps no model table. Its checks also found what
a host meets on that platform before anything else: a key that is refused by
name on the other platform, sampling parameters the endpoint fixes, an output
limit that counts the chain, an effort vocabulary that refuses nothing, and —
for the account the checks ran on — a rate limit of three requests a minute
and one request in flight per model, which the verification script now paces
itself for. Nothing on the wire changed for an existing configuration, and no
host changes a line. The suite is offline and goes 1180 → 1284 passed; the
live checks are run by hand, never in CI.

- **feature: Moonshot's mainland-China endpoint is the fourth vendor in the
  registry** (`transports.vendors.moonshot_cn`, `bundles.providers`). The
  chat-completions endpoint of Kimi's open platform under
  `https://api.moonshot.cn/v1`, where a key belongs to its platform: the
  mainland-China key is 401 `invalid_authentication_error` on the
  international platform's root, `https://api.moonshot.ai/v1`, which is why
  the module, the class, the registry key, the preset and the sample file all
  say `cn`. *What the live endpoint does* was asked before anything was
  written. No model checked needs a chain back and none refuses one: the turn
  after a tool call is 200 with the chain not sent, sent as it came, sent as
  an empty string, sent as `null`, sent fabricated, and sent on a turn the
  endpoint never generated; and every model the catalog lists counts a chain
  sent as input — `kimi-k3` 285 → 324 prompt tokens, `kimi-k3.1-pro` 272 →
  304, `kimi-k2.6` 111 → 158, `kimi-k2.7-code` 112 → 153 and its high-speed
  variant 112 → 144. With thinking off a chain sent is left out of the
  context (the same prompt count either way). *What the frontend sends*: the
  chain of each assistant turn the kernel's replay policy names
  (`LLMConfig.reasoning_replay` / `reasoning_scope`), read off the
  reasoning-source tag as the DeepSeek and DashScope frontends read it, and
  only where the turn has one to give — this endpoint requires none, so
  nothing is made up for a turn without a chain, and the rule is the
  endpoint's, not a table's: the five models the catalog lists answered
  alike. `reasoning_effort` goes as given: the catalog names `low`, `high`
  and `max` for the K3 series, and values it does not name (`minimal`,
  `medium`, an invented one) are 200 with thinking still on, so a misspelt
  effort surfaces nowhere; thinking is turned off by
  `reasoning_effort: "none"` or `thinking: {"type": "disabled"}` on the K3
  series and on `kimi-k2.6`, and the `kimi-k2.7-code` pair takes neither (400
  `invalid thinking: only type=enabled is allowed for this model`). *No
  probes*: the output limit goes out as `max_completion_tokens`, the spelling
  the endpoint documents (`max_tokens` is deprecated there and still taken);
  it is honored (one token ends the reply with `finish_reason: length` and an
  empty `content`) and it counts the chain — at the default effort a limit of
  8 ends the reply before its tool call — which the preset's notes say out
  loud. The sampling parameters are fixed (`temperature` at 1.0 — 0.6 on
  `kimi-k2.6` with thinking off —, `top_p` at 0.95, `n` at 1, the penalties
  at 0) and a host's other value is a 400 in the endpoint's own words: the
  kernel sends `temperature` only when the host set one, and this frontend
  forwards it rather than fixing it up as LiteLLM does. `tool_choice` is the
  kernel's `auto` / `none` (`required` is taken on the K3 series and 400 on
  the K2 models; a named function is 400 under thinking).
  `stream_options.include_usage` is sent on streams, and beside
  `stream: false` it is ignored. A session identifier goes on no wire: the
  prompt cache is implicit and keyed by the prefix, in 256-token blocks —
  its hits come and go at short intervals (twenty and forty seconds after a
  write each missed once, later reads hit), so the checks record them rather
  than judge them — and the same prefix was read under another
  `prompt_cache_key` and under none, so `prompt_cache_key` and
  `prompt_cache_options` (`ttl`: `5m` or `1h`) are the host's, through
  `extra_body`. The `moonshot` preset is left as it was,
  still on the fallback: pointing an existing preset at its frontend is the
  preset round's work.
- **design: a rule every model answers alike is the endpoint's, not a
  model's** (`transports.vendors.moonshot_cn`, `bundles.providers`). The two
  frontends before it taught the other lesson: DeepSeek's rule follows the
  request (a chain goes back with `tools`), DashScope's follows the model
  (Kimi K3 reads one, Qwen does not). Asked of every model this endpoint's
  catalog lists, the answer was the same each time — a chain sent back is
  counted, none is required, none is refused — so the frontend states one rule
  for the endpoint and keeps no table; a model the catalog adds later is sent
  its chain too, the vendor's documentation being the same for the line. The
  choice is written where the next maintainer can reverse it (the plan's
  decision list), because it is policy, not measurement.
- **tests: Moonshot through the one exercise, and its own rules on the wire**
  (`tests/samples_moonshot_cn.json`, `tests/test_frontends_moonshot_cn.py`,
  `examples/verify_vendors.py`). The conformance pack is six real replies of
  `kimi-k3` — three turns, each plain and as SSE — recorded at the endpoint's
  defaults, thinking on; the second request of the loop carried the first
  reply's chain back, the way the frontend sends it, and a test ties the pack
  to its recorder and checks that nothing of the account is in the file. The
  unit tests hold the frontend's own rules: which turns carry a chain and
  which chain, nothing made up for a turn without one, the rule reaching
  every model (the endpoint's, so no table), the body's spelling (the limit
  as `max_completion_tokens`, the host's `temperature` forwarded), nothing
  probed (the generic fallback under the same 400 makes the retry this
  frontend does not), the stream, the address, no session on the wire — and,
  through the runtime, the first reply's chain going back on step 2 for a
  named model and for one the catalog never heard of. The script's Moonshot
  section re-asks each fact the module states — a full run is about 180
  requests over the two K3 models, the release gate among them: a real tool
  loop through the runtime, plain and streamed, on each model, the second
  request's chain compared with the first reply's by digest, beside a
  contrast run of the same loop through the generic fallback — and asks the
  K2 models only what the rule says of them, while the catalog still lists
  them. `--record` takes the pack.
- **tooling: the verification script paces itself to the account, and
  strikes the account out of what the kernel logs**
  (`examples/verify_vendors.py`). This endpoint's account is allowed three
  requests a minute and one request in flight, per model; both limits answer
  429 `rate_limit_reached_error` with `Retry-After`. The Moonshot section
  holds a per-model flight lock for the whole of each request — the release
  gate's runtime loop included, with two slots reserved for its two requests
  — spaces request starts a minute, and waits out the 429s it still meets;
  `MOONSHOT_RPM` raises the pace for an account allowed more. The endpoint
  names the organization, the project and the key in those 429s, and the
  kernel logs a failed call's body verbatim, so the section's `red()` also
  strikes `org-`, `proj-` and `ak-` identifiers (JSON-escaped ones included),
  and a logging filter applies it to the two loggers the runtime warns
  through. None of it runs in CI.

A preset was one dialect per platform, which an aggregator cannot honor:
one address and one key serve models from many makers, and they differ. A
preset now says what is true of a model *on its platform*, one entry per
model id; `apply_preset` lays four layers — the platform, the model, the
effort row the host's `reasoning_effort` selects, the host's own values —
each winning over the ones before; `LLMConfig.protocol` carries the
entry's protocol to the frontend that serves several; and the perception
bundles ask the model through the same frontend a loop call takes. On
OpenCode Go, asked of the live endpoint on 2026-12-10 with every text model
the catalog lists and the account could call, the entries are written for
all 26: the path each model is native to, its limits, what it takes as
input, how it is asked to think and to stop, and where it reads a document.
What that changes on the wire is what the entries say — a configuration on
this preset now sends its model down the catalog's native path with the
output limit as its `max_tokens`, and for seven models that is another path
than before. Nothing else changed for an existing configuration: the three
built-in protocols' requests are held to their recording, a preset without a
`models` table lays what it did, and a host's own `protocol`, `max_tokens`
and `extra_body` still win. The suite is offline and goes 1284 → 1326
passed.

- **design: a model's entry under its platform** (`bundles.providers`,
  `runtime/config.py`). Asked of eight model families, `apply_preset(
  "opencode_go", model=…)` returned the same fields for every one — no
  protocol, no context window, no thinking switch — so a Claude model
  behind that gateway ran with nothing declared, thinking asked for in
  whatever shape the host guessed. Each preset may now carry a `models`
  table keyed by exact model id. An entry states the protocol a
  multi-protocol gateway serves the model through (`protocol`, which
  becomes `LLMConfig.protocol`), its `context_window` / `max_tokens` /
  `document_format` / `reasoning_replay` / `reasoning_scope` /
  `extra_body`, the modalities it takes (`input`, which goes on no wire),
  and an effort table: each level the host may ask for, mapped to the
  fields that ask for it in that model's spelling, a value of `None` in a
  row keeping its field off the wire. Where a row names `reasoning_effort`
  the row's word stands — `"off"` said as `"none"`, or the field dropped
  because the model is asked in another shape — and a level no row names
  passes as given, the endpoint's own error naming what it takes. Nothing
  is shared between platforms: the same model takes other effort values and
  carries another id from one to the next (`claude-haiku-5-5` on OpenCode
  Go, `anthropic/claude-haiku-5.5` on OpenRouter). A model no entry names
  keeps the platform's fields and the family tables, as before.
  `effort_levels(provider, model)` names the levels a host may ask for in
  that model's spelling — what a picker offers, and what a host consults
  before sending a level of its own such as `off`.
- **change: the adaptive-thinking special case is an effort table, dict
  fields merge at every depth, and a misspelt key fails at import**
  (`bundles.providers`). The branch that put `extra_body["thinking"]`
  together for Claude's newest families is gone from `apply_preset`: the
  family list reads as one row per level, and the same code lays every
  model's rows. `extra_body` / `default_headers` merge key by key at every
  depth instead of one level deep — no shipped preset carried a dict
  before, so no existing configuration changes; a test holds that a host's
  `thinking.type` still wins and its sibling keys still sit under the mode
  the preset named. The result shares no dict with the table or with the
  caller's arguments, and `_check_tables` refuses, at import, a key this
  module does not read: `contex_window` in a table of hundreds would
  otherwise leave one model quietly without its limit.
- **the entries: every OpenCode Go text model an account could call**
  (`bundles.providers`). The 26 models asked of the live endpoint on
  2026-12-10, in two tables read side by side: `_GO_CATALOG`, the catalog's
  own line per model (the protocol it is native to, its context window, its
  output limit, its input modalities — so that table can be taken from the
  catalog again without touching what follows), and `_GO_CHECKED`, what was
  asked of the endpoint beyond it. The catalog's output limit is sent as
  `max_tokens` for each — accepted on every model and path asked, and
  Claude's 128000 is the maximum its upstream names — so a Claude model on
  Go leaves the Messages protocol's 4096 floor. The protocol is the
  catalog's own native API: for seven models another path than the
  frontend's table picks (Qwen and MiniMax M3 are native to Messages, Grok
  and Subq Savant to Responses), and a real tool loop through the kernel
  completed on each, plain and streamed; the table still decides for a
  model no entry names. An `off` row is written where the model thinks by
  default and a spelling switched it off — `reasoning_effort: "none"` on
  most of the chat and Responses paths, `thinking: {"type": "disabled"}` on
  Messages and on two chat models — and nowhere else: five models thought
  through every spelling tried, and two do not think unless asked. On the
  Messages path each level is asked in the adaptive mode. Where the catalog
  and the endpoint disagreed the endpoint won: `longcat-2.5` named four
  solid colours wrong, so its entry declares no image input. The five
  models the gateway refused (contributor and free tiers: 403 by region,
  400 for a privacy setting) have no entry — a refusal is the account's,
  not the model's. `gemini-4-argon` is native to none of the three APIs
  and is entered on chat-completions, where it answered.
- **the protocol reaches the wire** (`runtime/loop.py`, `transports`). The
  runtime hands `LLMConfig.protocol` to the frontend beside `session_id`;
  every frontend takes it, and one reads it — the only one whose endpoint
  serves several protocols. OpenCode Go now takes a model's path from the
  first of three that speak: an address that already ends in a protocol's
  path (the host typed it), the protocol named for the call (the preset's
  entry or the host's word), the path the model is native to. The protocol
  is spent there, on the choice of path, as the session id is on its
  header: no protocol frontend is asked about it. A protocol the gateway
  does not serve is refused by name. The promise made for `session_id` is
  kept for it: `make_transport` wraps a host transport whose methods take
  neither keyword and drops what it cannot take, so a transport written
  before either — or between the two — needs no change.
- **the perception bundles ask through the platform's frontend**
  (`bundles._perception`, `bundles.images`, `bundles.documents`). An image
  or document call used to go out as chat-completions whatever the
  configuration said — a `ChatCompletionsTransport` of the bundle's own,
  posting to `{base_url}/chat/completions` — which is not the request a
  platform with a frontend of its own takes: on OpenCode Go it has neither
  the protocol's path nor the session header the gateway refuses a request
  without. The call now goes the way a loop call of the same configuration
  goes: through the frontend `LLMConfig.transport` names, with the run's
  session id found as the runtime finds it and the model's protocol beside
  it. The message is still written in the kernel's chat shape and
  translated by whichever protocol answers — an `image_url` block becomes
  a Messages image source — and a block the protocol cannot translate
  raises, so `analyze_document` reports the failure in so many words
  instead of sending the document nowhere. The documents bundle's
  inline-file block is now translated on every protocol — sent as it is on
  chat-completions, as an `input_file` carrying the data on Responses, as a
  `document` with a base64 source on Messages — each shape read back from
  the live gateway with a one-page PDF; an uploaded file's id, which the
  Messages protocol has no block for, still raises. On OpenCode Go a model
  whose entry names `document_format` read the PDF through the preset's own
  configuration, and an image was named on all three paths; the gateway has
  no files upload (404) and refuses an uploaded file's id, so the two-step
  dialect has nothing to offer there. A configuration on the fallback chat
  frontend sends what it always sent.
- **tooling: the verification script asks every entry and every row of a
  preset** (`examples/verify_vendors.py`). Six checks join the OpenCode Go
  section: `presets` — every entry answered through the runtime on its
  entry's path with the catalog's output limit, and every row answered, an
  `off` row leaving no reasoning by the gateway's count and by what the
  body carries; `preset-gate` — the release gate on each entry that takes a
  path the frontend's own table would not; `documents` and `images` — a PDF
  and a red square through the perception bundles on each path, the files
  upload's 404 and the refused file id; `output-limit`; and `refused` —
  the models the gateway refused to the account, reported rather than
  assumed. Run by hand on 2026-12-10: 108 passed beside the 57 of 12-09.
- **DashScope's Beijing endpoint gets an entry for every model that
  answered chat** (`bundles.providers`, `examples/verify_vendors.py`).
  The platform hosts Qwen's models and third-party ones under their own
  ids — by its documentation, the same model under several deployments,
  each with its own thinking mode — so it takes the same per-model table,
  keyed by its own ids and shared with no other preset. Asked on
  2026-12-10 with every model of an account's catalog (197 ids; 88
  answered chat; the third-party ones with a vendor prefix were all "not
  activated" for that account), 86 are entered. Its catalog lists ids
  only, so the output limit is read from the endpoint itself — it names
  the range it takes when it refuses a `max_tokens` (`[1, 131072]` on
  `qwen3.8-flash`) — and, where it validates nothing, from models.dev;
  the context window is models.dev's reading of the platform's
  documentation where it has the model, absent for most dated snapshots;
  `image` only where the model named a solid-colour square. `off` is the
  model's own `reasoning_effort: "none"` on 38 models (Qwen 3.5–3.8,
  Qwen4, Kimi K3, DeepSeek V4.1 Flash, GLM 5–5.2) and
  `thinking: {"type": "disabled"}` on the two DeepSeek models that have
  no `none`; the eight models that think through every spelling
  (thinking-only, as the documentation says of them) have no row.
  `qwen-plus` and its snapshots that think, `qwen-flash` and
  `tongyi-xiaomi-analysis-pro` read no effort field and think only when
  asked, so every level is `enable_thinking: true` — where a host's
  `reasoning_effort` used to be sent and silently ignored. The
  confirmation run through the kernel is what found the eleven lines to
  correct: three character models that name a wider range for ten
  million than they enforce for the value sent, two models whose answer
  has nothing the kernel can read, and one that answers nothing once
  thinking is on. The entry checks of the verification script now serve
  any preset with a `models` table (`--only presets`): 168 passed.
- **DeepSeek's official endpoint and Moonshot's mainland-China one get
  their entries** (`bundles.providers`, `examples/verify_vendors.py`). The
  two presets take the same per-model table, in two tables read side by
  side. DeepSeek: an entry for each of the two models its catalog lists —
  a 1M context and a 384K output limit, both the endpoint's own (it names
  `[1, 393216]` when it refuses a `max_tokens`) — so a configuration on
  this preset now sends `max_tokens: 393216` for them (sent none, the
  endpoint's default is 8K, 64K with thinking) and trims by token against
  the window; `off` is the model's own `reasoning_effort: "none"`. Moonshot:
  an entry for each of the five models an account's catalog listed, the
  context length the catalog states (1M for the K3 series, 256K for the K2
  models, which the documentation retires at the end of 2026), no output
  limit (the endpoint states none; the 1048576 the documentation gives the
  K3 series is left to the host), and `off` on the three models that take
  it — the `kimi-k2.7-code` pair takes neither switch and has no row. The
  input modalities are the one thing read of each platform's documentation
  rather than asked of its endpoint, and the table says so: `deepseek-flash`
  takes images and `deepseek-v4-pro` does not, as the catalog's own
  `input_modalities` line states; every Kimi model listed takes text, image
  and video, as the vision guide and the catalog's capability flags do. No
  document dialect is declared for either: DeepSeek answers from a file
  uploaded to its Files API and named by `file_id`, in a block shape and
  under purposes the kernel's `files-api` does not write; Moonshot's way is
  to put an uploaded file's extracted text in the prompt, and an inline
  file block is a 400 there. Neither preset's `transport` changed —
  `deepseek` still names the fallback. The verification script's `presets`
  check now runs for both, each reading the catalog first and holding the
  table to it — the entries' limits, and the modalities where the catalog
  states them — and on Moonshot pacing every run as one request under the
  model's flight lock. It was dry-run offline against stand-in endpoints,
  five scenarios, and has not been run against the live endpoints, which
  take a key. The suite is offline and goes 1326 → 1332 passed.

## 0.3.1 (2026-12-09)

The vendor-frontend round. Vendor differences lived as conditional branches
and probe ladders inside transports that every endpoint shared: a known
vendor paid the same diagnostic 400s as an unknown one, and each difference
added for one endpoint was a merge layer for them all. The transport layer
is now shaped like a compiler — codecs that know one protocol, frontends
that know one vendor, wire plumbing that knows neither — and the first
thing it gained is a place to put a vendor. The first vendor is in that
place now: OpenCode Go, whose frontend states only what was checked against
its live endpoint, and whose checks stay in `examples/verify_vendors.py`
for the next vendor to be held to. DeepSeek's official endpoint is the next
to be held to them, and the first thing its checks showed is that the
documented rule it exists for is not quite what the endpoint does.
DashScope's Beijing region follows, and its checks showed the one rule it
was written for to be each model's own. Every other vendor still waits for
the same. Nothing on the wire changed for an existing configuration, and no
host changes a line. The suite is offline and goes 850 → 1180 passed; the
live checks are run by hand, never in CI.

- **refactor: the protocol translation is a codec — pure, and blind to
  vendors** (`transports.codecs`). What each wire format says on paper
  moved out of the three transport modules into
  `lithe.transports.codecs.{chat_completions,responses,messages}`: dict in,
  dict out, no I/O, no configuration. Every name the functions carried
  where they used to live stays importable from there and from
  `lithe.transports` (`_messages_to_anthropic`, `_parse_output`,
  `strip_think`, `_chat_reasoning_items`, ...); the codec spells them
  without a vendor in them (`messages_to_turns`, `parse_output`,
  `reasoning_items`). The chat stream's folding of SSE payloads —
  tool-call fragments joined by index, the reasoning chain reassembled, the
  `[DONE]` check — is one object (`ChatStreamAssembler`) that the client
  function feeds and reads, so the retry policy keeps its facts
  (`delivered`, `saw_done`) without owning the assembly. One signature
  changed on purpose: which assistant turns replay their reasoning is the
  kernel's policy (`LLMConfig.reasoning_replay` / `reasoning_scope`), not a
  rule of any protocol, so a codec no longer takes it as a switch.
  `base.replaying_turns` resolves it against a message list once for every
  protocol, and the codec receives only the result: the indexes that
  replay.
- **refactor: a registry for vendor frontends** (`transports.vendors`). `FRONTENDS` maps a vendor name to its frontend
  class and `make_transport` consults it after the three protocol names, so
  `LLMConfig(transport="<vendor>")` resolves the way `"chat"` does; an
  unknown name still raises `ValueError`, listing every accepted one. The
  three protocol modules are the frontends for their makers' endpoints —
  `openai_chat` doubles as the generic *fallback* for an endpoint nothing
  is known about, which is where the probe-on-400 ladders belong and where
  they stay. No vendor joins the registry until each of its differences was
  verified against the live endpoint; until then its endpoint is served by
  the fallback, which probes. OpenCode Go is the first to join (below).
- **tests: two structure guards** (`tests/test_transport_structure.py`). A
  vendor module never imports another vendor module (the registry is the
  one place allowed to name them), and no vendor name appears in `codecs/`
  or `wire.py`. Both scanners are shown to fail on synthetic sources before
  they are trusted on the tree, and the vendor list is read from the preset
  table and the registry, so a new vendor joins the guard without a test
  edit. Holding `wire.py` to the second rule cost one sentence of
  user-visible text: the 400 hint for `extra_body` fields said that one
  vendor's official endpoint rejects unknown parameters; it now says that
  some official endpoints do.
- **chat reasoning items say where they came from** (`transports.codecs`).
  The kernel stored every chat-shaped reasoning chain as the same
  `{"type": "reasoning", "thinking": text}`, whether the endpoint had sent
  it as `reasoning_content`, as `reasoning`, as `<think>` blocks leaked
  into the content, or as encrypted `reasoning_details` with nothing
  readable — and whether it may be replayed is a per-endpoint, even a
  per-model rule that the text cannot tell. Each item now carries a
  `source` (`reasoning_content` / `reasoning` / `think_tag` /
  `reasoning_details`). The one item that needed care is the streamed case
  where only encrypted details arrived: the assembler writes a readable
  marker under `reasoning_content`, and that marker is tagged with the
  details' source, so it can never be mistaken for a replayable chain. An
  item without `source` predates the tag — stored history needs no
  migration — and reads as display-only. The tag survives the store and the
  replay validation (`memory._parse_reasoning` keeps the keys it does not
  know). That change replayed nothing anywhere: the generic fallback still
  strips every reasoning field on the way out. The first frontend to read
  the tag is DeepSeek's (below).
- **feature: `LLMConfig.session_id`** (`runtime.config`, `runtime.loop`,
  `bundles.host`, `bundles.subagents`, `transports`). A neutral name for
  the conversation a run belongs to, which an endpoint that keys its prompt
  cache by session wants on every request. The kernel carries it and puts
  it nowhere: only a frontend knows whether its endpoint wants one and
  where it goes, and none of the built-in protocols sends anything. Three
  ways it gets a value — the host's config; the host's context
  (`AgentContext.extra["session_id"]`, the cross-run spelling, applied by
  `AgentHost.run` to that run's config through a copy, never to the shared
  object); and, when the host set neither, the run's id, so every step of
  one run shares one value with zero host setup. A delegation speaks under
  the run's session either way.
- **compat: a host transport that predates `session_id` keeps working**
  (`transports.make_transport`). `LLMTransport.complete` and
  `complete_stream` take the keyword now, which would have been a
  `TypeError` mid-run in every custom transport written with the parameters
  spelled out. `make_transport` inspects a custom instance and, when a
  method takes neither the keyword nor `**kwargs`, returns a wrapper that
  drops it on the way in and forwards everything else — attributes
  included, so a host reading its own fields off `runtime.transport` still
  can. A transport that accepts the keyword (or `**kwargs`) is returned
  as-is and sees it. The wrapper's stream relay closes the legacy generator
  in the same task on a mid-stream cancellation, as the built-in streams
  do.
- **tests: the wire has a fingerprint** (`tests/test_wire_fingerprint.py`).
  One scripted two-step tool loop runs through each built-in protocol,
  streaming on and off, and every HTTP request — method, URL, the headers
  the transport set, the JSON body — is compared with a recording taken
  from the 0.2.3 tree (`tests/wire_fingerprint.json`), also with a session
  id set. It is the proof of the promise above (nothing on the wire
  changed), and it stays for the vendor frontends: an existing
   configuration's requests are not theirs to change. A wanted change is
   re-recorded, and said so alongside it.
- **feature: OpenCode Go is the first vendor in the registry**
  (`transports.vendors.opencode_go`, `bundles.providers`). Its gateway serves
  the three wire protocols behind one address and one key, so the frontend
  owns four things and composes the rest: it calls the three protocol
  frontends and inherits nothing, so a change in how the chat or the
  Messages wire is spoken reaches this gateway exactly as it reaches the
  protocol's own endpoint. (1) *The address* — the root with the protocol's
  path under it, and each model sent down the path it is native to:
  `claude-*` to Messages, `gpt-*` to Responses, everything else to
  chat-completions, the one path every model answers on; a `base_url` that
  already names a protocol's root pins that protocol instead. (2) *Auth* —
  Bearer on every path, the Messages path included, beside the protocol's
  own `x-api-key` (the gateway takes either, and checks the Bearer). (3)
  *The session header* — `x-opencode-session`, which Go refuses a request
  without (400 `MissingSessionID` on all three paths, an empty value
  counting as missing) and which, on the chat path, keys the prompt cache:
  the same 33k-token prefix read 33792 tokens back under the same session
  and none under a new one. It is the first frontend to put
  `LLMConfig.session_id` on a wire, so a run whose host set no session
  speaks under its own id. The Messages path's explicit `cache_control`
  cache is not parted by session, and the module says so. (4) *The client's
  name* — a `User-Agent`, unless the host sends its own. A frontend's name
  is the endpoint that was checked, no wider: the module, the class, the
  registry key, the `opencode_go` preset and its default address all say Go,
  because only the Go root was verified. The pay-as-you-go root is the same
  gateway under another `base_url`, and the one thing checked there is the
  402 it gives a Go key; it joins under a name of its own once it is
  checked. Everything the module states was checked against the live Go
  root before it was written down, and the release gate — a real multi-turn
  tool loop through the runtime on all three paths, plain and streamed —
  was run, not inferred.
- **tests: one exercise, every frontend** (`tests/_conformance.py`,
  `tests/test_frontends_conformance.py`, `tests/samples_opencode_go.json`).
  The layout's own proof: the six behaviors a frontend must have whoever
  the vendor is — a plain call, a tool loop, streamed deltas that add up,
  normalized usage, reasoning lifted and replayed by the frontend's own
  rule, a cancelled stream that is closed — are asserted on every pack, and
  a vendor that joins the registry without a pack fails a test instead of
  shipping unchecked. The built-in protocols run on synthetic replies;
  OpenCode Go's three routes on real replies recorded from the gateway's Go
  root — which is why the pack, the test ids and the frontend itself say
  Go: the pay-as-you-go root was not recorded from. Two things in that pack are said out loud
  rather than passed off as recordings. The Responses tool-call turn that
  carries a reasoning item is a splice of two recorded replies, plain and
  streamed (the model gives no reasoning before a tool call) — the shape
  the kernel sends when a model does, which the live endpoint was checked
  to accept. And a streamed run is held to the stream's own tool-call id,
  since a recorded stream is another generation than the recorded plain
  reply. `tests/test_frontends_opencode_go.py` holds the frontend's own rules
  to the wire: the model table on both roots, an address that pins a
  protocol, the session header (the run's value, never a fixed one, and
  none without one), Bearer beside `x-api-key`, `User-Agent`, and
  composition — everything but the address, the key, the model and the
  headers reaches exactly one protocol frontend untouched.
- **tooling: `examples/verify_vendors.py`**. The checks a vendor must pass
  before its frontend may state anything, kept instead of re-discovered:
  run by hand, never in CI; the key comes from the environment and is
  printed nowhere. For OpenCode Go it re-asks every fact the module states —
  the session header absent and empty on each path, five auth combinations,
  each path's shape plain and streamed, `reasoning_effort`, reasoning
  replayed and not replayed with a real chain on all three paths,
  `cache_control`, the catalog the model table rests on, the usage fields,
  the 402 and the free-model refusal — and runs the release gate through
  the runtime. `--record` takes the sample pack from the endpoint with the
  probe set the offline suite drives; a test holds the two copies equal and
  rebuilds the committed splice from the committed single replies, byte for
   byte. Vendors still unverified are listed with the key each needs, and
   nothing is claimed for them.
- **feature: DeepSeek's official endpoint is the second vendor in the
  registry** (`transports.vendors.deepseek`, `bundles.providers`). Its
  documentation states one rule the plain protocol does not have — a request
  that carries `tools` must carry `reasoning_content` on every assistant
  turn of the tool loop, or the API returns a 400 — and that rule is the
  whole frontend. *What the live endpoint does* was asked before anything
  was written, and is not quite the documentation. A chain dropped on a turn
  the endpoint itself generated is filled back in — HTTP 200, and a prompt
  as long as with the chain replayed, by token count every time it was
  asked, on both models — so the generic fallback's tool loop completes on
  the live endpoint (checked through the runtime: its second request
  carries no chain, and the run ends `done`), the omission repaired by the
  endpoint itself (how long it remembers a turn was not checked). The 400
  comes for a turn it cannot fill in: one it never generated, a final
  answer left without the field inside the loop, a history made in
  non-thinking mode and sent in thinking mode. An empty string is never
  refused. *What the
  frontend sends*: on a request that carries `tools`, every assistant turn
  of the kernel's replay span — the active loop by default, the same span
  the endpoint requires — goes out with `reasoning_content`: its own chain
  (the reasoning item tagged `reasoning_content`, joined if there are
  several), or an empty string where it has none — a turn made without
  thinking, by another endpoint, or stored before the tag existed. Nothing
  is left to the endpoint's memory, and the reasoning-source tag has its
  first reader. Without `tools`, before the last user message, and with
  `LLMConfig.reasoning_replay=False` (the host's word, kept), nothing goes
  back: the endpoint requires nothing there and leaves a sent chain out of
  the context. *No probes*: `max_tokens` is the endpoint's spelling
  (`max_completion_tokens` is ignored, not rejected) and
  `stream_options.include_usage` is documented, so both are sent up front
  and a 400 is raised as it came. *Address and auth*:
  `https://api.deepseek.com` with `/chat/completions` appended, the key in a
  Bearer. Thinking is on by default and is the host's to switch —
  `LLMConfig.reasoning_effort` (`none` turns it off, seven other values are
  taken) or a `thinking` object in `extra_body` — so the frontend adds no
  field for it and sends no session header. Two things the documentation
  says and the endpoint did not do are noted in the module rather than
  relied on: `tool_choice` `required` and a named tool are documented as
  refused under thinking and answered 200 on both models, and `temperature`
  is accepted. The name is `deepseek`: the official root's chat-completions
  path, asked of both models the catalog lists; the Responses and Anthropic
  protocols the endpoint also serves were not checked and are not routed
  to. The `deepseek` preset's notes no longer say the chain is never sent
  back; its `transport` still names the fallback until the preset round
  points presets at their frontends.
- **design: a vendor frontend composes below the protocol's frontend when
  the difference is inside it** (`transports.vendors.deepseek`). OpenCode
  Go's frontend calls the three protocol frontends because its differences
  are all around the request; this one's single difference is the outbound
  rule, which the generic chat frontend fixes for whoever answers — it
  never sends a chain back. So the frontend builds its own body (the
  protocol's standard fields, in the endpoint's spelling) and its own
  outbound messages, and calls what lies below that frontend: the protocol
  module's client functions (`chat_completion`, `iter_chat_completion`,
  looked up on the module at call time, as everywhere else) and the codec's
  `parse_completion`. The docstrings of the generic fallback that named this
  vendor as the reason the chat protocol never replays now state the rule
  for what it is — the conservative reading for an unknown endpoint — with
  no line of behavior changed.
- **tests: DeepSeek through the one exercise, and its own rules on the
  wire** (`tests/samples_deepseek.json`, `tests/test_frontends_deepseek.py`,
  `examples/verify_vendors.py`). The conformance pack is six real replies of
  `deepseek-flash` — three turns, each plain and as SSE — recorded with the
  script's probe set, and a test ties the pack to its recorder (the probe
  set, the model, the root, and what it holds each recorded pair to: a
  chain on both replies of the first two turns, the probe's tool call on
  the tool-call turn), so a pack re-recorded from the endpoint runs
  unchanged. The unit tests hold the frontend's own rules: which turns carry
  a chain and which chain, what never goes back, the body's spelling with
  nothing probed (the generic fallback under the same 400 makes the retry
  this frontend does not), the stream, the address, no session on the wire
  — and, through the runtime over an endpoint that holds the rule strictly,
  the same two requests failing under `transport="chat"` with the
  endpoint's own words and completing under `transport="deepseek"`. The
  script's DeepSeek section re-asks each fact the module states — 80 checks
  over both models, the release gate among them: a real tool loop through
  the runtime, plain and streamed, on each model, the second request's
  chain compared with the first reply's by digest — beside a contrast run
  of the same loop through the generic fallback, which the script expects
  to complete for as long as the endpoint fills its own chains back in.
  `--record` takes the pack.
- **feature: DashScope's Beijing region is the third vendor in the
  registry** (`transports.vendors.dashscope_beijing`,
  `bundles.providers`). The OpenAI-compatible chat-completions endpoint of
  Alibaba Cloud Model Studio, where whether a model reads a reasoning chain
  sent back is each model's own rule, and the models do not agree. *What
  the live endpoint does* was asked before anything was written. No model
  checked needs a chain back and none refuses one: the turn after a tool
  call was 200 with the chain not sent, sent as it came, sent empty and
  sent fabricated, on four Qwen models, two Kimi K3 models and two DeepSeek
  models. Which of them read it is the difference: a chain sent is counted
  as input — it costs — on Kimi K3 as Model Studio hosts it (`kimi-k3`,
  `kimi-k3.1-pro`), and likewise on the newer Qwen and the DeepSeek
  models; `qwen-plus` discards it (207 prompt tokens sent or not), and
  `preserve_thinking` changed no count. *What the frontend sends*: for Kimi
  K3 the chain goes back on the assistant turns the kernel's replay policy
  names — the policy the Responses and Messages frontends already follow
  (`LLMConfig.reasoning_replay` / `reasoning_scope`), read off the
  reasoning-source tag as DeepSeek's frontend reads it: what the endpoint
  itself sent as `reasoning_content`, and nothing else; a turn without a
  chain of its own goes back without one, nothing is made up for it. For
  every other model nothing goes back — for Qwen because its documentation
  says not to, for the rest because no rule is made up for them — and a
  model the table does not name gets the generic fallback's request byte
  for byte. *No probes*: `max_tokens` is the spelling sent — and
  `max_completion_tokens` is a 200 too, which on an open-source model came
  back with the chain inside `content`, a change a 400-triggered replay
  could never notice — `stream_options.include_usage` is sent on streams,
  and a 400 is raised as it came. `reasoning_effort` goes as given: the
  vocabulary is each model's, named by the endpoint in its own 400, so an
  invented value surfaces where the model minds and is a silent 200 on the
  two that read none of it; the thinking switch (`enable_thinking`),
  `thinking_budget` and the rest are the host's, through `extra_body`.
  *Address and auth*: the region's shared root
  `https://dashscope.aliyuncs.com/compatible-mode/v1` with
  `/chat/completions` under it, the key in a Bearer and nothing else
  (`x-api-key` reads as no key); no session on the wire — the prompt cache
  is implicit, and nothing a request could set was found to key it. The
  name says Beijing because a key belongs to its region and only that
  region was checked: the Beijing key is 401 on the Singapore root, and the
  other regions, the region's workspace-specific domain, the
  Responses-compatible and the native DashScope endpoints, and the models
  Moonshot serves through the same console were not.
- **tests: DashScope through the one exercise, once per rule, and its own
  rules on the wire** (`tests/samples_dashscope_beijing.json`,
  `tests/test_frontends_dashscope_beijing.py`, `examples/verify_vendors.py`).
  One pack per rule of the model table — a Qwen model (`strip`) and Kimi K3
  (`replay`) — each six real replies recorded with nothing set on the
  requests, so the same suite asserts the chain lifted and *not* replayed
  on one pack and lifted and replayed on the other; the recorder holds
  every recorded pair to a chain on both replies, so the rule that drops it
  has something to drop. A test ties the pack to its recorder. The unit
  tests hold the frontend's own rules: the table, which turns carry the
  chain and which chain, nothing made up for a turn without one, the body
  with nothing probed (the generic fallback under the same 400 makes the
  retry this frontend does not), the stream, the address, no session on the
  wire, a model outside the table getting the fallback's request byte for
  byte — and, through the runtime, the first reply's chain going back on
  step 2 for Kimi K3 and not for a Qwen model. The script's DashScope
  section re-asks each fact the module states — 125 checks, the release
  gate among them: a real tool loop through the runtime, plain and
  streamed, on one model per rule, the second request's chain compared
  with the first reply's by digest — and records, without judging, three
  things seen: the implicit cache's hits, which come and go; what
  `max_completion_tokens` does to an open-source model's answer; and a
  model the account has not activated. `--record` takes the pack.

## 0.2.3 (2026-12-02)

The Claude-and-coding round: a review of how the kernel serves an Anthropic
endpoint inside a coding agent found the prompt cache working inside a tool
loop but undone at every turn boundary by the host side, a `max_tokens`
floor that truncated file writes, no recovery when the real context window
was hit, an `edit_file` round trip wasted on the tool's own line numbers,
and `reasoning_effort` a hard 400 on the newest Claude models. All
offline-tested against scripted gateways; the per-model numbers and the
thinking-mode facts come from Anthropic's published model and
adaptive-thinking pages.

- **anthropic transport: adaptive thinking, and what each model rejects is
  remembered** (`transports.anthropic`, `bundles.providers`). The newest
  Claude models take ONLY `thinking: {"type": "adaptive"}` guided by
  `output_config.effort` — a manual `{"type": "enabled", "budget_tokens"}` is
  a 400 on Fable 5, Mythos 5, Opus 4.7 / 4.8 and Sonnet 5 — and Fable 5,
  Mythos 5, Opus 4.7 / 4.8 and Sonnet 5 reject a non-default
  `temperature` / `top_p` / `top_k` on EVERY request, thinking or not. Three
  pieces fix that. (1) The provider preset lists the adaptive families;
  when the host turns thinking on through `reasoning_effort` it names the
  mode in `extra_body["thinking"]["type"]`, and the transport sends
  `adaptive` + the effort level (`max` / `xhigh` pass through; on a
  manual-only model they land on the top band). (2) Two more degradation
  steps, ordered by the 400's own words: a body that names `thinking` with
  no thinking input blocks switches a rejected manual budget to adaptive
  (switched, not switched off), and only when that fails too is thinking
  disabled outright; a body that names `temperature` / `top_p` / `top_k`
  drops the sampling parameters. A replay complaint — thinking input blocks
  present — still answers with the input-drop. (3) What a gateway+model
  rejected is remembered for the process, like the cache shapes: adaptive
  models, no-thinking models, sampling-rejecting models. A host without the
  preset pays each diagnostic 400 once. The cascade is built by one
  `_Degradation` state and one `_assemble` per pass for the streaming and
  non-streaming paths alike, instead of two copies. Also: a cache
  breakpoint never lands on a thinking block (the protocol does not allow
  it) — a turn ending in one is marked at its last ordinary block.
- **one bound on a tool result, and it holds on replay**
  (`runtime.loop`, `memory`). `DEFAULT_TOOL_RESULT_CAP` is 40000 (was 8000,
  below the bundled tools' own ceilings) and is now applied when a result
  ENTERS the live conversation and the store, not only on replay: whatever
  the tool — bundled, MCP, foreign — a turn replays exactly what the
  previous turn sent, which is what keeps a prompt-cache prefix intact
  across user messages. The test for it caught a second bug:
  `truncate_tool_result` returned `cap` PLUS its marker, so applying the
  same cap again cut into the first pass's kept head and tail and rewrote
  the marker — the replayed turn differed from the sent one precisely when
  the bound mattered. The result now never exceeds `cap`, marker included,
  which makes the function idempotent; the kept head and tail are each
  `(cap − marker) // 2`.
- **an assistant turn's reasoning items are persisted** (`bundles.host`,
  `bundles.store`). The loop's record carries them "for pass-back", the
  docstring said — and `StoreSink` dropped them on the floor, so
  `LLMConfig.reasoning_scope="conversation"` had nothing to replay from a
  store and `run_timeline` never saw a stored turn's digest.
  `StoredMessage.reasoning` (last field, default None) rides the Jsonl row
  only when present — a reasoning-less model's rows are byte-identical to
  before — and `replay_messages` already knew what to do with it.
- **listings are bounded where they can say so** (`bundles.workspace`).
  `list_files` caps at 800 entries with the total and the way to narrow
  (`dirs`, `glob_files`); `read_file` on a directory pages by 500 when no
  `limit` was given, with the usual `offset=` continuation; a `read_file`
  cut by the per-read cap now cuts at a line boundary (a half-shown line
  reads as a whole one, and the model builds `old_text` off these lines)
  and says which lines it showed and how to continue. Before, a listing of
  a large tree was the one unbounded result, and the kernel's head+tail
  bound would have swallowed the middle of a sorted tree without a trace.
- **anthropic preset: `max_tokens` and `context_window` default per model
  family** (`lithe.bundles.providers`). The Messages transport's 4096 floor
  is the only value every model the endpoint ever served accepts, and it
  cut a 300-line `write_file` off mid-JSON — `finish_reason="length"`, a
  tool call whose arguments no longer parse, a whole regeneration. And no
  preset ever declared a context window, so the token-calibrated mid-run
  trim never switched on for a Claude profile. The preset now carries
  `max_tokens_by_model` and `context_window_by_model` tables (metadata,
  like `notes`); `apply_preset` resolves each against the named model when
  the host left the field unset — the family's documented value, or the
  floor across its sub-versions where they differ (`claude-opus-4` 32000
  for 4 and 4.1, safe for every later 4.x) — longest family name first,
  matched as a substring so Bedrock / Vertex ids resolve too. Output: 5
  series 128k, haiku-4.5 and 3.7-sonnet 64k, opus-4 / sonnet-4 32k, 3.5
  8k. Window: 5 series 1M, every Claude since 2.1 200k. A model outside
  the tables, or a host that sets the field, is unchanged. A 1M model
  behind a gateway that has not enabled the 1M window recovers through the
  next item.
- **context-window rejection: trim and retry once** (`runtime.loop`,
  `events`). A request the gateway refused for exceeding the model's
  context window — Anthropic's `prompt is too long: 213456 tokens > 200000
  maximum`, OpenAI's `context_length_exceeded` / `exceeds the context
  window`, either status 400 or 413 — used to fail the run outright,
  whatever the trim policy could have saved. The runtime now recognizes
  the rejection by its words (an unrelated 400 sheds nothing), sizes a
  trim from the numbers the gateway named (its limit less the trim
  policy's headroom, in chars at the ratio the rejected payload itself
  measured; half the conversation when it named none), runs
  `_trim_context` — old tool outputs first, whole old exchanges if need
  be, pairing kept valid — emits the new `context_trimmed` event
  (`reason="overflow"`, chars removed and left, the token counts said),
  and resends. Once per step; a second rejection fails as before. Works on
  the streaming path too (nothing has been delivered when the 400 lands).
  The rewrite ends the prompt-cache prefix at the first changed block — a
  cost of recovering, not a choice.
- **anthropic transport: the prefix breakpoint keeps a 1-hour TTL, a
  gateway's rejections are remembered per gateway, and the 400 cascade
  reads the 400** (`transports.anthropic`). Three fixes to one mechanism.
  (1) The tools+system breakpoint now carries `ttl: "1h"`: a user who
  thinks for ten minutes between turns came back to an expired 5-minute
  cache and re-paid the whole prefix; the rolling message breakpoints keep
  5 minutes (a step's next call is seconds away, and the 1h write bills 2×
  vs 1.25×), and the longer TTL precedes the shorter as the protocol
  requires. (2) Which shape a gateway rejects is remembered for the
  *process*, per `base_url` — `AgentHost` builds a fresh runtime (and
  transport) per run, so the old instance-level flag re-paid the same
  diagnostic 400s on every turn; one relay's rejection still never
  disables caching for another endpoint. (3) The cascade is thinking input
  → 1-hour TTL → breakpoints, each cumulative, and a body that names
  `cache_control` goes straight to the cache steps instead of paying a
  thinking-less call for a rejection thinking never caused. A downgrade is
  remembered only when a replay with it cleared the 400, as before.
- **`edit_file` undoes read_file's line-number prefix on a copied
  `old_text`** (`bundles.workspace`, `bundles._textmatch`). `read_file`
  numbers every line; an `old_text` pasted from it verbatim failed the
  exact match, and the strict rule (0.1.8) answered with a hint and a
  round trip — the most common wasted step of a coding session. The
  prefix is the tool's own decoration, not a divergence in the file, so
  taking it back off still locates the span by an exact match on the real
  lines — never a guess at a location. Only when the text provably carries
  it: every non-empty line numbered at column 0 (read_file never indents a
  number), the numbers consecutive and ascending; an indented dict or YAML
  literal, or arbitrary numbered prose, keeps the strict path. A
  de-numbered `old_text` that hits more than once is still the
  multi-match refusal. The result says the prefix was removed.
  `apply_patch` does not undo it (a chunk's context lines are also its
  insert lines) but names it when a failed chunk carries it.

## 0.2.2 (2026-12-02)

The safety-and-accounting round. A review of the README's "Safety defaults
on" claims against the code found four that did not fully hold, and the
usage path under-counted the one protocol that caches. All offline-tested;
the test count goes 624 → 704.

- **security: the workspace walk no longer follows Windows junctions**
  (`lithe.bundles.workspace`). `walk()` / `list()` only tested
  `is_symlink()`, which is False for a junction (a mount-point reparse
  point) on every Python version, while `resolve()` follows it like a
  symlink — and `mklink /J` needs no privilege. A junction planted in the
  workspace made `search_files` / `glob_files` read host directories that
  `read_file` itself refused to serve. `Workspace._tree()` now scans with
  `os.scandir` and never descends into a link of either kind (junctions via
  `os.path.isjunction` on 3.12+, `st_reparse_tag` before); `list()` shows a
  junction as an opaque `symlink` entry like any other link.
- **security: file I/O is byte-faithful** (`Workspace.read` / `write`).
  Reads used `errors="replace"` and both sides used platform newline
  translation: a GBK/Latin-1 file read as replacement characters and the
  next write made that permanent (undo restored the mojibake too), and
  every edit rewrote the whole file's line endings to `os.linesep` — an LF
  file became CRLF on Windows, a CRLF file became LF on POSIX. `read` now
  decodes UTF-8 strictly (a non-UTF-8 file raises `UnicodeDecodeError`) and
  returns LF-normalized text; `write` keeps the terminator the file already
  had (a brand-new file takes the platform default, as before). The text
  tools turn the decode failure into an actionable refusal (「编码不支持」:
  transcode first, or delete and recreate) instead of destroying the file.
  Residual: undoing an `apply_patch` file deletion on Windows restores a
  deleted LF file with the platform default, since the action carries no
  terminator.
- **security: sensitive paths are denied by default** (`Workspace.deny`).
  The `ignored` list only hid names from listings — `read_file` and
  `search_files` reached `.git/config` (remote URLs with embedded tokens),
  `.env`, and key files directly. `safe_path` now refuses, for every tool
  and for reads *and* writes, any path with a component matching the
  default deny set (`.git` / `.hg` / `.svn` internals, `.ssh` / `.gnupg` /
  `.aws` / `.netrc`, `.env` and `.env.*` except the `.example` / `.sample`
  / `.template` / `.dist` templates, `*.pem` / `*.key` / `*.p12` / `*.pfx`
  / `*.kdbx`, SSH private keys), at any depth; `walk()` skips them so the
  search never even opens them. Hosts narrow or drop the set with
  `Workspace(root, deny=...)` — `deny=frozenset()` restores the old
  behavior.
- **fix: the ignore filter is relative to the root**
  (`lithe.bundles.workspace`). `rglob` yields absolute paths and the
  filter tested every component of them, so a workspace living *under* a
  directory named `venv/`, `.git/`, `node_modules/`… listed as empty.
- **security: the dangerous-command classifier classifies every command
  position** (`lithe.bundles.command`). `classify_command` folded all
  whitespace first and matched command words only at the start of the
  string or right after `; & | (` — so `echo hi\nrm -rf /`, `X=1 rm -rf
  /`, `if true; then rm -rf /; fi`, `time rm -rf /`, `xargs rm -rf /` all
  classified as safe and ran unapproved. Newlines are now separators, and
  wrapper words (`time` / `nice` / `nohup` / `exec` / `command` / `env` /
  `xargs` / `then` / `do` / `else` / `elif` / `if` / `while` / `until` /
  `!` / `VAR=value`), their options and assignments are stripped so the
  command behind them is what gets classified; inline shells (`bash -c`,
  `powershell -Command`, `cmd /c`, `eval`) and even a PowerShell
  `-EncodedCommand` payload are classified by their inner text. Also
  caught: `tee` to a block device, `Format-Volume` / `Clear-Disk`,
  `Stop-Computer` / `Restart-Computer`, `find <anchor> -delete|-exec`,
  `git -C <path> clean -f`, `rm -rf ${HOME}`. It remains a speed bump, not
  a sandbox — `run_command` still runs with the host user's authority.
- **security: `run_code` says what it is** (`lithe.bundles.sandbox`). The
  tool description promised 「沙箱内，禁网」 regardless of backend, while
  the passthrough runner (every Windows host, any host without bwrap) runs
  a plain subprocess with full file and network access. The description now
  follows the backend that will actually run. Output is also read through a
  bounded first+tail window (`_Capped`) instead of `communicate()`: an
  infinite `print` loop could exhaust host memory inside the timeout, and
  partial output now survives the kill.
- **fix: Anthropic cache tokens are counted** (`norm_usage`,
  `lithe.runtime`). The Messages API reports `input_tokens` *without* the
  cached prefix and lists `cache_read_input_tokens` /
  `cache_creation_input_tokens` alongside; the kernel read only
  `input_tokens`, so — with the transport turning caching on for every
  call — `prompt_tokens`, context fullness, the chars-per-token trim
  calibration and cost all under-counted by nearly the whole tool-loop
  context. Both are added back; `cached_tokens` / `cache_write_tokens`
  carry the split, `LLMConfig.pricing` accepts `cache_write_prompt` (a
  cache write bills at a premium; defaults to the `prompt` price),
  `RunStats` gains `cache_write_tokens`, and the `usage` event carries it.
- **fix: chat `reasoning_tokens` were never lifted** — only the Responses
  detail key (`output_tokens_details`) was read, so the chat shape
  (`completion_tokens_details.reasoning_tokens`) accounted 0.
- **fix: a Responses stream ending in `response.incomplete` is not a clean
  finish** (`openai_responses`). The terminal event of a token-capped
  stream was ignored along with its usage and `incomplete_details`, so a
  truncated tool call was diagnosed as "invalid JSON" and the call billed
  nothing. It is now read like `response.completed` (mapping
  `max_output_tokens` onto `finish_reason="length"`); the stream stops at
  the terminal event instead of waiting on a held-open proxy, and a stream
  that ends with neither a terminal event nor any content is a retryable
  error instead of an empty result.
- **fix: in-band chat stream errors are not empty successes**
  (`openai_chat`). OpenRouter-style relays report a provider failure as a
  `{"error": …}` frame followed by `[DONE]`; it has no `choices`, so the
  chunk was skipped and the run ended as `empty_response` with the
  gateway's message lost. The frame now raises (retried before the first
  delta, raised after it). A 200 whose body is not SSE (a JSON error
  document) fails loudly as well instead of parsing as zero chunks.
- **fix: degradation flags are remembered only once the retry proves them**
  (all three transports). `_cache_control` / `_include_reasoning` /
  `_include_usage` flipped *before* the replay, so a 400 with another cause
  (an `extra_body` field, a bad message) permanently switched prompt
  caching, reasoning replay or in-stream usage off for the runtime's life
  — contradicting the documented "a 400 that *clears after dropping*". The
  flag now sticks only when the degraded replay succeeds. The Messages
  thinking-drop pass also sends `thinking: disabled`: the API requires a
  thinking block first in the assistant turn whenever thinking is on in a
  tool loop, so dropping the blocks alone could never clear the 400.
- **fix: Responses input no longer emits empty `output_text` parts** for a
  tool-call-only assistant turn (not a valid content part; the Messages
  translator already dropped them).
- **fix: `base_url` trailing slashes no longer double up** on the chat and
  Messages paths (`https://gw/v1//chat/completions`).
- **fix: non-streamed chat reasoning reaches the display** — OpenRouter's
  `message.reasoning` string is read (the stream path already did), readable
  `reasoning_details` items are shown instead of the encrypted marker, and
  `reasoning_details` is stripped from outbound assistant messages like the
  other per-turn fields.
- **fix: `_apply_prompt_cache` never mutates the host's
  `extra_body["system"]` list** (a marker left there kept being sent after a
  later downgrade), and a host's own `extra_body["stream_options"]` keys
  merge under the internal request instead of being clobbered.
- **fix: `max_tokens` → `max_completion_tokens`** (`openai_chat`). OpenAI's
  reasoning models reject the chat-era spelling with a 400 that names the
  other one; the transport replays in that spelling and remembers it once
  the replay clears (hosts could not work around it before: internal keys
  win the merge).
- **fix: `Retry-After` is clamped** to 60 s and non-finite values are
  unparseable (`wire._retry_after`) — one header could park a call for an
  hour, or forever for `inf`, with only cancellation to break the sleep.
- **fix: streamed calls close their inner generator deterministically**
  (`contextlib.aclosing` in every `complete_stream`); the generator holding
  the HTTP stream used to be released by the reference-count finalizer only.
  `iter_chat_completion` and the private `_stream_attempts` are typed
  `AsyncGenerator` accordingly.

The boundary round: four README promises that held only for hosts that
wired things themselves, a command classifier that could not see
PowerShell's own ways of running things, a deny list Windows spellings
walked around, and a model-supplied regex that could freeze the process.

- **security: the runtime dispatches only what it advertised**
  (`AgentRuntime.run`). A mode shaped the spec list — and nothing else: a
  model calling `write_file` in an anchored (read-only) run, or a subagent
  calling a tool its trimmed toolset never offered, got it executed. The
  spec list is now the dispatch fence: a call naming an unadvertised tool
  is answered with a failed result (「不在本次运行的可用工具列表中」) and
  never dispatched, whatever the registry holds. A nameless call gets its
  own message instead of a bogus 「arguments 不是合法 JSON」.
- **security: the dangerous-command fence is part of `run_command`**
  (`lithe.bundles.command`). The tool description promised that
  catastrophic commands are refused and destructive ones approved, but the
  classifier only ran for hosts that also installed `make_command_guard`
  as a middleware — a minimal host ran `rm -rf /` unchecked.
  `register_command_tools` now applies the same decision in its handler
  (refuse / ask the `approver` / run); a registry that carries the
  host-wired middleware is recognised, so nothing asks twice. `stdin` is
  classified too when the program runs what it reads (`sh`, `python`,
  `xargs` …): `{"command": "sh", "stdin": "rm -rf /\n"}` used to walk past
  the guard. stdin handed to grep / sort / cat is data and stays
  unclassified.
- **security: the classifier reads PowerShell, and no longer reads commit
  messages** (`classify_command`). Segmentation is quote-aware (a quoted
  string is data: `git commit -m "wip & shutdown handling"` was an
  unoverridable denial; a stray apostrophe no longer hides the next
  command), and the payload of a script carrier — `bash -c`, `python -c`,
  `iex`, `Start-Process`, `Start-Job`, `Invoke-Command`, `% {…}` — is
  segmented again on its own separators. Caught now: `iex "Remove-Item
  -Recurse -Force C:\"`, `iex (irm …)` (the Windows `curl | sh`), `-Rec`
  parameter prefixes, `-EncodedCommand:<b64>`, `Start-Process cmd
  -ArgumentList '/c rd …'`, a `-Recurse` upstream of `| Remove-Item`,
  `python -c "…rmtree(…)"` (asks). Approved-class now: `git -C … reset
  --hard`, `git push origin +main`, `git stash drop`, `git reflog expire`,
  `git checkout HEAD -- .`, `curl | /bin/bash` / `| python`,
  `Stop-Process -Name`, `robocopy /mir`, `rsync --delete`,
  `vssadmin delete shadows`, account and autostart creation, writes into
  `/etc`, `/boot`, `~/.ssh`, `C:\Windows`. Denied now: `blkdiscard` /
  `wipefs`, `dd of="/dev/sda"`, `> /dev/vda`, `reg delete "HKLM\…" /f`,
  and every drive root and UNC share root is an anchor (`rd /s /q F:\`
  was merely "approve"), `/./` and `//` spellings included.
- **security: the deny list holds for paths that do not exist yet**
  (`Workspace.safe_path`). `resolve()` keeps an as-typed path verbatim
  while Win32 later drops a trailing dot or space from each component and
  treats `::$DATA` as the file itself — so `write_file(".git./hooks/
  pre-commit")`, `".ssh./authorized_keys"` and `".env::$DATA"` created
  files under names the deny list forbids. The deny check now also runs on
  the typed components, and Windows rejects components that end in a dot
  or space or carry a colon.
- **security: a model-supplied regex can no longer freeze the process**
  (`search_files`). `re` runs synchronously and one call cannot be
  interrupted, so `(a+)+$` against a single line hung the event loop —
  every concurrent run — with the tool timeout unable to fire. A pattern
  with a quantified group that can match one stretch of text in more than
  one way (nested quantifiers, `(a|a)`, `(a|ab)`) is refused with rewrite
  guidance; reading and matching moved into the worker thread per file;
  the per-line cap drops to 2k; the wall budget is checked per file (small
  files never reached the per-N-lines check) on a high-resolution clock.
- **security: `download_file` never trusts the environment**
  (`lithe.bundles.download`). `trust_env=True` (httpx's default) let an
  `HTTPS_PROXY` proxy resolve the host the per-hop validation had just
  vouched for, and attached `~/.netrc` credentials to whatever answered.
- **security: `run_file` on a downloaded script needs a human**
  (`register_code_tools(approver=…)`). Any workspace path ran; one under
  `downloads/` came off the network, and on a passthrough backend it runs
  as the host user. Refused without an approver, approved through the
  host's channel otherwise.
- **security: a subagent on another endpoint brings its own key**
  (`SubagentEngine`). A spec naming a `base_url` without an `api_key`
  silently inherited the orchestrator's key. The roster is refused at
  construction; sharing a key is an explicit `api_key=` on the spec.
- **security: delegation is one level deep by identity**
  (`trimmed_tools`). Only the literal `delegate` was dropped from a
  subagent's toolset; `delegate_parallel`, or a delegate registered under
  another name, in a roster spec handed the subagent a delegation tool.
  Every handler built by the delegate factories is marked and excluded
  whatever its name.
- **fix: a queued parallel task no longer burns its timeout**
  (`delegate_parallel`). The `max_parallel` semaphore was acquired inside
  the timed coroutine, so the last tasks of a batch timed out before they
  began; the clock starts once a slot is held, as the docstring promised.
- **fix: a raising transform or a junk middleware verdict is a failed tool
  result** (`ToolRegistry.dispatch`). Both escaped dispatch and killed the
  run with no error event; a stray middleware value was returned as-is to
  a caller expecting `ToolResult`.
- **fix: a stream that ends before its terminal event is never a complete
  answer** (`openai_chat`, `anthropic`, `openai_responses`). A relay that
  closed early (upstream failure, proxy timeout) yielded its partial
  content with `finish_reason=None` and the run recorded it as the final
  answer. All three streams now track the terminal event (`[DONE]` /
  `message_stop` / `response.completed`): nothing delivered is a retryable
  error; a partial answer carries `finish_reason="stream_cut"`, which the
  runtime marks like the max_tokens cap (「连接在输出完成前中断」 — for the
  text and for a cut tool call's arguments). The Messages stream also
  refuses a 200 that is not SSE, as chat already did, and a
  `response.cancelled` event is an error.
- **fix: non-stream errors say what the gateway said**
  (`wire.raise_for_status` / `http_error`). httpx's `raise_for_status()`
  leaves only `Client error '401 Unauthorized' for url: …` — so a bad
  key, an exhausted quota and a missing model were indistinguishable in
  every error event, log line and stored `run_final` row (the stream paths
  already carried the body). All six call sites now raise with the
  response body (capped, folded to one line); a 3xx names the redirect
  target; the runtime puts the detail on the ERROR event. The URL in the
  message is query-free (`wire.safe_url`), so a key passed as `?key=` no
  longer reaches a log line or a store row.
- **fix: `finish_reason` has one vocabulary** (`norm_finish_reason`).
  Messages `max_tokens` / Responses `max_output_tokens` → `length`;
  Messages `refusal` → `content_filter`; a Responses `status: "failed"`
  body (HTTP 200) raises with the provider's message instead of parsing
  as an empty success, and `response.failed` reads its nested `error`. A
  filtered generation is no longer retried as an "empty response": with
  no text it ends with a `content_filter` error event and `stats.error`;
  with text, the text is kept under a notice.
- **fix: failed tool results are flagged for the model** (`is_error`). The
  runtime marks its failed tool messages and the Messages transport sends
  `tool_result.is_error`, so a refusal (「非法路径」) no longer reads as a
  plain result. Chat strips the flag (strict gateways 400 on it).
- **fix: the merge rules hold on every transport** — the Responses
  transport's internal `include` is a union with the host's
  `extra_body["include"]` instead of overwriting it (the include-drop pass
  removes only the internal entry); chat's `extra_body["model"]` /
  `["messages"]` / `["stream"]` no longer replace the real ones.
- **fix: thinking with `reasoning_replay=False` is no longer an
  unrecoverable 400** (`anthropic`). Thinking on requires a thinking block
  first in every assistant turn of the loop, so the blocks are replayed
  whatever `include_reasoning` says; the thinking-drop degradation pass
  still turns both off together.
- **fix: a chat `message.content` block list is flattened** instead of
  raising `TypeError` mid-run (the Responses parser already took both
  shapes).
- **fix: `max_cost` / `max_total_tokens` are the run's ceiling, delegations
  included** (`SubagentEngine`). Each delegation started with the full cap,
  so N sequential delegations reached (N+1) × max_cost while the `done`
  event reported a number above the configured budget. A delegation now
  gets what is left after the orchestrator's own spend (published live by
  its runtime as `shared["_runtime_spend"]`) and every finished
  delegation's; a delegation starting over budget is refused without a
  model call. In-flight siblings were already counted live.
- **fix: a timed-out or cancelled delegation keeps its spend** — the fold
  into the run-wide accumulator moved into `finally` (it ran only on
  normal completion), and the delegation's transcript gets a terminal
  `status: "cancelled"` marker instead of staying "running" forever.
- **fix: a reused context no longer carries the previous run's subagent
  spend** (`AgentHost.run` resets `_subagent_usage` and `_runtime_spend`).
- **feature: a tool's own model call is accounted**
  (`ToolResult.usage`). `analyze_image` / `analyze_document` make a side
  call whose tokens and cost appeared nowhere — not in the `usage` events,
  not in `RunStats`, not against the budget. A handler now reports the
  gateway's usage block on its result; the runtime prices it like any
  call, emits a `usage` event (`source="tool"`) and counts it toward the
  budget. Both bundles also forward `extra_body` / `default_headers`, as
  every loop call does.
- **fix: `JsonlRunStore` is safe with more than one process**
  (`log_action` / `create_conversation` / `create_run`). The id counters
  and the run-id set live in memory, so two processes on one store each
  minted id 5 and each believed a run id unique — two actions under one
  id, one of them lost to undo. Allocation and append are now one critical
  section under `<file>.lock` (an `O_EXCL` file: no dependency, every
  platform; a lock left by a crashed holder expires), and a counter is
  reseeded from the file whenever another process appended since this one
  last did.
- **fix: an append after a torn line terminates it first** — the next
  record used to be glued onto the torn one, and both vanished from every
  later read.
- **fix: run-scoped reads rehydrate only their own blobs** (`list_actions`
  / `get_action` fold with `run_id` / `user_id` / `only_id` prefilters, as
  the subagent filter already did): undo was O(file) blob reads per
  reverted step. Blob writes are temp + rename, and `load` verifies the
  digest instead of serving a truncated file.
- **fix: the documented `subagent=""` sentinel returns the orchestrator's
  rows** (it compared `None != ""` and returned nothing).
- **fix: every way out of `AgentRuntime.run` leaves `RunStats` honest**. A
  task cancellation, or a consumer closing the generator, sets
  `status="cancelled"` and the duration (both used to leave the default
  `"done"`); a raising sink under `strict_records=True` sets `"failed"`
  with the error. Run-scoped handles (`_runtime_stop` / `_runtime_inbox`)
  are cleared when the run ends, and `seq` is per context — two
  overlapping runs on one runtime no longer produce duplicate sequence
  numbers.
- **feature: `RunStats.status` is typed** (`RunStatus`, a `Literal`): the
  kernel's statuses plus the host's `"abandoned"`.
- **fix: timings use a high-resolution clock** — `time.monotonic()` ticks
  every ~15 ms on Windows, so a short run's `duration_s` read `0.0`.
- **fix: `AgentContext.to_dict()` is JSON-safe** (`disabled_tools` as a
  sorted list, not a frozenset) and `from_dict(..., shared=…)` builds a
  context on the run's shared state.

## 0.2.1 (2026-10-12)

(0.2.0 was retired before announcement — PyPI never reuses a version
number, so the release lands as 0.2.1.)

- **tests: the suite is reorganized by behavior** — the two grab-bag
  milestone files (`test_lithe_p1_round.py` / `p2_round.py`, process
  history, not behavior) are dissolved into the modules they pin; the two
  1,400+ line monsters (`test_lithe_transports.py` / `test_lithe_runtime.py`)
  split by protocol and by runtime concern (loop, cancellation, streaming,
  tool policy, windowing, limits, usage, steering); the `test_lithe_` file
  prefix (redundant in a standalone repo) is gone and `test_lithe.py`
  becomes `test_contract.py`. A shared `tests/_fakes.py` now carries the
  scripted-transport toolbox (`FakeTransport` / `BoomTransport` /
  `StreamTransport` / `KwTransport` / `Sink`, payload builders, the
  mocked-httpx SSE helpers) that was previously copy-pasted into five
  files. Test count is byte-identical before and after (624 passed,
  1 skipped).
- **ci: mypy joins ruff + pytest** — the README has claimed "whole
  codebase is typed" since the first release while nothing checked it.
  `pyproject.toml` gains a `[tool.mypy]` section (`files = ["lithe"]`,
  check_untyped_defs, no_implicit_optional, warn_return_any, …) and CI
  runs it on every matrix cell. Fixing the initial 75 errors surfaced two
  real defects: `SubagentEngine`'s `EnabledGate` was a *string* (never a
  usable type alias), and MCP stdio start unpacked `command=None` into
  `create_subprocess_exec` (now a clear config error). The rest was
  Optional-narrowing (`assert`/locals after guards), platform-guarded
  POSIX-only APIs resolved via `getattr`, and annotations on internal
  fold helpers. `AgentRuntime.run` / `_loop_step` now return
  `AsyncGenerator` (a subtype of the old `AsyncIterator`) so the
  `aclosing()` deterministic-close sites type-check.
- **breaking: `lithe.llm` removed** — the module was demoted to a
  deprecated warning shim earlier in this cycle (see below) and is now
  deleted outright. Since this release also drops the stale
  `lithe.skills` alias, the version leaves the 0.1.x line to mark the
  removals. Hosts import the chat client from
  `lithe.transports.openai_chat` (or top-level `lithe`) and the wire
  plumbing from `lithe.wire`.

- **refactor: `runtime.py` finished as a `runtime/` package** — the
  half-split trio (`runtime.py` 966 lines + `runtime_helpers.py` +
  `runtime_accounting.py`, grab-bag names) became four named modules:
  `config` (`LLMConfig` / `RunStats`), `loop` (`AgentRuntime` and the step
  machinery), `protocol` (argument parsing, stop-handle adapter, steering
  drain, assistant normalization), `accounting` (usage coercion, cost
  computation). Everything the old modules ever exported — including the
  underscore aliases the tests pin (`_parse_args`, `_normalize_assistant`,
  `_computed_cost`, …) and incidental namespace attributes (`lithe.runtime.httpx`,
  `EventType`) — is re-exported from `lithe.runtime`, so no caller changes.
  `lithe.runtime_helpers` / `lithe.runtime_accounting` are gone (internal,
  never exported, no importers outside the runtime itself).
- **refactor: workspace revision bookkeeping extracted to
  `bundles/_revisions.py`** — the stale-content guard (stat snapshots +
  per-context write generations), the per-run file-creation brake, and the
  run-wide write lock moved out of `bundles/workspace.py` (966 → ~640
  lines) into the internal sibling of `_textmatch`, because three bundles
  need them: workspace, `patch` (its function-level private import from
  workspace is hoisted to a clean module-level import), and `download`
  (which imported `_check_run_growth` / `_note_created` across module
  boundaries). `workspace` re-exports the moved names, so existing
  `from lithe.bundles.workspace import _check_fresh` calls keep working.
  The `Workspace` class, file tools, and diff/UI helpers are untouched.
- **refactor: `lithe.llm` demoted to a deprecated alias; the chat client
  lives in `lithe.transports.openai_chat`** — the client
  (`chat_completion` / `iter_chat_completion` / `first_content` /
  `strip_think`) moved into the chat protocol's transport module: one
  protocol, one module, and nothing in the kernel imports `lithe.llm`
  anymore. The images / documents bundles now make their one-shot
  perception calls through `ChatCompletionsTransport.complete` (same wire
  payload, same retry policy — the unified-result mapping replaces
  `first_content`). Top-level `lithe` exports are unchanged and importing
  `lithe` stays warning-clean. The stale `lithe.skills` alias (deprecated
  one cycle earlier) is deleted in this release — import from
  `lithe.bundles`; `lithe.llm` follows it out (see the breaking note
  above).
- **refactor: `transports.py` split into a `transports/` package** — the
  module had grown to ~2,100 lines holding three wire protocols plus the
  shared contract. Now one module per protocol (`openai_chat`,
  `openai_responses`, `anthropic`) over a shared `base` (the `LLMTransport`
  protocol, `TransportResult`, usage normalization, `_flatten_text`,
  `_merge_extra`), with `__init__` carrying the factory and the full
  compatibility surface: every name importable from the old flat module —
  including the private translation helpers the tests pin
  (`_messages_to_input`, `_messages_to_anthropic`, `_parse_anthropic`, …) —
  is still importable from `lithe.transports`. Zero behavior change; the
  whole suite (kernel + CLI) runs green against the split.
- **refactor: wire plumbing extracted into `lithe.wire`** — retry policy
  (retryable statuses, `Retry-After` parsing, equal-jitter backoff),
  `bearer_headers`, SSE framing (`iter_sse_lines`) and the 400
  `extra_body` diagnosis moved out of `lithe.llm` into a protocol-neutral
  module. This inverts a dependency that pointed the wrong way: the
  transports used to import their plumbing from the legacy chat client, so
  every new protocol deepened the coupling to it; now `llm` and the
  transports are siblings over `wire`. `lithe.llm` keeps re-exporting the
  moved names (`bearer_headers`, `iter_sse_lines`, `extra_body_hint`, …),
  so existing imports keep working.
- **refactor: `context_window.py` renamed to `windowing.py`** — two modules
  named "context*" with unrelated meanings (request context vs context
  window management) confused every newcomer. The module was never exported
  from `lithe/__init__` and had a single internal importer (the runtime);
  its rename is a clean move, no shim left behind. `LLMConfig.context_window`
  and the `context_window` event fields are untouched — they name the
  model's token window, not this module.
- **feat: prompt caching on the Messages transport** — every
  `MessagesTransport` call now carries `cache_control` breakpoints
  (`_apply_prompt_cache`): the end of `system` (covering the
  tools→system prefix; the last tool when there is no system) plus the
  tail blocks of the last two turns, the rolling agent-loop pattern the
  protocol documents. The kernel's ReAct step loop re-sends the whole
  conversation on every model call, so without breakpoints each of up to
  35 steps re-pays full input price; with them, step N+1 reads step N's
  cached prefix at 0.1× and pays full price only for the assistant turn
  and tool results it added (a cache write costs 1.25×, amortized to
  once per step). Marked blocks are rebuilt as new dicts — pass-through
  tool dicts and replayed thinking blocks stay byte-stable, which prefix
  matching requires anyway. A gateway 400 that clears after dropping the
  breakpoints disables them for the transport instance
  (`_cache_control`, mirroring the Responses `_include_reasoning`
  pattern) — availability over economy, one gateway's rejection must not
  flip behavior for other endpoints in the process.
- **fix: chat-completions reasoning never reached the display** —
  `ChatCompletionsTransport._to_result` lifted only content / tool_calls /
  usage / finish_reason, so DeepSeek/GLM-style `reasoning_content` (and
  inline `<think>` blocks) were dropped on the floor and the runtime never
  emitted REASONING events on the chat protocol — hosts showed no thinking
  process even though the deepseek preset's notes promised display-layer
  use. The transport now captures both flavors as display-only
  `{"type": "reasoning", "thinking": text}` items (streamed
  `reasoning_content` deltas reassemble onto the message in
  `iter_chat_completion`, OpenRouter's `reasoning` string delta included);
  `<think>` leakage moves out of the answer text into the reasoning items.
  Per the per-turn-state contract, none of it goes back on the wire:
  `_chat_outbound` strips `reasoning` / `reasoning_content` from outgoing
  assistant messages (DeepSeek forbids pass-back; strict gateways 400 on
  the unknown field).
- **encrypted-only reasoning gets an honest marker** — GPT-6-style relays
  stream `reasoning_details` items whose chain is encrypted
  (`reasoning.encrypted`, no summary): nothing readable exists to display,
  so the reasoning digest now says so (「模型思考 N 段；本端点仅返回加密
  推理，无可显示内容」) instead of rendering nothing — the user sees that
  thinking happened rather than concluding the feature is broken.

## 0.1.9 (2026-10-10)

The third-protocol round: Anthropic Messages joins chat-completions and
Responses behind the same `LLMTransport` interface. The runtime stays
protocol-agnostic — the whole change is one transport, one preset, and the
thinking-block replay path.

- **`MessagesTransport` (`transport="messages"`)** — the Anthropic Messages
  API: chat `messages` become `(system, turns)` with `tool_use` /
  `tool_result` content blocks (consecutive same-role turns merge, parallel
  tool results batch into the following user turn); `content[]` parses back
  into the unified `{content, tool_calls, usage, finish_reason}` shape
  (`tool_use.input` dicts re-serialized to chat-style JSON-string
  arguments; `stop_reason` mapped onto the chat vocabulary). Auth is the
  protocol's own `x-api-key` + `anthropic-version` headers — no bearer
  token. `base_url` is the API root (`/messages` appended, matching the
  chat convention). Streaming parses the `content_block_delta` event
  family (text deltas delivered live; `input_json_delta` fragments joined;
  `message_start`/`message_delta` usage merged).
- **protocol shims, not vendor knowledge** — `max_tokens` is required by
  the protocol and defaulted (4096) when unset; `reasoning_effort` maps
  onto thinking budgets (low/medium/high → 2k/8k/16k, minimal enables
  nothing) with the two constraints the protocol imposes fixed up after
  the extra_body merge: `temperature` dropped while thinking is enabled,
  and `max_tokens` raised to budget + 4096 when it would not exceed the
  budget. A host wanting an exact budget sets `extra_body["thinking"]`
  instead of the effort knob — the merge makes the two exclusive.
- **thinking replay** — `thinking` / `redacted_thinking` blocks are
  captured as `reasoning` items and re-emitted verbatim (signature intact)
  within the active tool loop, same `reasoning_scope` semantics as the
  Responses transport; memory replay validation and the display digest
  accept the Messages shapes. A 400 that clears after dropping thinking
  input degrades for that one call — availability over continuity, the
  same cascade pattern as before.
- **`anthropic` provider preset** — the only place the vendor enters:
  `base_url` + `transport="messages"` + `document_format="none"` as plain
  data under host overrides; the CLI needed zero changes (its `"chat"`
  default deliberately never clobbers a preset that knows better).

## 0.1.8 (2026-10-06)

edit_file switches to strict exact matching (the Kilo discipline). The
previous whole-line fuzzy ladder — tolerant of trailing whitespace,
indentation drift, full/half-width punctuation, double-escaped backslashes
and copied `N: ` prefixes — traded safety for round-trips: a guessed span
can anchor the *wrong* location, which is strictly worse than a failed
call. A miss is now a hard error.

- **exact match only** — `old_text` must equal the file content character
  for character, whitespace and indentation included. Zero hits: refuse
  with the exactness discipline spelled out (no `N: ` prefixes, mind
  trailing blanks / full-width punctuation / escaping depth) plus, as a
  read-only diagnostic, the nearest real block with line numbers and a
  similarity score so the model rebuilds `old_text` from actual content
  in one round. Multiple hits: still refused with the first five line
  numbers; `replace_all` remains the explicit opt-in.
- **tolerance moves where it belongs** — `apply_patch` keeps the
  whole-line ladder (with `@@` context anchoring), mirroring how
  high-success-rate agents split the job: strict single-spot edits,
  tolerant context-anchored patches.
- **schema/description now teach the discipline** — `old_text` is
  documented as verbatim content with the `N: ` prefix stripped, and the
  tool description states that misses never fuzzy-guess a location.

## 0.1.7 (2026-10-06)

The cwd round. A usage audit of a real delegation session showed the model
burning ~6 of its first 15 `run_command` calls on path failures: commands
always ran at the workspace root, CI/docs snippets use project-relative
paths, and the only workaround (`Set-Location <abs>; ...` prefixed onto
every command) was undiscoverable — nothing told the model where commands
ran. Modeled on how high-success-rate agents solve it: one tool, a
workdir parameter, containment by default, approval for the outside.

- **`run_command` takes `cwd`** — a working directory anchored at the
  workspace root (relative path, or an absolute path inside it); it must
  exist. `_resolve_cwd` checks containment post-``resolve()`` so ``..``
  and in-root symlinks cannot slip the anchor, and refuses fast (clear
  message, no spawn) on missing directories. The tool description now
  states the default (workspace root) and tells the model to use `cwd`
  for sub-projects/nested repos instead of stitching `cd` into commands.
- **external cwd is an approval, not a hard wall** — a cwd resolving
  outside the workspace routes through the host's existing approver
  channel (the same human-confirmation path as destructive commands):
  no approver means refusal with guidance, denial means don't-retry,
  approval executes there. Containment is a navigation guardrail, not a
  sandbox — the command itself still runs with full host authority by
  design; direct `CommandRunner` callers get the same defaults via
  `run(..., cwd=..., allow_external_cwd=True)` after their own checks.
- **the host shell note now teaches idioms, not just prohibitions** —
  PowerShell: chain dependent commands with `cmd1; if ($?) { cmd2 }`,
  invoke programs in the current directory with a `.\` prefix, use the
  call operator `& "..."` for spaced paths, prefer file tools over
  `Get-Content` (or add `-Encoding UTF8`) to avoid CJK mojibake, escape
  with backticks. POSIX: chain with `&&`, prefer file tools for reads.
  These were the exact stumbles observed (bare `.\`-less invocations,
  ANSI-decoded UTF-8 files) that the caveats-only note didn't prevent.

## 0.1.6 (2026-10-06)

The shell-reliability round, from a usage audit: of 225 real `run_command`
calls in the wild, 83 (36.9%) failed — versus 0.5% for `read_file`. Dispatch
and argument validation were blameless; every dominant failure class lived in
`lithe.bundles.command`'s execution layer. Half of it was one silent trap:
`shell="bash"` on Windows resolved `shutil.which("bash")` to WSL's
`System32\bash.exe`, so POSIX-dialect commands ran inside the Linux subsystem
— a different OS with its own interpreters, PATH and filesystem view
(`python: command not found`, venvs dying on `/mnt` drvfs, installs landing in
the wrong world).

- **`bash` on Windows no longer means WSL** — `_windows_bash` excludes the
  WSL stub and resolves Git for Windows (`%ProgramFiles%\Git\bin\bash.exe`),
  the only bash sharing this OS's filesystem and interpreters. No Windows-side
  bash at all: the call fails loudly with rewrite guidance (use PowerShell
  syntax, or the new explicit `wsl`) instead of silently switching OS or
  dialect. `wsl` is now a first-class, Windows-only `shell` enum value:
  cross-boundary execution must be a choice, never a fallback.
- **the tool description states the host platform** — `_host_shell_note`,
  resolved at registration from what is actually installed: auto's real
  target (with the PowerShell 5.1 caveats: no `&&`, no `VAR=x cmd`, no POSIX
  utils), the machine's actual shell inventory, and the no-bash guidance.
  The model stops guessing the OS; observed dialect failures (`cd x && … |
  tail`, `if [ -x … ]`) were largely invitations from a platform-blind
  description.
- **the child env no longer breaks real tooling** — `_WINDOWS_ENV` forwards
  `SYSTEMDRIVE`/`OS`/`USERNAME`/`USERDOMAIN`/`COMPUTERNAME`/`PSMODULEPATH`
  (ACL checks in pytest runs of this very project died on the missing account
  vars; the missing `PSModulePath` made every PowerShell spawn rescan modules
  and emit `#< CLIXML` stderr noise). The sandbox bundle's Windows allowlist
  gains the account vars too. Children get `PYTHONUTF8=1` /
  `PYTHONIOENCODING=utf-8` injected (overridable via `extra_env`), aligned
  with the sandbox bundle.
- **mojibake fixed at the decode boundary** — `_read_capped` buffers bytes
  (bounded head+tail windows) and decodes UTF-8-first with a
  `locale.getpreferredencoding` fallback on Windows, replacing the hard-wired
  incremental UTF-8 decoder that turned GBK child output into `δ??װ Numba`.
- **per-call timeout** — `run_command` accepts `timeout` (1–1800s, default
  raised 120→300s): `pip install` / venv creation no longer die at exactly
  120s mid-download; the registry-level ToolSpec timeout sits above the cap
  so the runner's output-preserving kill always fires before asyncio's hard
  cancellation. PowerShell preamble sets `$ProgressPreference =
  'SilentlyContinue'` to suppress serialized progress records in stderr.


## 0.1.5 (2026-10-06)

- Persist subagent lifecycle records with task metadata, display name, terminal status, step count, and change count for history consumers.


## 0.1.4 (2026-10-06)

The parallelism round: session #56 fanned three read-only review tasks to one
`researcher` in a single `delegate_parallel` — and they ran strictly one after
another, because same-agent tasks were serialized (0.1.2's guard against
snapshot-diff attribution cross-claiming). The guard's premise is now gone:
delegations are keyed per *instance*, not per agent identity, matching how
Claude Code / Kilo Code's Task tool works (each call is its own child session;
the agent type is just a persona). Same-agent tasks now run concurrently like
everyone else's.

- **delegations are instance-scoped** (`lithe.bundles.subagents`) — every
  delegation gets a unique tag ``"<agent>:<hex8>"`` used as the context /
  store ``subagent`` tag, the action-attribution high-water query and the
  live-usage slot. Two concurrent delegations of one subagent can no longer
  cross-claim each other's mutations in summaries or undo labels — the reason
  same-agent serialization existed. ``SubagentEngine.run`` accepts an optional
  ``instance=`` (reuse a tag for resume-like accounting); progress envelopes
  and ``subagent_start`` / ``subagent_end`` UI events carry the ``instance``.
- **`delegate_parallel` runs same-agent tasks concurrently** — the
  same-agent chaining (``run_after``) is removed; every task starts at once,
  bounded only by ``max_parallel``. The tool description now tells the model
  that all tasks, including several on one agent, execute simultaneously.

## 0.1.3 (2026-10-06)

The diagnosability round, from a real failure: session #54 fanned two review
tasks to `researcher` in one `delegate_parallel`; the first burned ~670K
prompt tokens, then a transient upstream/gateway error killed the second
delegation's very first model call *and* the orchestrator's next call — and
nothing stored could say why. The follow-up analysis session (and the user)
hit a dead end because the kernel logged the exception to stderr and emitted
only a generic `模型请求出错，请稍后重试。`: no detail in the error event,
no detail in the delegation summary, no detail in the run's stored final
state. Failures are now diagnosable after the fact, end to end.

- **failed model calls keep their reason** (`lithe.runtime`) — `RunStats`
  gains an ``error`` field (exception class + message, single line, capped
  at 300 chars); every failure branch sets it (HTTP status errors, generic
  exceptions, stream-without-result, empty responses) and the generic
  branch's error event now carries the detail inline
  （``模型请求出错（ConnectError: …），请稍后重试。``）instead of hiding it
  in the log.
- **delegation summaries explain failures** (`lithe.bundles.subagents`) —
  `summarize` appends a ``失败原因：…`` line from `RunStats.error`, so the
  orchestrator's model sees *why* a worker died (a transient gateway error
  invites one retry; a 404 does not) instead of a bare ``运行失败``.
- **run_final rows record the error** (`lithe.bundles.store`,
  `lithe.bundles.host`) — `finish_run` accepts an ``error`` diagnostic,
  `JsonlRunStore` persists it on the `run_final` line and folds it back
  into `StoredRun.error`; `AgentHost` forwards `RunStats.error` on every
  close path (model failure, host-level exception, abandoned) and stamps
  it on the `done` event, so stored post-mortems no longer depend on the
  process's stderr.

## 0.1.2 (2026-10-05)

The parallel-duplicates round plus a maintenance pass: `delegate_parallel`
no longer rejects a batch that gives one subagent several tasks, the
kernel's context-trimming logic moves to its own module, and both
repositories gain a build-validation gate in CI and publish.

- **`delegate_parallel` accepts same-agent duplicates** (`lithe.bundles.subagents`)
  — session logs showed the model naturally assigning one subagent (e.g.
  researcher) two tasks in a single fan-out, and the old guard rejected
  the whole batch with `重复子代理`, forcing extra rounds of merging or
  re-calling. Tasks on the same agent now run sequentially in listed
  order while distinct agents stay concurrent: the snapshot-diff action
  attribution (a delegation's mutations = "actions new since this
  subagent's pre-run snapshot") keeps its one-live-task-per-agent
  invariant, so summaries and undo labels cannot cross-claim. Queueing
  behind a same-agent predecessor does not burn the per-task timeout, a
  crashed predecessor does not doom its queued sibling, and parent
  cancellation still propagates.
- **`lithe.context_window` extracted** — the context-trimming constants,
  sizing and stage/drop logic moved out of `lithe.runtime` into their own
  module (runtime imports them back; `lithe.runtime._OMITTED_TURNS_NOTE`
  & co. remain importable for existing callers and tests).
- **release gate** — `scripts/check_release.py` builds isolated wheel +
  sdist, verifies PEP 625 artifact names and Name/Version metadata against
  the source `__version__` (line-ending agnostic — setuptools writes CRLF
  METADATA on Windows), runs `twine check --strict`, and can clean stale
  `build/` / `dist/` / `.egg-info` (`--clean-only`); CI and the publish
  workflow run it before upload.

## 0.1.1 (2026-10-05)

The search_files single-file round: session logs showed models routinely
passing an existing FILE path as `search_files`' `dir=` (e.g.
`dir="pkg/module.py"`), and the tool answered `目录不存在` for a path
that plainly exists — the model then retried sibling directories and
never converged (16 of the 79 failed tool calls in one local session
store had exactly this shape). `dir=` naming a file now greps just that
file.

- **`search_files` `dir=` accepts a file** (`lithe.bundles.workspace`) —
  when `dir=` resolves to an existing file, the search runs inside that
  single file (`glob` is meaningless there and is ignored); only a path
  that exists nowhere still reports `目录不存在`.

## 0.1.0 (2026-10-04)

Clean renumber: every earlier PyPI release (the whole 0.9.x line,
including a briefly published 0.9.3) was deleted at the maintainer's
request; PyPI permanently retires deleted version numbers and filenames,
so the published line restarts at the lowest conventional version. This
release contains all development to date — the todos localization and
parallel-safety rounds previously numbered 0.9.25/0.9.26, plus every
round in the history below.

The parallel-safety round: parallel subagents can no longer silently
clobber each other's writes, `delegate_parallel` gains per-task timeouts,
and delegation can no longer widen a restricted mode's powers. Plus the
todos localization round.

- **`update_todos` / `list_todos` descriptions localized** — the tool
  descriptions and the `todos` schema texts (array guidance, item
  content/status/priority) were the only English on an otherwise
  all-Chinese tool surface; mixed languages dilute instruction weight
  for models that anchor on the system prompt's language. The guidance
  is preserved one-to-one (optional planning tool; read before replace;
  send the COMPLETE list, not a delta; at most one in_progress; never a
  fixed count) — only the language changed.
- **run-wide file-mutation lock + write generations** (`lithe.bundles.workspace`)
  — the stale-content guard was check-then-act with an `await` between the
  check and the write, so two parallel subagents writing the same file
  both passed the check and the second silently clobbered the first
  (reproduced 60/60 under plain concurrent dispatch). Fixes, both
  required: (1) `write_file` / `edit_file` / `apply_patch` now hold a
  per-run `asyncio.Lock` (stored in `ctx.shared`, shared by reference
  with every subagent context) across check → write → revision-record;
  (2) the guard gained a per-path write *generation* (bumped by every
  in-run write) plus per-context "observed-at" stamps in `ctx.extra` —
  the first writer refreshes the shared snapshot to its own stat, which a
  stat comparison alone cannot distinguish from fresh, but the sibling's
  older generation stamp can: the second writer is refused with the
  existing re-read guidance. Reads stay lock-free (READ tools remain
  parallel); `read_file` now records its snapshot stat-BEFORE-read inside
  one worker-thread unit, so a write landing between the two leaves the
  snapshot older than the content seen — the next write is
  conservatively refused instead of a blind overwrite passing a
  fresh-looking snapshot.
- **`delegate_parallel` per-task timeout** (`lithe.bundles.subagents`) —
  `make_parallel_delegate_tool(engine, timeout=...)` caps each delegated
  task's wall-clock individually (counted while running, not while queued
  behind the `max_parallel` semaphore): a hung worker is cancelled — the
  delegation's inner runtime generator closes deterministically via the
  existing `aclosing` — and reported as that agent's failure block while
  its siblings keep running. `register_delegate_tools(..., timeout=)`
  now applies to both tools; previously the parallel batch had no
  timeout at all, so one stuck subagent hung the whole gather past any
  cancellation checkpoint.
- **mode fence on delegation** (`lithe.bundles.subagents`, `host`) —
  `AgentHost.run` stashes its `mode` in `ctx.shared["_host_mode"]`, and
  `SubagentEngine.trimmed_tools` filters each worker's toolset to that
  mode's admitted categories: an anchored (read-only) conversation can
  still delegate research to read-only workers, but can no longer hand a
  write-capable coder subagent the pen. Direct `engine.run` callers
  without a stashed mode keep the declared roster unchanged.

## 0.9.24 (2026-10-04)

The dangerous-command guard: `run_command` gains a pre-execution policy
layer. Catastrophic commands never run; destructive-but-scoped ones
require a human yes first.

- **`classify_command` / `make_command_guard`** (`lithe.bundles.command`) —
  a pure, dialect-agnostic classifier (bash / PowerShell / cmd) plus a
  pre-dispatch middleware factory for `run_command`. Three verdicts:
  **"deny"** — recursive deletion aimed at a filesystem anchor (`/`, `~`,
  `.`, `..`, `*`, `$HOME`, system trees, drive roots), `mkfs`, `dd` to a
  device, `format c:`, `shutdown`, fork bombs — refused outright, no
  approver can override. **"approve"** — `rm -r` on a scoped path,
  `sudo`, `git push --force`, `git reset --hard`, `git clean -f`, broad
  kills, `curl | sh`, `chmod -R`, `crontab -r` … — runs only when the
  host-supplied async approver returns True; without an approver channel
  the call is denied with guidance to hand it to the user, so an
  unattended agent never runs destructive operations silently. Anything
  else runs as before. The recursive-deleter family (`rm` / `rd` /
  `del` / `Remove-Item` / `chmod` / `chown`) is analyzed token-wise with
  per-dialect flag syntax (`-r` vs `/s`), so `rm -rf /usr` keeps `/usr`
  a target rather than a flag, and `git push --force-with-lease` stays
  unflagged. The `run_command` tool description now tells the model the
  guard exists and not to retry a refused command verbatim.

## 0.9.23 (2026-10-04)

The workspace-tools round: `search_files` gains the options a coding
agent actually reaches for, and `read_file` stops dumping binary noise
into model context.

- **`search_files` options** — `ignore_case`, `literal`, `context=N`,
  `limit`, all optional and combinable. `literal` escapes the pattern so
  `f(` searches as text instead of failing to compile; `context` expands
  each hit to grep-`-C`-style blocks (overlapping/adjacent blocks merged,
  `--` between the rest, clamped 0–10; `context=0` output is
  byte-identical with the previous format, so `read_file` line-number
  consumers are unaffected); `limit` caps matching lines (not display
  lines) with an honest truncation note naming the effective cap.
- **`read_file` on directories** — a directory `path` now lists one level
  of entries `ls`-style: subdirectories carry a trailing `/`, symlinks
  list as opaque names (never followed), ignored names stay hidden, and
  the same `offset`/`limit` paging applies with a continue-at hint.
- **`read_file` attachment/binary guard** — a 4096-byte magic-byte sniff
  runs before any text read: images (jpeg/png/gif/webp) are refused with
  a pointer to `analyze_image`/`image_info`, PDF/OOXML likewise point at
  `analyze_document`/`document_info`, other binary content (NUL bytes /
  >30% control chars) is refused outright, and UTF-16/32 BOM text is
  reported as an encoding problem instead of passing through
  `errors="replace"` mojibake. Magic bytes decide — a text file named
  `notes.png` still reads. Without the guard, one multi-MB image read
  landed in model context as ~20k replacement-character tokens of pure
  noise.

## 0.9.22 (2026-10-03)

A one-field follow-up to 0.9.20's observability round: the *host* run
envelope now reports how long the run took.

- **`duration_s` on the host DONE event** — `AgentRuntime` already stamped
  `RunStats.duration_s` and its own envelope carried it, but `AgentHost`'s
  richer DONE event (the one CLI-style hosts actually consume) omitted the
  field, so frontends had to re-time turns themselves. The host DONE event
  and the host `stats` dict now carry `duration_s` (wall-clock seconds of
  the whole run, prompt assembly included).

## 0.9.21 (2026-10-03)

A one-fix follow-up to the steering inbox (0.9.16): injected messages
are now actually persisted.

- **StoreSink writes user rows** — `on_record` historically persisted
  only assistant and tool records, so a steering injection's `_record`
  call was silently dropped: the injected line vanished from the stored
  conversation, and a resumed session replayed model answers referencing
  an input that was no longer in the transcript. User records now land
  like every other turn (the host writes the initial task row directly,
  so nothing doubles). Caught by wiring the CLI's steering path against
  the real store.

## 0.9.20 (2026-10-03)

The hardening + observability round: an injected client can no longer
silently time out, dirty gateway usage can no longer kill a run, every
event carries attribution and order, runs report how long things took,
parallel workers share one budget ceiling, and the workspace tools keep
their disk I/O off the event loop.

- **injected `http_client` timeout upgrade** — a host-supplied
  `httpx.AsyncClient()` carries httpx's 5-second default reads, far below
  `LLMConfig.timeout` (180s) and fatal for reasoning-model calls; the
  runtime now upgrades that exact default to `cfg.timeout` before driving
  the run. A deliberately narrowed or widened timeout (or a duck-typed
  client without one) is left untouched.
- **fault-tolerant usage normalization** — `norm_usage` coerces every
  integer field through a `_to_int` helper (comma-grouped strings like
  `"1,234"` parse; unparseable values degrade to 0), matching the
  runtime's long-standing `_as_int` contract for custom transports: one
  malformed usage field from a gateway can no longer crash an otherwise
  successful multi-step run from inside the built-in transports.
- **event attribution** — every event leaving the runtime is stamped with
  its run's `run_id` and a monotonic per-run `seq` (reset at each
  `run()`), so a consumer multiplexing runs over one channel can
  attribute, order and gap-check without per-host enrichment.
- **timing metrics** — `RunStats.duration_s` (also on the runtime-emitted
  `done` envelope); `elapsed_ms` on every `tool_result` (frontends can
  render "search_files (2.3s)" from the event, not private patching);
  `ttft_ms` on the first `assistant_delta` of each streamed call, echoed
  on that call's `usage` event (`None` when not streaming).
- **parallel-delegation budget visibility** — each delegation registers a
  live-usage slot in the run's shared state and folds every usage event
  into it as the child spends; concurrently running siblings count each
  other's live spend against their own `max_cost` / `max_total_tokens`
  caps, so N parallel workers share one ceiling instead of each burning
  the full cap (previously (N+1)× the ceiling could be in flight before
  any check fired). Slots are keyed per delegation and popped at
  completion — sequential delegations keep their independent caps, and
  the run-wide accounting fold is unchanged.
- **workspace tools off the event loop** — `read_file` / `write_file` /
  `edit_file` / `list_files` / `glob_files` and the `search_files` tree
  walk now run their disk I/O through `asyncio.to_thread` (batched reads
  for the scan), the same policy the images/documents bundles already
  followed: one slow read on a cold or NFS workspace no longer stalls
  every concurrent agent run in the process. Diffs and line-delta
  computation ride along.

## 0.9.19 (2026-10-03)

The document-perception round: models that read PDFs become reachable
through the same tool-tier pattern as vision, with the wire dialect
selected per endpoint family instead of guessed from the URL.

- **new `documents` bundle** — `document_info` (a stdlib-only probe: PDF
  magic + version + best-effort `/Type /Page` count, OOXML subtype via
  the zip central directory with a name-suffix fallback) and
  `analyze_document` (one chat call carrying the document as a content
  block plus the question, memoized per file hash + question + format,
  size-capped before reading, tool-level timeout). The document never
  enters the main conversation — the kernel's context budget / trimming /
  replay machinery is untouched, mirroring the images bundle.
- **`document_format` dialects** — `inline-file` (one
  `{"type": "file", "file": {"filename", "file_data": data-URL}}` block,
  the OpenRouter family incl. self-built routers speaking its format
  behind their own base_url), `files-api` (strict OpenAI two-step:
  multipart upload to `/files` with purpose `user_data`, then a
  `file_id` block), `none` (probe only). The format follows what the
  *gateway* accepts, not what the URL looks like.
- **`LLMConfig.document_format`** — endpoint knowledge the documents
  bundle reads off its perception config; the tool loop itself ignores
  it. Provider presets contribute each family's default (openai →
  `files-api`, openrouter → `inline-file`, zai/deepseek/qwen/moonshot →
  `none`), an explicit profile field or registration argument overrides,
  and an unrecognized value raises at registration instead of surfacing
  as a mystery 400 later.
- **400 diagnostics for dialect mismatches** — an endpoint 400 on the
  analyze call (or a failed `/files` upload) returns a tool result that
  names `document_format` and the alternatives, the same
  self-correcting philosophy as `extra_body_hint`.

## 0.9.18 (2026-10-02)

The reasoning-effort release: a first-class intensity knob for reasoning
models, mapped per protocol and safe to combine with vendor budget fields.

- **`LLMConfig.reasoning_effort`** — the vendor reasoning-intensity knob
  (`minimal`/`low`/`medium`/`high`, model dependent), passed through
  verbatim: the chat transport sends OpenAI-style top-level
  `reasoning_effort`, the Responses transport sends
  `reasoning: {"effort": ...}`. `None` (default) sends nothing; an
  unsupported value surfaces through the 0.9.17 400 diagnostics instead of
  silent mangling. Usage-side nothing changes: `reasoning_tokens` was
  already normalized, accumulated and priced.
- **`_merge_extra` deep-merges dict fields per key** — the Responses
  transport's internal `reasoning: {"effort": ...}` no longer clobbers a
  host's `extra_body["reasoning"]` siblings (`max_tokens` for budget-style
  models, `exclude`, ...): dict-vs-dict collisions combine key-wise with
  the internal value winning each key. The openrouter preset's notes now
  spell out its `reasoning` object (effort/max_tokens/exclude) and the
  `/models` `supported_parameters` capability source.

## 0.9.17 (2026-10-02)

The diagnosability round: a 400 that may stem from host-supplied vendor
fields now says so, and provider presets move "which fields does this
endpoint understand?" from every user to one maintained table.

- **400s name the `extra_body` suspects** — strict gateways (OpenAI's API
  among them) reject unknown request arguments with a plain 400; a lenient
  one ignores them. When a request carried `LLMConfig.extra_body` and came
  back 400, the raised `HTTPStatusError` now carries the field names, the
  gateway's own error body (first 200 chars, where OpenAI-style 400s name
  the offending argument), and a `lithe_hint` attribute that the runtime
  appends to the run's error event — on all four paths (chat/responses ×
  stream/non-stream; the Responses 400-degradation cascade still runs
  first, unaffected). Without `extra_body` the error is byte-identical to
  before.
- **new `providers` bundle** — vendor presets as plain data:
  `get_preset(name)` / `apply_preset(name, **overrides)` /
  `known_providers()`, shipping openai / zai / deepseek / openrouter /
  qwen / moonshot. Each preset carries only what is stable (base_url,
  transport, safe-for-every-model notes on the vendor-specific knobs);
  model-specific switches stay in `notes` instead of hard-coded
  `extra_body`, because half the models behind an endpoint would break.
  `apply_preset` merges preset-under-overrides (dict fields per key),
  strips `notes`, skips `None` overrides, and never supplies credentials.
  Unknown names raise with the known list. lithe-cli profiles consume this
  via their `provider` field (see the lithe-cli 0.8.1 changelog).

## 0.9.16 (2026-10-02)

The P1 round: five host-ergonomics gaps in the zero-I/O core — vendor
field/header passthrough, self-computed cost, enum + transform tool
validation, multimodal fidelity on the Responses path, and a mid-run
steering channel.

- **`LLMConfig.extra_body` / `default_headers`** — vendor request fields the
  kernel does not model (`top_p`, `seed`, `stop`, `response_format`,
  `enable_thinking`, Responses `reasoning` effort, ...) now travel on every
  call through both transports, stream and non-stream; gateway headers
  (OpenRouter's `HTTP-Referer`/`X-Title`, `OpenAI-Organization`, ...) merge
  over the bearer/JSON defaults. Internal keys (`tools`, `tool_choice`,
  `max_tokens`, `model`, ...) win on collision — those knobs have
  first-class config members, and a payload field must not silently break
  the loop mechanics. Previously each of these meant a custom transport.
- **`LLMConfig.pricing` makes `max_cost` real without gateway cost** —
  OpenAI's API and many gateways never report `usage.cost`, so cost
  accounting and the `max_cost` budget silently read 0 there. A
  per-1M-token price table (`{"prompt", "completion", "cached_prompt"?}`,
  validated at construction) computes each call's cost when the gateway is
  silent; a reported cost still wins, and cached input defaults to the
  prompt price (over-counting is the safe direction for a budget).
- **`validate_args` checks top-level `enum`s** — the highest-value
  self-correcting failure class after required/type: the model picking a
  disallowed value now gets "只能取 [...] 之一" back as a failed tool
  result listing every legal value, instead of executing with junk.
- **`registry.add_transform(fn)`** — a new pre-*validation* argument hook,
  `async (ctx, name, args) -> args`: canonicalize paths, inject defaults,
  clamp sizes, redact secrets. Middlewares run after transforms and see the
  rewritten args (still observe-or-veto); a transform returning a non-dict
  is rejected as a failed tool result instead of smuggling junk into the
  handler.
- **Responses transport maps multimodal input instead of dropping it** —
  `_messages_to_input` now translates `image_url` blocks (remote URL or
  inline `data:` base64) to `input_image` items block-by-block; any block
  it cannot express **raises** instead of silently degrading, which used to
  have the model answer about an image it never saw. Plain-string content
  keeps its byte-identical fast path. Side fix: `_message_size` counts
  list-type (multimodal) content — text blocks by length, image blocks by
  payload — where it previously counted 0, skewing the trim budget and the
  chars-per-token calibration.
- **Steering inbox — `AgentRuntime.run(..., inbox=...)`** (forwarded by
  `AgentHost.run`): a queue of user texts (`asyncio.Queue` in-loop,
  `queue.Queue` cross-thread) drained at each step boundary; each text
  becomes a recorded, replayable user message announced via a
  `user_injected` event, so "the user typed while the agent worked"
  reaches the model on its next call. Precedence: stop and budgets are
  checked first; the forced wrap-up step skips the drain (its tools are
  withheld — an injected request could not be acted on) and unconsumed
  items stay in the host's queue. The handle is stashed in
  `ctx.shared["_runtime_inbox"]` for symmetry with `_runtime_stop`, but
  subagent runtimes deliberately do not consume it — steering addresses
  the orchestrator.

## 0.9.15 (2026-10-02)

The kernel-hardening release: three behavior-level fixes in the zero-I/O
core — a process-global flag leaking between endpoints, a stuck-model guard
that misfired on legitimate re-reads, and a context trimmer that gave up
while the next request still overflowed the window.

- **`ResponsesTransport` include-degradation memory is per instance** — the
  "gateway 400-rejected-the-`include`-field" flag was a *class* attribute:
  one gateway's 400 permanently disabled reasoning-include requests for
  every other host and endpoint in the same process. It is now instance
  state (mirroring `ChatCompletionsTransport._include_usage`); each runtime
  owns its transport, so the memory still spans that runtime's runs without
  cross-endpoint bleed.
- **the identical-repeat nudge resets after a mutating tool** — `repeat_state`
  counted every (tool, args) occurrence for the whole run, so a model doing
  the correct read → edit → read → edit cycle on one file got "repeating the
  same call" nudges from the 4th read on (the stale-file guard even demands
  re-reads). Counters are now epoch-based: every WRITE/META dispatch bumps
  the epoch and resets all read signatures — a read after a write is a fresh
  observation. A mutating tool's *own* identical retries still count (that
  re-send is exactly the stuck loop the guard exists for), and the nudge
  text now says 连续 (consecutive).
- **mid-run context trimming escalates to dropping old exchanges** — tier 1
  (head+tail shrinking of old tool results) only shrinks tool messages, so
  a conversation over budget because of long user/assistant prose or
  protected-recent results went to the API anyway, overflowing the window.
  Tier 2 now drops complete old exchanges (one assistant turn plus its tool
  results, always as a unit, so pairing stays valid) oldest-first and
  replaces them with a single omission note. System/user messages are never
  dropped, the newest exchanges are protected, drops commit only when they
  actually reach the budget (no losing history for nothing), the note stays
  unique across passes, and a still-over-budget conversation logs a warning
  instead of silently overflowing. Dropped turns remain in sinks/records —
  only the live model context loses them.

## 0.9.14 (2026-10-02)

The store-v2 release: the JSONL store learns what multi-session hosts
(lithe-cli's workbench) need — time, tokens, conversation metadata — all
additive, all backward compatible.

- **run timestamps** — `create_run` stamps `created_at` and `finish_run`
  stamps `finished_at` (unix floats, overridable for tests). Legacy rows
  read back as `None`, never a fabricated zero.
- **token persistence** — `finish_run` accepts optional
  `prompt_tokens` / `completion_tokens` / `cached_tokens` /
  `total_tokens` and `AgentHost._close_run` forwards the run's
  `RunStats` totals, so a resumed session can reconstruct its
  cumulative usage. Unknown (legacy, or a transport that reports no
  usage) stays `None` — "unknown", not "zero".
- **conversation metadata** — `create_conversation` takes a `meta`
  dict (workspace, pinned profile/model, …) and the new
  `update_conversation_meta` merges patches append-only; the fold
  survives reopens.
- **conversation summaries** — `conversation_summaries(user_id)`
  returns one aggregated row per conversation (title, meta, run count,
  last status/task/model, updated_at, cost + token totals), newest
  activity first, falling back to file order for legacy unstamped rows.
- **`messages_for_conversation`** — the store-side join hosts used to
  hand-roll (`runs_for_conversation` → `messages_for_runs`).

## 0.9.12 (2026-10-01)

The Windows release: `run_code` works outside POSIX for the first time.

- **sandbox env keeps Windows children alive** — the secret-free child
  environment now forwards `SYSTEMROOT` (plus `SYSTEMDRIVE`, `WINDIR`,
  `COMSPEC`, `PATHEXT`, `TEMP`/`TMP` and a few more runtime names) on
  Windows. Without `SYSTEMROOT` a child Python aborts before running
  any code with `Fatal Python error: _Py_HashRandomization_Init` (hash
  seeding reaches for the CryptoAPI, which resolves through it). None
  of the forwarded names can carry secrets, so the leak guarantee is
  unchanged.
- **timeout kills work on Windows** — the kill path used
  `os.killpg`/`signal.SIGKILL`, neither of which exists there, so a
  timed-out run raised `AttributeError` instead of killing. Killing now
  branches per platform: POSIX keeps the process-group kill; Windows
  walks the process tree with `taskkill /PID <pid> /T /F`, so spawned
  grandchildren die with the child instead of surviving it.

## 0.9.11 (2026-09-30)

The todo-restraint release: planning stays available but stops firing
on ordinary questions, and persisted lists get stricter integrity.

- **`update_todos` is explicitly optional** — the tool and parameter
  descriptions now say not to call it for questions, explanations,
  single-step actions or small edits, and to consult `list_todos` and
  preserve unrelated active items before replacing an existing list.
  The "one task per distinct step, never a fixed count" guidance from
  0.9.9 is retained.
- **at most one in_progress is enforced** — `TodoStore.replace` rejects
  a list with two or more active items instead of silently accepting a
  state the tool contract forbids; failures leave the previous list
  untouched.
- **load/restore paths sanitize too** — `TodoStore(...)`, `restore()`
  and `JsonTodoStore` loads repair conflicting active statuses, drop
  malformed rows and cap the list at `max_todos` (the constructor also
  validates `max_todos` is a positive integer), so undo and hand-edited
  files can no longer reintroduce an invalid list.
- **collision-safe atomic saves** — the JSON temp file is uniquely named
  per save, so two processes writing the same scope can no longer clobber
  each other's intermediate `.tmp` file.

## 0.9.10

The line-delta release: file-mutating tools now report coding-agent
style `+N -M` line counts, so frontends can show what an edit changed
at a glance.

- **`write_file` / `edit_file` / `apply_patch` summaries carry counts** —
  e.g. `写入 a.py（+2 行，新建）`, `编辑 a.py（+3 -1 行）`, `应用 2 项（+5 -2 行）`.
  Counts come from a `difflib.SequenceMatcher` over the real before/after
  line lists (deleted files count their lines as removed; identical
  rewrites add no note).
- **`file_change` UI events carry `added` / `removed`** alongside
  `old`/`new`, so hosts and sinks can render deltas without re-diffing
  full contents. Undo contracts are unchanged.

## 0.9.9

The todo-planning fix: models kept drafting exactly three tasks no
matter the work, because nothing in the tool contract said the list
should match the actual step count.

- **`update_todos` sizes the list to the work** — the tool description
  and the `todos` array description now say explicitly: one task per
  genuinely distinct step; a two-step errand gets 2 tasks and a
  ten-step build gets 10; never pad or clip to a fixed count (e.g.
  always 3). Behavior is otherwise unchanged (replace semantics,
  `max_todos=20` ceiling, undo, persistence).

## 0.9.8

The project-workspace fix: the file-count guard measured the wrong thing
and made real project directories unwritable for the agent.

- **root cause** — `Workspace.write()` refused NEW files whenever the whole
  tree held more than `max_files` (500) entries, counting everything via
  `rglob("*")`. A project workspace holding a `venv`/`node_modules`/`.git`
  (thousands of files the agent never touches), or simply a large repo,
  therefore rejected every new-file write — and `undo`'s restore path
  (`_revert_write`/`_revert_edit` → `ws.write`) failed the same way. The
  guard's stated purpose was capping *unbounded agent growth*; the size of
  the user's pre-existing project has nothing to do with that.
- **growth guard moved to the tool layer, per-run** — `Workspace.write` /
  `write_bytes` never count the tree again (hosts, reverters, undo always
  write through). The brake now measures what it meant to: how many NEW
  files this run creates through the bundled write tools
  (`write_file`, `apply_patch` adds/move-destinations, `download_file`),
  tracked in `ctx.shared` and shared by reference with subagent contexts —
  parallel workers count against the same `max_files` budget. Overwriting
  existing files never counts.
- **dependency/VCS dirs ignored** — `venv`, `node_modules`, `.git`, `.hg`,
  `.svn`, `.tox`, `.mypy_cache`, `.ruff_cache` join the default `ignored`
  set (alongside `.venv` etc.), so listings, search, glob, and `_count()`
  no longer drown in them (a `venv`-bearing workspace previously listed
  3800+ entries straight into the model's context).
- **tests** — regression cases for the venv-bearing project workspace
  (write succeeds), the per-run cap (runaway loop refused at the budget,
  overwrites free, subagents shared), direct-I/O freedom, and undo restore
  in an over-`max_files` workspace.

## 0.9.7

The shell release: an opt-in command-execution bundle closes the gap
where hosts needed the agent to run system commands (installs, builds,
git) rather than only Python.

- **`command` bundle** — `CommandRunner` + `register_command_tools`
  register a `run_command` tool that executes a shell command in the
  host-selected workspace. Shell selection is cross-platform: `auto`
  picks bash (sh fallback) on Linux/macOS and PowerShell (cmd fallback)
  on Windows; `bash` / `sh` / `powershell` / `cmd` can be forced per
  call. Bounded by a timeout (default 120s, kernel backstop +10s) and
  head+tail output caps per stream; the whole child process group is
  killed on timeout (POSIX `killpg`, `taskkill /T /F` on Windows) so
  grandchildren cannot wedge the call. The child env is a filtered
  allow-list (PATH/locale/proxy basics) — `*_API_KEY`-style secrets
  never leak into commands.
- **classification** — `run_command` is WRITE-category: invisible in
  read-only modes and serialized with other writes. Its tool description
  states plainly that commands run with the host user's permissions, are
  not sandboxed, and cannot be undone — enabling it is a host trust
  decision, never a default.
- **tests** — 10 new cases in `tests/test_lithe_command_bundle.py`:
  stdout/exit-code capture, timeout group-kill, head+tail truncation,
  stdin, empty-command refusal, WRITE classification + anchored-mode
  invisibility, env secret filtering, and Windows argv selection
  (PowerShell pick, cmd fallback) verified without needing Windows.

## 0.9.6

- **`SubagentEngine(capture_actions=False)`** — hosts whose tools log their
  own domain actions (custom undo kinds a generic `file_change` capture
  cannot know — e.g. an app-wide `chapter_create` / `guidance` vocabulary)
  could not stop the subagent run's StoreSink from ALSO capturing the
  `file_change` ui into a second action row, duplicating every delegated
  mutation. The new flag mirrors `AgentHost(capture_actions=False)` and is
  forwarded to the engine's internal StoreSink; message recording is
  unaffected.

## 0.9.5

Docs-and-rename release: the beta→lithe sweep is finished and the README is
rewritten as a proper landing page.

- **rename leftovers fixed** — README and this changelog still told hosts to
  set `BETA_API_KEY` / `BETA_BASE_URL` / `BETA_MODEL` for
  `examples/live_host.py`, which actually reads `LITHE_*`; following the docs
  failed the example's preflight check. (The `Development Status :: 4 - Beta`
  classifier is a maturity level, not the old name, and stays.)
- **README rewritten** — the per-module changelog-style walls of prose are
  replaced by a structured overview: pitch, highlights, install, quickstart,
  an architecture table per core module and per bundle, a safety-defaults
  section (path sandboxing, SSRF guard, secret hygiene, write serialization,
  run budgets), the storage model, and examples. The when/why of each change
  keeps living in this file, as before.
- packaging metadata (name, description, license) already read `lithe`;
  no code changes in this release.

## 0.9.4

- **`reasoning_scope`** — hosts choose which assistant turns replay their
  reasoning items: `"loop"` (default, previous behavior: active tool loop
  only) or `"conversation"` (every turn — cross-turn chain continuity for
  quality-over-cost policies; the kernel still never compresses reasoning).
  `LLMConfig` validates the value; both transport `complete` signatures carry
  it through.
- **400-degradation cascade** — a gateway 400 now degrades in two steps
  before failing: drop the `include` parameter (remembered process-wide),
  then drop reasoning *input* items for that call (e.g. items minted by
  another model after a host-side switch). Applies to the streamed path too,
  running only while nothing has been delivered; deltas still stream through
  unbuffered.
- **token-calibrated trim budget** — `AgentRuntime(context_token_threshold=
  0.8)` (default): when the host declared `LLMConfig.context_window`, the
  mid-run char budget derives from the real token window — `window ×
  threshold × chars_per_token`, with the ratio calibrated from each call's
  measured `prompt_tokens` (conservative 2.0 default before the first
  measurement). This supersedes the plain 400k-char `context_budget`, fixing
  the chars-vs-tokens unit mismatch; without a declared window the classic
  char budget applies unchanged.

## 0.9.3

- **reasoning pass-back within the tool loop** — reasoning models (Responses
  protocol) return their chain-of-thought as encrypted `reasoning` output
  items; multi-step tool loops must pass them back or the model re-derives
  its plan every step. `ResponsesTransport` now (a) requests them via
  `include: ["reasoning.encrypted_content"]` (a gateway 400 that looks like
  an `include` rejection is retried once without it, remembered
  process-wide), (b) captures them in `_parse_output` (unified result gains
  a `reasoning` field), and (c) re-emits stored items from `messages` into
  `input` ahead of that turn's `function_call` items — scoped to the active
  loop (assistant turns after the last user message), so reasoning from
  previous turns / a previous model is dropped automatically once a new user
  message arrives. `LLMConfig(reasoning_replay=False)` is the escape hatch
  for gateways that reject reasoning input items.
- The runtime attaches captured items to the assistant message
  (`_normalize_assistant` keeps a `reasoning` key, opaque and never trimmed —
  dropping one orphans its function_call pairing), records them on the
  persistence channel (`on_record` rows carry `reasoning` when present),
  emits a display-only `reasoning` event carrying the human-readable summary
  digest, and `replay_messages` rehydrates them from stored rows (JSON string
  or list) with strict type filtering. `run_timeline` surfaces the digest too.
- `norm_usage` also lifts `output_tokens_details.reasoning_tokens` to a
  top-level `reasoning_tokens`; `RunStats` accumulates it and `usage` events
  carry the per-call value.
- chat-completions flavor (`reasoning_content` / `<think>`) is deliberately
  NOT replayed — per-turn state by vendor contract; `include_reasoning` is a
  no-op on `ChatCompletionsTransport`.

## 0.9.2

- **usage: cached-token accounting** — `norm_usage` now lifts cached input
  tokens to a top-level `cached_tokens` from either vendor detail shape
  (`prompt_tokens_details.cached_tokens` on chat-completions,
  `input_tokens_details.cached_tokens` on Responses), `RunStats` accumulates
  them across calls, and the per-step `usage` event carries the per-call
  value. Cached tokens are a *subset* of `prompt_tokens` (not additive), so
  hosts can show "输入 X（缓存 Y）· 输出 Z" without double counting.

## 0.9.1

- **sandbox: optional `mount_proc` (default True)** — Docker containers commonly
  forbid mounting a fresh procfs even with seccomp/apparmor unconfined
  (`mount("proc")` → EPERM) while pid/mount/user namespaces work fine, so a
  host running inside such a container now constructs
  `CodeRunner(..., mount_proc=False)` instead of losing the sandbox entirely.
  Ordinary compute code (numpy/pandas parsing, plotting) doesn't need /proc;
  multiprocessing/psutil-dependent code does.

## 0.9.0

New **download bundle** — the controlled ingress the network-isolated sandbox
deliberately lacked. `register_download_tools(registry, workspace_for, *, max_bytes,
timeout, max_redirects)` registers `download_file(url, path?)`, streaming one
HTTP(S) resource into the same `Workspace` the file/code tools use, closing the
"search → download → read/parse" loop without ever handing the model a shell:

- **SSRF guard**: http/https only; redirects followed manually with *every hop*
  re-validated; all resolved addresses of every hop must be globally routable
  (`ipaddress.is_global` rejects loopback/private/link-local/CGN/reserved/
  multicast — cloud metadata included). Checking all A/AAAA records up front
  narrows DNS rebinding to the TTL window (documented, not eliminated; an
  egress proxy decides its own destinations).
- **size cap**: `Content-Length` pre-check plus a streaming accumulation
  cutoff — a lying header gets cut mid-stream and the partial `.part` file
  is removed; downloads land atomically (`.part` → rename).
- **no overwrites**: an existing target is a failed result telling the model
  to pick another name, so the tool mutates nothing undoable (no reverter).
- **defaults**: `max_bytes` 64MB, total-time budget 120s (kernel `ToolSpec`
  timeout as backstop), max 5 redirects; default landing path
  `downloads/<basename>` with a Content-Type→extension fallback.
- WRITE-classified like the other workspace-mutating tools (serialized,
  excluded from read-only modes).

## 0.8.0

Kernel robustness (P2 round), subagent/store/host integrity, tool-bundle
hardening (MCP env allow-list, pagination, credential-safe logs), packaging
fixes for the 0.7.0 PyPI page (runnable README quickstart, LICENSE file).
Behavior change: `run_code`/`run_file` are WRITE-classified (they can mutate
the sandboxed workspace).

### Kernel robustness (P2 round)

- **tool_call ids are synthesized at one point**: a non-streamed gateway that
  omits `id` previously produced `tool_call_id: null` on the paired result
  (a 400 on the next request), and the streaming assembler minted
  per-response `call_0`-style ids that collide across steps. The streamed
  side now leaves ids `None` and `_normalize_assistant` synthesizes
  collision-free ids (`call_` + uuid fragment) in place, so messages,
  records and events all agree.
- **replay window never starts with an orphan tool message**: a tool row
  whose calling assistant turn fell outside the host's window is dropped
  (its call id was never emitted in-window) instead of being sent as a
  first message the chat API rejects.
- **empty model responses are retried once and reported honestly**: a
  completely empty response (no text, no tool calls, not truncated) gets one
  retry; if it stays empty the run ends with `status="empty_response"` and
  an error event instead of "successfully" finishing with empty text.
- **synthetic run endings are recorded**: the max-step / budget / wrap-up
  fallback texts now land in `messages` and in the record channel (like any
  assistant turn), so sinks and the next run's replay see why the run ended
  — previously they were display-only.
- **`to_sse` never crashes on non-JSON values** (`default=str`): a
  `datetime` (or Path, or set) inside a tool's `ui` payload serializes
  instead of raising TypeError out of the host's SSE layer.
- **optional runtime run envelope**: `AgentRuntime(envelope=True)` emits
  `run_start`/`done` itself for hosts that drive the runtime directly (off
  by default so `AgentHost` hosts never see duplicates).
- **injectable HTTP client**: `AgentRuntime(http_client=...)` /
  `AgentHost(http_client=...)` reuse one host-owned `httpx.AsyncClient`
  across runs (never closed by the runtime) — connection pooling, limits,
  proxy/verify/redirect config for long-lived service hosts; the default
  per-run client is unchanged. Subagent runtimes forward the host's client.
- **inner generators are aclosed deterministically**: the runtime closes its
  step generator and transport streams via `contextlib.aclosing`, the host
  closes the runtime generator, and `SubagentEngine.run` closes the
  sub-runtime generator — a disconnecting consumer releases the HTTP client
  and streams immediately instead of waiting for GC finalizers.
- **`dispatch`/`validate_args` reject non-object args as failed tool
  results**: a JSON string parsing to a number/array (or any junk value)
  previously raised a bare `TypeError` from `validate_args` — outside the
  handler try — when `dispatch` is called as a public API.
- **`run_timeline` no longer sniffs error prefixes**: a tool row without
  `meta` reports `ok=None` (unknown) instead of probing the content for the
  Chinese error-message prefix, decoupling replay from a display string;
  unknown-ok legacy rows still rebuild their side-effects.

### Subagents / orchestration

- **`list_actions(subagent=...)`**: the RunStore protocol (and JsonlRunStore)
  gained a subagent filter applied during the fold, so the engine's
  per-delegation snapshots skip other rows' blob rehydration — a long
  many-delegation run no longer pays O(N²) reads over `actions.jsonl`.
- **`delegate_parallel` rejects duplicate agents in one batch**: two parallel
  tasks on the same agent share the subagent tag, so each would claim the
  other's actions in its "new since snapshot" set.
- **`make_delegate_tool(engine, timeout=...)`** (and `register_delegate_tools`)
  wire a `ToolSpec.timeout` onto delegation: a hung subagent tool can no
  longer hold the orchestrator's whole step forever.
- **`SubagentEngine.roster` is read-only** (a property): the delegate schema
  enum freezes over the roster at registration time, so reassigning it
  afterwards left "unknown subagent" shadows; build a new engine instead.
- **`_thin_event` caps what it forwards**: `tool_call` args (JSON-capped at
  500 chars) and `tool_result` summary/error join assistant text at the 300
  -char cap — a 50KB `write_file` payload no longer rides the progress
  callback that exists to be thin.

### Store / host integrity

- **`undo_run` surfaces status-mark failures**: a reversion that succeeded
  but whose `set_action_status("reverted")` failed (store IO error) now
  appends to `report.errors` and flips `ok=False` instead of being swallowed
  — an unmarked row re-runs its reverter on the next undo, and a
  non-idempotent reverter would damage twice.
- **`JsonlRunStore`: torn lines are loud, writes can fsync**: unparseable
  lines log a warning and count in `dropped_lines` (a torn line can be an
  undo-able action going missing); `fsync=True` flushes each append,
  matching the crash-safe claim.
- **todos survive corrupt files and crash mid-save**: `JsonTodoStore`
  sanitizes items on load (bad status / missing content rows are dropped
  instead of crashing `to_block` — which renders into every run's system
  prompt), catches OS/decode errors, and saves atomically (tmp +
  `os.replace`); `TodoStore.to_block` is defensive about malformed items.
- **`DictToolAdapter` warns on handler-less specs and accepts `reverters=`**:
  a typo'd handler name no longer silently drops the tool, and dict-tool
  hosts can wire their own action kinds into `undo_run`'s default map.

### Tool bundles

- **MCP: `tools/list` pagination followed** (`nextCursor`, page-capped at
  64) — paginated servers no longer silently lose half their tools.
- **MCP: stdout non-object JSON lines are ignored** instead of crashing the
  reader loop with an `AttributeError` that took the whole session down.
- **MCP: stderr tail is bounded** (`deque(maxlen=64)`) — a chatty server no
  longer grows an unbounded list for the process lifetime.
- **MCP: the timeout path's `notifications/cancelled` is bounded (1s)** — a
  server that stopped reading its stdin has a full pipe, and an unbounded
  drain hung the timeout path it was trying to escape.
- **MCP: spawned servers get a safe env allow-list** (PATH/locale/HOME/
  TMPDIR + the configured `env`), never all of `os.environ` with its
  secrets; `inherit_env=True` restores the legacy full inheritance,
  `inherit_env=False` forwards only `env`.
- **MCP: logs don't leak credentials**: connected-server logs print
  scheme://host only, and `parse_servers` errors name the offending key and
  type instead of embedding the raw spec (which can carry keys in URLs).
- **`edit_file` fuzzy path aligns trailing blanks**: a phantom trailing
  newline in `old_text` now drops its counterpart in `new_text` (mirroring
  `apply_patch`), so each fuzzy hit no longer inserts an extra blank line.
- **`apply_patch`: `*** End of File` chunks run the tail-anchored ladder at
  full strength before any forward match** — a whitespace-mismatched tail
  beats an exact look-alike earlier in the file instead of silently editing
  the wrong site (the forward fallback for non-tail patterns is kept,
  matching the codex scenario suite); two same-position pure insertions in
  one section keep document order (splices tie-break on chunk sequence —
  back-to-front application reversed them before).
- **images: stat before reading, bounded probe window, off-loop reads**:
  `image_info` reads at most a 256KB header window (constant memory for
  huge files), `analyze_image` refuses oversize files by stat instead of
  loading them first, both read off the event loop, and `detail="auto"`
  shares a cache key with an omitted detail (the API treats them
  identically — no double billing for the same question asked both ways).
- **`search_files` can't hang the loop**: lines longer than 10k chars are
  skipped (catastrophic backtracking is exponential in the subject), the
  scan carries a 10s wall budget with an honest partial-result notice, the
  handler yields to the event loop so its 30s `ToolSpec.timeout` can
  actually fire.
- **skills: failed remote refreshes clean up and stay quiet**: a failed
  refresh removes its `.staging` dir, keeps the previous cache
  authoritative (the new index signature commits only after the swap) and
  logs at debug; `_ensure_remote` no longer `pass`es in silence.
- **`Workspace.list(dirs=...)` goes through `safe_path`**: an escaping
  `dirs` entry raises the guard's clean error instead of walking host
  paths.
- **`run_code`/`run_file` descriptions state their side effects are not
  undoable** (no `file_change` events → no undo records; durable edits
  belong to the write tools).

### Facade / packaging

- **README quickstart is runnable again**: the sketch wrapped its root in a
  `Workspace` (the API takes `workspace_for(ctx) -> Workspace`, not a str)
  and imported `AgentContext` — both shipped broken on the 0.7.0 PyPI page.
- **LICENSE file added** (MIT, as the README always claimed) plus the
  `license` field and classifier in pyproject.
- **placeholder project URLs removed** (they pointed at a non-existent
  github org); restore them when the repository exists.
- **`AgentHost(capture_actions=False)`** reaches the StoreSink opt-out that
  previously required hand-building the runtime — `examples/minimal_host.py`
  uses it to stop its own ActionSink from double-capturing.
- **`lithe.skills` alias emits a `DeprecationWarning`** on import.
- **`examples/live_host.py` has no default endpoint/model** — it requires
  `LITHE_*` env vars instead of silently hitting a third-party URL.
- **CI**: Python 3.13 leg added; the offline example runs as a CI step.
- CHANGELOG fix: the stale-file guard's revision map lives in `ctx.shared`
  (the 0.7.0 entry said `ctx.extra`).

- **`tool_choice` never travels without `tools`**: both transports omit the
  field when the request carries no tools list — OpenAI-compatible endpoints
  reject the combination with a 400, which broke zero-tool hosts on their
  first call and the max-steps wrap-up (`tool_choice="none"`) exactly when
  it triggered.
- **workspace walks never follow symlinks** (`walk()` / `list_files` /
  `search_files` / `glob_files`): model-executed code (`run_code` binds the
  workspace read-write) could plant a symlink to a host file and read it
  back through the walk family, bypassing `safe_path`. Symlinks now list as
  an opaque `symlink` type instead of being followed.
- **zero-configuration `undo_run` actually reverts**: `ToolRegistry.register`
  gained `revert_kind` (the `Action.kind` a reverter serves, defaulting to
  the tool name), and the bundled tools register the exact kinds their
  stored actions use (`file_write` / `file_edit` / `file_delete` /
  `todo_replace`). The default reverter map therefore lines up with the rows
  a `StoreSink` writes — previously the fallback was keyed by tool name and
  silently reverted nothing while reporting `ok=True`. A loud warning now
  fires when no loaded action kind matches the reverter map.
- **`BlobStore.load` validates refs**: a blob ref must be
  `sha256:` + 64 hex chars; forged refs (e.g. a tool-supplied
  `old_value` of `blob:sha256:../../.ssh/id_rsa`) raise instead of reading
  arbitrary host files on rehydrate, and literal look-alike strings surface
  verbatim rather than crashing the read.
- **MCP session (re)spawns are serialized**: `revive()` and
  `_sync_registry()` share a spawn lock with an in-lock liveness re-check —
  two parallel dispatches to a dead server (READ-classified MCP tools run
  concurrently) no longer each start a subprocess and leak the loser's
  process and reader tasks.
- **malformed tool_calls and dirty usage can't kill a run**: a tool_call
  whose `function` dict lacks a usable `name` is answered as a failed tool
  result (the id still gets its tool message) instead of raising KeyError
  out of the generator with no ERROR event; non-integer usage values from
  custom transports degrade to zero instead of crashing the loop.
- **pre-runtime host failures funnel into the error envelope**: a crashing
  `build_system_prompt`, store IO error, or multimodal (list) history
  content now yields an `error` event and closes the run `failed`, instead
  of escaping the generator and stranding the run at `running` forever.
- **`JsonlRunStore.create_run` rejects duplicate run ids** (they corrupted
  the fold — chimera `StoredRun`, doubled listings, and cross-user
  `run_final` overwrites); legacy files with duplicate headers list once.
- **subagent spend folds into the parent run's accounting**: each
  delegation's cost/tokens accumulate in the run's shared state, and the
  host `done` event, stats dict and store row report the totals plus a
  `subagent_*` breakdown — a multi-delegation run no longer reports only
  the orchestrator's own spend.
- **sandbox timeouts kill the process group and reap with a deadline**:
  executions start in their own session; on timeout the whole group is
  SIGKILLed (a `Popen`-spawned grandchild holding the stdout pipe can no
  longer drag the tool far past its timeout), the post-kill drain is
  bounded at 5s, and `run_code`/`run_file` carry a kernel-level
  `ToolSpec.timeout` backstop.
- **patch chunks treat `" "` as a blank context line**: only a truly empty
  line ends a chunk — a blank context line inside an Update chunk used to
  either fail parsing or silently truncate the chunk so the fuzzy ladder
  could anchor it at the wrong site.
- **Responses-path fatal 4xx fail fast** (matching the chat path): 401/400
  class errors are not retried through the attempts budget, in both the
  plain and streaming variants; the chat `stream_options` adaptive
  downgrade now triggers only on HTTP 400 (not any 4xx) and replays once
  instead of under a fresh retry budget.
- **truncated generations are marked, not silent** (`finish_reason`
  passthrough): transports now surface `finish_reason` in the unified result
  (chat-completions natively; the Responses API's
  `status="incomplete"` + `incomplete_details.reason="max_output_tokens"`
  maps to `"length"`). When a generation was cut off by the token cap the
  runtime appends a visible truncation notice to the final text, reports
  `finish_reason` on the per-call `usage` event, and — for a tool_call whose
  arguments JSON was cut mid-string — returns "arguments truncated by
  max_tokens, re-issue the call" instead of a bare "invalid JSON" error that
  invited a byte-identical retry.
- **Responses-transport 429 handling aligned with the chat path**: it now
  retries whenever attempts remain (previously `sleep_429=0` meant no retry
  at all) and honors the server's `Retry-After` header (seconds or
  HTTP-date) over the `sleep_429` base, in both the plain and streaming
  variants.
- **`AgentContext.shared`: per-run, cross-context state.** A new field on
  the kernel context, shared *by reference* with derived subagent contexts
  (as opposed to `extra`, host data copied per context). Two consumers
  moved onto it: the workspace stale-file guard's revision map (fixing
  parallel subagents clobbering a file the orchestrator/another subagent
  read — the guard now spans the whole run) and the run's cancellation
  handle (see next item). It is runtime-internal identity, not data: not
  part of the mapping surface, does not round-trip through `to_dict`.
- **cancellation propagates into subagents**: `AgentRuntime.run` stashes
  its `stop` handle in `ctx.shared["_runtime_stop"]`; `SubagentEngine.run`
  forwards it to the sub-runtime, so cancelling the orchestrating run ends
  an in-flight subagent between its model calls / tool dispatches instead
  of letting it run (and spend) to completion. Cancelled / budget-cut
  delegations report `ok=False` with a distinct summary header, and
  `cancelled` events now flow through the `subagent_progress` heartbeat.
- **subagent action high-water is id-membership based**: the "new since this
  delegation" snapshot compared action ids numerically, assuming the
  protocol's opaque/host-assigned ids were ints — a store using string ids
  got lexicographic comparison (silent miscounts). The snapshot is now a
  set of ids; membership is the only contract.
- **`run_code` / `run_file` re-classified as WRITE tools** (were READ):
  executing model-written code can mutate the sandboxed workspace, so the
  old classification let them run in read-only agent modes and in parallel
  with other tool calls — a write race the runtime's grouping exists to
  prevent, and a mode escape for read-only hosts. Behavior change: code
  execution is invisible in `anchored` mode and serialized against other
  writes.

- **runtime: `tool_call` events now precede execution.** Previously every
  `tool_call` display event was emitted only after the whole step's tools had
  finished (they were gathered, then announced) — a slow tool left the
  frontend blind to what was pending. The runtime now announces all of the
  step's `tool_call` events before dispatching anything; `tool_result`
  events, records, and message appends still follow in model order, so turn
  reconstruction and persistence are unchanged.
- **runtime: cancellation aborts an in-flight model stream.** `stop` was only
  checked before each model call; a cancellation arriving mid-generation
  still paid for the entire response. The streaming loop now checks `stop`
  between deltas and closes the transport stream explicitly (dropping the
  underlying HTTP response); the run ends with the usual `cancelled` event
  and no assistant turn is recorded, so memory replay has nothing dangling.
- **runtime: run budgets `max_cost` / `max_total_tokens`.** A runaway loop
  previously burned money until the step cap. Crossing either budget after a
  model call now cuts the run with `status="budget_exceeded"`: the step's
  tool calls are not executed and no further model calls are made; the run
  ends with the model's own text or a budget notice. A host seeding `stats`
  with prior-conversation totals budgets across runs (the pre-call guard
  blocks the very first call). A model that finishes naturally on the
  crossing step still reports `status="done"`. `AgentHost` forwards both
  knobs; subagent runs apply them per delegation.
- **runtime: identical-repeat guard `repeat_call_limit` (default 3).** A
  stuck model reissuing the exact same (tool, args) call — the classic
  "didn't understand the error, retry harder" loop — now gets an inline
  nudge appended to that tool's result ("this is call #N with identical
  arguments; change the args or the approach"), feeding self-correction
  without touching display events. `repeat_call_limit=None` disables.

- **Undo chain completed — StoreSink captures mutation events into stored
  actions**: `StoreSink.on_event` (previously a no-op) now maps the
  undo-bearing UI events tools emit into `store.log_action` rows —
  `file_change` → `file_write` / `file_edit` / `file_delete` (covering
  `write_file`, `edit_file` and all of `apply_patch`'s event shapes) and
  `todo_change` → `todo_replace`. This was the missing middle of the
  persisted-undo chain: tools emit the events and `undo_run` reads
  `store.list_actions`, but nothing connected them, so a default assembly
  could never undo across sessions. Now it does with zero host code —
  `AgentHost.run` attaches the sink, the runtime forwards each ui event, rows
  carry the emitting context's `subagent` tag (so subagent mutations revert
  with the orchestrator's run), and large old/new values spill to blobs per
  the store's own policy (8KB default, rehydrated transparently on read).
  A `file_change` event without a recognized `action` is skipped instead of
  writing a junk `file_None` row; `StoreSink(store, capture_actions=False)`
  opts out for hosts that persist actions themselves.
- **`lithe.bundles.patch`**: `apply_patch` — a line-oriented multi-file
  patch tool speaking the OpenAI Codex `*** Begin Patch` envelope (Add /
  Update (+ `*** Move to:`) / Delete File sections, `@@` chunks of context /
  `-` / `+` lines, `*** End of File` tail anchoring). Chunk location runs a
  four-pass fuzzy ladder (exact → ignore trailing whitespace → ignore
  leading/trailing → fold typographic Unicode punctuation), so a model's
  near-miss whitespace or smart-quote output still lands. Application is
  all-or-nothing: hunks are resolved and derived hunk-over-hunk against an
  in-memory overlay (a later section of the same file sees an earlier
  section's effect; a patch may create a file and then edit it) before the
  disk is touched once per path — a bad hunk leaves the workspace untouched.
  Emits the same `file_change` UI events as `write_file`/`edit_file` and
  adds one undo kind, `file_delete` (reverters from
  `register_apply_patch_tool` merge with `register_file_tools`' map); a move
  emits one write event for the destination plus one delete event for the
  source. Parsing is strict — an unrecognized non-blank line is an error, not
  a silent skip — with blank separator lines the one tolerated deviation.
  Patches wrapped in a `cat <<'EOF'` heredoc are unwrapped automatically.
  Design references: opencode's `patch/index.ts` (MIT) and OpenAI's
  `codex-rs/apply-patch` (Apache-2.0); scenario coverage ported from the
  latter's test suite.
- **workspace P0 reliability round**: `read_file` now prefixes every line
  with its 1-based number (`42: ...`, full reads and offset/limit windows
  alike) — the coordinate system models build unique `edit_file` old_text
  spans and `apply_patch` `@@` contexts from. `edit_file` rejects
  `old_text == new_text` (was a silent no-op write) and, when the exact
  substring match finds nothing, falls back to a whole-line fuzzy match via
  the shared `_textmatch` ladder (trailing whitespace / indentation /
  typographic punctuation tolerated, `N: ` prefixes copied from numbered
  read output stripped; multi-hit ambiguity and `replace_all` behave exactly
  like the exact path). All write tools (`write_file`/`edit_file`/
  `apply_patch`) gain an optimistic-concurrency guard: `read_file` records a
  per-run `(mtime_ns, size)` snapshot in `ctx.shared`, and a write to a path
  whose stat no longer matches its last-read snapshot is refused with
  "re-read the file" instead of silently clobbering an external change;
  successful writes refresh the snapshot so chained write→edit flows never
  false-alarm. The fuzzy comparator ladder lives in
  `lithe.bundles._textmatch`, shared by `apply_patch` seeking and
  `edit_file`'s fallback.

## 0.7.0

New optional `images` bundle (tool-tier image perception, zero kernel
changes) + robustness fixes (P0 round): run lifecycle under consumer
disconnects, history reconciliation, event-loop hygiene, parallel-delegation
isolation.

- **`lithe.bundles.images`**: `image_info` — a stdlib-only
  PNG/JPEG/GIF/BMP/WEBP header probe (dimensions, dpi where the container
  carries it, color type) that answers deterministic questions with no model
  call — and `analyze_image`, a single-shot VLM request (OpenAI `image_url`
  data-URL content block + question) whose text answer is all the main
  conversation ever sees; results memoized per (file hash, question, detail)
  in-process. Deliberately not a subagent: one `chat_completion` round-trip
  instead of a full ReAct runtime. The perception model is whatever
  `LLMConfig` the host passes to `register_image_tools` — the main-loop
  config reuses the main model; a dedicated config routes vision to another
  endpoint; omitting it registers only the deterministic probe.
- **`AgentHost.run` closes abandoned runs**: a consumer that stops iterating
  mid-stream (disconnecting SSE client / cancelled task — `CancelledError` /
  `GeneratorExit`, both `BaseException`) previously bypassed the
  `except Exception` funnel, leaving the run `running` in the store forever.
  It is now closed with `status="abandoned"` (store + host `stats` dict)
  before the cancellation re-raises; a disconnect at the final `done` yield
  no longer rewrites an already-recorded terminal status.
- **`assemble_messages` reconciles orphan tool calls** (two-sided, like
  `replay_messages`): an assistant `tool_call` with no matching tool result —
  e.g. a run cancelled between the model's call and its execution — and a
  tool result whose call is gone are both dropped, so a cancelled turn can no
  longer poison the next request with an API-rejected payload. Legacy JSON
  string `tool_calls` in history rows are parsed first.
- **`load_skill` never blocks the event loop**: `register_skill_tool`'s
  handler offloads library calls (`index_text`/`resolve`/`load`) to a worker
  thread via `asyncio.to_thread` — a `SkillPackages` over `RemoteSkillSource`
  does sync network + filesystem refresh work that previously froze every
  concurrent agent run in the process for up to `(1+N) × timeout`.
  `RemoteSkillSource` TTL now uses `time.monotonic()` (immune to wall-clock
  adjustments); hosts calling the library directly (prompt builders) should
  offload the same way (documented).
- **`delegate_parallel` isolates crashed delegates**: `gather(...,
  return_exceptions=True)` — a delegate that raises a real exception (store
  failure, bug) is reported as that agent's failure block instead of
  aborting the whole step and leaving sibling subagents running as unawaited
  orphans.

## 0.6.0

Orchestration & undo depth, skills relocated, polish. **Breaking:**
`UndoEngine.undo` and `host.undo_run` are now `async` (awaiting async
reverters), and `SkillPackages`/`RemoteSkillSource` are exported from
`lithe.bundles` instead of the `lithe` root (core stays zero-I/O;
`import lithe.skills` still works as a deprecated alias).

### Subagents
- **Parallel delegation**: `delegate_parallel` tool (via `register_delegate_tools`
  or `make_parallel_delegate_tool`) fans independent tasks out to several
  subagents concurrently (`max_parallel` semaphore, `max_batch` cap); one
  failing subagent doesn't abort the others — per-agent blocks + overall ok.
- **Live progress**: `SubagentEngine(on_subagent_event=...)` forwards thin,
  tagged `subagent_progress` events (step/tool/assistant/error, text capped)
  to a host push channel; without it subagent events stay recorded-only.
- `SubagentSpec(transport=...)` routes a subagent to a different endpoint or
  wire protocol.

### Undo
- Reverters may be sync **or** async; `UndoEngine.undo` awaits whatever the
  reverter returns (`undo_run` is `async` now).

### Skills
- `SkillPackages` / `RemoteSkillSource` moved into `lithe.bundles.skills`
  (merged with `SkillLibrary`, shared frontmatter/description helpers);
  `import lithe` no longer pulls any bundle.

### Workspace / runtime polish
- `read_file` gained `offset`/`limit` line-window reads (paginate long files
  instead of head-only truncation).
- Context-fullness accounting is incremental (running char total maintained
  across steps; `_trim_context` returns the post-trim size) — no per-step
  rescan of the whole conversation.

## 0.5.0

Kernel correctness, controllability, observability and packaging — everything
since 0.4.6.

### Core runtime
- **Cancellation**: `AgentRuntime.run(..., stop=Event|callable)` → `cancelled`
  event, `status="cancelled"`; `AgentHost.run` forwards `stop=`.
- **Streaming**: `LLMConfig(stream=True)` emits `assistant_delta` events while
  the model generates (chat-completions and Responses transports; unsupported
  transports fall back silently). The full `assistant` event still follows.
- **Tool argument validation feedback**: malformed `arguments` JSON and schema
  violations (missing required / wrong declared types) come back to the model
  as failed tool results instead of executing with empty/wrong args.
  `ToolSpec(validate=False)` opts out.
- **Tool execution policy**: model order preserved; consecutive READ tools run
  in parallel, every WRITE/META tool runs alone (no write races);
  `ToolSpec(timeout=...)` cancels hung calls.
- **Max-step wrap-up**: the last step of a multi-step budget is a forced
  toolless call (`tool_choice="none"`) producing a real summary;
  `status="max_steps"` marks truncation honestly.
- **Mid-run context budget**: `context_budget` (default 400k chars) shrinks
  old tool results head+tail so long runs don't blow the context window;
  `None` disables.
- **Sink error isolation**: broken sinks log instead of killing the run;
  `strict_records=True` makes record failures fatal.
- **Usage / context observability**: per-call `usage` events
  (prompt/completion/total tokens, cost, `context_tokens`, `context_chars`,
  `context_window`, `context_percent` via `LLMConfig(context_window=...)`);
  `RunStats` and the host `done` event carry the cumulative breakdown.
  Transports normalize usage across chat-completions and Responses shapes.
- **LLMConfig**: `temperature` / `max_tokens` forwarded on every call;
  `SubagentEngine` inherits all policy fields via `dataclasses.replace`.

### LLM client
- Retry classification: fatal 4xx fail after one request (fallback still
  honored); 429 respects `Retry-After` (seconds or HTTP-date); malformed 200s
  stay retryable. Streaming follows the same policy.

### Tools & modes
- `ToolRegistry.unregister(name)`; `registry.add_middleware(...)` for audit /
  quota / human-in-the-loop confirmation of write tools.
- `register_mode(name, categories)` for host-defined modes; unknown modes now
  raise `ValueError` instead of silently degrading to read-only.

### Bundles
- `workspace`: new `search_files` (regex grep with dir/glob filters) and
  `glob_files` tools; `edit_file` rejects ambiguous `old_text` with line
  hints and supports explicit `replace_all`; edits return a compact diff.
- `sandbox`: stdout/stderr truncation keeps head+tail so tracebacks stay
  visible.
- `mcp`: JSON-RPC id-space collision fixed (server-initiated requests are
  answered with method-not-found, never matched against pending futures);
  dead sessions lazily self-heal on the next tool call (`MCPManager.revive`).
- `host`: `undo_run(..., extra=...)` seeds the reverters' context;
  `AgentHost(sinks=[...])` attaches extra EventSinks (metrics, action capture,
  frontend fan-out) that observe the full run lifecycle including
  `run_start`/`done`.
- `store` (JsonlRunStore): id counters are in-memory (no per-append rescan);
  action values larger than `spill_threshold` (default 8KB) externalize to
  content-addressed blobs and rehydrate transparently on read.

### Packaging
- `py.typed` (PEP 561); version single-sourced from `lithe.__version__`
  (`import` it, or read `lithe.__version__`); ruff target py310 with
  B/UP/ASYNC rules; CHANGELOG, CI workflow and a runnable example.

## 0.4.x

Initial extraction rounds: storage-free kernel (runtime/llm/tools/actions/
memory/events/context/modes/transports) + optional bundles (host, store,
subagents, admin, workspace, sandbox, skills, mcp, todos).
