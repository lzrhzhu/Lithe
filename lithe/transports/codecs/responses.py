"""Responses codec: the pure translation between the kernel's chat-shaped
messages and the Responses wire format.

What the protocol's own specification fixes, and nothing else:

- :func:`messages_to_input` — chat ``messages`` → ``(instructions, input[])``
  with ``function_call`` / ``function_call_output`` items;
- :func:`content_blocks` — multimodal chat content → Responses content blocks;
- :func:`input_file` — a chat ``file`` block → a Responses ``input_file``;
- :func:`convert_tools` / :func:`convert_tool_choice` — the chat tool
  spellings → the Responses ones;
- :func:`parse_output` — an ``output[]`` list → the unified result.

Dicts in, dicts out; no I/O, no configuration, no vendor knowledge. Which
assistant turns replay their reasoning is the caller's policy and arrives
here as data (see :func:`messages_to_input`).
"""
from __future__ import annotations

from collections.abc import Collection
from typing import Any

from lithe.transports.base import (
    TransportResult, _flatten_text, norm_finish_reason, norm_usage,
)


def input_file(part: dict) -> dict:
    """Map a chat ``file`` block onto a Responses ``input_file``.

    The block is the documents bundle's (``lithe.bundles.documents``): the
    inline-file dialect, ``{"file": {"filename": ..., "file_data":
    "data:<mediatype>;base64,..."}}``, becomes ``file_data`` with the name
    beside it; the files-api dialect, ``{"file": {"file_id": ...}}``,
    becomes ``file_id``. Anything else raises, as an image block without
    a URL does: the model must not be asked to answer about a document
    that was dropped on the way.
    """
    file = part.get("file")
    if not isinstance(file, dict):
        raise ValueError("file block without a file object")
    data = file.get("file_data")
    if isinstance(data, str) and data:
        out = {"type": "input_file", "file_data": data}
        if isinstance(file.get("filename"), str) and file["filename"]:
            out["filename"] = file["filename"]
        return out
    if file.get("file_id"):
        return {"type": "input_file", "file_id": file["file_id"]}
    raise ValueError("file block with neither file_data nor file_id")


def content_blocks(content: Any, *, role: str) -> list[dict] | None:
    """Map chat content blocks to Responses content blocks, or return None.

    ``None`` means "plain text is enough" (a string, an empty list, or a
    list of only-string parts): the caller then uses its text-only fast
    path, which keeps the 99%-text case byte-identical to before. Otherwise:

    - text blocks (``text`` / ``input_text`` / ``output_text``) map to the
      role-appropriate Responses text type;
    - ``image_url`` blocks map to ``input_image`` (the URL — remote
      ``https://`` or inline ``data:`` base64 — passes through verbatim);
    - ``file`` blocks map to ``input_file`` (:func:`input_file`);
    - anything else **raises**: silently dropping a block would have the
      model answer about content it never saw, which is the worst failure
      mode (plausible but wrong). A loud error lets the host switch to the
      chat transport or drop the block deliberately.
    """
    if not isinstance(content, list) or not content:
        return None
    text_type = "output_text" if role == "assistant" else "input_text"
    out: list[dict] = []
    for part in content:
        if isinstance(part, str):
            if part:
                out.append({"type": text_type, "text": part})
            continue
        if not isinstance(part, dict):
            raise ValueError(
                f"cannot map content block {part!r} onto the Responses "
                f"input format (supported: text, image_url, file)"
            )
        ptype = part.get("type")
        if ptype in ("text", "input_text", "output_text"):
            out.append({"type": text_type, "text": part.get("text") or ""})
        elif ptype == "image_url":
            url = (
                (part.get("image_url") or {}).get("url")
                if isinstance(part.get("image_url"), dict)
                else None
            )
            if not isinstance(url, str) or not url:
                raise ValueError("image_url block without a usable url")
            out.append({"type": "input_image", "image_url": url})
        elif ptype == "file":
            out.append(input_file(part))
        else:
            raise ValueError(
                f"cannot map content block type {ptype!r} onto the Responses "
                f"input format (supported: text, image_url, file)"
            )
    return out or None


def messages_to_input(
    messages: list[dict],
    *,
    replay: Collection[int] = (),
) -> tuple[str | None, list[dict]]:
    """Translate chat ``messages`` to Responses ``(instructions, input[])``.

    - ``system`` → top-level ``instructions`` (aggregated)
    - ``user`` / ``assistant`` → role items with ``input_text`` / ``output_text``
    - ``assistant`` ``tool_calls`` → ``function_call`` items
    - ``{role:"tool"}`` results → ``function_call_output`` items
    - the ``reasoning`` of an assistant message whose index is in ``replay``
      → its stored reasoning items, re-emitted verbatim ahead of that turn's
      role/function_call items.

    ``replay`` names, by index into ``messages``, the assistant turns whose
    reasoning goes back on the wire. Which turns those are is a policy
    (the kernel's ``reasoning_replay`` / ``reasoning_scope``, applied by the
    calling transport — see
    :func:`lithe.transports.base.replaying_turns`), not a rule of the
    protocol, so it never arrives here as a switch. A turn outside
    ``replay`` is translated as usual; its reasoning simply becomes no
    input item.

    The re-emitted items are shallow-copied but otherwise untouched:
    ``encrypted_content`` is opaque to this kernel and must round-trip
    exactly (id included) for the gateway to reattach the model's reasoning.
    """
    instruction_parts: list[str] = []
    input_items: list[dict] = []
    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")

        if role == "system":
            text = _flatten_text(content)
            if text:
                instruction_parts.append(text)
            continue

        if role == "tool":
            # tool result → function_call_output (call_id links to the call)
            input_items.append(
                {
                    "type": "function_call_output",
                    "call_id": msg.get("tool_call_id"),
                    "output": content
                    if isinstance(content, str)
                    else _flatten_text(content),
                }
            )
            continue

        # reasoning first: in a raw Responses output the reasoning item
        # precedes the message/function_call it produced — replay keeps that
        # order so the gateway pairs chain and call correctly.
        if role == "assistant" and idx in replay:
            for r in msg.get("reasoning") or []:
                if isinstance(r, dict) and r.get("type") == "reasoning":
                    input_items.append(dict(r))

        # user / assistant (and any other role)
        blocks = content_blocks(content, role=role or "user")
        if blocks is not None:
            # Multimodal content (text + image blocks) maps block-by-block;
            # unmappable blocks raise rather than degrade silently.
            input_items.append({"role": role or "user", "content": blocks})
        else:
            text = _flatten_text(content)
            has_calls = bool(msg.get("tool_calls")) or bool(msg.get("reasoning"))
            if role == "assistant" and not text and has_calls:
                # A tool-call-only assistant turn carries no text: an empty
                # ``output_text`` part is not a valid content part (the
                # Messages translator drops it for the same reason), and the
                # function_call items below say everything there is to say.
                pass
            else:
                ctype = "output_text" if role == "assistant" else "input_text"
                input_items.append(
                    {
                        "role": role or "user",
                        "content": [{"type": ctype, "text": text or ""}],
                    }
                )
        # assistant tool_calls → function_call items
        for tc in msg.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            if not isinstance(fn, dict):
                fn = {}
            input_items.append(
                {
                    "type": "function_call",
                    "call_id": tc.get("id") or tc.get("call_id"),
                    "name": fn.get("name"),
                    "arguments": fn.get("arguments", ""),
                }
            )

    instructions = "\n\n".join(p for p in instruction_parts if p).strip() or None
    return instructions, input_items


def convert_tools(tools: list[dict]) -> list[dict]:
    """Flatten chat tools ``{type:function, function:{...}}`` → responses tools."""
    out: list[dict] = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        if t.get("type") == "function" and isinstance(t.get("function"), dict):
            fn = t["function"]
            out.append(
                {
                    "type": "function",
                    "name": fn.get("name"),
                    "description": fn.get("description", ""),
                    "parameters": fn.get("parameters", {}),
                    "strict": False,
                }
            )
        else:
            out.append(t)  # pass built-in/unknown tools through
    return out


def convert_tool_choice(choice: Any) -> Any:
    """Map chat ``tool_choice`` to responses form. ``None`` → omit."""
    if choice is None:
        return None
    if isinstance(choice, str):
        return choice  # "auto" / "required" / "none"
    if isinstance(choice, dict):
        if choice.get("type") == "function" and isinstance(
            choice.get("function"), dict
        ):
            return {"type": "function", "name": choice["function"].get("name")}
        return choice
    return choice


def parse_output(data: dict) -> TransportResult:
    """Parse a Responses body into ``{content, tool_calls, reasoning, usage}``.

    ``reasoning`` collects the raw reasoning output items (id + encrypted
    content + summary). They are captured regardless of any replay setting:
    the runtime decides whether to attach them; keeping capture unconditional
    means a host that only wants the human-readable summary for display still
    gets it.
    """
    content_parts: list[str] = []
    tool_calls: list[dict] = []
    reasoning: list[dict] = []
    output = data.get("output")
    if not isinstance(output, list):
        output = []
    for item in output:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "reasoning":
            reasoning.append(item)
        elif itype == "message":
            # Some gateways return message content as a plain string instead
            # of the spec's block list — flatten either.
            content_parts.append(_flatten_text(item.get("content")))
        elif itype == "function_call":
            tool_calls.append(
                {
                    "id": item.get("call_id") or item.get("id"),
                    "type": "function",
                    "function": {
                        "name": item.get("name"),
                        "arguments": item.get("arguments", ""),
                    },
                }
            )
    # Truncation signal: the Responses API reports an incomplete response via
    # status + incomplete_details rather than a finish_reason field; map the
    # reasons onto the chat-completions vocabulary so the runtime's handling
    # is protocol-agnostic (max_output_tokens → "length", content_filter →
    # "content_filter").
    incomplete = data.get("incomplete_details") or {}
    finish_reason = (
        norm_finish_reason(incomplete.get("reason"))
        if data.get("status") == "incomplete" else None
    )
    if data.get("status") in ("failed", "cancelled"):
        # HTTP 200 with a failed body: parsed as an empty success it went
        # through the empty-response retry and ended as "empty_response" with
        # the provider's message lost.
        err = data.get("error") or {}
        why = (err.get("message") if isinstance(err, dict) else str(err)) or "no detail"
        raise RuntimeError(f"responses 返回 {data.get('status')} 状态：{why}")
    return {
        "content": "".join(content_parts),
        "tool_calls": tool_calls,
        "reasoning": reasoning,
        "usage": norm_usage(data.get("usage")),
        "finish_reason": finish_reason,
    }
