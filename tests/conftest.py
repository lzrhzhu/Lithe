"""Shared fixtures for the kernel suite.

The Messages transport remembers, per gateway (base_url) and — for what is
a property of the model behind it — per (base_url, model), which request
shapes were rejected. The memory lives for the process so it outlives the
per-run transport instance; tests share fake base_urls and model names, so
each one starts from and leaves a clean memory."""
from __future__ import annotations

import asyncio

import pytest


@pytest.fixture
def slow_spawn(monkeypatch):
    """Stretch every process start to ~0.3 s, so that a cancel can be made
    to land inside the start itself — the window in which a cancelled
    creation used to wait forever on Windows with Python 3.11 and later
    (``lithe.bundles.command._spawn`` says why)."""
    real = asyncio.create_subprocess_exec

    async def slow(*argv, **options):
        await asyncio.sleep(0.3)
        return await real(*argv, **options)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", slow)


@pytest.fixture(autouse=True)
def _fresh_transport_memory():
    from lithe.transports import anthropic

    def clear() -> None:
        anthropic._cache_ttl_rejects.clear()
        anthropic._cache_control_rejects.clear()
        anthropic._adaptive_models.clear()
        anthropic._no_thinking_models.clear()
        anthropic._sampling_rejects.clear()

    clear()
    yield
    clear()
