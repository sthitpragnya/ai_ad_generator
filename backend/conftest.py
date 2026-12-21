import json

import pytest
from django.core.cache import cache
from django.test import Client

PASSWORD = "correct-horse-battery-9"


@pytest.fixture(autouse=True)
def _fake_llm(monkeypatch):
    """Tests never call a paid provider, whatever .env says."""
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("MEDIA_PROVIDER", "fake")


@pytest.fixture(autouse=True)
def _clear_cache():
    """Throttle counters live in the cache; isolate them per test."""
    cache.clear()
    yield
    cache.clear()


class ApiClient(Client):
    """Django test client (real middleware + sessions) with JSON helpers for /api/v1."""

    prefix = "/api/v1"

    def _url(self, path: str) -> str:
        return path if path.startswith(self.prefix) else f"{self.prefix}{path}"

    def get_json(self, path, **kw):
        return self.get(self._url(path), **kw)

    def post_json(self, path, data=None, **kw):
        return self.post(self._url(path), json.dumps(data or {}), "application/json", **kw)

    def put_json(self, path, data=None, **kw):
        return self.put(self._url(path), json.dumps(data or {}), "application/json", **kw)

    def patch_json(self, path, data=None, **kw):
        return self.patch(self._url(path), json.dumps(data or {}), "application/json", **kw)

    def delete_json(self, path, **kw):
        return self.delete(self._url(path), **kw)


@pytest.fixture
def api():
    return ApiClient()


@pytest.fixture
def allow_email(db):
    from accounts.models import AllowedEmail

    def _allow(email: str, active: bool = True):
        return AllowedEmail.objects.create(email=email, is_active=active)

    return _allow


@pytest.fixture
def make_user(db, allow_email):
    """Create an allowlisted user through the real registration service."""
    from accounts.services import register_user

    def _make(email: str):
        allow_email(email)
        return register_user(email=email, password=PASSWORD)

    return _make


@pytest.fixture
def login(make_user):
    """Return an ApiClient logged in as a freshly registered user, plus the user."""

    def _login(email: str):
        user = make_user(email)
        client = ApiClient()
        client.force_login(user)
        return client, user

    return _login
