import pytest

from conftest import ApiClient
from studio.tests.conftest import BRIEF

pytestmark = pytest.mark.django_db


def test_a_new_project_has_no_brief_yet(alice, project):
    client, _ = alice

    resp = client.get_json(f"/projects/{project['id']}/brief")

    assert resp.status_code == 404


def test_put_creates_then_replaces_the_brief(alice, project):
    client, _ = alice
    url = f"/projects/{project['id']}/brief"

    first = client.put_json(url, BRIEF)
    second = client.put_json(url, {**BRIEF, "duration_seconds": 15, "notes": "Keep it light"})

    assert first.status_code == 200 and second.status_code == 200
    got = client.get_json(url).json()
    assert got["duration_seconds"] == 15 and got["notes"] == "Keep it light"
    assert got["objective"] == BRIEF["objective"] and got["mandatory_points"] == ["Zero sugar"]
    assert "updated_at" in got


@pytest.mark.parametrize(
    "bad",
    [{"objective": ""}, {"duration_seconds": 3}, {"duration_seconds": 200}, {"extra_field": 1}],
)
def test_put_validates_the_brief(alice, project, bad):
    client, _ = alice

    resp = client.put_json(f"/projects/{project['id']}/brief", {**BRIEF, **bad})

    assert resp.status_code == 422


def test_brief_requires_authentication(project):
    assert ApiClient().get_json(f"/projects/{project['id']}/brief").status_code == 401
