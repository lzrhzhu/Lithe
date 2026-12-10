"""lithe.bundles.images: tool-tier image perception.

Pinning (a) the stdlib-only header probe for every supported container
(PNG/JPEG/GIF/BMP/WEBP), (b) the analyze_image wire shape (OpenAI image_url
data-URL block + text), (c) the (hash, question, detail) answer cache, and
(d) the degradation paths — non-image, oversized, no-llm_config registration.
All VLM calls are faked; no network."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import httpx
import pytest

from lithe import AgentContext, LLMConfig, ToolRegistry
from lithe.bundles.images import probe_image, register_image_tools
from lithe.bundles.workspace import Workspace

from _fakes import mock_async_clients


# --- hand-built minimal images (headers only; probe never decodes pixels) ---

def _png(w: int = 3, h: int = 2, ppu: int | None = None) -> bytes:
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)  # RGB, 8bit
    out = b"\x89PNG\r\n\x1a\n"
    out += struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00" * 4
    if ppu:
        phys = struct.pack(">IIB", ppu, ppu, 1)
        out += struct.pack(">I", 9) + b"pHYs" + phys + b"\x00" * 4
    return out


def _jpeg(w: int = 640, h: int = 480, dpi: int = 300) -> bytes:
    jfif = (b"JFIF\x00" + b"\x01\x02" + b"\x01"
            + struct.pack(">HH", dpi, dpi) + b"\x00\x00")
    sof = b"\x08" + struct.pack(">HH", h, w) + b"\x03" + (
        b"\x01\x22\x00\x02\x11\x01\x03\x11\x01")
    return (b"\xff\xd8"
            + b"\xff\xe0" + struct.pack(">H", len(jfif) + 2) + jfif
            + b"\xff\xc0" + struct.pack(">H", len(sof) + 2) + sof
            + b"\xff\xd9")


def _gif(w: int = 10, h: int = 20) -> bytes:
    return b"GIF89a" + struct.pack("<HH", w, h) + b"\x00" * 3


def _bmp(w: int = 8, h: int = -6) -> bytes:  # negative height = top-down
    return b"BM" + b"\x00" * 16 + struct.pack("<ii", w, h) + b"\x00" * 8


def _webp_vp8l(w: int = 5, h: int = 7) -> bytes:
    bits = (w - 1) | ((h - 1) << 14)
    payload = b"\x2f" + struct.pack("<I", bits)
    body = b"WEBP" + b"VP8L" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _ctx() -> AgentContext:
    return AgentContext(run_id="r", user_id="u")


# --- probe_image ---

def test_probe_png():
    info = probe_image(_png(1024, 768, ppu=11811))  # 11811 ppm ≈ 300 dpi
    assert info["format"] == "PNG"
    assert (info["width"], info["height"]) == (1024, 768)
    assert info["color_type"] == "RGB"
    assert info["bit_depth"] == 8
    assert info["dpi"] == (300.0, 300.0)


def test_probe_jpeg():
    info = probe_image(_jpeg(640, 480, dpi=300))
    assert info["format"] == "JPEG"
    assert (info["width"], info["height"]) == (640, 480)
    assert info["dpi"] == (300.0, 300.0)
    assert info["progressive"] is False


def test_probe_gif_bmp_webp():
    assert probe_image(_gif(10, 20))["width"] == 10
    bmp = probe_image(_bmp(8, -6))
    assert (bmp["width"], bmp["height"]) == (8, 6)
    wl = probe_image(_webp_vp8l(5, 7))
    assert (wl["format"], wl["width"], wl["height"], wl["lossless"]) == \
        ("WEBP", 5, 7, True)


def test_probe_unknown():
    assert probe_image(b"hello world, definitely not an image")["format"] is None
    assert probe_image(b"")["format"] is None


# --- image_info tool ---

async def test_image_info_roundtrip(tmp_path):
    ws = Workspace(tmp_path)
    ws.write_bytes("fig.png", _png(1024, 768, ppu=11811))
    reg = ToolRegistry()
    register_image_tools(reg, lambda ctx: ws)
    res = await reg.dispatch("image_info", {"path": "fig.png"}, _ctx())
    assert res.ok
    assert "PNG" in res.content and "1024×768" in res.content
    assert "300×300 dpi" in res.content


async def test_image_info_errors(tmp_path):
    ws = Workspace(tmp_path)
    ws.write_bytes("x.txt", b"plain text")
    reg = ToolRegistry()
    register_image_tools(reg, lambda ctx: ws)
    missing = await reg.dispatch("image_info", {"path": "nope.png"}, _ctx())
    assert not missing.ok and "不存在" in missing.content
    binary = await reg.dispatch("image_info", {"path": "x.txt"}, _ctx())
    assert not binary.ok and "图片格式" in binary.content
    escape = await reg.dispatch("image_info", {"path": "../etc"}, _ctx())
    assert not escape.ok


# --- analyze_image tool ---

def _fake_chat(calls: list):
    async def fake(client, *, base_url, api_key, model, messages, **kw):
        calls.append({"base_url": base_url, "model": model,
                      "messages": messages})
        return {"choices": [{"message": {
            "content": "<think>hidden</think>图中是一条上升的折线。"}}]}
    return fake


def _registry_with_vision(ws, monkeypatch, calls, **kw):
    # the bundle calls the chat client through ChatCompletionsTransport,
    # which resolves it from its home module — patch it there
    monkeypatch.setattr("lithe.transports.openai_chat.chat_completion",
                        _fake_chat(calls))
    reg = ToolRegistry()
    register_image_tools(reg, lambda ctx: ws, llm_config=LLMConfig(
        model="vision-model", base_url="http://vlm.test/v1",
        api_key="k"), **kw)
    return reg


async def test_analyze_image_wire_shape_and_think_strip(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    ws.write_bytes("fig.png", _png())
    calls: list = []
    reg = _registry_with_vision(ws, monkeypatch, calls)
    res = await reg.dispatch(
        "analyze_image", {"path": "fig.png", "question": "图里是什么",
                          "detail": "low"}, _ctx())
    assert res.ok
    assert res.content == "图中是一条上升的折线。"  # <think> stripped
    sent = calls[0]["messages"][0]
    assert sent["role"] == "user"
    assert [b["type"] for b in sent["content"]] == ["image_url", "text"]
    assert sent["content"][0]["image_url"]["url"].startswith(
        "data:image/png;base64,")
    assert sent["content"][0]["image_url"]["detail"] == "low"
    assert sent["content"][1]["text"] == "图里是什么"
    assert calls[0]["model"] == "vision-model"


async def test_analyze_image_cache(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    ws.write_bytes("fig.png", _png())
    calls: list = []
    reg = _registry_with_vision(ws, monkeypatch, calls)
    same = {"path": "fig.png", "question": "图里是什么"}
    r1 = await reg.dispatch("analyze_image", same, _ctx())
    r2 = await reg.dispatch("analyze_image", same, _ctx())
    assert len(calls) == 1  # second hit served from cache
    assert r1.content == r2.content
    await reg.dispatch(
        "analyze_image", {"path": "fig.png", "question": "换个问题"}, _ctx())
    assert len(calls) == 2  # new question misses
    await reg.dispatch(
        "analyze_image", {"path": "fig.png", "question": "图里是什么",
                          "detail": "high"}, _ctx())
    assert len(calls) == 3  # different detail misses


async def test_analyze_image_guards(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    ws.write_bytes("big.png", _png())
    ws.write_bytes("x.txt", b"text")
    calls: list = []
    reg = _registry_with_vision(ws, monkeypatch, calls, max_image_bytes=8)
    big = await reg.dispatch(
        "analyze_image", {"path": "big.png", "question": "?"}, _ctx())
    assert not big.ok and "图片过大" in big.summary
    nonimg = await reg.dispatch(
        "analyze_image", {"path": "x.txt", "question": "?"}, _ctx())
    assert not nonimg.ok and "非图片" in nonimg.summary
    noq = await reg.dispatch("analyze_image", {"path": "big.png"}, _ctx())
    assert not noq.ok
    assert calls == []  # every guard fired before any HTTP request


async def test_no_llm_config_registers_info_only(tmp_path):
    ws = Workspace(tmp_path)
    reg = ToolRegistry()
    register_image_tools(reg, lambda ctx: ws)
    assert "image_info" in reg.names()
    assert "analyze_image" not in reg.names()
    res = await reg.dispatch("analyze_image", {"path": "x"}, _ctx())
    assert not res.ok  # unknown tool


# --- the frontend the configuration names ----------------------------------------

_GO = "https://opencode.ai/inference/go"


def _reply(request: httpx.Request) -> httpx.Response:
    """Each protocol's own minimal answer, by the path the request took."""
    if request.url.path.endswith("/messages"):
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": "图中是一个方块。"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1}})
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": "图中是一个方块。"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})


async def test_the_call_takes_the_platform_frontend_s_path_and_session(
    tmp_path, monkeypatch,
):
    """感知调用走配置所指的前端：OpenCode Go 上是它自己的路径、Bearer 和会话头。
    会话标识的取法与运行时相同：上下文里的跨运行值、配置里的、运行的 id。"""
    ws = Workspace(tmp_path)
    ws.write_bytes("fig.png", _png())
    sent = mock_async_clients(monkeypatch, _reply)
    for configured, on_context, expected in ((None, None, "r"), ("cfg-s", None, "cfg-s"),
                                             (None, "ctx-s", "ctx-s"),
                                             ("cfg-s", "ctx-s", "ctx-s")):
        reg = ToolRegistry()
        register_image_tools(reg, lambda ctx: ws, llm_config=LLMConfig(
            model="qwen3.8-flash", base_url=_GO, api_key="k",
            transport="opencode_go", session_id=configured))
        ctx = AgentContext(run_id="r", user_id="u",
                           extra={"session_id": on_context} if on_context else {})
        res = await reg.dispatch(
            "analyze_image", {"path": "fig.png", "question": "?"}, ctx)
        assert res.ok, res.content
        assert res.content == "图中是一个方块。"
        request = sent[-1]
        assert str(request.url) == _GO + "/openai/v1/chat/completions"
        assert request.headers["x-opencode-session"] == expected
        assert request.headers["authorization"] == "Bearer k"
        body = json.loads(request.content)
        assert body["model"] == "qwen3.8-flash"
        assert body["messages"][0]["content"][0]["type"] == "image_url"


async def test_the_model_s_protocol_is_followed_and_the_block_translated(
    tmp_path, monkeypatch,
):
    ws = Workspace(tmp_path)
    ws.write_bytes("fig.png", _png())
    sent = mock_async_clients(monkeypatch, _reply)
    reg = ToolRegistry()
    register_image_tools(reg, lambda ctx: ws, llm_config=LLMConfig(
        model="claude-haiku-5-5", base_url=_GO, api_key="k",
        transport="opencode_go", protocol="messages"))
    res = await reg.dispatch(
        "analyze_image", {"path": "fig.png", "question": "?"}, _ctx())
    assert res.ok and res.content == "图中是一个方块。"
    (request,) = sent
    assert str(request.url) == _GO + "/anthropic/v1/messages"
    image = json.loads(request.content)["messages"][0]["content"][0]
    assert image["type"] == "image"
    assert image["source"]["type"] == "base64"
    assert image["source"]["media_type"] == "image/png" and image["source"]["data"]


async def test_a_host_transport_is_the_one_asked(tmp_path):
    """宿主自己的传输层实例同样被问到；写在 protocol 之前的实现收不到新参数。"""
    ws = Workspace(tmp_path)
    ws.write_bytes("fig.png", _png())
    asked: list[dict] = []

    class _Host:
        async def complete(self, client, *, base_url, api_key, model, messages,
                           attempts=1, sleep_429=0.0, sleep_err=0.0,
                           extra_body=None, extra_headers=None, session_id=None):
            asked.append(dict(model=model, base_url=base_url, session_id=session_id))
            return {"content": "来自宿主的传输层", "tool_calls": [], "usage": {}}

    reg = ToolRegistry()
    register_image_tools(reg, lambda ctx: ws, llm_config=LLMConfig(
        model="m", base_url="http://x", api_key="k", transport=_Host(),
        protocol="messages"))
    res = await reg.dispatch(
        "analyze_image", {"path": "fig.png", "question": "?"}, _ctx())
    assert res.ok and res.content == "来自宿主的传输层"
    assert asked == [dict(model="m", base_url="http://x", session_id="r")]


# --------------------------------------------------------------------------- #
# images
# --------------------------------------------------------------------------- #

_PNG_MIN = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" +
            (4).to_bytes(4, "big") + (3).to_bytes(4, "big") +
            b"\x08\x06\x00\x00\x00")


async def test_analyze_image_detail_auto_shares_cache_key(tmp_path,
                                                           monkeypatch):
    from lithe.bundles.images import register_image_tools
    from lithe.bundles.workspace import Workspace
    ws = Workspace(tmp_path)
    ws.write_bytes("img.png", _PNG_MIN)
    reg = ToolRegistry()
    register_image_tools(
        reg, lambda ctx: ws,
        llm_config=LLMConfig(model="m", base_url="x", api_key="k"))
    calls = {"n": 0}

    async def fake_completion(client, **kw):
        calls["n"] += 1
        return {"choices": [{"message": {"content": "看到一张图"}}]}

    # the bundle now calls the chat client through ChatCompletionsTransport,
    # which resolves it from its home module — patch it there
    monkeypatch.setattr("lithe.transports.openai_chat.chat_completion",
                        fake_completion)
    r1 = await reg.dispatch("analyze_image",
                            {"path": "img.png", "question": "是什么",
                             "detail": "auto"}, _ctx())
    r2 = await reg.dispatch("analyze_image",
                            {"path": "img.png", "question": "是什么"}, _ctx())
    assert r1.ok and r2.ok
    assert calls["n"] == 1, "detail=auto 与缺省是同一缓存键，不得重复付费"


async def test_image_info_probe_window_bounded(tmp_path):
    from lithe.bundles.images import _PROBE_WINDOW, register_image_tools
    from lithe.bundles.workspace import Workspace
    ws = Workspace(tmp_path)
    ws.write_bytes("big.png", _PNG_MIN + b"\x00" * (_PROBE_WINDOW + 65536))
    reg = ToolRegistry()
    register_image_tools(reg, lambda ctx: ws)
    res = await reg.dispatch("image_info", {"path": "big.png"}, _ctx())
    assert res.ok
    assert "PNG" in res.content and "4×3" in res.content


async def test_analyze_image_oversize_refused_by_stat(tmp_path):
    from lithe.bundles.images import register_image_tools
    from lithe.bundles.workspace import Workspace
    ws = Workspace(tmp_path)
    ws.write_bytes("huge.png", _PNG_MIN + b"\x00" * 1024)  # 先写小文件
    reg = ToolRegistry()
    read_bytes_calls = {"n": 0}
    orig_read = Path.read_bytes

    def counting_read(self):
        read_bytes_calls["n"] += 1
        return orig_read(self)

    register_image_tools(
        reg, lambda ctx: ws, max_image_bytes=8,
        llm_config=LLMConfig(model="m", base_url="x", api_key="k"))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "read_bytes", counting_read)
        res = await reg.dispatch("analyze_image",
                                 {"path": "huge.png", "question": "?"}, _ctx())
    assert not res.ok and "超过上限" in res.content
    assert read_bytes_calls["n"] == 0, "超限应先 stat 拒绝，不整读文件"
