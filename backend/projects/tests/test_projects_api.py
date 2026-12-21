import pytest
from django.db import IntegrityError

from conftest import ApiClient

pytestmark = pytest.mark.django_db


@pytest.fixture
def alice(login):
    return login("a@test.dev")


@pytest.fixture
def bob(login):
    return login("b@test.dev")


def _create(client, name="Summer launch", **extra):
    resp = client.post_json("/projects", {"name": name, **extra})
    assert resp.status_code == 201, resp.content
    return resp.json()


# --- projects -----------------------------------------------------------------


def test_create_project_returns_it_with_an_empty_brand_kit(alice):
    from brandkits.models import BrandKit

    client, _ = alice
    project = _create(client, client_name="Acme")

    assert project["name"] == "Summer launch"
    assert project["client_name"] == "Acme"
    assert project["archived_at"] is None
    kit = BrandKit.objects.get(project_id=project["id"])
    assert kit.colors == [] and kit.claims == []


def test_list_returns_only_my_projects(alice, bob):
    a_client, _ = alice
    b_client, _ = bob
    _create(a_client, "A1")
    _create(a_client, "A2")
    _create(b_client, "B1")

    names = [p["name"] for p in a_client.get_json("/projects").json()["items"]]

    assert sorted(names) == ["A1", "A2"]


def test_rename_project(alice):
    client, _ = alice
    project = _create(client)

    resp = client.patch_json(f"/projects/{project['id']}", {"name": "Renamed"})

    assert resp.status_code == 200
    assert client.get_json(f"/projects/{project['id']}").json()["name"] == "Renamed"


def test_archive_hides_project_from_default_list_but_keeps_brand_kit(alice):
    from brandkits.models import BrandKit

    client, _ = alice
    project = _create(client)

    resp = client.post_json(f"/projects/{project['id']}/archive")

    assert resp.status_code == 200
    assert resp.json()["archived_at"] is not None
    assert client.get_json("/projects").json()["items"] == []
    archived = client.get_json("/projects?include_archived=true").json()["items"]
    assert [p["id"] for p in archived] == [project["id"]]
    assert BrandKit.objects.filter(project_id=project["id"]).exists()


@pytest.mark.parametrize("name", ["", "   ", "x" * 121])
def test_project_name_must_be_non_blank_and_at_most_120_chars(alice, name):
    client, _ = alice

    resp = client.post_json("/projects", {"name": name})

    assert resp.status_code == 422


def test_projects_require_authentication():
    assert ApiClient().get_json("/projects").status_code == 401


# --- brand kit ----------------------------------------------------------------


def test_get_and_update_brand_kit(alice):
    client, _ = alice
    project = _create(client)
    url = f"/projects/{project['id']}/brand-kit"

    resp = client.put_json(
        url,
        {
            "product_url": "https://acme.test/widget",
            "colors": ["#ff0000", "#00ff00"],
            "claims": ["Ships in 24h"],
            "tone_notes": "Playful",
        },
    )

    assert resp.status_code == 200
    kit = client.get_json(url).json()
    assert kit["colors"] == ["#FF0000", "#00FF00"]
    assert kit["claims"] == ["Ships in 24h"]
    assert kit["product_url"] == "https://acme.test/widget"


def test_brand_kit_rejects_invalid_colour(alice):
    client, _ = alice
    project = _create(client)

    resp = client.put_json(f"/projects/{project['id']}/brand-kit", {"colors": ["red"]})

    assert resp.status_code == 422


def test_a_project_cannot_have_a_second_brand_kit(alice):
    from brandkits.models import BrandKit
    from projects.models import Project

    client, _ = alice
    project = Project.objects.get(pk=_create(client)["id"])

    with pytest.raises(IntegrityError):
        BrandKit.objects.create(project=project)


def test_brand_kits_are_independent_per_project(alice):
    client, _ = alice
    p1, p2 = _create(client, "P1"), _create(client, "P2")

    client.put_json(f"/projects/{p1['id']}/brand-kit", {"colors": ["#111111"]})

    assert client.get_json(f"/projects/{p2['id']}/brand-kit").json()["colors"] == []


# --- tenant isolation ---------------------------------------------------------

CROSS_TENANT_CALLS = [
    ("get_json", "/projects/{id}", None),
    ("patch_json", "/projects/{id}", {"name": "hijack"}),
    ("post_json", "/projects/{id}/archive", None),
    ("get_json", "/projects/{id}/brand-kit", None),
    ("put_json", "/projects/{id}/brand-kit", {"colors": ["#000000"]}),
]


@pytest.mark.parametrize(("method", "path", "body"), CROSS_TENANT_CALLS)
def test_other_users_projects_are_404(alice, bob, method, path, body):
    a_client, _ = alice
    b_client, _ = bob
    project = _create(a_client)

    call = getattr(b_client, method)
    url = path.format(id=project["id"])
    resp = call(url, body) if body is not None or method != "get_json" else call(url)

    assert resp.status_code == 404
    unchanged = a_client.get_json(f"/projects/{project['id']}").json()
    assert unchanged["name"] == "Summer launch" and unchanged["archived_at"] is None
    assert a_client.get_json(f"/projects/{project['id']}/brand-kit").json()["colors"] == []
