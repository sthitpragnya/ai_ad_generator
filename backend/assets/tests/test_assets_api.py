"""Asset upload/download against the real Azurite emulator (docker compose) — no SDK mocks."""

import urllib.request

import pytest
from django.test import override_settings

from conftest import ApiClient

pytestmark = pytest.mark.django_db

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 120
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 120
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 120
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 120


@pytest.fixture(scope="session", autouse=True)
def _storage_container(django_db_blocker):
    from assets import storage

    with django_db_blocker.unblock():
        storage.ensure_container()
    yield
    from django.conf import settings

    storage.service().delete_container(settings.AZURE_STORAGE_CONTAINER)


@pytest.fixture
def alice(login):
    client, user = login("a@test.dev")
    p1 = client.post_json("/projects", {"name": "P1"}).json()
    p2 = client.post_json("/projects", {"name": "P2"}).json()
    return client, p1["id"], p2["id"]


@pytest.fixture
def bob(login):
    return login("b@test.dev")[0]


def http_put(url: str, data: bytes, content_type: str) -> int:
    """What the browser does: a raw PUT of the bytes to the SAS URL."""
    req = urllib.request.Request(
        url,
        data=data,
        method="PUT",
        headers={"x-ms-blob-type": "BlockBlob", "Content-Type": content_type},
    )
    with urllib.request.urlopen(req) as resp:
        return resp.status


def http_get(url: str) -> bytes:
    with urllib.request.urlopen(url) as resp:
        return resp.read()


def start_upload(client, project_id, filename, content_type, size, kind=None):
    body = {"filename": filename, "content_type": content_type, "size": size}
    if kind:
        body["kind"] = kind
    return client.post_json(f"/projects/{project_id}/assets/uploads", body)


def upload(client, project_id, filename, content_type, data, kind=None):
    started = start_upload(client, project_id, filename, content_type, len(data), kind)
    assert started.status_code == 201, started.content
    payload = started.json()
    assert http_put(payload["upload_url"], data, content_type) == 201
    done = client.post_json(f"/projects/{project_id}/assets/{payload['asset']['id']}/complete")
    return done


# --- starting an upload -------------------------------------------------------


def test_start_upload_creates_pending_asset_with_project_scoped_key(alice):
    from assets.models import Asset

    client, p1, _ = alice
    resp = start_upload(client, p1, "logo.png", "image/png", 128, kind="logo")

    assert resp.status_code == 201
    body = resp.json()
    assert body["asset"]["status"] == "pending"
    assert body["asset"]["kind"] == "logo"
    assert "sig=" in body["upload_url"]
    asset = Asset.objects.get(pk=body["asset"]["id"])
    ws = asset.project.workspace_id
    assert asset.storage_key == f"workspaces/{ws}/projects/{p1}/assets/{asset.pk}/logo.png"


@pytest.mark.parametrize("content_type", ["image/svg+xml", "application/pdf", "text/html"])
def test_start_upload_rejects_disallowed_content_types(alice, content_type):
    client, p1, _ = alice

    resp = start_upload(client, p1, "x.bin", content_type, 10)

    assert resp.status_code == 400


def test_start_upload_rejects_files_over_the_kind_limit(alice):
    client, p1, _ = alice
    limits = {"image": 100, "logo": 100, "video": 100, "audio": 100}

    with override_settings(ASSET_MAX_BYTES=limits):
        resp = start_upload(client, p1, "big.mp4", "video/mp4", 101)

    assert resp.status_code == 400
    assert "too large" in resp.json()["detail"].lower()


def test_start_upload_rejects_kind_that_does_not_match_content_type(alice):
    client, p1, _ = alice

    resp = start_upload(client, p1, "clip.mp4", "video/mp4", 10, kind="logo")

    assert resp.status_code == 400


def test_filename_is_sanitised_in_the_storage_key(alice):
    from assets.models import Asset

    client, p1, _ = alice
    resp = start_upload(client, p1, "../../evil name?.png", "image/png", 10)

    key = Asset.objects.get(pk=resp.json()["asset"]["id"]).storage_key
    assert ".." not in key
    assert key.endswith("/evil_name_.png")


# --- completing an upload -----------------------------------------------------


def test_upload_then_complete_marks_asset_ready(alice):
    client, p1, _ = alice

    resp = upload(client, p1, "hero.png", "image/png", PNG)

    assert resp.status_code == 200
    assert resp.json()["status"] == "ready"
    assert resp.json()["size_bytes"] == len(PNG)


def test_complete_before_upload_is_a_conflict_and_stays_pending(alice):
    client, p1, _ = alice
    started = start_upload(client, p1, "hero.png", "image/png", len(PNG)).json()

    resp = client.post_json(f"/projects/{p1}/assets/{started['asset']['id']}/complete")

    assert resp.status_code == 409
    assert client.get_json(f"/projects/{p1}/assets").json()["items"][0]["status"] == "pending"


def test_complete_with_size_mismatch_marks_asset_failed(alice):
    client, p1, _ = alice
    started = start_upload(client, p1, "hero.png", "image/png", 10).json()
    http_put(started["upload_url"], PNG, "image/png")

    resp = client.post_json(f"/projects/{p1}/assets/{started['asset']['id']}/complete")

    assert resp.status_code == 400
    assert client.get_json(f"/projects/{p1}/assets").json()["items"][0]["status"] == "failed"


def test_complete_rejects_bytes_that_are_not_the_declared_type(alice):
    client, p1, _ = alice

    resp = upload(client, p1, "fake.png", "image/png", b"<html>not a png</html>" + b" " * 100)

    assert resp.status_code == 400
    assert client.get_json(f"/projects/{p1}/assets").json()["items"][0]["status"] == "failed"


def test_upload_url_cannot_overwrite_the_blob_after_it_was_validated(alice):
    import urllib.error

    client, p1, _ = alice
    started = start_upload(client, p1, "hero.png", "image/png", len(PNG)).json()
    http_put(started["upload_url"], PNG, "image/png")
    client.post_json(f"/projects/{p1}/assets/{started['asset']['id']}/complete")

    with pytest.raises(urllib.error.HTTPError) as exc:
        http_put(started["upload_url"], b"<script>alert(1)</script>", "text/html")

    assert exc.value.code in (403, 409)


def test_complete_is_idempotent_for_ready_assets(alice):
    client, p1, _ = alice
    asset = upload(client, p1, "hero.png", "image/png", PNG).json()

    again = client.post_json(f"/projects/{p1}/assets/{asset['id']}/complete")

    assert again.status_code == 200 and again.json()["status"] == "ready"


# --- listing / download / delete ----------------------------------------------


def test_assets_are_scoped_to_their_project_and_filterable_by_kind(alice):
    client, p1, p2 = alice
    upload(client, p1, "hero.png", "image/png", PNG)
    upload(client, p1, "clip.mp4", "video/mp4", MP4)

    p1_items = client.get_json(f"/projects/{p1}/assets").json()["items"]
    videos = client.get_json(f"/projects/{p1}/assets?kind=video").json()["items"]

    assert sorted(a["original_filename"] for a in p1_items) == ["clip.mp4", "hero.png"]
    assert [a["original_filename"] for a in videos] == ["clip.mp4"]
    assert client.get_json(f"/projects/{p2}/assets").json()["items"] == []


def test_download_returns_a_url_that_serves_the_bytes(alice):
    client, p1, _ = alice
    asset = upload(client, p1, "track.wav", "audio/wav", WAV).json()

    resp = client.get_json(f"/projects/{p1}/assets/{asset['id']}/download")

    assert resp.status_code == 200
    assert http_get(resp.json()["url"]) == WAV


def test_download_of_a_pending_asset_is_a_conflict(alice):
    client, p1, _ = alice
    started = start_upload(client, p1, "hero.png", "image/png", 10).json()

    resp = client.get_json(f"/projects/{p1}/assets/{started['asset']['id']}/download")

    assert resp.status_code == 409


def test_delete_hides_the_asset(alice):
    client, p1, _ = alice
    asset = upload(client, p1, "hero.jpg", "image/jpeg", JPEG).json()

    assert client.delete_json(f"/projects/{p1}/assets/{asset['id']}").status_code == 204
    assert client.get_json(f"/projects/{p1}/assets").json()["items"] == []
    assert client.get_json(f"/projects/{p1}/assets/{asset['id']}/download").status_code == 404


def test_delete_is_blocked_while_the_brand_kit_uses_the_asset_as_logo(alice):
    client, p1, _ = alice
    logo = upload(client, p1, "logo.png", "image/png", PNG, kind="logo").json()
    client.put_json(f"/projects/{p1}/brand-kit", {"logo_asset_id": logo["id"]})

    resp = client.delete_json(f"/projects/{p1}/assets/{logo['id']}")

    assert resp.status_code == 409


# --- brand kit logo -----------------------------------------------------------


def test_brand_kit_logo_accepts_a_ready_image_from_the_same_project(alice):
    client, p1, p2 = alice
    logo = upload(client, p1, "logo.png", "image/png", PNG, kind="logo").json()

    resp = client.put_json(f"/projects/{p1}/brand-kit", {"logo_asset_id": logo["id"]})

    assert resp.status_code == 200
    assert resp.json()["logo_asset_id"] == logo["id"]
    assert client.get_json(f"/projects/{p2}/brand-kit").json()["logo_asset_id"] is None


def test_brand_kit_logo_rejects_an_asset_from_another_project(alice):
    client, p1, p2 = alice
    logo = upload(client, p1, "logo.png", "image/png", PNG, kind="logo").json()

    resp = client.put_json(f"/projects/{p2}/brand-kit", {"logo_asset_id": logo["id"]})

    assert resp.status_code == 400


def test_brand_kit_logo_rejects_pending_or_non_image_assets(alice):
    client, p1, _ = alice
    pending = start_upload(client, p1, "logo.png", "image/png", 10).json()["asset"]
    video = upload(client, p1, "clip.mp4", "video/mp4", MP4).json()

    for asset in (pending, video):
        resp = client.put_json(f"/projects/{p1}/brand-kit", {"logo_asset_id": asset["id"]})
        assert resp.status_code == 400


# --- tenant isolation ---------------------------------------------------------


def test_other_users_cannot_touch_my_project_assets(alice, bob):
    client, p1, _ = alice
    asset = upload(client, p1, "hero.png", "image/png", PNG).json()
    base = f"/projects/{p1}/assets"

    assert start_upload(bob, p1, "x.png", "image/png", 10).status_code == 404
    assert bob.get_json(base).status_code == 404
    assert bob.post_json(f"{base}/{asset['id']}/complete").status_code == 404
    assert bob.get_json(f"{base}/{asset['id']}/download").status_code == 404
    assert bob.delete_json(f"{base}/{asset['id']}").status_code == 404
    assert client.get_json(base).json()["items"][0]["status"] == "ready"


def test_an_asset_is_not_reachable_through_another_projects_url(alice):
    client, p1, p2 = alice
    asset = upload(client, p1, "hero.png", "image/png", PNG).json()

    assert client.get_json(f"/projects/{p2}/assets/{asset['id']}/download").status_code == 404
    assert client.delete_json(f"/projects/{p2}/assets/{asset['id']}").status_code == 404


def test_assets_require_authentication(alice):
    _, p1, _ = alice

    assert ApiClient().get_json(f"/projects/{p1}/assets").status_code == 401
