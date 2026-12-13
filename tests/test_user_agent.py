"""The kernel's name on the wire: ``User-Agent: lithe/<version>`` on every
request to a model endpoint, and whose word wins.

Through 0.4.0 only the OpenCode Go frontend named the kernel — OpenCode
asks clients to identify themselves — and every other request went out
under httpx's stock ``python-httpx/<version>``. The name is the client's,
not one gateway's: it is put on where the protocol frontends assemble
their headers (:func:`lithe.wire.name_request`), so every frontend carries
it — the OpenCode Go frontend included, which adds nothing of its own for
it — and so do the perception calls and the files upload. (The conformance
suite holds every frontend's every request to it. ``download`` keeps a
name of its own, ``lithe-download/<version>``: it speaks to file servers,
not to models.)

The host's word wins: a ``User-Agent`` in ``LLMConfig.default_headers``, in
any spelling of the name, and a client the host configured to introduce
itself; one header, never two.
"""
from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import httpx
import pytest

import lithe
from lithe import AgentContext, LLMConfig, ToolRegistry, __version__, user_agent
from lithe.bundles.documents import register_document_tools
from lithe.bundles.images import register_image_tools
from lithe.bundles.workspace import Workspace
from lithe.transports.anthropic import _ANTHROPIC_VERSION, anthropic_headers
from lithe.wire import bearer_headers, name_request

from _conformance import PACKS, drive
from _fakes import mock_async_clients

NAME = f"lithe/{__version__}"
NAMED = {"User-Agent": NAME}
STOCK = f"python-httpx/{httpx.__version__}"
PACK_IDS = [pack.name for pack in PACKS]
EVERY = pytest.mark.parametrize("pack", PACKS, ids=PACK_IDS)
BOTH = pytest.mark.parametrize("stream", [False, True], ids=["plain", "stream"])


# -- the name, and whose word wins, on the helpers --------------------------------


def test_the_kernel_s_name_is_its_own_name_and_version():
    assert user_agent() == NAME
    # exported where the header builder is, for a host naming itself beside it
    assert lithe.user_agent is user_agent


@pytest.mark.parametrize("spelling", ["User-Agent", "user-agent", "USER-AGENT"])
def test_a_header_the_host_already_set_is_left_as_it_is(spelling):
    headers = {spelling: "host/1.0"}
    assert name_request(headers) is headers
    assert headers == {spelling: "host/1.0"}


def test_the_name_goes_on_once_where_nothing_else_names_the_request():
    assert name_request({}) == NAMED
    assert name_request({}, None) == NAMED
    assert name_request({}, object()) == NAMED
    assert name_request({}, SimpleNamespace()) == NAMED
    # headers that cannot be read as such name nobody
    assert name_request({}, SimpleNamespace(headers=["a", "b"])) == NAMED


async def test_a_client_the_host_configured_to_introduce_itself_is_left_to_it():
    assert name_request({}, SimpleNamespace(headers={"User-Agent": "my-app/2"})) == {}
    assert name_request({}, SimpleNamespace(headers={"user-agent": "my-app/2"})) == {}
    assert name_request({}, SimpleNamespace(headers={"X-App": "thesis"})) == NAMED
    # httpx's own stock name is nobody's word: the kernel's replaces it
    assert name_request({}, SimpleNamespace(headers={"User-Agent": STOCK})) == NAMED
    # the real thing, not a stand-in: the stock name is not a guess at httpx
    async with httpx.AsyncClient() as client:
        assert name_request({}, client) == NAMED
    async with httpx.AsyncClient(headers={"User-Agent": "my-app/2"}) as client:
        assert name_request({}, client) == {}


async def test_both_header_builders_name_the_request():
    assert bearer_headers("k") == {
        "Authorization": "Bearer k", "Content-Type": "application/json", **NAMED}
    assert bearer_headers("k", {"user-agent": "host/1.0"}) == {
        "Authorization": "Bearer k", "Content-Type": "application/json",
        "user-agent": "host/1.0"}
    assert anthropic_headers("k") == {
        "x-api-key": "k", "anthropic-version": _ANTHROPIC_VERSION,
        "Content-Type": "application/json", **NAMED}
    async with httpx.AsyncClient(headers={"User-Agent": "my-app/2"}) as client:
        assert "User-Agent" not in bearer_headers("k", client=client)


# -- through every frontend: the host's word ---------------------------------------


@BOTH
@EVERY
@pytest.mark.parametrize("spelling", ["User-Agent", "user-agent"])
async def test_the_host_s_own_header_wins_on_every_frontend(pack, stream, spelling):
    run = await drive(pack, stream=stream, kind="text",
                      default_headers={spelling: "host/1.0"})
    assert run.status == "done", run.events[-1]
    (request,) = run.requests
    assert request["user_agent"] == ["host/1.0"]


@BOTH
@EVERY
async def test_a_client_the_host_named_is_left_to_it_on_every_frontend(pack, stream):
    run = await drive(pack, stream=stream, kind="text",
                      client_headers={"User-Agent": "my-app/2"})
    assert run.status == "done", run.events[-1]
    (request,) = run.requests
    assert request["user_agent"] == ["my-app/2"]


@BOTH
@EVERY
async def test_the_host_s_header_wins_over_its_client_too(pack, stream):
    run = await drive(pack, stream=stream, kind="text",
                      default_headers={"user-agent": "host/1.0"},
                      client_headers={"User-Agent": "my-app/2"})
    (request,) = run.requests
    assert request["user_agent"] == ["host/1.0"]


@BOTH
@EVERY
async def test_a_stock_client_is_named_by_the_kernel_on_every_request(pack, stream):
    run = await drive(pack, stream=stream)
    assert run.status == "done", run.events[-1]
    assert [r["user_agent"] for r in run.requests] == [[NAME]] * 2


# -- the calls the bundles make ----------------------------------------------------


def _answer(request: httpx.Request) -> httpx.Response:
    """The files upload's id, then each protocol's own minimal answer."""
    if request.url.path.endswith("/files"):
        return httpx.Response(200, json={"id": "file-9"})
    if request.url.path.endswith("/messages"):
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": "一个方块。"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1}})
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": "一个方块。"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})


def _png() -> bytes:
    ihdr = struct.pack(">IIBBBBB", 3, 2, 8, 2, 0, 0, 0)  # RGB, 8 bit
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00" * 4


def _pdf() -> bytes:
    return (b"%PDF-1.4\n<< /Type /Page /MediaBox [0 0 595 842] >>\n"
            b"<< /Type /Pages /Kids [] /Count 0 >>\n%%EOF")


async def test_the_perception_call_names_the_kernel(tmp_path, monkeypatch):
    """图像和文档的模型调用走配置所指的前端，自建客户端时同样带内核的名字；
    宿主在 default_headers 里设了 User-Agent，就是宿主的。"""
    ws = Workspace(tmp_path)
    ws.write_bytes("fig.png", _png())
    ws.write_bytes("plan.pdf", _pdf())
    sent = mock_async_clients(monkeypatch, _answer)
    for headers, expected in ((None, NAME), ({"User-Agent": "host/1.0"}, "host/1.0")):
        ctx = AgentContext(run_id="r", user_id="u")
        images, documents = ToolRegistry(), ToolRegistry()
        register_image_tools(images, lambda ctx: ws, llm_config=LLMConfig(
            model="deepseek-flash", base_url="https://api.deepseek.com", api_key="k",
            transport="deepseek", default_headers=headers))
        register_document_tools(documents, lambda ctx: ws, llm_config=LLMConfig(
            model="deepseek-flash", base_url="https://api.deepseek.com", api_key="k",
            transport="deepseek", default_headers=headers), document_format="inline-file")
        seen = await images.dispatch("analyze_image", {"path": "fig.png", "question": "?"}, ctx)
        read = await documents.dispatch(
            "analyze_document", {"path": "plan.pdf", "question": "?"}, ctx)
        assert seen.ok and read.ok, (seen.content, read.content)
        for request in sent[-2:]:
            assert request.headers.get_list("user-agent") == [expected]


async def test_the_files_upload_names_the_kernel_too(tmp_path, monkeypatch):
    """files-api 的两步：上传和随后的模型调用都带内核的名字，上传仍是 multipart。"""
    ws = Workspace(tmp_path)
    ws.write_bytes("plan.pdf", _pdf())
    sent = mock_async_clients(monkeypatch, _answer)
    reg = ToolRegistry()
    register_document_tools(reg, lambda ctx: ws, llm_config=LLMConfig(
        model="m", base_url="http://relay.test/v1", api_key="k",
        transport="chat"), document_format="files-api")
    res = await reg.dispatch(
        "analyze_document", {"path": "plan.pdf", "question": "?"},
        AgentContext(run_id="r", user_id="u"))
    assert res.ok, res.content
    upload, call = sent
    assert str(upload.url) == "http://relay.test/v1/files"
    assert upload.headers.get_list("user-agent") == [NAME]
    assert upload.headers["authorization"] == "Bearer k"
    assert "multipart/form-data" in upload.headers["content-type"]
    assert call.headers.get_list("user-agent") == [NAME]
    block = json.loads(call.content)["messages"][0]["content"][0]
    assert block == {"type": "file", "file": {"file_id": "file-9"}}
