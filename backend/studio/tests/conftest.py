import pytest


@pytest.fixture
def alice(login):
    return login("a@test.dev")


@pytest.fixture
def bob(login):
    return login("b@test.dev")


@pytest.fixture
def project(alice):
    client, _ = alice
    resp = client.post_json("/projects", {"name": "Summer launch"})
    assert resp.status_code == 201, resp.content
    return resp.json()


BRIEF = {
    "objective": "Launch the zero-sugar summer flavour",
    "audience": "Gen Z beach-goers",
    "platform": "TikTok",
    "duration_seconds": 30,
    "key_message": "All the taste, none of the sugar",
    "cta": "Grab one today",
    "mandatory_points": ["Zero sugar"],
    "notes": "",
}


@pytest.fixture
def with_brief(alice, project):
    client, _ = alice
    resp = client.put_json(f"/projects/{project['id']}/brief", BRIEF)
    assert resp.status_code == 200, resp.content
    return project
