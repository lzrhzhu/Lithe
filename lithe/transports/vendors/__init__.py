"""Vendor frontends: one self-contained module per vendor endpoint.

A *frontend* implements the :class:`~lithe.transports.base.LLMTransport`
protocol for one endpoint. For the three wire protocols as their makers
document them, the frontend is the protocol's own module
(``openai_chat`` — which doubles as the generic fallback for an endpoint
nothing is known about —, ``openai_responses``, ``anthropic``). For every
other vendor, it is a module in this package, and that module is the
vendor's *whole* difference from the plain protocol, read top to bottom:

- endpoint and auth — how the address is built, which auth header, the
  fixed headers;
- request body — the codec's standard body plus this vendor's fields;
- outbound messages — what this vendor needs of assistant turns and tool
  results that the protocol does not say;
- response decoding — the codec's parse plus this vendor's reasoning
  fields;
- per-model rules — the model-level differences, in a small table in the
  same file.

Two rules keep vendor differences from reaching each other, and two tests
in ``tests/test_transport_structure.py`` hold them:

- a vendor module never imports another vendor module, and never subclasses
  a transport: it calls the shared codecs, the :mod:`lithe.wire` helpers and
  the protocol frontends — plain calls and composition, nothing inherited.
  A change to one vendor cannot reach another. (A change inside a protocol
  frontend reaches every frontend that speaks that protocol, a vendor's
  included: that is what the conformance suite, ``tests/_conformance.py``,
  runs every frontend through.)
- the shared layers (:mod:`lithe.transports.codecs`, :mod:`lithe.wire`) name
  no vendor. What one vendor does differently is that vendor's frontend's
  business.

This package is the registry: vendor name → frontend class, consulted by
:func:`lithe.transports.make_transport` after the three protocol names, so
``LLMConfig(transport="<vendor>")`` reaches a frontend the way
``transport="chat"`` does. A vendor joins in two lines — its module, and
one entry in :data:`FRONTENDS` here, the one place allowed to import it —
and only once each of its differences was checked against the live
endpoint: a frontend states what an endpoint does, it does not probe for
it. A vendor whose differences are still unverified does not join; until
then that endpoint is served by the generic fallback (``transport="chat"``),
which probes, and its checks wait in ``examples/verify_vendors.py``. One
frontend is here on the documentation alone — Kimi Code's, whose
subscription rules out the scripted calls a check is — and its file says so
at its head.

A name says the endpoint that was checked, no wider. Five have joined:
OpenCode Go — the Go subscription's root
(:mod:`lithe.transports.vendors.opencode_go`), which says Go because only
that root was verified, its pay-as-you-go root joining under a name of its
own once it is checked; DeepSeek's official endpoint
(:mod:`lithe.transports.vendors.deepseek`), whose one difference from the
chat-completions protocol is that the chain of thought has to go back with
a tool loop; DashScope's Beijing region
(:mod:`lithe.transports.vendors.dashscope_beijing`), which says Beijing
because only that region was verified and whose one difference is that
whether the chain of thought goes back is each model's own rule; Moonshot's
Kimi open platform on its mainland-China root
(:mod:`lithe.transports.vendors.moonshot_cn`), which says ``cn`` because a
key belongs to its platform and only that one was verified, and whose one
difference is that the chain of thought goes back — read by every model,
required by none; and the Kimi Code API on its mainland-China root
(:mod:`lithe.transports.vendors.kimi_code_cn`), the membership
subscription's endpoint, which requires the chain in a tool loop, and
which says ``cn`` because its overseas root is a host's ``base_url`` away —
neither having been asked.
"""
from __future__ import annotations

from collections.abc import Callable

from lithe.transports.base import LLMTransport
from lithe.transports.vendors.dashscope_beijing import DashScopeBeijingTransport
from lithe.transports.vendors.deepseek import DeepSeekTransport
from lithe.transports.vendors.kimi_code_cn import KimiCodeCnTransport
from lithe.transports.vendors.moonshot_cn import MoonshotCnTransport
from lithe.transports.vendors.opencode_go import OpenCodeGoTransport

# Vendor name → frontend class. Keys are the names ``LLMConfig.transport``
# and ``make_transport`` accept alongside "chat" / "responses" / "messages";
# values are zero-argument factories (the frontend classes take none).
FRONTENDS: dict[str, Callable[[], LLMTransport]] = {
    "dashscope_beijing": DashScopeBeijingTransport,
    "deepseek": DeepSeekTransport,
    "kimi_code_cn": KimiCodeCnTransport,
    "moonshot_cn": MoonshotCnTransport,
    "opencode_go": OpenCodeGoTransport,
}


def frontend_names() -> tuple[str, ...]:
    """Registered vendor names, sorted (error messages, listings, tests)."""
    return tuple(sorted(FRONTENDS))


__all__ = ["FRONTENDS", "frontend_names"]
