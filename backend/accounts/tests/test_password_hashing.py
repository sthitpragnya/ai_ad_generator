"""Production password hashing. Test settings swap in a fast hasher, so these tests opt back
in to the real PASSWORD_HASHERS list from config.settings."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.test import override_settings

from config.settings import PASSWORD_HASHERS as PRODUCTION_HASHERS
from conftest import PASSWORD

pytestmark = pytest.mark.django_db
User = get_user_model()


@override_settings(PASSWORD_HASHERS=PRODUCTION_HASHERS)
def test_new_passwords_are_hashed_with_argon2id(make_user):
    user = make_user("a@test.dev")

    algorithm, variant, *_ = user.password.split("$")
    assert (algorithm, variant) == ("argon2", "argon2id")
    assert PASSWORD not in user.password


@override_settings(PASSWORD_HASHERS=PRODUCTION_HASHERS)
def test_existing_pbkdf2_hash_is_upgraded_to_argon2_on_login(api, allow_email):
    allow_email("a@test.dev")
    legacy = make_password(PASSWORD, hasher="pbkdf2_sha256")
    User.objects.create(email="a@test.dev", password=legacy)

    resp = api.post_json("/auth/login", {"email": "a@test.dev", "password": PASSWORD})

    assert resp.status_code == 200
    assert User.objects.get(email="a@test.dev").password.startswith("argon2$argon2id$")
