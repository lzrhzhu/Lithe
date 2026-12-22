"""lithe.bundles.mcp: resources and prompts bridged as READ tools.

Covers what the brief promises about the bridge: it is opt-in (a server
that offers resources changes nothing for a host that did not ask), it is
gated on the advertised capability, its tools are READ and take part in
attach / ensure / self-healing exactly like ``tools/list`` tools, a name
collision is skipped with a warning, ``resources/list`` pagination is
followed, a blob is reported rather than inlined, ``isError`` maps to
``ok=False``, prompts render as ``role: text`` lines, and a failed call is
mapped to the same error results as ``tools/call`` — against the fake stdio
server, no network.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

from fake_mcp_server import USERS_BLOB
from lithe import AgentContext, ToolRegistry, ToolResult, ToolSpec
from lithe.bundles.mcp import MCPManager, MCPServerConfig, parse_servers

FAKE = Path(__file__).parent / "fake_mcp_server.py"
BLOB_BYTES = len(b'{"rows": 1}')
PLAIN_TOOLS = ["fake__echo", "fake__boom", "fake__echo_env", "fake__slow"]
RESOURCE_TOOLS = ["fake__list_resources", "fake__read_resource"]
PROMPT_TOOLS = ["fake__list_prompts", "fake__get_prompt"]


def _cfg(env: dict[str, str] | None = None, **over) -> MCPServerConfig:
    kw = {"name": "fake", "command": [sys.executable, str(FAKE)],
          "env": env or {}, "startup_timeout": 15.0, "timeout": 5.0}
    kw.update(over)
    return MCPServerConfig(**kw)


def _ctx() -> AgentContext:
    return AgentContext(run_id="r", user_id="u")


async def _placeholder(ctx, args):
    return ToolResult(True, "占位")


async def test_bridge_is_off_by_default_even_when_the_server_offers_it():
    """A host that never heard of resources keeps the exact tool list it had."""
    mgr = MCPManager([_cfg({"FAKE_MCP_RESOURCES": "1", "FAKE_MCP_PROMPTS": "1"})])
    reg = ToolRegistry()
    try:
        report = await mgr.attach(reg)
        assert report["fake"] == PLAIN_TOOLS
        assert reg.names() == PLAIN_TOOLS
    finally:
        await mgr.close()


async def test_resources_list_read_text_blob_and_iserror():
    mgr = MCPManager([_cfg({"FAKE_MCP_RESOURCES": "1"}, resources=True)])
    reg = ToolRegistry()
    try:
        report = await mgr.attach(reg)
        assert report["fake"] == PLAIN_TOOLS + RESOURCE_TOOLS
        for name in RESOURCE_TOOLS:
            spec = reg.spec(name)
            assert spec.category.value == "read"
            assert "MCP 服务器 fake" in spec.description

        listing = await reg.dispatch("fake__list_resources", {}, _ctx())
        assert listing.ok, listing.content
        assert listing.ui == []
        assert "共 3 个资源、1 个资源模板" in listing.content
        assert "- readme <file:///README.md>（text/markdown）：项目说明" in listing.content
        assert "- users <db://tables/users>（application/json）：用户表" in listing.content
        assert "- [模板] table <db://tables/{table}>（application/json）：按表名读取" \
            in listing.content

        text = await reg.dispatch("fake__read_resource", {"uri": "file:///README.md"}, _ctx())
        assert text.ok and text.content == "你好，世界"
        assert text.summary == "fake·read_resource"

        blob = await reg.dispatch("fake__read_resource", {"uri": "db://tables/users"}, _ctx())
        assert blob.ok
        assert f"{BLOB_BYTES} 字节" in blob.content, "blob 以解码后的大小报告"
        assert "application/json" in blob.content
        assert USERS_BLOB not in blob.content, "blob 不得内联"

        refused = await reg.dispatch("fake__read_resource",
                                     {"uri": "file:///secret.env"}, _ctx())
        assert refused.ok is False
        assert refused.summary == "fake·read_resource（失败）"
        assert refused.content == "无权读取该资源"
    finally:
        await mgr.close()


async def test_prompts_list_and_get_prompt_rendering():
    mgr = MCPManager([_cfg({"FAKE_MCP_PROMPTS": "1"}, prompts=True)])
    reg = ToolRegistry()
    try:
        report = await mgr.attach(reg)
        assert report["fake"] == PLAIN_TOOLS + PROMPT_TOOLS
        for name in PROMPT_TOOLS:
            assert reg.spec(name).category.value == "read"

        listing = await reg.dispatch("fake__list_prompts", {}, _ctx())
        assert listing.ok, listing.content
        assert "- greet：生成问候语（参数：style*, lang；* 为必填）" in listing.content
        assert "- review：多消息代码评审" in listing.content

        got = await reg.dispatch("fake__get_prompt",
                                 {"name": "greet", "arguments": {"style": "正式"}}, _ctx())
        assert got.ok and got.summary == "fake·get_prompt"
        assert got.content == "问候提示\nuser: 用正式风格问候（中文）"

        multi = await reg.dispatch("fake__get_prompt", {"name": "review"}, _ctx())
        assert multi.ok
        assert multi.content == ("user: 评审这段代码\n要严格\n"
                                 "assistant: 好的，开始评审")
    finally:
        await mgr.close()


async def test_opting_in_against_a_server_without_the_capability_adds_nothing(
        caplog):
    mgr = MCPManager([_cfg(resources=True, prompts=True)])
    reg = ToolRegistry()
    try:
        with caplog.at_level(logging.INFO, logger="lithe.mcp"):
            report = await mgr.attach(reg)
        assert report["fake"] == PLAIN_TOOLS
        assert not set(RESOURCE_TOOLS + PROMPT_TOOLS) & set(reg.names())
        notes = [rec for rec in caplog.records
                 if rec.levelno == logging.INFO and "capability" in rec.message]
        assert len(notes) == 2, "每个未公布的 capability 一条 info"
        assert "resources" in notes[0].message and "prompts" in notes[1].message
    finally:
        await mgr.close()


async def test_name_collision_is_skipped_with_a_warning(caplog):
    mgr = MCPManager([_cfg({"FAKE_MCP_RESOURCES": "1"}, resources=True)])
    reg = ToolRegistry()
    reg.register(ToolSpec("fake__list_resources", "占位"), _placeholder)
    try:
        with caplog.at_level(logging.WARNING, logger="lithe.mcp"):
            report = await mgr.attach(reg)
        assert report["fake"] == PLAIN_TOOLS + ["fake__read_resource"]
        assert reg.spec("fake__list_resources").description == "占位", "现有工具不被覆盖"
        assert any("fake__list_resources" in rec.message and "collides" in rec.message
                   for rec in caplog.records if rec.levelno == logging.WARNING)
        # ensure() 对已注册的名字静默跳过，与 tools/list 工具一致
        assert (await mgr.ensure(reg))["fake"] == []
    finally:
        await mgr.close()


async def test_resource_list_pagination_is_followed():
    mgr = MCPManager([_cfg({"FAKE_MCP_RESOURCES": "1", "FAKE_MCP_PAGES": "2"},
                           resources=True)])
    reg = ToolRegistry()
    try:
        await mgr.attach(reg)
        listing = await reg.dispatch("fake__list_resources", {}, _ctx())
        assert "共 3 个资源" in listing.content
        for name in ("readme", "users", "secret"):
            assert name in listing.content
    finally:
        await mgr.close()


async def test_templates_listing_failure_is_tolerated():
    """公布了 resources 却对 templates/list 报错的服务器：资源列表照常返回。"""
    mgr = MCPManager([_cfg({"FAKE_MCP_RESOURCES": "1", "FAKE_MCP_NO_TEMPLATES": "1"},
                           resources=True)])
    reg = ToolRegistry()
    try:
        await mgr.attach(reg)
        listing = await reg.dispatch("fake__list_resources", {}, _ctx())
        assert listing.ok, listing.content
        assert "共 3 个资源、0 个资源模板" in listing.content
        assert "[模板]" not in listing.content
    finally:
        await mgr.close()


async def test_bridged_tools_self_heal_like_plain_tools():
    """缓存型 registry：会话死后桥接工具按名找到新会话，ensure 保持幂等。"""
    mgr = MCPManager([_cfg({"FAKE_MCP_PROMPTS": "1"}, prompts=True)])
    reg = ToolRegistry()
    try:
        await mgr.attach(reg)
        await mgr._sessions["fake"].close()
        assert not mgr.status()["fake"]["alive"]
        listing = await reg.dispatch("fake__list_prompts", {}, _ctx())
        assert listing.ok and "greet" in listing.content
        assert mgr.status()["fake"]["alive"]
        names_before = set(reg.names())
        assert (await mgr.ensure(reg))["fake"] == []
        assert set(reg.names()) == names_before
    finally:
        await mgr.close()


async def test_bridged_tool_failures_map_like_tools_call():
    mgr = MCPManager([_cfg({"FAKE_MCP_RESOURCES": "1", "FAKE_MCP_PROMPTS": "1"},
                           resources=True, prompts=True)])
    reg = ToolRegistry()
    try:
        await mgr.attach(reg)

        unknown = await reg.dispatch("fake__read_resource", {"uri": "file:///nope"}, _ctx())
        assert unknown.ok is False and unknown.summary == "MCP 调用失败"
        assert "fake·read_resource 调用异常" in unknown.content
        assert "unknown resource" in unknown.content

        bad_prompt = await reg.dispatch("fake__get_prompt", {"name": "nope"}, _ctx())
        assert bad_prompt.ok is False and bad_prompt.summary == "MCP 调用失败"
        assert "unknown prompt" in bad_prompt.content

        missing = await reg.dispatch("fake__read_resource", {}, _ctx())
        assert missing.ok is False and missing.summary == "参数校验失败"

        mgr.configs["fake"].command = ["/nonexistent/binary"]
        await mgr._sessions["fake"].close()
        dead = await reg.dispatch("fake__list_prompts", {}, _ctx())
        assert dead.ok is False and dead.summary == "MCP 服务器已断开"
        assert "list_prompts 不可用" in dead.content
    finally:
        await mgr.close()


def test_config_flags_round_trip_and_oauth_needs_http():
    text = json.dumps([{"name": "s", "url": "https://mcp.example.com/mcp",
                        "resources": True, "prompts": True, "oauth": True,
                        "oauth_scopes": "read write",
                        "oauth_client_id": "cid", "oauth_client_secret": "cs",
                        "oauth_redirect_uri": "http://127.0.0.1:1/callback"}])
    cfg = parse_servers(text)[0]
    assert (cfg.resources, cfg.prompts, cfg.oauth) == (True, True, True)
    assert cfg.oauth_scopes == "read write"
    assert (cfg.oauth_client_id, cfg.oauth_client_secret) == ("cid", "cs")
    assert cfg.oauth_redirect_uri == "http://127.0.0.1:1/callback"

    plain = parse_servers('{"s": {"url": "https://mcp.example.com/mcp"}}')[0]
    assert (plain.resources, plain.prompts, plain.oauth) == (False, False, False)
    assert plain.oauth_scopes is None and plain.oauth_client_id is None

    with pytest.raises(ValueError, match="oauth"):
        MCPServerConfig(name="s", command=["x"], oauth=True)
