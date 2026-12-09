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
  included.)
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
then its endpoint is served by the generic fallback (``transport="chat"``),
which probes. The registry is empty on that purpose: no vendor's
differences have been checked against its live endpoint yet.
"""
from __future__ import annotations

from collections.abc import Callable

from lithe.transports.base import LLMTransport

# Vendor name → frontend class. Keys are the names ``LLMConfig.transport``
# and ``make_transport`` accept alongside "chat" / "responses" / "messages";
# values are zero-argument factories (the frontend classes take none).
FRONTENDS: dict[str, Callable[[], LLMTransport]] = {}


def frontend_names() -> tuple[str, ...]:
    """Registered vendor names, sorted (error messages, listings, tests)."""
    return tuple(sorted(FRONTENDS))


__all__ = ["FRONTENDS", "frontend_names"]
