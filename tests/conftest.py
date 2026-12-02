"""Shared test setup."""

import pytest


@pytest.fixture(scope="session")
def _no_models(tmp_path_factory):
    return tmp_path_factory.mktemp("ollama-models")


@pytest.fixture(autouse=True)
def _empty_model_store(_no_models, monkeypatch):
    """Ollama's model store is read from disk (``nova.brain.store``): tests see an empty one, never the laptop's.
    A test that needs models builds its own tree and points ``OLLAMA_MODELS`` (or ``root=``) at it."""
    monkeypatch.setenv("OLLAMA_MODELS", str(_no_models))
