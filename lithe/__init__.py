"""lithe — a reusable, storage-free ReAct agent kernel.

Hosts (e.g. a thesis-writing application) plug in their own tools, prompt,
domain model and persistence. The kernel knows nothing about how runs are
stored, or even whether they are: it emits events (which a host may sink to a
DB, a file, or drop) and reads prior turns through an optional memory provider
(added in a later step).

Layout:
  - wire       : protocol-neutral wire plumbing (retry, Retry-After, headers
                  with the kernel's own User-Agent, SSE framing, 400
                  diagnosis) shared by every transport
  - transports : frontends — one LLMTransport per endpoint (base contract,
                  openai_chat client + generic fallback transport,
                  openai_responses, anthropic, and a registry of
                  self-contained vendor frontends under vendors/) over the
                  pure per-protocol codecs they share (codecs/) + factory
  - events     : Event vocabulary, EventSink, SSE serialization
  - context    : AgentContext (typed, mapping-compatible)
  - windowing  : conversation sizing + safe mid-run context compaction
  - modes      : AgentMode / ToolCategory + category filtering
  - actions    : Action model + UndoEngine (pure logic, no storage)
  - tools      : ToolSpec / ToolResult / ToolRegistry (dispatch + undo wiring)
  - runtime    : the ReAct loop package (loop, config, protocol, accounting)
"""
# Single source of truth for the package version; pyproject reads it via
# [tool.setuptools.dynamic] (statically, without importing this module).
__version__ = "0.4.8"

from lithe.actions import (  # noqa: F401
    Action, Reverter, UndoEngine, UndoReport,
)
from lithe.context import AgentContext  # noqa: F401
from lithe.events import (  # noqa: F401
    EVENTS_VERSION, Event, EventSink, EventType, RunEvent, to_sse,
    validate_event,
)
from lithe.memory import (  # noqa: F401
    DEFAULT_REPLAY_LIMIT, DEFAULT_TOOL_RESULT_CAP, MemoryProvider,
    recap_text, replay_messages, reasoning_summary_text, run_timeline,
    truncate_tool_result, window_with_recap,
)
from lithe.modes import (  # noqa: F401
    AgentMode, ToolCategory, categories_for, register_mode,
)
from lithe.runtime import (  # noqa: F401
    AfterModelCall, BeforeModelCall, DEFAULT_CONTEXT_BUDGET,
    DEFAULT_REPEAT_CALL_LIMIT, AgentRuntime, ContextSummarizer, LLMConfig,
    ModelCall, RunBudget, RunStats, RunStatus, StructuredAnswer,
)
from lithe.tools import (  # noqa: F401
    ToolAfterMiddleware, ToolHandler, ToolMiddleware, ToolRegistry,
    ToolResult, ToolSpec, ToolTransform,
)
from lithe.transports import (  # noqa: F401
    ChatCompletionsTransport, LLMTransport, ResponsesTransport, make_transport,
)
from lithe.transports.openai_chat import (  # noqa: F401
    chat_completion, first_content, strip_think,
)
from lithe.wire import bearer_headers, user_agent  # noqa: F401

__all__ = [
    "Action", "AgentContext", "AgentMode", "AgentRuntime",
    "AfterModelCall", "BeforeModelCall",
    "ChatCompletionsTransport",
    "ContextSummarizer",
    "DEFAULT_CONTEXT_BUDGET", "DEFAULT_REPEAT_CALL_LIMIT",
    "DEFAULT_REPLAY_LIMIT", "DEFAULT_TOOL_RESULT_CAP",
    "EVENTS_VERSION",
    "Event", "EventSink", "EventType", "LLMConfig", "LLMTransport",
    "MemoryProvider", "ModelCall",
    "ResponsesTransport",
    "Reverter", "RunBudget", "RunEvent", "RunStats", "RunStatus",
    "StructuredAnswer",
    "ToolCategory", "ToolAfterMiddleware", "ToolHandler", "ToolMiddleware",
    "ToolTransform",
    "ToolRegistry", "ToolResult", "ToolSpec", "UndoEngine", "UndoReport",
    "bearer_headers", "categories_for", "chat_completion", "first_content",
    "make_transport", "register_mode",
    "recap_text", "replay_messages", "reasoning_summary_text",
    "run_timeline", "strip_think",
    "to_sse", "truncate_tool_result", "user_agent", "validate_event",
    "window_with_recap",
]
