"""Block network calls. Tests read fixtures or build series in memory."""

import urllib.request

import pytest


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("network is blocked in tests")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
