"""The wire fingerprint: what the built-in protocols put on the wire is not
the transport layer's to change.

``tests/_wire_fingerprint.py`` drives one scripted two-step tool loop
through each built-in protocol, streaming on and off, and records every
HTTP request as the transport sent it — method, URL, the headers the
transport set, the JSON body — plus what the run made of the replies.
``tests/wire_fingerprint.json`` is that recording, taken from the 0.2.3
tree before the transports were reorganized into codecs and frontends. The
kernel's promise to its hosts is that the reorganization — and every vendor
frontend built on top of it — leaves an existing configuration's requests
exactly what they were: a host that changes no code and no config sees no
difference on the wire.

A failure here is a wire change. When one is wanted (a new field, another
header), re-record it from a tree the change is wanted from and say so
alongside the change: from the repository root,

    python -m tests._wire_fingerprint > tests/wire_fingerprint.json
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from _wire_fingerprint import BASE_URLS, capture, capture_one

RECORDING = Path(__file__).with_name("wire_fingerprint.json")


def _recorded() -> dict:
    return json.loads(RECORDING.read_text(encoding="utf-8"))


@pytest.mark.parametrize("mode", ["plain", "stream"])
@pytest.mark.parametrize("protocol", sorted(BASE_URLS))
def test_built_in_protocol_wire_is_what_was_recorded(protocol, mode):
    recorded = _recorded()[protocol][mode]
    # the recording is a real one: a full tool loop, two requests, a run
    # that finished with the scripted answer
    assert [r["method"] for r in recorded["requests"]] == ["POST", "POST"]
    assert recorded["run"]["status"] == "done" and recorded["run"]["final_text"]
    assert capture_one(protocol, stream=(mode == "stream")) == recorded


def test_whole_fingerprint_is_what_was_recorded():
    assert capture() == _recorded()


@pytest.mark.parametrize("mode", ["plain", "stream"])
@pytest.mark.parametrize("protocol", sorted(BASE_URLS))
def test_a_session_id_reaches_none_of_the_builtin_wires(protocol, mode):
    """``LLMConfig.session_id`` is carried to the frontend and put on the
    wire only where an endpoint is known to want it. No built-in endpoint
    is, so a host that sets one — or merely gets the run's id as the
    fallback — must see exactly the recorded requests, header for header."""
    recorded = _recorded()[protocol][mode]
    for session_id in ("sess-7f3a", None):
        assert capture_one(protocol, stream=(mode == "stream"),
                           session_id=session_id) == recorded, session_id
