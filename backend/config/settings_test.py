"""Test settings: same as production settings, with safe local defaults injected first."""

import os
import uuid

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-secret-key")
os.environ.setdefault("CACHE_KEY_PREFIX", "adgen-test")
os.environ.setdefault("CHANNELS_PREFIX", "adgen-test")
# Unique per test session: the test DB restarts id sequences every run, so blob keys repeat, and
# create-only upload SAS URLs (correctly) refuse to overwrite blobs left by an earlier run.
os.environ.setdefault("AZURE_STORAGE_CONTAINER", f"adgen-test-{uuid.uuid4().hex[:12]}")

from config.settings import *  # noqa: E402,F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # fast tests only
