"""Messages codec: the pure translation between the kernel's chat-shaped
messages and the Messages wire format.

What the protocol's own specification fixes, and nothing else:

- :func:`messages_to_turns` — chat ``messages`` → ``(system, turns)`` with
  ``tool_use`` / ``tool_result`` content blocks;
- :func:`user_blocks` / :func:`image_source` / :func:`document_block` —
  chat user content → Messages content blocks (text, image sources,
  documents);
- :func:`tools_to_messages` / :func:`tool_choice_to_messages` — the chat
  tool spellings → the Messages ones;
- :func:`blocks_to_result` / :func:`parse_messages` — ``content[]`` blocks →
  the unified result.

Dicts in, dicts out; no I/O, no configuration, no vendor knowledge. Which
assistant turns replay their thinking is the caller's policy and arrives
here as data (see :func:`messages_to_turns`).
"""
from __future__ import annotations

import json
from collections.abc import Collection
from typing import Any

from lithe.transports.base import (
    TransportResult, _flatten_text, norm_finish_reason, norm_usage,
)


def _data_url(url: str) -> tuple[str, str]:
    """``(media type, data)`` out of a ``data:<mediatype>;base64,<data>`` URL."""
    head, _, data = url.partition(",")
    return head[len("data:"):].split(";", 1)[0], data


def image_source(url: str) -> dict:
    """Map a chat ``image_url`` URL onto a Messages image ``source``.

    Inline ``data:<mediatype>;base64,<data>`` URLs (the chat-completions
    vision shape) become base64 sources; remote ``http(s)://`` URLs become
    url sources. Anything else raises — same discipline as the Responses
    mapping: a silently dropped block would have the model answer about an
    image it never saw.
    """
    if url.startswith("data:"):
        media_type, data = _data_url(url)
        return {"type": "base64", "media_type": media_type or "image/png", "data": data}
    if url.startswith("http://") or url.startswith("https://"):
        return {"type": "url", "url": url}
    raise ValueError(
        f"cannot map image_url {url[:60]!r} onto the messages input "
        f"format (supported: data:/http(s):// URLs)"
    )


def document_block(part: dict) -> dict:
    """Map a chat ``file`` block onto a Messages ``document`` block.

    The block is the documents bundle's (``lithe.bundles.documents``) in
    the inline-file dialect: ``{"file": {"filename": ..., "file_data":
    "data:<mediatype>;base64,..."}}`` becomes a base64 source carrying the
    data URL's media type, titled with the file's name. The protocol takes
    a document as its data or its URL, never as an uploaded file's id, so
    the files-api dialect (``file_id``) raises here instead of having the
    model answer about a document it never saw.
    """
    file = part.get("file")
    if not isinstance(file, dict):
        raise ValueError("file block without a file object")
    data_url = file.get("file_data")
    if not (isinstance(data_url, str) and data_url.startswith("data:")
            and "," in data_url):
        raise ValueError(
            "cannot map a file block without inline file_data onto the "
            "messages input format (a document is sent as its data or its "
            "URL, not as an uploaded file's id)")
    media_type, data = _data_url(data_url)
    block: dict[str, Any] = {
        "type": "document",
        "source": {"type": "base64",
                   "media_type": media_type or "application/pdf", "data": data},
    }
    name = file.get("filename")
    if isinstance(name, str) and name:
        block["title"] = name
    return block


def user_blocks(content: Any) -> list[dict]:
    """Chat user content → Messages content blocks (text / image / document).

    Empty text parts are dropped (the protocol rejects empty text blocks);
    a wholly empty message yields no blocks, skipping the turn.
    """
    if not isinstance(content, list) or not content:
        text = _flatten_text(content)
        return [{"type": "text", "text": text}] if text else []
    out: list[dict] = []
    for part in content:
        if isinstance(part, str):
            if part:
                out.append({"type": "text", "text": part})
            continue
        if not isinstance(part, dict):
            raise ValueError(
                f"cannot map content block {part!r} onto the messages "
                f"input format (supported: text, image_url, file)"
            )
        ptype = part.get("type")
        if ptype in ("text", "input_text", "output_text"):
            text = part.get("text") or ""
            if text:
                out.append({"type": "text", "text": text})
        elif ptype == "image_url":
            iu = part.get("image_url")
            url = iu.get("url") if isinstance(iu, dict) else None
            if not isinstance(url, str) or not url:
                raise ValueError("image_url block without a usable url")
            out.append({"type": "image", "source": image_source(url)})
        elif ptype == "file":
            out.append(document_block(part))
        else:
            raise ValueError(
                f"cannot map content block type {ptype!r} onto the messages "
                f"input format (supported: text, image_url, file)"
            )
    return out


def tool_input(args: Any) -> dict:
    """Chat tool-call ``arguments`` (a JSON string) → the protocol's dict.

    A malformed string degrades to ``{}`` — the runtime re-validates
    arguments at dispatch anyway, and a hard failure here would turn a
    replayable history into an API-rejected payload.
    """
    if isinstance(args, dict):
        return args
    if isinstance(args, str) and args.strip():
        try:
            parsed = json.loads(args)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def messages_to_turns(
    messages: list[dict],
    *,
    replay: Collection[int] = (),
) -> tuple[str | None, list[dict]]:
    """Translate chat ``messages`` to Messages ``(system, turns)``.

    - ``system`` messages → one top-level ``system`` string (aggregated)
    - ``user`` / ``assistant`` → role turns with content blocks
    - ``assistant`` ``tool_calls`` → ``tool_use`` blocks (canonical order:
      thinking replay first, then text, then tool_use)
    - ``{role:"tool"}`` results → ``tool_result`` blocks batched into the
      user turn that immediately follows the assistant tool_use turn
    - the ``reasoning`` of an assistant message whose index is in ``replay``
      → its ``thinking`` / ``redacted_thinking`` blocks, re-emitted
      verbatim (signature included — it must round-trip exactly for the
      model to reattach its chain).

    ``replay`` names, by index into ``messages``, the assistant turns whose
    thinking blocks go back on the wire. Which turns those are is a policy
    (the kernel's ``reasoning_replay`` / ``reasoning_scope``, applied by the
    calling transport — see
    :func:`lithe.transports.base.replaying_turns`), not a rule of the
    protocol, so it never arrives here as a switch.

    Consecutive same-role chat turns merge into one turn (the protocol
    requires alternating user/assistant roles); empty text is dropped.
    """
    system_parts: list[str] = []
    turns: list[dict] = []

    def _append(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": list(blocks)})

    pending_results: list[dict] = []

    def _flush_results() -> None:
        if pending_results:
            _append("user", pending_results)
            pending_results.clear()

    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")

        if role == "system":
            text = _flatten_text(content)
            if text:
                system_parts.append(text)
            continue

        if role == "tool":
            result_block: dict = {
                "type": "tool_result",
                "tool_use_id": msg.get("tool_call_id"),
                "content": content
                if isinstance(content, str)
                else _flatten_text(content),
            }
            if msg.get("is_error"):
                # The runtime marks failed tool results; without the flag
                # Messages shows a refusal ("非法路径") as a plain result and
                # the model reads it as success.
                result_block["is_error"] = True
            pending_results.append(result_block)
            continue

        # A non-tool message after tool results: flush them into their own
        # user turn first so they sit right after the assistant tool_use
        # turn, whatever comes next.
        _flush_results()

        if role == "assistant":
            blocks: list[dict] = []
            if idx in replay:
                for r in msg.get("reasoning") or []:
                    if isinstance(r, dict) and r.get("type") in (
                        "thinking",
                        "redacted_thinking",
                    ):
                        blocks.append(dict(r))
            text = _flatten_text(content)
            if text:
                blocks.append({"type": "text", "text": text})
            for tc in msg.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function")
                if not isinstance(fn, dict):
                    fn = {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc.get("id") or tc.get("call_id"),
                        "name": fn.get("name") or "",
                        "input": tool_input(fn.get("arguments", "")),
                    }
                )
            _append("assistant", blocks)
        else:  # user (any other role maps onto user, as the Responses codec does)
            _append("user", user_blocks(content))
    _flush_results()

    system = "\n\n".join(p for p in system_parts if p).strip() or None
    return system, turns


def tools_to_messages(tools: list[dict]) -> list[dict]:
    """Flatten chat tools ``{type:function, function:{...}}`` → Messages tools."""
    out: list[dict] = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        if t.get("type") == "function" and isinstance(t.get("function"), dict):
            fn = t["function"]
            out.append(
                {
                    "name": fn.get("name"),
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters") or {"type": "object"},
                }
            )
        else:
            out.append(t)  # pass server/built-in tools through
    return out


def tool_choice_to_messages(choice: Any) -> dict | None:
    """Map chat ``tool_choice`` onto the protocol's object form.

    ``"none"`` maps to ``None`` — the protocol cannot express "tools present
    but do not use them", so the caller drops the tools list entirely.
    """
    if choice is None or choice == "auto":
        return {"type": "auto"}
    if choice == "required":
        return {"type": "any"}
    if choice == "none":
        return None
    if isinstance(choice, dict):
        if choice.get("type") == "function" and isinstance(
            choice.get("function"), dict
        ):
            return {"type": "tool", "name": choice["function"].get("name")}
        return choice
    return {"type": "auto"}


def blocks_to_result(
    blocks: list, usage: dict | None, stop_reason: str | None
) -> TransportResult:
    """Parse Messages ``content[]`` blocks into the unified shape.

    ``tool_use.input`` (a dict) is serialized back to the chat shape's
    JSON-string ``arguments``; streaming callers pre-join fragments into
    ``input_json`` instead. Thinking blocks are captured as ``reasoning``
    items regardless of any replay setting — the runtime decides.
    """
    content_parts: list[str] = []
    tool_calls: list[dict] = []
    reasoning: list[dict] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            if block.get("text"):
                content_parts.append(block["text"])
        elif btype == "tool_use":
            raw = block.get("input_json")
            if raw is None:
                inp = block.get("input")
                raw = json.dumps(inp) if isinstance(inp, dict) else (inp or "{}")
            tool_calls.append(
                {
                    "id": block.get("id"),
                    "type": "function",
                    "function": {
                        "name": block.get("name") or "",
                        "arguments": raw or "{}",
                    },
                }
            )
        elif btype in ("thinking", "redacted_thinking"):
            reasoning.append(block)
    return {
        "content": "".join(content_parts),
        "tool_calls": tool_calls,
        "reasoning": reasoning,
        "usage": norm_usage(usage),
        "finish_reason": norm_finish_reason(stop_reason),
    }


def parse_messages(data: dict) -> TransportResult:
    """Parse a Messages response body via :func:`blocks_to_result`."""
    content = data.get("content")
    if not isinstance(content, list):
        content = []
    return blocks_to_result(content, data.get("usage"), data.get("stop_reason"))
