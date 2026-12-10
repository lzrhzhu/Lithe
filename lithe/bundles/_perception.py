"""The one model call the perception bundles make (images, documents).

A perception call used to go out as chat-completions whatever the host's
configuration said: a ``ChatCompletionsTransport`` of the bundle's own,
posting to ``{base_url}/chat/completions``. That is not the request a
platform with a frontend of its own takes — OpenCode Go serves each
protocol under its own path and refuses a request without the session
header — so the call now goes the way a loop call of the same
configuration goes: through the frontend ``LLMConfig.transport`` names,
with the run's session id and the model's protocol beside it.

The message list is still written in the kernel's chat shape. A protocol
frontend translates it as it translates a loop call's, and a block it
cannot translate raises instead of vanishing.
"""
from __future__ import annotations

from typing import Any

from lithe.bundles.host import llm_config_for_run
from lithe.context import AgentContext
from lithe.runtime import LLMConfig
from lithe.transports import LLMTransport, TransportResult, make_transport


def perception_frontend(cfg: LLMConfig) -> LLMTransport:
    """The frontend a perception call on ``cfg`` goes through: the one a
    loop call of the same configuration takes."""
    return make_transport(cfg.transport)


async def perceive(
    frontend: LLMTransport,
    cfg: LLMConfig,
    ctx: AgentContext,
    client: Any,
    messages: list[dict],
) -> TransportResult:
    """One model call for a perception tool.

    What a loop call of this run sends, minus what only a loop needs
    (tools, streaming, reasoning and its replay, the output limit). The
    session id is found the way the runtime finds it: the host's cross-run
    value on the context, else the configured one, else the run's id.
    """
    return await frontend.complete(
        client, base_url=cfg.base_url, api_key=cfg.api_key, model=cfg.model,
        messages=messages, attempts=cfg.attempts, sleep_429=cfg.sleep_429,
        sleep_err=cfg.sleep_err,
        # the host's vendor fields and gateway headers, as on every loop call
        extra_body=cfg.extra_body, extra_headers=cfg.default_headers,
        session_id=llm_config_for_run(cfg, ctx).session_id or ctx.run_id or None,
        protocol=cfg.protocol)
