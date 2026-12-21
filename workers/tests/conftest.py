import pytest


@pytest.fixture(autouse=True)
def _fake_llm(monkeypatch):
    """Tests never call a paid provider, whatever .env says (live test builds its own client)."""
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("MEDIA_PROVIDER", "fake")
