"""Chat-completions codec: the pure translation of the ``/chat/completions``
wire shape into the kernel's unified result.

Decoding only. The request body is assembled by whichever frontend sends it
(the plain chat-completions one is the protocol's own transport module),
because every field of it is a host's or a vendor's choice; what the
specification fixes is the response side, and that is what lives here:

- :func:`parse_completion` — a response body → the unified result;
- :func:`reasoning_items` — the reasoning a response carries (readable
  chains, inline ``<think>`` blocks, encrypted detail items) → display
  items;
- :func:`strip_think` — ``<think>…</think>`` leakage removed from an answer;
- :class:`ChatStreamAssembler` — the SSE ``data:`` payloads of a streamed
  response folded into one response-shaped dict.

Reading reasoning is deliberately lenient: every spelling seen in the wild
is understood. Whether any of it goes back on the wire is a frontend's
decision and is never made here.
"""
from __future__ import annotations

import json
import re

from lithe.transports.base import (
    TransportResult, _flatten_text, norm_finish_reason, norm_usage,
)

THINK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)

# Inline reasoning leakage in agent-style chat content (extracted into a
# display-only reasoning item; the tags never reach the user's answer).
THINK_BLOCK_RE = re.compile(r"<think>(.*?)</think>", re.IGNORECASE | re.DOTALL)

# What an assembled stream message says when the stream carried its reasoning
# only as encrypted ``reasoning_details``: no readable chain exists, so an
# honest marker reports that thinking happened. It is a stand-in for those
# details, never a chain — :func:`reasoning_items` tags it with their source.
ENCRYPTED_STREAM_MARKER = "（模型思考中；本端点仅返回加密推理，无可显示内容）"

# Where a chat-shaped reasoning item was lifted from. A frontend that must
# decide whether a chain goes back on the wire — one vendor requires it,
# another forbids it — reads the tag; it cannot tell from the text.
REASONING_SOURCES = ("reasoning_content", "reasoning", "think_tag",
                     "reasoning_details")


def strip_think(text: str) -> str:
    """Remove ``<think>…</think>`` reasoning leakage from agent-style models."""
    return THINK_RE.sub("", text).strip()


def reasoning_items(msg: dict, content: str) -> list[dict]:
    """Display-only reasoning items from a chat-completions message.

    Reasoning-model endpoints send the chain as a ``reasoning_content``
    string (streamed deltas are reassembled onto the message); some relays
    spell it ``reasoning``; agent-style models leak ``<think>…</think>`` into
    the content itself. Each becomes a ``{"type": "reasoning", "thinking":
    text}`` item — the shape :func:`lithe.memory.reasoning_summary_text`
    renders and the runtime turns into REASONING events. Some relays send
    only encrypted ``reasoning_details``; nothing readable exists there, so
    an honest marker item reports that thinking happened (the chain itself
    is opaque by the endpoint's design), while readable detail items are
    shown in place of the marker.

    Every item carries a ``source`` (:data:`REASONING_SOURCES`) naming the
    field it was lifted from. That is what a frontend needs to decide
    whether it may go back on the wire: the text alone cannot say whether
    it is a replayable chain or an opaque marker, and whether replaying is
    required, allowed or forbidden is the endpoint's rule, not the
    protocol's. An item without ``source`` predates the tag — stored
    history needs no migration — and is display-only: never replayable.

    Order: the chain is read from ``reasoning_content``, else ``reasoning``;
    every leaked ``<think>`` block is one more item; the details are read
    only when neither produced anything (a readable chain is never replaced
    by — or merged with — an opaque marker).

    These items are display/record state by default. The plain chat
    transport never sends them back: for an endpoint it knows nothing about,
    the conservative outbound rule is to strip them.
    """
    items: list[dict] = []
    raw = msg.get("reasoning_content")
    if isinstance(raw, str) and raw.strip():
        chain = raw.strip()
        items.append({
            "type": "reasoning", "thinking": chain,
            "source": ("reasoning_details" if chain == ENCRYPTED_STREAM_MARKER
                       else "reasoning_content"),
        })
    if not items:
        # a relay's alternative spelling (the stream path reads it too)
        raw = msg.get("reasoning")
        if isinstance(raw, str) and raw.strip():
            items.append({"type": "reasoning", "thinking": raw.strip(),
                          "source": "reasoning"})
    leaked = [t.strip() for t in THINK_BLOCK_RE.findall(content) if t.strip()]
    if leaked:
        items.append({"type": "reasoning", "thinking": "\n".join(leaked),
                      "source": "think_tag"})
    if not items:
        details = msg.get("reasoning_details")
        if isinstance(details, list) and details:
            # a readable summary item is displayable; only encrypted items
            # get the opaque marker
            texts = [d.get("text", "").strip() for d in details
                     if isinstance(d, dict) and isinstance(d.get("text"), str)]
            items.append(
                {"type": "reasoning",
                 "thinking": "\n".join(t for t in texts if t)
                 or f"（模型思考 {len(details)} 段；"
                   "本端点仅返回加密推理，无可显示内容）",
                 "source": "reasoning_details"}
            )
    return items


def parse_completion(data: dict) -> TransportResult:
    """Parse a chat-completions body into the unified result.

    ``choices[0].message`` is read as the assistant turn: its content (a
    string, or a block list from multimodal gateways — flattened), its tool
    calls, and the reasoning :func:`reasoning_items` lifts out of it. A
    ``<think>`` block that moved into the reasoning items leaves the answer
    text itself clean.
    """
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content = msg.get("content") or ""
    if not isinstance(content, str):
        # block-list content (multimodal gateways) used to crash here
        content = _flatten_text(content)
    reasoning = reasoning_items(msg, content)
    if reasoning and THINK_BLOCK_RE.search(content):
        # the leaked <think> blocks moved into the reasoning items —
        # the answer text itself stays clean
        content = strip_think(content)
    return {
        "content": content,
        "tool_calls": msg.get("tool_calls") or [],
        "usage": norm_usage(data.get("usage")),
        "reasoning": reasoning,
        # Surfaced so the runtime can tell a truncated generation
        # (finish_reason == "length") from a complete one instead of
        # diagnosing half-written tool_call JSON as "invalid JSON".
        "finish_reason": norm_finish_reason(choice.get("finish_reason")),
    }


class ChatStreamAssembler:
    """Folds a chat-completions SSE stream into one response-shaped dict.

    :meth:`feed` takes one frame's ``data:`` payload at a time (the SSE
    framing itself is :func:`lithe.wire.iter_sse_lines`) and returns the text
    deltas that frame carried, for the caller to yield as they arrive;
    :meth:`result` is the assembled body, shaped like a non-streamed response
    (``choices[0].message`` with the full content, the reasoning chain and
    the tool calls — fragments joined in ``index`` order — plus the
    ``usage`` the gateway sent in-stream, empty when it sent none).

    Two facts stay readable for the caller's retry policy:

    - ``delivered`` — anything at all arrived (text, reasoning or encrypted
      reasoning markers). Once it is set a failure must not be retried:
      text deltas cannot be unsent, and reasoning already billed cannot be
      un-billed.
    - ``saw_done`` — the ``[DONE]`` frame ended the stream. A stream that
      closes without it was cut (a relay's upstream failure, a proxy
      timeout); :meth:`result` marks whatever it delivered as such.

    An in-band ``{"error": …}`` frame raises from :meth:`feed`: some relays
    report a provider failure that way and then send ``[DONE]``, and
    skipping the frame turned a gateway error into an empty "success".
    """

    def __init__(self) -> None:
        self.delivered = False
        self.saw_done = False
        self._content: list[str] = []
        self._reasoning: list[str] = []
        self._saw_encrypted_reasoning = False
        self._tool_frags: dict[int, dict] = {}
        self._usage: dict = {}
        self._finish_reason: str | None = None

    @property
    def has_tool_fragments(self) -> bool:
        """Whether any tool-call fragment arrived (a cut stream that already
        started a tool call is partial work, not an empty failure)."""
        return bool(self._tool_frags)

    def feed(self, data_txt: str) -> list[str]:
        """Fold one ``data:`` payload; the text deltas it carried, in order.

        The caller stops reading at ``saw_done``. Frames that are not JSON
        objects are skipped; a frame that names no choice (a bare usage
        frame, a keep-alive) updates nothing but the usage.
        """
        if data_txt == "[DONE]":
            self.saw_done = True
            return []
        try:
            chunk = json.loads(data_txt)
        except ValueError:
            return []
        if not isinstance(chunk, dict):
            return []
        if chunk.get("error") is not None:
            # Some relays report a provider failure as an in-band
            # {"error": ...} frame and then [DONE]. It has no choices, so
            # skipping it turned a gateway error into an empty "success".
            err = chunk["error"]
            why = (err.get("message") if isinstance(err, dict)
                   else str(err)) or data_txt[:200]
            raise RuntimeError(f"chat 流错误：{why}")
        if isinstance(chunk.get("usage"), dict):
            self._usage = chunk["usage"]
        choices = chunk.get("choices") or []
        if not choices:
            return []
        choice = choices[0]
        self._finish_reason = choice.get("finish_reason") or self._finish_reason
        delta = choice.get("delta") or {}
        text = delta.get("content")
        if text and not isinstance(text, str):
            # a gateway streaming block-list content
            text = _flatten_text(text)
        texts: list[str] = []
        if text:
            self._content.append(text)
            self.delivered = True
            texts.append(text)
        # Reasoning chunks (``reasoning_content`` deltas, ``reasoning`` on
        # the relays that spell it so): per-turn display state, accumulated
        # onto the assembled message — never yielded as content.
        rtoken = delta.get("reasoning_content")
        if not isinstance(rtoken, str) or not rtoken:
            rtoken = delta.get("reasoning")
        if isinstance(rtoken, str) and rtoken:
            self._reasoning.append(rtoken)
            self.delivered = True
        elif delta.get("reasoning_details"):
            # Some relays stream encrypted reasoning items — no readable
            # text exists; flag their presence so the assembled message can
            # carry an honest marker.
            self._saw_encrypted_reasoning = True
            self.delivered = True
        for frag in delta.get("tool_calls") or []:
            if not isinstance(frag, dict):
                continue
            idx = frag.get("index") or 0
            slot = self._tool_frags.setdefault(
                idx, {"id": None, "name": None, "args": []})
            if frag.get("id"):
                slot["id"] = frag["id"]
            fn = frag.get("function") or {}
            if fn.get("name"):
                slot["name"] = fn["name"]
            if fn.get("arguments"):
                slot["args"].append(fn["arguments"])
        return texts

    def result(self) -> dict:
        """The assembled response body (see the class doc).

        A stream that never saw ``[DONE]`` reports whatever finish reason
        the gateway did send, or ``stream_cut`` when it sent none — a
        partial answer is never passed off as a complete one.
        """
        finish_reason = self._finish_reason
        if not self.saw_done:
            finish_reason = finish_reason or "stream_cut"
        tool_calls = [
            # A missing id stays None here: the runtime's
            # _normalize_assistant is the single synthesis point, so a
            # gateway that never sends ids gets collision-free ids
            # everywhere (messages, records, events) instead of
            # per-response "call_0"-style ids that collide across steps.
            {"id": slot["id"], "type": "function",
             "function": {"name": slot["name"] or "",
                          "arguments": "".join(slot["args"])}}
            for _, slot in sorted(self._tool_frags.items())
        ]
        message: dict = {"content": "".join(self._content)}
        reasoning_text = "".join(self._reasoning).strip()
        if not reasoning_text and self._saw_encrypted_reasoning:
            reasoning_text = ENCRYPTED_STREAM_MARKER
        if reasoning_text:
            message["reasoning_content"] = reasoning_text
        if tool_calls:
            message["tool_calls"] = tool_calls
        return {"choices": [{"message": message, "finish_reason": finish_reason}],
                "usage": self._usage}
