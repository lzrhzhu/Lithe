"""Chat-completions wire: the one-shot client and the transport together --
payload shape (tool_choice never travels without tools), SSE stream assembly
of deltas/tool_calls/usage, stream_options adaptive downgrade, retry
classification (fatal 4xx once, 429 via Retry-After), extra_body /
default_headers passthrough, reasoning_effort emission, multimodal
passthrough and 400 diagnostics. All offline: scripted clients and mocked
httpx only."""
from __future__ import annotations

import json
import time

import httpx
import pytest

from lithe.transports import ChatCompletionsTransport
from lithe.transports.openai_chat import chat_completion, first_content

from _fakes import SSEBytes, CaptureClient, drain, mock_client, sse


def _ok_body(text="ok"):
    return {"choices": [{"message": {"content": text}}]}


# -- finish_reason passthrough ---------------------------------------------------


def test_to_result_carries_finish_reason():
    res = ChatCompletionsTransport._to_result(
        {
            "choices": [{"message": {"content": "hi"}, "finish_reason": "length"}],
            "usage": {},
        }
    )
    assert res["finish_reason"] == "length"
    assert (
        ChatCompletionsTransport._to_result(
            {"choices": [{"message": {"content": "hi"}}]}
        )["finish_reason"]
        is None
    )


async def test_fatal_401_not_retried():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(401, text="bad key")

    async with mock_client(handler) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await chat_completion(client, base_url="http://x", api_key="k",
                                  model="m", messages=[], attempts=3,
                                  sleep_err=0.01)
    assert calls["n"] == 1, "401 重试不可能成功，不应烧掉 attempts"


async def test_fatal_401_still_yields_fallback_after_one_request():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(404, text="no such model")

    async with mock_client(handler) as client:
        data = await chat_completion(client, base_url="http://x", api_key="k",
                                     model="m", messages=[], attempts=3,
                                     fallback="抱歉，模型暂不可用。")
    assert first_content(data) == "抱歉，模型暂不可用。"
    assert calls["n"] == 1


async def test_429_honors_retry_after_header():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.05"},
                                  text="slow down")
        return httpx.Response(200, json=_ok_body())

    started = time.monotonic()
    async with mock_client(handler) as client:
        data = await chat_completion(client, base_url="http://x", api_key="k",
                                     model="m", messages=[], attempts=2)
    elapsed = time.monotonic() - started
    assert calls["n"] == 2 and first_content(data) == "ok"
    # sleep_429=0：若不读 Retry-After 会立刻重试；此处必须等满服务器要求
    assert elapsed >= 0.045


async def test_500_then_success_is_retried():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json=_ok_body())

    async with mock_client(handler) as client:
        data = await chat_completion(client, base_url="http://x", api_key="k",
                                     model="m", messages=[], attempts=2,
                                     sleep_err=0.01)
    assert calls["n"] == 2 and first_content(data) == "ok"


async def test_malformed_200_is_retryable():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"choices": []})  # 网关坏响应
        return httpx.Response(200, json=_ok_body())

    async with mock_client(handler) as client:
        data = await chat_completion(client, base_url="http://x", api_key="k",
                                     model="m", messages=[], attempts=2)
    assert calls["n"] == 2 and first_content(data) == "ok"


async def test_streamed_tool_calls_leave_id_none_for_single_synthesis():
    """The streaming assembler must not mint per-response call_0 ids — the
    runtime's normalize step owns id synthesis."""
    from lithe.transports.openai_chat import iter_chat_completion

    def handler(request):
        sse = (
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
            '"function":{"name":"f","arguments":"{\\"a\\":"}}]}}]}\n\n'
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
            '"function":{"arguments":"1}"}}]}}]}\n\n'
            'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=sse,
                              headers={"content-type": "text/event-stream"})

    async with mock_client(handler) as c:
        result = None
        async for part in iter_chat_completion(c, base_url="http://x",
                                                api_key="k", model="m",
                                                messages=[]):
            if "result" in part:
                result = part["result"]
    tcs = result["choices"][0]["message"]["tool_calls"]
    assert tcs[0]["id"] is None, "streaming 侧不得自行合成 id"
    assert tcs[0]["function"]["arguments"] == '{"a":1}'


_CHAT_FRAMES = [
    'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n',
    'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n',
    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1",'
    '"function":{"name":"echo","arguments":"{\\"x\\":"}}]}}]}\n\n',
    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
    '"function":{"arguments":"1}"}}]}}]}\n\n',
    'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}],'
    '"usage":{"total_tokens":9}}\n\n',
    "data: [DONE]\n\n",
]


async def test_chat_complete_stream_assembles_deltas_toolcalls_usage():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return sse(_CHAT_FRAMES)

    async with mock_client(handler) as client:
        t = ChatCompletionsTransport()
        deltas, result = await drain(
            t.complete_stream(
                client,
                base_url="http://gw",
                api_key="k",
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                tools=[
                    {"type": "function", "function": {"name": "echo", "parameters": {}}}
                ],
            )
        )

    assert deltas == ["Hel", "lo"]
    assert result["content"] == "Hello"
    assert result["tool_calls"] == [
        {
            "id": "c1",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"x":1}'},
        }
    ]
    assert result["usage"]["total_tokens"] == 9
    # payload asked to stream and requested in-stream usage
    assert seen[0]["stream"] is True
    assert seen[0]["stream_options"] == {"include_usage": True}


async def test_chat_stream_options_adaptive_downgrade():
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if "stream_options" in body:
            return httpx.Response(400, text="stream_options unsupported")
        return sse(_CHAT_FRAMES)

    t = ChatCompletionsTransport()
    async with mock_client(handler) as client:
        deltas, result = await drain(
            t.complete_stream(
                client,
                base_url="http://gw",
                api_key="k",
                model="m",
                messages=[{"role": "user", "content": "hi"}],
            )
        )
    assert result["content"] == "Hello" and deltas == ["Hel", "lo"]
    assert t._include_usage is False
    # 第一次带 stream_options 被 400，第二次省略后成功
    assert len(requests) == 2
    assert "stream_options" in requests[0] and "stream_options" not in requests[1]
    # the downgrade is remembered: the next streamed call omits it up front
    async with mock_client(handler) as client:
        await drain(
            t.complete_stream(
                client,
                base_url="http://gw",
                api_key="k",
                model="m",
                messages=[{"role": "user", "content": "hi"}],
            )
        )
    assert len(requests) == 3


async def test_chat_stream_retries_429_before_first_delta():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, text="slow down")
        return sse(_CHAT_FRAMES)

    async with mock_client(handler) as client:
        t = ChatCompletionsTransport()
        deltas, result = await drain(
            t.complete_stream(
                client,
                base_url="http://gw",
                api_key="k",
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                attempts=2,
                sleep_429=0.01,
            )
        )
    assert calls["n"] == 2
    assert deltas == ["Hel", "lo"] and result["content"] == "Hello"


def test_chat_payload_omits_tool_choice_without_tools():
    """OpenAI 端点拒绝「有 tool_choice 无 tools」（400）：零工具 host 与
    max-steps 收尾调用（tool_choice="none"）都不能带上该字段。"""
    t = ChatCompletionsTransport()
    extra = t._payload_extra(None, "none", None, None)
    assert "tools" not in extra and "tool_choice" not in extra
    extra = t._payload_extra([], "auto", None, None)
    assert "tool_choice" not in extra
    extra = t._payload_extra(
        [{"type": "function", "function": {"name": "e"}}], "auto", None, None
    )
    assert extra["tool_choice"] == "auto"


async def test_chat_stream_options_downgrade_not_triggered_by_401():
    """只有 400 才可能是 stream_options 字段被拒；401 直接上抛，
    不翻转 _include_usage、不重发请求。"""
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        body = json.loads(request.content)
        assert "stream_options" in body  # 首帧仍带
        return httpx.Response(401, text="bad key")

    t = ChatCompletionsTransport()
    async with mock_client(handler) as client:
        try:
            await drain(
                t.complete_stream(
                    client,
                    base_url="http://gw",
                    api_key="k",
                    model="m",
                    messages=[{"role": "user", "content": "hi"}],
                )
            )
        except httpx.HTTPStatusError:
            pass
        else:
            raise AssertionError("401 should raise")
    assert calls["n"] == 1
    assert t._include_usage is True, "401 不得触发 stream_options 降级"


async def test_chat_extra_body_and_default_headers():
    client = CaptureClient(
        {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
    t = ChatCompletionsTransport()
    res = await t.complete(client, base_url="http://gw", api_key="k",
                           model="m",
                           messages=[{"role": "user", "content": "hi"}],
                           temperature=0.2,
                           extra_body={"top_p": 0.9, "enable_thinking": False},
                           extra_headers={"HTTP-Referer": "https://app"})
    assert res["content"] == "ok"
    p = client.posts[0]["json"]
    assert p["top_p"] == 0.9 and p["enable_thinking"] is False
    assert p["temperature"] == 0.2  # 内部字段照常存在
    h = client.posts[0]["headers"]
    assert h["HTTP-Referer"] == "https://app"
    assert h["Authorization"] == "Bearer k" and h["Content-Type"]


async def test_extra_body_cannot_override_internal_keys():
    client = CaptureClient(
        {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
    t = ChatCompletionsTransport()
    await t.complete(client, base_url="http://gw", api_key="k", model="m",
                     messages=[{"role": "user", "content": "hi"}],
                     tools=[{"type": "function",
                             "function": {"name": "e", "parameters": {}}}],
                     tool_choice="auto", temperature=0.5,
                     extra_body={"tool_choice": "none", "tools": [],
                                 "temperature": 0.0})
    p = client.posts[0]["json"]
    assert p["tool_choice"] == "auto"
    assert p["tools"] and p["tools"][0]["function"]["name"] == "e"
    assert p["temperature"] == 0.5


async def test_chat_stream_extra_body_and_headers():
    frames = ['data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
              'data: [DONE]\n\n']
    seen = []

    def handler(request):
        seen.append((json.loads(request.content), request.headers))
        return httpx.Response(200, content=SSEBytes(frames))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    t = ChatCompletionsTransport()
    deltas, result = await drain(t.complete_stream(
        client, base_url="http://gw", api_key="k", model="m",
        messages=[{"role": "user", "content": "hi"}],
        extra_body={"top_p": 0.9}, extra_headers={"X-Title": "t"}))
    await client.aclose()
    assert deltas == ["ok"] and result["content"] == "ok"
    body, headers = seen[0]
    assert body["top_p"] == 0.9 and body["stream"] is True
    assert headers["x-title"] == "t" and headers["authorization"]


async def test_chat_400_with_extra_body_annotated():
    def handler(request):
        return httpx.Response(
            400, json={"error": {"message":
                                 "Unrecognized request argument supplied: top_q"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    t = ChatCompletionsTransport()
    with pytest.raises(httpx.HTTPStatusError) as ei:
        await t.complete(client, base_url="http://gw", api_key="k", model="m",
                         messages=[{"role": "user", "content": "hi"}],
                         extra_body={"top_q": 0.9})
    await client.aclose()
    exc = ei.value
    # 消息带上提示与字段名；网关响应体里的原始报错也被保留
    assert "extra_body" in str(exc) and "top_q" in str(exc)
    assert "Unrecognized request argument" in str(exc)
    # runtime 读取的 lithe_hint 属性
    assert getattr(exc, "lithe_hint", None) and "top_q" in exc.lithe_hint


async def test_chat_400_without_extra_body_not_annotated():
    def handler(request):
        return httpx.Response(400, json={"error": {"message": "bad payload"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    t = ChatCompletionsTransport()
    with pytest.raises(httpx.HTTPStatusError) as ei:
        await t.complete(client, base_url="http://gw", api_key="k", model="m",
                         messages=[{"role": "user", "content": "hi"}])
    await client.aclose()
    assert "extra_body" not in str(ei.value)
    assert not getattr(ei.value, "lithe_hint", None)


async def test_chat_stream_400_with_extra_body_annotated():
    def handler(request):
        return httpx.Response(400, text="stream rejected")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    t = ChatCompletionsTransport()
    with pytest.raises(httpx.HTTPStatusError) as ei:
        async for _ in t.complete_stream(
                client, base_url="http://gw", api_key="k", model="m",
                messages=[{"role": "user", "content": "hi"}],
                extra_body={"enable_thinking": True}):
            pass
    await client.aclose()
    assert "extra_body" in str(ei.value)
    assert "enable_thinking" in getattr(ei.value, "lithe_hint", "")


async def test_chat_transport_emits_reasoning_effort():
    client = CaptureClient(
        {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
    t = ChatCompletionsTransport()
    await t.complete(client, base_url="http://gw", api_key="k", model="m",
                     messages=[{"role": "user", "content": "hi"}],
                     reasoning_effort="high")
    assert client.posts[0]["json"]["reasoning_effort"] == "high"
    # None → 字段不发
    client2 = CaptureClient(
        {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
    await t.complete(client2, base_url="http://gw", api_key="k", model="m",
                     messages=[{"role": "user", "content": "hi"}])
    assert "reasoning_effort" not in client2.posts[0]["json"]


async def test_chat_transport_passes_multimodal_content_verbatim():
    client = CaptureClient(
        {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})
    t = ChatCompletionsTransport()
    content = [{"type": "text", "text": "hi"},
               {"type": "image_url",
                "image_url": {"url": "data:image/png;base64,AAA"}}]
    await t.complete(client, base_url="http://gw", api_key="k", model="m",
                     messages=[{"role": "user", "content": content}])
    assert client.posts[0]["json"]["messages"][0]["content"] == content


# -- stream failure honesty ---------------------------------------------------


async def _stream(t, client, **kw):
    return await drain(t.complete_stream(
        client, base_url="http://gw", api_key="k", model="m",
        messages=[{"role": "user", "content": "hi"}], **kw))


async def test_chat_stream_in_band_error_frame_raises_instead_of_empty_success():
    """OpenRouter-style relays report a provider failure as an in-band
    {"error": ...} frame followed by [DONE]. It carries no choices, so the
    old `if not choices: continue` turned a gateway error into an empty
    'success' that the runtime then diagnosed as empty_response."""
    calls = []

    def handler(request):
        calls.append(1)
        return sse(['data: {"error":{"message":"Provider returned error","code":502}}\n\n',
                    "data: [DONE]\n\n"])

    async with mock_client(handler) as client:
        t = ChatCompletionsTransport()
        with pytest.raises(RuntimeError, match="Provider returned error"):
            await _stream(t, client, attempts=3)
    assert len(calls) == 3, "a failure before the first delta is retried"


async def test_chat_stream_in_band_error_after_a_delta_is_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return sse([
            'data: {"choices":[{"delta":{"content":"partial"},"index":0}]}\n\n',
            'data: {"error":{"message":"upstream died"}}\n\n', "data: [DONE]\n\n"])

    async with mock_client(handler) as client:
        t = ChatCompletionsTransport()
        with pytest.raises(RuntimeError, match="upstream died"):
            await _stream(t, client, attempts=3)
    assert len(calls) == 1, "deltas already sent: no retry"


async def test_chat_stream_non_sse_body_is_not_parsed_as_zero_chunks():
    """A 200 whose body is a JSON document (a gateway that ignores stream=true
    or reports the failure in the body) must fail loudly, not come back as an
    empty completion."""
    async with mock_client(lambda req: httpx.Response(
            200, json={"error": {"message": "streaming disabled"}},
            headers={"content-type": "application/json"})) as client:
        t = ChatCompletionsTransport()
        with pytest.raises(RuntimeError, match="不是 SSE"):
            await _stream(t, client)
    # no content-type at all (some proxies) keeps the lenient SSE path
    async with mock_client(lambda req: sse(_CHAT_FRAMES)) as client:
        deltas, result = await _stream(ChatCompletionsTransport(), client)
    assert deltas == ["Hel", "lo"] and result["content"] == "Hello"


async def test_chat_stream_400_that_never_clears_keeps_include_usage():
    """The downgrade used to be remembered BEFORE the retry: one unrelated 400
    (an extra_body field, a bad message) switched in-stream usage off for the
    rest of the transport's life. It is remembered only once proven."""
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(400, text="unknown parameter: seed")

    t = ChatCompletionsTransport()
    async with mock_client(handler) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await _stream(t, client, extra_body={"seed": 7})
    assert len(calls) == 2, "one replay, then the failure stands"
    assert t._include_usage is True
    # so the next call still asks for usage up front
    def ok_handler(request):
        calls.append(json.loads(request.content))
        return sse(_CHAT_FRAMES)

    async with mock_client(ok_handler) as client:
        await _stream(t, client)
    assert len(calls) == 3 and "stream_options" in calls[0] and "stream_options" in calls[-1]


async def test_chat_stream_host_stream_options_merge_and_survive_downgrade():
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if body["stream_options"].get("include_usage"):
            return httpx.Response(400, text="include_usage unsupported")
        return sse(_CHAT_FRAMES)

    t = ChatCompletionsTransport()
    async with mock_client(handler) as client:
        deltas, result = await _stream(
            t, client, extra_body={"stream_options": {"include_obfuscation": False}})
    assert result["content"] == "Hello"
    # merged per key (the host's sibling key was previously clobbered)...
    assert requests[0]["stream_options"] == {"include_usage": True,
                                              "include_obfuscation": False}
    # ...and only the internal key leaves on the downgrade
    assert requests[1]["stream_options"] == {"include_obfuscation": False}
    assert t._include_usage is False


async def test_chat_max_tokens_renamed_for_reasoning_models():
    """OpenAI's reasoning models reject the chat-era ``max_tokens`` with a 400
    naming ``max_completion_tokens``; the transport replays in that spelling
    and remembers it once the replay clears."""
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if "max_tokens" in body:
            return httpx.Response(400, json={"error": {"message":(
                "Unsupported parameter: 'max_tokens' is not supported with "
                "this model. Use 'max_completion_tokens' instead.")}})
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "ok"}, "finish_reason": "stop"}]})

    t = ChatCompletionsTransport()
    async with mock_client(handler) as client:
        r = await t.complete(client, base_url="http://gw", api_key="k", model="o9",
                             messages=[{"role": "user", "content": "hi"}],
                             max_tokens=50)
        assert r["content"] == "ok"
    assert requests[0]["max_tokens"] == 50 and "max_completion_tokens" not in requests[0]
    assert requests[1]["max_completion_tokens"] == 50 and "max_tokens" not in requests[1]
    # remembered: the next call sends the accepted spelling up front
    async with mock_client(handler) as client:
        await t.complete(client, base_url="http://gw", api_key="k", model="o9",
                         messages=[{"role": "user", "content": "hi"}],
                         max_tokens=50)
    assert len(requests) == 3 and "max_completion_tokens" in requests[2]
    # a 400 that does not name the field is not a rename request
    t2 = ChatCompletionsTransport()
    async with mock_client(lambda req: httpx.Response(400, text="bad messages")) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await t2.complete(client, base_url="http://gw", api_key="k", model="o9",
                              messages=[{"role": "user", "content": "hi"}],
                              max_tokens=50)
    assert t2._max_tokens_field == "max_tokens"


async def test_base_url_trailing_slash_does_not_double_up():
    client = CaptureClient({"choices": [{"message": {"content": "ok"},
                                         "finish_reason": "stop"}]})
    await ChatCompletionsTransport().complete(
        client, base_url="http://gw/v1/", api_key="k", model="m",
        messages=[{"role": "user", "content": "hi"}])
    assert client.posts[0]["url"] == "http://gw/v1/chat/completions"


# -- stream truncation honesty ---------------------------------------------------


async def test_chat_stream_without_done_marks_delivered_content_as_cut():
    """A relay that closes the stream without [DONE] (upstream failure, proxy
    timeout) used to hand its partial content over as a complete answer."""
    async with mock_client(lambda req: sse([
            'data: {"choices":[{"delta":{"content":"partial ans"}}]}\n\n'])) as client:
        deltas, result = await _stream(ChatCompletionsTransport(), client)
    assert deltas == ["partial ans"] and result["content"] == "partial ans"
    assert result["finish_reason"] == "stream_cut"


async def test_chat_stream_without_done_or_content_is_retryable():
    async with mock_client(lambda req: sse([])) as client:
        with pytest.raises(RuntimeError, match=r"\[DONE\]"):
            await _stream(ChatCompletionsTransport(), client)


async def test_chat_stream_finish_reason_without_done_still_counts_as_complete():
    async with mock_client(lambda req: sse([
            'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'])) as client:
        _, result = await _stream(ChatCompletionsTransport(), client)
    assert result["finish_reason"] == "stop"


# -- error bodies and URLs -------------------------------------------------------


async def test_fatal_error_carries_the_gateway_body_and_a_query_free_url():
    def handler(request):
        return httpx.Response(401, json={"error": {"message":
                                                    "Incorrect API key provided: sk-a***"}})

    async with mock_client(handler) as client:
        with pytest.raises(httpx.HTTPStatusError) as ei:
            await chat_completion(client, base_url="http://gw/v1?key=SECRET",
                                  api_key="k", model="m", messages=[])
    text = str(ei.value)
    assert "Incorrect API key provided" in text
    assert "SECRET" not in text, "the query string never reaches an error message"
    assert "[http://gw/v1]" in text


async def test_redirect_is_diagnosed_not_followed():
    def handler(request):
        return httpx.Response(301, headers={"Location": "https://other.example/v1/chat/completions"})

    async with mock_client(handler) as client:
        with pytest.raises(httpx.HTTPStatusError, match="redirect to https://other.example"):
            await chat_completion(client, base_url="http://gw/v1", api_key="k",
                                  model="m", messages=[])


# -- merge rules and shapes ------------------------------------------------------


async def test_extra_body_cannot_replace_model_or_messages():
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=_ok_body())

    async with mock_client(handler) as client:
        await ChatCompletionsTransport().complete(
            client, base_url="http://gw", api_key="k", model="real-model",
            messages=[{"role": "user", "content": "real task"}],
            extra_body={"model": "other-model", "messages": [], "top_p": 0.5})
    body = requests[0]
    assert body["model"] == "real-model" and body["messages"] == [{"role": "user", "content": "real task"}]
    assert body["top_p"] == 0.5


def test_to_result_flattens_block_list_content():
    res = ChatCompletionsTransport._to_result(
        {"choices": [{"message": {"content": [{"type": "text", "text": "block"}]}}]})
    assert res["content"] == "block"


def test_chat_outbound_strips_the_failed_result_flag():
    from lithe.transports.openai_chat import _chat_outbound

    out = _chat_outbound([
        {"role": "tool", "tool_call_id": "c1", "content": "非法路径", "is_error": True},
        {"role": "tool", "tool_call_id": "c2", "content": "fine"},
    ])
    assert out == [{"role": "tool", "tool_call_id": "c1", "content": "非法路径"},
                   {"role": "tool", "tool_call_id": "c2", "content": "fine"}]
