"""Protocol codecs: the pure, vendor-blind translation between the kernel's
chat-shaped messages and each wire format.

One module per protocol — :mod:`~lithe.transports.codecs.chat_completions`,
:mod:`~lithe.transports.codecs.responses`, :mod:`~lithe.transports.codecs.messages`
— holding what the protocol's own specification says: how a request body is
spelled, how a response body parses back into the unified result, how the
stream events of that protocol assemble. Every function is a pure one, dicts
in and dicts out: no I/O, no configuration, no logging.

Two rules hold the layer honest, and two tests in
``tests/test_transport_structure.py`` enforce the second:

- **Data in, never policy.** A codec signature carries no switch for "whether
  to replay reasoning", "which spelling to use" or the like. When a vendor
  document — not the protocol — decides how a request looks, that decision
  belongs to that vendor's frontend (:mod:`lithe.transports.vendors`, or one
  of the three protocol modules), which hands the codec the resulting data.
- **No vendor names.** What one vendor does differently from the protocol is
  that vendor's frontend's business; a codec that knows a vendor is a codec
  that has started accumulating the conditional branches this layer exists to
  keep out.
"""
