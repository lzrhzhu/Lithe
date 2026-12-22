"""Runtime configuration and accounting types: :class:`LLMConfig` and
:class:`RunStats`.

``LLMConfig`` is the host-declared endpoint + policy for every model call
(the same object drives the main loop and the perception calls the
images/documents bundles make); ``RunStats`` is the mutable per-run
accounting the host reads to build its ``done`` event. Pure data — no I/O,
no loop machinery (that is :mod:`lithe.runtime.loop`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from lithe.transports import LLMTransport


@dataclass
class LLMConfig:
    """Endpoint + retry policy for the runtime's model calls.

    ``transport`` selects the wire protocol: ``"chat"`` (OpenAI
    chat-completions, default), ``"responses"`` (OpenAI Responses API) or
    ``"messages"`` (Anthropic Messages API). A host may also pass a custom
    :class:`~lithe.transports.LLMTransport`
    instance. ``stream=True`` asks a streaming-capable transport for token
    deltas (the runtime then emits ``assistant_delta`` events ahead of the
    final ``assistant`` one; unsupported transports fall back silently).
    ``context_window`` is the model's token window (host knowledge — the
    kernel cannot know it); when set, usage events and :class:`RunStats`
    report ``context_percent`` so a frontend can show how full the
    conversation is. ``temperature`` / ``max_tokens`` are plain sampling
    parameters forwarded on every model call (``None`` leaves them unset).
    ``reasoning_replay`` (default True) asks a reasoning-capable transport to
    pass reasoning items back (Responses / Messages protocols, and a vendor
    frontend whose endpoint reads a chain back); set False
    for gateways that reject reasoning input items. ``reasoning_scope`` selects which turns
    replay their reasoning: ``"loop"`` (default) scopes pass-back to the
    active tool loop (vendor's cost guidance — dropped once a new user
    message arrives); ``"conversation"`` replays every turn's reasoning,
    giving cross-turn chain continuity for hosts that prefer quality over
    token cost (the kernel never compresses reasoning either way; a host
    decides when to compact).

    ``extra_body`` carries vendor request fields the kernel does not model
    (``top_p``, ``seed``, ``stop``, ``response_format``,
    ``enable_thinking``, ``reasoning`` effort, ...) into the JSON payload of
    every call, both transports; internally computed keys (``tools``,
    ``tool_choice``, ``max_tokens`` ...) win on collision — those knobs have
    first-class members here. ``default_headers`` merges over the bearer /
    JSON content-type headers (OpenRouter's ``HTTP-Referer`` /
    ``X-Title``, ``OpenAI-Organization``, ...) and over the kernel's own
    ``User-Agent`` (``lithe/<version>``, :func:`lithe.wire.user_agent`): a
    host that wants its model requests to introduce themselves puts its own
    there. Values in both must be JSON-serializable / header-safe.

    ``pricing`` is a host-declared per-1M-token price table,
    ``{"prompt": float, "completion": float, "cached_prompt": float?,
    "cache_write_prompt": float?}``, used to compute call cost when the
    gateway reports none (OpenAI's API and many gateways never send
    ``usage.cost`` — without a table the ``max_cost`` budget and cost
    accounting silently read 0 there). A gateway-reported cost always wins
    over the computed one; cached input is billed at ``cached_prompt`` when
    given, else at the ``prompt`` price (over-counting is the safe direction
    for a budget); prompt-cache *writes* (Anthropic's
    ``cache_creation_input_tokens``) at ``cache_write_prompt`` when given.

    ``reasoning_effort`` is the vendor reasoning-intensity knob
    (``"minimal"`` / ``"low"`` / ``"medium"`` / ``"high"`` — model
    dependent). The value passes through *verbatim*: the chat transport
    sends it as OpenAI-style top-level ``reasoning_effort``, the Responses
    transport as ``reasoning: {"effort": ...}``, deep-merged with any
    ``extra_body["reasoning"]`` keys (internal wins per key, so a host can
    still add ``max_tokens``/``exclude`` alongside); the Messages transport
    maps levels onto thinking budgets (low/medium/high → 2k/8k/16k, with
    the ``temperature``/``max_tokens`` shims the protocol requires). ``None``
    sends nothing. Which values a model actually accepts is the endpoint's
    call — an unsupported value surfaces through the 400 diagnostics instead
    of silent mangling.

    ``document_format`` is the document-content-block dialect this endpoint
    family accepts (``"inline-file"`` / ``"files-api"`` / ``"none"`` —
    see ``lithe.bundles.documents``). The tool loop itself ignores it:
    documents never enter the main conversation. It is endpoint knowledge
    the documents bundle reads off its perception ``LLMConfig``, so a
    provider preset can contribute a default (provider type constrains the
    format family) while a hand-written profile field or an explicit
    registration argument overrides it — what matters is what the gateway
    accepts, not what the URL looks like.

    ``session_id`` is a neutral identifier for the conversation a run
    belongs to. The kernel does not know what an endpoint does with it and
    puts it nowhere itself: only a frontend knows whether its endpoint wants
    one and where it goes (a request header, for an endpoint that keys its
    prompt cache by session); a frontend whose endpoint has no such
    requirement sends nothing. ``None`` (the default) falls back to the
    run's id inside :meth:`AgentRuntime.run`, so every step of one run
    shares one value with zero host setup. A host that wants one value
    *across* runs puts it on the context instead —
    ``AgentContext.extra["session_id"]``, the ``extra["conversation_id"]``
    convention — and ``AgentHost.run`` applies it to that run's config. Use
    a random id, not a business one: integer ids repeat across machines,
    and a third-party endpoint has no need to learn a thesis id.

    ``protocol`` names which of a gateway's protocols a model is sent
    through — ``"chat"``, ``"responses"`` or ``"messages"`` — where one
    endpoint serves several behind one address and one key, and its models
    differ in which is theirs. A provider preset states it per model
    (``PRESETS[...]["models"]``) and a host's value wins; ``None``, the
    default, leaves the choice to the frontend, which is all a
    single-protocol endpoint ever needs. It does not replace ``transport``:
    that names the frontend that sends, this names the path it takes.
    """
    model: str
    base_url: str
    api_key: str
    timeout: float = 180.0
    attempts: int = 1
    sleep_429: float = 0.0
    sleep_err: float = 0.0
    transport: str | LLMTransport = "chat"
    stream: bool = False
    context_window: int | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    reasoning_replay: bool = True
    reasoning_scope: str = "loop"
    reasoning_effort: str | None = None
    extra_body: dict | None = None
    default_headers: dict | None = None
    pricing: dict[str, float] | None = None
    document_format: str | None = None
    # Last, with a default: every existing positional construction of the
    # config keeps meaning what it meant.
    session_id: str | None = None
    protocol: str | None = None

    def __post_init__(self) -> None:
        if self.reasoning_scope not in ("loop", "conversation"):
            raise ValueError(
                f"LLMConfig.reasoning_scope must be 'loop' or 'conversation', "
                f"got {self.reasoning_scope!r}")
        if self.protocol not in (None, "chat", "responses", "messages"):
            raise ValueError(
                f"LLMConfig.protocol must be 'chat', 'responses' or 'messages', "
                f"got {self.protocol!r}")
        if self.pricing is not None:
            bad = sorted(k for k, v in self.pricing.items()
                         if k not in ("prompt", "completion", "cached_prompt",
                                      "cache_write_prompt")
                         or isinstance(v, bool)
                         or not isinstance(v, (int, float)) or v < 0)
            if bad or not ({"prompt", "completion"}
                           & set(self.pricing)):
                raise ValueError(
                    "LLMConfig.pricing must map 'prompt' and/or 'completion' "
                    "(optionally 'cached_prompt', 'cache_write_prompt') to "
                    f"non-negative per-1M-token prices; bad keys/values: {bad}")


# How a run ended. ``done`` / ``max_steps`` are completions; the rest are
# cut short, each for a reason the host can show: ``cancelled`` (the stop
# handle or a task cancellation), ``budget_exceeded`` (a cost, token or time
# cap — ``RunStats.budget`` says which), ``empty_response`` (nothing usable
# came back, including a content-filter block), ``failed`` (a model call
# raised), ``abandoned`` (the consumer walked away mid-run — set by
# AgentHost). Typed, so a host switching on it gets exhaustiveness help
# instead of a silent typo.
RunStatus = Literal[
    "done", "max_steps", "cancelled", "budget_exceeded", "empty_response",
    "failed", "abandoned",
]

# The run budget that ended a run as ``budget_exceeded``.
RunBudget = Literal["cost", "tokens", "duration"]


@dataclass
class RunStats:
    """Mutable accounting for one run; the host reads it to build its ``done`` event.

    Token fields are cumulative across every model call; ``cached_tokens``
    counts input tokens served from the provider's cache (a subset of
    ``prompt_tokens``, not additive) and ``cache_write_tokens`` input tokens
    written to it (Anthropic's ``cache_creation_input_tokens``; also part of
    ``prompt_tokens``); ``context_tokens`` is the *input*
    context length of the last call (what the model actually saw —
    the number to compare against ``context_window`` for a fullness gauge).
    ``duration_s`` is the wall-clock length of the run, stamped when it
    ends (the DONE event carries it too). ``budget`` names the cap that
    ended a ``budget_exceeded`` run (``cost`` / ``tokens`` / ``duration``);
    ``None`` on every other path. ``error`` carries the diagnostic
    of a failed call (exception class + message, capped) so hosts, stores
    and delegation summaries can show *why* a run failed — not only that
    it did;     ``None`` on every non-failed path. ``fallbacks`` names, in order, the
    endpoints the run was moved to by ``AgentRuntime(fallbacks=)`` after a
    call failed on the one before it — empty when the run stayed on its
    primary.
    """
    final_text: str = ""
    status: RunStatus = "done"
    error: str | None = None
    budget: RunBudget | None = None
    fallbacks: list[str] = field(default_factory=list)
    last_step: int = 0
    duration_s: float = 0.0
    total_cost: float = 0.0
    total_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    context_tokens: int = 0
    context_window: int | None = None

    @property
    def context_percent(self) -> float | None:
        """How full the context window was at the last model call (0-100),
        or None when either side of the ratio is unknown."""
        if not self.context_window or not self.context_tokens:
            return None
        return round(100.0 * self.context_tokens / self.context_window, 1)
