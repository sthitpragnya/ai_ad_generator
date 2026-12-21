import pytest
from django.contrib.auth import get_user_model

from conftest import PASSWORD, ApiClient

pytestmark = pytest.mark.django_db

User = get_user_model()
GENERIC_REGISTER_ERROR = "Registration is not available for this email."


# --- register ---------------------------------------------------------------


def test_register_rejects_email_not_on_allowlist(api):
    resp = api.post_json("/auth/register", {"email": "c@test.dev", "password": PASSWORD})

    assert resp.status_code == 400
    assert resp.json()["detail"] == GENERIC_REGISTER_ERROR
    assert not User.objects.filter(email__iexact="c@test.dev").exists()


def test_register_rejects_inactive_allowlist_entry(api, allow_email):
    allow_email("a@test.dev", active=False)

    resp = api.post_json("/auth/register", {"email": "a@test.dev", "password": PASSWORD})

    assert resp.status_code == 400
    assert resp.json()["detail"] == GENERIC_REGISTER_ERROR


def test_register_creates_user_workspace_and_owner_membership(api, allow_email):
    from workspaces.models import WorkspaceMembership

    allow_email("a@test.dev")

    resp = api.post_json("/auth/register", {"email": "a@test.dev", "password": PASSWORD})

    assert resp.status_code == 201
    assert resp.json()["email"] == "a@test.dev"
    user = User.objects.get(email="a@test.dev")
    membership = WorkspaceMembership.objects.get(user=user)
    assert membership.role == "owner"
    assert membership.workspace.name


def test_register_logs_the_user_in(api, allow_email):
    allow_email("a@test.dev")
    api.post_json("/auth/register", {"email": "a@test.dev", "password": PASSWORD})

    assert api.get_json("/auth/me").status_code == 200


def test_register_matches_allowlist_case_insensitively_and_normalises_email(api, allow_email):
    allow_email("Alice@Test.dev")

    resp = api.post_json("/auth/register", {"email": "ALICE@test.DEV", "password": PASSWORD})

    assert resp.status_code == 201
    assert User.objects.get().email == "alice@test.dev"


def test_register_twice_is_rejected_with_the_generic_error(api, make_user):
    make_user("a@test.dev")

    resp = api.post_json("/auth/register", {"email": "A@test.dev", "password": PASSWORD})

    assert resp.status_code == 400
    assert resp.json()["detail"] == GENERIC_REGISTER_ERROR
    assert User.objects.count() == 1


def test_register_rejects_weak_password(api, allow_email):
    allow_email("a@test.dev")

    resp = api.post_json("/auth/register", {"email": "a@test.dev", "password": "password"})

    assert resp.status_code == 400
    assert "password" in resp.json()["detail"].lower()
    assert not User.objects.exists()


# --- login / me / logout ----------------------------------------------------


def test_login_with_correct_password_starts_a_session(api, make_user):
    make_user("a@test.dev")

    resp = api.post_json("/auth/login", {"email": "A@Test.dev", "password": PASSWORD})

    assert resp.status_code == 200
    me = api.get_json("/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "a@test.dev"


def test_login_with_wrong_password_is_rejected(api, make_user):
    make_user("a@test.dev")

    resp = api.post_json("/auth/login", {"email": "a@test.dev", "password": "wrong-password-1"})

    assert resp.status_code == 401
    assert api.get_json("/auth/me").status_code == 401


def test_login_is_refused_when_allowlist_entry_is_deactivated(api, make_user):
    from accounts.models import AllowedEmail

    make_user("a@test.dev")
    AllowedEmail.objects.filter(email="a@test.dev").update(is_active=False)

    resp = api.post_json("/auth/login", {"email": "a@test.dev", "password": PASSWORD})

    assert resp.status_code == 401


def test_deactivating_allowlist_entry_ends_an_existing_session(login):
    from accounts.models import AllowedEmail

    client, _ = login("a@test.dev")
    assert client.get_json("/auth/me").status_code == 200

    AllowedEmail.objects.filter(email="a@test.dev").update(is_active=False)

    assert client.get_json("/auth/me").status_code == 401
    # The session is flushed, not just refused once.
    AllowedEmail.objects.filter(email="a@test.dev").update(is_active=True)
    assert client.get_json("/auth/me").status_code == 401


def test_login_is_throttled_after_five_attempts_per_email(make_user):
    make_user("a@test.dev")
    statuses = []
    for i in range(6):
        # A fresh client per attempt so only the per-email throttle can trip
        client = ApiClient(REMOTE_ADDR=f"10.0.0.{i + 1}")
        resp = client.post_json("/auth/login", {"email": "a@test.dev", "password": "nope-nope-1"})
        statuses.append(resp.status_code)

    assert statuses[:5] == [401] * 5
    assert statuses[5] == 429


def test_login_is_throttled_after_five_attempts_per_ip(make_user):
    make_user("a@test.dev")
    client = ApiClient(REMOTE_ADDR="10.9.9.9")
    statuses = [
        client.post_json("/auth/login", {"email": f"x{i}@test.dev", "password": "nope"}).status_code
        for i in range(6)
    ]

    assert statuses[5] == 429


def test_logout_ends_the_session(login):
    client, _ = login("a@test.dev")

    assert client.post_json("/auth/logout").status_code == 204
    assert client.get_json("/auth/me").status_code == 401


def test_me_requires_authentication(api):
    assert api.get_json("/auth/me").status_code == 401


# --- CSRF -------------------------------------------------------------------


def test_login_requires_csrf_token(make_user):
    make_user("a@test.dev")
    client = ApiClient(enforce_csrf_checks=True)

    resp = client.post_json("/auth/login", {"email": "a@test.dev", "password": PASSWORD})

    assert resp.status_code == 403


def test_login_succeeds_with_csrf_token_from_csrf_endpoint(make_user):
    make_user("a@test.dev")
    client = ApiClient(enforce_csrf_checks=True)

    client.get_json("/auth/csrf")
    token = client.cookies["csrftoken"].value
    resp = client.post_json(
        "/auth/login", {"email": "a@test.dev", "password": PASSWORD}, HTTP_X_CSRFTOKEN=token
    )

    assert resp.status_code == 200


def test_register_is_throttled_per_ip():
    client = ApiClient(REMOTE_ADDR="10.8.8.8")
    bodies = [{"email": f"r{i}@test.dev", "password": PASSWORD} for i in range(6)]
    statuses = [client.post_json("/auth/register", body).status_code for body in bodies]

    assert statuses[:5] == [400] * 5
    assert statuses[5] == 429
