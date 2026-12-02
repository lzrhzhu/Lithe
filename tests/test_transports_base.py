"""Transport-shared contract: usage normalization across gateway shapes
(chat / responses, cached-token details, dirty values) and the
make_transport factory."""
from __future__ import annotations

import httpx
import pytest

from lithe.transports import (
    ChatCompletionsTransport, ResponsesTransport, make_transport,
)


# -- usage normalization --------------------------------------------------------


def test_norm_usage_maps_responses_shape():
    from lithe.transports import norm_usage

    u = norm_usage(
        {"input_tokens": 7, "output_tokens": 3, "cost_breakdown": {"total_cost": 0.01}}
    )
    assert u["prompt_tokens"] == 7 and u["completion_tokens"] == 3
    assert u["total_tokens"] == 10  # computed when the vendor omits it
    assert u["cost_breakdown"] == {"total_cost": 0.01}  # extras pass through


def test_norm_usage_completes_chat_shape():
    from lithe.transports import norm_usage

    u = norm_usage({"prompt_tokens": 5, "completion_tokens": 2})
    assert u["total_tokens"] == 7
    assert norm_usage(None) == {}
    assert norm_usage({}) == {}


def test_norm_usage_lifts_cached_tokens():
    from lithe.transports import norm_usage

    # chat-completions shape
    u = norm_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 4,
            "prompt_tokens_details": {"cached_tokens": 80},
        }
    )
    assert u["cached_tokens"] == 80
    # responses shape
    u = norm_usage(
        {
            "input_tokens": 50,
            "output_tokens": 2,
            "input_tokens_details": {"cached_tokens": 30},
        }
    )
    assert u["prompt_tokens"] == 50 and u["completion_tokens"] == 2
    assert u["total_tokens"] == 52
    assert u["cached_tokens"] == 30
    # absent details → no cached_tokens key (not a zero that lies)
    assert "cached_tokens" not in norm_usage({"input_tokens": 5, "output_tokens": 1})


def test_norm_usage_tolerates_dirty_gateway_values():
    from lithe.transports import norm_usage

    # comma-grouped strings, whitespace, floats-as-str and outright garbage
    # degrade to coerced/0 values instead of raising out of the transport
    u = norm_usage(
        {"prompt_tokens": "1,234", "completion_tokens": " 56 ", "total_tokens": "1,290"}
    )
    assert u["prompt_tokens"] == 1234 and u["completion_tokens"] == 56
    assert u["total_tokens"] == 1290
    u = norm_usage({"input_tokens": "junk", "output_tokens": [3]})
    assert u["prompt_tokens"] == 0 and u["completion_tokens"] == 0
    assert u["total_tokens"] == 0
    u = norm_usage(
        {
            "prompt_tokens": 5,
            "completion_tokens": 2,
            "prompt_tokens_details": {"cached_tokens": "1,0"},
            "output_tokens_details": {"reasoning_tokens": "x"},
        }
    )
    assert u["cached_tokens"] == 10 and u["reasoning_tokens"] == 0


def test_norm_usage_adds_back_anthropic_cache_tokens():
    """Anthropic's input_tokens EXCLUDES the cached prefix and reports it in
    cache_read_input_tokens / cache_creation_input_tokens. The transport turns
    caching on for every call, so skipping these under-counted prompt_tokens
    by nearly the whole tool-loop context."""
    from lithe.transports import norm_usage

    u = norm_usage({
        "input_tokens": 500, "output_tokens": 120,
        "cache_creation_input_tokens": 30000, "cache_read_input_tokens": 0,
    })
    assert u["prompt_tokens"] == 30500 and u["completion_tokens"] == 120
    assert u["total_tokens"] == 30620
    assert u["cached_tokens"] == 0 and u["cache_write_tokens"] == 30000

    u = norm_usage({
        "input_tokens": 500, "output_tokens": 120,
        "cache_read_input_tokens": 40000, "cache_creation_input_tokens": 0,
    })
    assert u["prompt_tokens"] == 40500
    assert u["cached_tokens"] == 40000 and u["cache_write_tokens"] == 0
    # both at once add; a gateway total_tokens is left alone
    u = norm_usage({
        "input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 7,
        "cache_creation_input_tokens": 3, "total_tokens": 99,
    })
    assert u["prompt_tokens"] == 20 and u["total_tokens"] == 99
    # zero-valued cache fields change nothing (no cache_write_tokens key lying)
    u = norm_usage({"input_tokens": 5, "output_tokens": 1,
                    "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0})
    assert u["prompt_tokens"] == 5 and "cache_write_tokens" not in u
    # the Messages parser end to end
    from lithe.transports.anthropic import _parse_anthropic

    res = _parse_anthropic({"content": [{"type": "text", "text": "ok"}],
                            "stop_reason": "end_turn",
                            "usage": {"input_tokens": 100, "output_tokens": 20,
                                      "cache_read_input_tokens": 1000,
                                      "cache_creation_input_tokens": 200}})
    assert res["usage"]["prompt_tokens"] == 1300
    assert res["usage"]["cached_tokens"] == 1000


def test_norm_usage_lifts_chat_reasoning_tokens():
    from lithe.transports import norm_usage

    # chat-completions spells the detail completion_tokens_details; only the
    # Responses key was read, so stats.reasoning_tokens stayed 0 on chat
    u = norm_usage({"prompt_tokens": 5, "completion_tokens": 40,
                    "completion_tokens_details": {"reasoning_tokens": 30}})
    assert u["reasoning_tokens"] == 30
    assert "reasoning_tokens" not in norm_usage({"prompt_tokens": 5,
                                                 "completion_tokens": 40})


def test_retry_after_is_clamped():
    """One header must not park a call for an hour (or forever, for `inf`)
    inside the retry loop where only cancellation would break the sleep."""
    import httpx

    from lithe.wire import _RETRY_AFTER_CAP, _retry_after

    def resp(value):
        return httpx.Response(429, headers={"Retry-After": value})

    assert _retry_after(resp("0.05")) == 0.05
    assert _retry_after(resp("3600")) == _RETRY_AFTER_CAP
    assert _retry_after(resp("inf")) is None
    assert _retry_after(resp("nan")) is None
    assert _retry_after(resp("-3")) == 0.0
    assert _retry_after(httpx.Response(429)) is None


# -- factory ------------------------------------------------------------------


def test_make_transport_builtins_and_custom():
    assert isinstance(make_transport("chat"), ChatCompletionsTransport)
    assert isinstance(make_transport("responses"), ResponsesTransport)
    custom = ChatCompletionsTransport()
    assert make_transport(custom) is custom
    with pytest.raises(ValueError):
        make_transport("bogus")


# -- finish / stop reason vocabulary ----------------------------------------------


def test_norm_finish_reason_maps_every_protocol_spelling():
    from lithe.transports import norm_finish_reason

    assert norm_finish_reason("max_tokens") == "length"          # Messages
    assert norm_finish_reason("MAX_TOKENS") == "length"
    assert norm_finish_reason("max_output_tokens") == "length"   # Responses
    assert norm_finish_reason("tool_use") == "tool_calls"
    assert norm_finish_reason("refusal") == "content_filter"
    assert norm_finish_reason("content_filter") == "content_filter"
    assert norm_finish_reason("end_turn") is None
    assert norm_finish_reason("stop_sequence") is None
    assert norm_finish_reason("length") == "length"
    assert norm_finish_reason("stop") == "stop"                  # chat passes through
    assert norm_finish_reason(None) == "" or norm_finish_reason(None) is None
    assert norm_finish_reason("stream_cut") == "stream_cut"


# -- diagnosable HTTP errors ------------------------------------------------------


def test_safe_url_drops_query_and_userinfo():
    from lithe.wire import safe_url

    assert safe_url("https://user:pw@gw.example/v1/x?key=SECRET#frag") == "https://gw.example/v1/x"
    assert safe_url("http://gw:8080/v1") == "http://gw:8080/v1"
    assert safe_url("") == ""


def test_http_error_carries_body_and_redirect_hint():
    from lithe.wire import http_error, raise_for_status

    resp = httpx.Response(401, json={"error": {"message": "Incorrect API key"}},
                          request=httpx.Request("POST", "https://gw/v1/chat/completions?key=S"))
    exc = http_error(resp)
    assert "HTTP 401" in str(exc) and "Incorrect API key" in str(exc)
    assert "key=S" not in str(exc)

    redirect = httpx.Response(
        307, headers={"Location": "https://other.example/v1/chat/completions"},
        request=httpx.Request("POST", "https://gw/v1/chat/completions"))
    with pytest.raises(httpx.HTTPStatusError, match="redirect to https://other.example"):
        raise_for_status(redirect)

    ok = httpx.Response(200, request=httpx.Request("POST", "https://gw/v1"))
    raise_for_status(ok)  # no-op

    def handler(request):
        return httpx.Response(500, text="upstream exploded\n" + "x" * 1000)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        big = client.post("https://gw/v1")
    assert len(str(http_error(big))) < 400, "the body is capped and folded to one line"
