"""Studio API: concepts, storyboard versions (append-only checkpoints), refine/restore/approve,
jobs and spend guards. Workflow starts are recorded instead of sent to Temporal; the workflows
themselves are covered in workers/tests/test_studio_workflow.py."""

import uuid

import pytest

from studio import services
from studio.models import Concept, GenerationJob, Storyboard

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def started(monkeypatch):
    calls = []

    async def fake_start(job):
        calls.append(job.pk)

    monkeypatch.setattr(services, "start_workflow", fake_start)
    return calls


def scene(**over):
    return {
        "scene_id": str(uuid.uuid4()),
        "duration_seconds": 10,
        "shot_prompt": "Product on a beach towel",
        "camera": "",
        "vo_line": "",
        "on_screen_text": "",
        "generation_mode": "image_to_video",
        "asset_id": None,
        **over,
    }


def content(n=3, **over):
    return {"title": "Board", "scenes": [scene() for _ in range(n)], **over}


def finish(job_id):
    GenerationJob.objects.filter(pk=job_id).update(status="succeeded")


def concept_for(project_id):
    job = GenerationJob.objects.create(project_id=project_id, kind="concepts", status="succeeded")
    return Concept.objects.create(
        project_id=project_id, job=job, index=0, title="Beach day", hook="h", angle="a"
    )


def version(project_id, n=3, **kw):
    return services.create_version(
        project_id=project_id, content=content(n), source=kw.pop("source", "generated"), **kw
    )


# --- concepts ----------------------------------------------------------------------------------


def test_generate_concepts_queues_a_job_and_starts_its_workflow(alice, with_brief, started):
    client, user = alice

    resp = client.post_json(f"/projects/{with_brief['id']}/concepts/generate")

    assert resp.status_code == 202, resp.content
    job = GenerationJob.objects.get(pk=resp.json()["id"])
    assert job.kind == "concepts" and job.status == "queued" and job.created_by == user
    assert job.workflow_id == f"studio-job-{job.pk}" and started == [job.pk]
    assert job.input["brief"]["duration_seconds"] == 30
    assert job.input["aspect_ratio"] == "9:16"


def test_generating_concepts_needs_a_brief(alice, project, started):
    client, _ = alice

    resp = client.post_json(f"/projects/{project['id']}/concepts/generate")

    assert resp.status_code == 400 and "brief" in resp.json()["detail"].lower()
    assert started == []


def test_only_one_job_can_be_active_per_project(alice, with_brief):
    client, _ = alice
    url = f"/projects/{with_brief['id']}/concepts/generate"

    assert client.post_json(url).status_code == 202
    second = client.post_json(url)

    assert second.status_code == 409
    assert GenerationJob.objects.filter(project_id=with_brief["id"]).count() == 1


def test_daily_job_cap_returns_429(alice, with_brief, settings):
    settings.STUDIO_MAX_JOBS_PER_USER_PER_DAY = 2
    client, _ = alice
    url = f"/projects/{with_brief['id']}/concepts/generate"
    for _ in range(2):
        resp = client.post_json(url)
        finish(resp.json()["id"])

    assert client.post_json(url).status_code == 429


def test_generation_endpoints_are_throttled_per_user(alice, with_brief, settings):
    settings.STUDIO_GENERATION_THROTTLE_RATE = "2/m"
    client, _ = alice
    url = f"/projects/{with_brief['id']}/concepts/generate"
    for _ in range(2):
        finish(client.post_json(url).json()["id"])

    assert client.post_json(url).status_code == 429


def test_a_failed_workflow_start_marks_the_job_failed_and_returns_503(
    alice, with_brief, monkeypatch
):
    async def broken(job):
        raise RuntimeError("temporal down")

    monkeypatch.setattr(services, "start_workflow", broken)
    client, _ = alice

    resp = client.post_json(f"/projects/{with_brief['id']}/concepts/generate")

    assert resp.status_code == 503
    job = GenerationJob.objects.get(project_id=with_brief["id"])
    assert job.status == "failed" and job.error_code == "start_failed"


def test_list_concepts_newest_batch_first(alice, with_brief):
    client, _ = alice
    old = concept_for(with_brief["id"])
    new = concept_for(with_brief["id"])

    items = client.get_json(f"/projects/{with_brief['id']}/concepts").json()

    assert [c["id"] for c in items] == [new.pk, old.pk]
    assert items[0]["title"] == "Beach day" and items[0]["job_id"] == new.job_id


def test_storyboard_from_a_concept_queues_a_storyboard_job(alice, with_brief, started):
    client, _ = alice
    concept = concept_for(with_brief["id"])

    resp = client.post_json(f"/projects/{with_brief['id']}/concepts/{concept.pk}/storyboard")

    assert resp.status_code == 202
    job = GenerationJob.objects.get(pk=resp.json()["id"])
    assert job.kind == "storyboard" and job.input["concept_id"] == concept.pk


def test_storyboard_from_another_projects_concept_is_404(alice, with_brief):
    client, _ = alice
    other = client.post_json("/projects", {"name": "Other"}).json()
    concept = concept_for(other["id"])

    resp = client.post_json(f"/projects/{with_brief['id']}/concepts/{concept.pk}/storyboard")

    assert resp.status_code == 404


# --- storyboard versions -----------------------------------------------------------------------


def test_list_versions_returns_metadata_newest_first(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    v1 = version(pid)
    version(pid, n=2, source="edited", parent=v1)

    items = client.get_json(f"/projects/{pid}/storyboards").json()

    assert [i["version"] for i in items] == [2, 1]
    assert items[0]["parent_version"] == 1 and items[0]["source"] == "edited"
    assert items[0]["scene_count"] == 2 and items[0]["total_seconds"] == 20
    assert "content" not in items[0]


def test_get_version_includes_content_and_a_duration_warning(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    version(pid, n=1)  # 10s against a 30s brief

    body = client.get_json(f"/projects/{pid}/storyboards/1").json()

    assert len(body["content"]["scenes"]) == 1
    assert "10s" in body["duration_warning"]


def test_a_manual_edit_appends_a_new_version_and_never_mutates_the_old_one(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    v1 = version(pid)
    edited = {**v1.content, "title": "Edited title"}

    resp = client.post_json(
        f"/projects/{pid}/storyboards", {"base_version": 1, "content": edited, "note": "Tweak"}
    )

    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["version"] == 2 and body["source"] == "edited" and body["parent_version"] == 1
    v1.refresh_from_db()
    assert v1.content["title"] == "Board"


def test_an_edit_based_on_a_stale_version_is_409(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    v1 = version(pid)
    version(pid, parent=v1, source="edited")

    resp = client.post_json(
        f"/projects/{pid}/storyboards", {"base_version": 1, "content": content(), "note": ""}
    )

    assert resp.status_code == 409
    assert Storyboard.objects.filter(project_id=pid).count() == 2


def test_an_edit_is_validated_against_the_storyboard_schema(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    version(pid)
    dup = scene()

    resp = client.post_json(
        f"/projects/{pid}/storyboards",
        {"base_version": 1, "content": {"title": "x", "scenes": [dup, dup]}, "note": ""},
    )

    assert resp.status_code == 422


def test_an_edit_cannot_reference_an_asset_from_another_project(alice, with_brief):
    from assets.models import Asset

    client, user = alice
    pid = with_brief["id"]
    version(pid)
    other = client.post_json("/projects", {"name": "Other"}).json()
    foreign = Asset.objects.create(
        project_id=other["id"],
        kind="video",
        original_filename="x.mp4",
        content_type="video/mp4",
        size_bytes=1,
        storage_key="k",
        status="ready",
        created_by=user,
    )
    footage = scene(generation_mode="uploaded_footage", asset_id=foreign.pk)

    resp = client.post_json(
        f"/projects/{pid}/storyboards",
        {"base_version": 1, "content": {"title": "x", "scenes": [footage]}, "note": ""},
    )

    assert resp.status_code == 400 and "asset" in resp.json()["detail"].lower()


def test_restore_copies_an_old_version_forward_as_the_newest(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    v1 = version(pid)
    version(pid, n=1, source="edited", parent=v1)

    resp = client.post_json(f"/projects/{pid}/storyboards/1/restore")

    assert resp.status_code == 201
    body = resp.json()
    assert body["version"] == 3 and body["source"] == "restored" and body["parent_version"] == 1
    assert body["content"] == v1.content
    assert Storyboard.objects.filter(project_id=pid).count() == 3


def test_approve_moves_the_single_approved_checkpoint(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    v1 = version(pid)
    version(pid, parent=v1, source="edited")

    assert client.post_json(f"/projects/{pid}/storyboards/1/approve").status_code == 200
    assert client.post_json(f"/projects/{pid}/storyboards/2/approve").status_code == 200

    approved = Storyboard.objects.filter(project_id=pid, approved_at__isnull=False)
    assert [b.version for b in approved] == [2]
    listing = client.get_json(f"/projects/{pid}/storyboards").json()
    assert [i["approved"] for i in listing] == [True, False]


def test_refine_queues_a_job_scoped_to_the_given_scenes(alice, with_brief, started):
    client, _ = alice
    pid = with_brief["id"]
    v1 = version(pid)
    target = v1.content["scenes"][0]["scene_id"]

    resp = client.post_json(
        f"/projects/{pid}/storyboards/1/refine",
        {"instructions": "More energy", "scene_ids": [target]},
    )

    assert resp.status_code == 202
    job = GenerationJob.objects.get(pk=resp.json()["id"])
    assert job.kind == "refine" and job.input["scope_scene_ids"] == [target]
    assert job.input["source_storyboard_id"] == v1.pk and job.input["instructions"] == "More energy"


def test_refine_rejects_scene_ids_that_are_not_in_that_version(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    version(pid)

    resp = client.post_json(
        f"/projects/{pid}/storyboards/1/refine",
        {"instructions": "x", "scene_ids": [str(uuid.uuid4())]},
    )

    assert resp.status_code == 400


def test_unknown_storyboard_version_is_404(alice, with_brief):
    client, _ = alice

    assert client.get_json(f"/projects/{with_brief['id']}/storyboards/9").status_code == 404


# --- jobs --------------------------------------------------------------------------------------


def test_jobs_list_and_detail_and_active_filter(alice, with_brief):
    client, _ = alice
    pid = with_brief["id"]
    done = GenerationJob.objects.create(
        project_id=pid,
        kind="concepts",
        status="failed",
        error_code="content_filtered",
        error_message="Blocked",
    )
    active = client.post_json(f"/projects/{pid}/concepts/generate").json()

    all_jobs = client.get_json(f"/projects/{pid}/jobs").json()
    only_active = client.get_json(f"/projects/{pid}/jobs?active=true").json()
    detail = client.get_json(f"/projects/{pid}/jobs/{done.pk}").json()

    assert [j["id"] for j in all_jobs] == [active["id"], done.pk]
    assert [j["id"] for j in only_active] == [active["id"]]
    assert detail["error_code"] == "content_filtered" and detail["error_message"] == "Blocked"


# --- tenant isolation --------------------------------------------------------------------------

CROSS_TENANT_CALLS = [
    ("get_json", "/projects/{id}/brief", None),
    ("put_json", "/projects/{id}/brief", {"objective": "x", "duration_seconds": 10}),
    ("post_json", "/projects/{id}/concepts/generate", {}),
    ("get_json", "/projects/{id}/concepts", None),
    ("post_json", "/projects/{id}/concepts/{concept}/storyboard", {}),
    ("get_json", "/projects/{id}/storyboards", None),
    ("get_json", "/projects/{id}/storyboards/1", None),
    ("post_json", "/projects/{id}/storyboards", {"base_version": 1, "content": None, "note": ""}),
    ("post_json", "/projects/{id}/storyboards/1/refine", {"instructions": "x"}),
    ("post_json", "/projects/{id}/storyboards/1/restore", {}),
    ("post_json", "/projects/{id}/storyboards/1/approve", {}),
    ("get_json", "/projects/{id}/jobs", None),
    ("get_json", "/projects/{id}/jobs/{job}", None),
]


@pytest.mark.parametrize(("method", "path", "body"), CROSS_TENANT_CALLS)
def test_other_users_studio_objects_are_404(alice, bob, with_brief, method, path, body):
    pid = with_brief["id"]
    v1 = version(pid)
    concept = concept_for(pid)
    b_client, _ = bob
    if body and body.get("content", "") is None:
        body = {**body, "content": v1.content}

    url = path.format(id=pid, concept=concept.pk, job=concept.job_id)
    call = getattr(b_client, method)
    resp = call(url, body) if method != "get_json" else call(url)

    assert resp.status_code == 404
    assert Storyboard.objects.filter(project_id=pid).count() == 1
    assert not GenerationJob.objects.filter(project_id=pid, status="queued").exists()
