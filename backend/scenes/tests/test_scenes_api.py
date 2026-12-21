"""Scenes API (M3). Workflow starts are recorded, never sent (no paid calls); the workflows are
covered in workers/tests/test_scene_workflows.py."""

import uuid

import pytest
from django.utils import timezone

from assets.models import Asset
from scenes.models import SceneClip, SceneKeyframe
from studio import services as studio_services
from studio.models import GenerationJob, Storyboard

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def started(monkeypatch):
    calls = []

    async def fake_start(job):
        calls.append((job.pk, job.kind))

    monkeypatch.setattr(studio_services, "start_workflow", fake_start)
    return calls


@pytest.fixture
def alice(login):
    return login("a@test.dev")


@pytest.fixture
def bob(login):
    return login("b@test.dev")


def scene(seconds=5, mode="image_to_video", **over):
    return {
        "scene_id": str(uuid.uuid4()),
        "duration_seconds": seconds,
        "shot_prompt": "Cola on a towel",
        "camera": "push-in",
        "vo_line": "",
        "on_screen_text": "",
        "generation_mode": mode,
        "asset_id": None,
        **over,
    }


@pytest.fixture
def board(alice):
    """A project whose approved storyboard has: a keyframe scene, a too-long cut,
    a text-to-video scene, an uploaded-footage scene and a 2s still."""
    client, user = alice
    project = client.post_json("/projects", {"name": "P"}).json()
    footage = asset(project["id"], user, kind="video")
    scenes = [
        scene(),
        scene(seconds=16),
        scene(seconds=6, mode="text_to_video"),
        scene(seconds=4, mode="uploaded_footage", asset_id=footage.pk),
        scene(seconds=2, mode="still"),
    ]
    sb = studio_services.create_version(
        project_id=project["id"], source="generated", content={"title": "T", "scenes": scenes}
    )
    Storyboard.objects.filter(pk=sb.pk).update(approved_at=timezone.now())
    return {"client": client, "user": user, "pid": project["id"], "scenes": scenes}


def asset(project_id, user, kind="image", origin="upload", status="ready"):
    return Asset.objects.create(
        project_id=project_id,
        kind=kind,
        origin=origin,
        original_filename=f"x.{kind}",
        content_type="image/png" if kind == "image" else "video/mp4",
        size_bytes=1,
        storage_key=f"k/{uuid.uuid4()}",
        status=status,
        created_by=user,
    )


def keyframe(b, scene_index=0, version=1, approved=False, **kw):
    s = b["scenes"][scene_index]
    return SceneKeyframe.objects.create(
        project_id=b["pid"],
        scene_id=s["scene_id"],
        version=version,
        source=kw.pop("source", "generated"),
        asset=asset(b["pid"], b["user"], origin="generated"),
        scene_spec={
            "shot_prompt": s["shot_prompt"],
            "camera": s["camera"],
            "generation_mode": s["generation_mode"],
        },
        approved_at=timezone.now() if approved else None,
        **kw,
    )


def url(b, path, i=0):
    return f"/projects/{b['pid']}/scenes/{b['scenes'][i]['scene_id']}{path}"


def finish_all(pid):
    GenerationJob.objects.filter(project_id=pid).update(status="succeeded")


# --- board -------------------------------------------------------------------------------------


def test_scenes_need_an_approved_storyboard(alice):
    client, _ = alice
    pid = client.post_json("/projects", {"name": "P"}).json()["id"]

    resp = client.get_json(f"/projects/{pid}/scenes")

    assert resp.status_code == 409 and "storyboard" in resp.json()["detail"].lower()


def test_board_lists_scenes_with_readiness_budget_and_prices(board):
    body = board["client"].get_json(f"/projects/{board['pid']}/scenes").json()

    assert body["storyboard_version"] == 1
    assert body["budget"] == {"video_seconds_cap": 60, "used_today": 0, "remaining": 60}
    assert body["prices"]["video_per_second_usd"] == {"480p": 0.05, "768p": 0.1}
    rows = body["scenes"]
    assert [r["needs_keyframe"] for r in rows] == [True, True, False, False, True]
    assert rows[0]["video_problem"] is None and "1–15s" in rows[1]["video_problem"]
    assert rows[3]["video_problem"] is None  # uploaded footage: nothing to generate
    assert [r["generate_seconds"] for r in rows] == [6, None, 7, None, 2.5]
    assert rows[0]["keyframe"] is None and rows[0]["clip"] is None


def test_board_shows_the_approved_keyframe_and_flags_outdated_ones(board):
    keyframe(board, version=1, approved=True)
    keyframe(board, version=2)
    stale = keyframe(board, scene_index=1, version=1)
    SceneKeyframe.objects.filter(pk=stale.pk).update(scene_spec={"shot_prompt": "old text"})

    rows = board["client"].get_json(f"/projects/{board['pid']}/scenes").json()["scenes"]

    assert rows[0]["keyframe"]["version"] == 1 and rows[0]["keyframe"]["approved"] is True
    assert rows[0]["keyframe_count"] == 2 and rows[0]["keyframe"]["outdated"] is False
    assert rows[1]["keyframe"]["outdated"] is True


# --- keyframes ---------------------------------------------------------------------------------


def test_generate_keyframe_queues_a_scene_job_on_the_image_workflow(board, started):
    resp = board["client"].post_json(url(board, "/keyframes/generate"))

    assert resp.status_code == 202, resp.content
    job = GenerationJob.objects.get(pk=resp.json()["id"])
    assert job.kind == "keyframe" and str(job.scene_id) == board["scenes"][0]["scene_id"]
    assert job.input["size"] == [864, 1536] and job.input["scene"]["shot_prompt"]
    assert started == [(job.pk, "keyframe")]


def test_two_scenes_generate_in_parallel_but_one_scene_only_once(board):
    board["scenes"][1]["generation_mode"] = "image_to_video"
    c = board["client"]

    assert c.post_json(url(board, "/keyframes/generate", 0)).status_code == 202
    assert c.post_json(url(board, "/keyframes/generate", 1)).status_code == 202
    assert c.post_json(url(board, "/keyframes/generate", 0)).status_code == 409


def test_keyframes_are_only_for_keyframe_first_scenes(board):
    resp = board["client"].post_json(url(board, "/keyframes/generate", 2))

    assert resp.status_code == 400


def test_unknown_scene_is_404(board):
    resp = board["client"].post_json(
        f"/projects/{board['pid']}/scenes/{uuid.uuid4()}/keyframes/generate"
    )

    assert resp.status_code == 404


def test_refine_restore_and_approve_keyframes(board, started):
    c = board["client"]
    v1 = keyframe(board)
    keyframe(board, version=2)

    refine = c.post_json(url(board, "/keyframes/1/refine"), {"instructions": "Warmer light"})
    restored = c.post_json(url(board, "/keyframes/1/restore"))
    approved = c.post_json(url(board, "/keyframes/3/approve"))

    assert refine.status_code == 202
    job = GenerationJob.objects.get(pk=refine.json()["id"])
    assert job.kind == "keyframe_refine" and job.input["source_keyframe_id"] == v1.pk
    assert restored.status_code == 201 and restored.json()["version"] == 3
    assert restored.json()["source"] == "restored" and restored.json()["parent_version"] == 1
    assert restored.json()["asset_id"] == v1.asset_id
    assert approved.status_code == 200
    assert list(
        SceneKeyframe.objects.filter(approved_at__isnull=False).values_list("version", flat=True)
    ) == [3]


def test_an_uploaded_image_can_become_a_keyframe(board):
    image = asset(board["pid"], board["user"])

    resp = board["client"].post_json(url(board, "/keyframes/upload"), {"asset_id": image.pk})

    assert resp.status_code == 201
    assert resp.json()["source"] == "uploaded" and resp.json()["asset_id"] == image.pk


@pytest.mark.parametrize("problem", ["other_project", "video", "pending"])
def test_upload_as_keyframe_needs_a_ready_image_from_this_project(board, problem):
    c, user = board["client"], board["user"]
    other = c.post_json("/projects", {"name": "Other"}).json()["id"]
    bad = {
        "other_project": lambda: asset(other, user),
        "video": lambda: asset(board["pid"], user, kind="video"),
        "pending": lambda: asset(board["pid"], user, status="pending"),
    }[problem]()

    resp = c.post_json(url(board, "/keyframes/upload"), {"asset_id": bad.pk})

    assert resp.status_code == 400


def test_keyframe_list_is_newest_first(board):
    keyframe(board)
    keyframe(board, version=2)

    items = board["client"].get_json(url(board, "/keyframes")).json()

    assert [k["version"] for k in items] == [2, 1]


# --- clips -------------------------------------------------------------------------------------


def test_clip_needs_an_approved_keyframe(board):
    keyframe(board)  # not approved

    resp = board["client"].post_json(url(board, "/clips/generate"), {"resolution": "480p"})

    assert resp.status_code == 400 and "keyframe" in resp.json()["detail"].lower()


def test_clip_generation_records_resolution_duration_estimate_and_keyframe(board, started):
    kf = keyframe(board, approved=True)

    resp = board["client"].post_json(url(board, "/clips/generate"), {"resolution": "768p"})

    assert resp.status_code == 202, resp.content
    job = GenerationJob.objects.get(pk=resp.json()["id"])
    assert job.kind == "video" and job.input["keyframe_id"] == kf.pk
    assert job.input["resolution"] == "768p" and job.input["cut_seconds"] == 5
    assert job.input["duration"] == 6  # 5s cut + 0.5s handle, rounded up to whole seconds
    assert job.input["estimate_usd"] == 0.6
    assert started[-1] == (job.pk, "video")


def test_text_to_video_scenes_generate_without_a_keyframe(board):
    resp = board["client"].post_json(url(board, "/clips/generate", 2), {"resolution": "480p"})

    assert resp.status_code == 202
    assert GenerationJob.objects.get(pk=resp.json()["id"]).input["keyframe_id"] is None


@pytest.mark.parametrize(("index", "reason"), [(1, "1–15s"), (3, "uploaded footage")])
def test_scenes_the_video_model_cannot_or_need_not_render_are_400(board, index, reason):
    resp = board["client"].post_json(url(board, "/clips/generate", index), {"resolution": "480p"})

    assert resp.status_code == 400 and reason in resp.json()["detail"]


def test_bad_resolution_is_rejected(board):
    keyframe(board, approved=True)

    resp = board["client"].post_json(url(board, "/clips/generate"), {"resolution": "1080p"})

    assert resp.status_code == 422


def test_the_daily_video_seconds_cap_is_global_and_returns_429(board, settings):
    settings.VIDEO_DAILY_SECONDS_CAP = 10
    keyframe(board, approved=True)
    c = board["client"]

    first = c.post_json(url(board, "/clips/generate", 2), {"resolution": "480p"})  # 7s generated
    finish_all(board["pid"])
    second = c.post_json(url(board, "/clips/generate", 0), {"resolution": "480p"})  # 6s > 3 left

    assert first.status_code == 202 and second.status_code == 429
    assert "3s left" in second.json()["detail"]


def test_free_failures_do_not_use_the_daily_video_budget(board, settings):
    settings.VIDEO_DAILY_SECONDS_CAP = 7
    c = board["client"]
    first = c.post_json(url(board, "/clips/generate", 2), {"resolution": "480p"}).json()
    GenerationJob.objects.filter(pk=first["id"]).update(status="failed", cost_usd=0)

    again = c.post_json(url(board, "/clips/generate", 2), {"resolution": "480p"})

    assert again.status_code == 202


def test_approve_clip_moves_the_checkpoint_and_the_board_shows_it(board):
    kf = keyframe(board, approved=True)
    for v in (1, 2):
        SceneClip.objects.create(
            project_id=board["pid"],
            scene_id=board["scenes"][0]["scene_id"],
            version=v,
            keyframe=kf,
            asset=asset(board["pid"], board["user"], kind="video", origin="generated"),
            duration_seconds=5,
            resolution="480p",
            cost_usd="0.25",
        )
    c = board["client"]

    assert c.post_json(url(board, "/clips/1/approve")).status_code == 200
    row = c.get_json(f"/projects/{board['pid']}/scenes").json()["scenes"][0]
    clips = c.get_json(url(board, "/clips")).json()

    assert row["clip"]["version"] == 1 and row["clip"]["approved"] is True
    assert [x["version"] for x in clips] == [2, 1] and clips[1]["cost_usd"] == 0.25


# --- brand kit references + asset origins ------------------------------------------------------


def test_brand_kit_accepts_up_to_four_product_reference_images(board):
    c, pid, user = board["client"], board["pid"], board["user"]
    images = [asset(pid, user) for _ in range(5)]

    ok = c.put_json(
        f"/projects/{pid}/brand-kit",
        {"reference_asset_ids": [i.pk for i in images[:4]], "logo_as_reference": True},
    )
    too_many = c.put_json(
        f"/projects/{pid}/brand-kit", {"reference_asset_ids": [i.pk for i in images]}
    )

    assert ok.status_code == 200, ok.content
    assert ok.json()["reference_asset_ids"] == [i.pk for i in images[:4]]
    assert ok.json()["logo_as_reference"] is True
    assert too_many.status_code == 422


def test_brand_kit_references_must_be_ready_images_of_this_project(board):
    c, user = board["client"], board["user"]
    other = c.post_json("/projects", {"name": "Other"}).json()["id"]

    resp = c.put_json(
        f"/projects/{board['pid']}/brand-kit", {"reference_asset_ids": [asset(other, user).pk]}
    )

    assert resp.status_code == 400


def test_keyframe_jobs_snapshot_the_reference_images(board):
    c, pid, user = board["client"], board["pid"], board["user"]
    ref = asset(pid, user)
    c.put_json(f"/projects/{pid}/brand-kit", {"reference_asset_ids": [ref.pk]})

    job_id = c.post_json(url(board, "/keyframes/generate")).json()["id"]

    assert GenerationJob.objects.get(pk=job_id).input["brand"]["reference_asset_ids"] == [ref.pk]


def test_asset_list_shows_uploads_unless_all_origins_are_requested(board):
    c, pid, user = board["client"], board["pid"], board["user"]
    asset(pid, user, origin="generated")

    uploads = c.get_json(f"/projects/{pid}/assets").json()["items"]
    everything = c.get_json(f"/projects/{pid}/assets?origin=all").json()["items"]

    assert all(a["origin"] == "upload" for a in uploads)
    assert len(everything) == len(uploads) + 1


# --- tenant isolation --------------------------------------------------------------------------

CROSS_TENANT = [
    ("get_json", "/projects/{pid}/scenes", None),
    ("get_json", "{scene}/keyframes", None),
    ("post_json", "{scene}/keyframes/generate", {}),
    ("post_json", "{scene}/keyframes/1/refine", {"instructions": "x"}),
    ("post_json", "{scene}/keyframes/upload", {"asset_id": 1}),
    ("post_json", "{scene}/keyframes/1/restore", {}),
    ("post_json", "{scene}/keyframes/1/approve", {}),
    ("get_json", "{scene}/clips", None),
    ("post_json", "{scene}/clips/generate", {"resolution": "480p"}),
    ("post_json", "{scene}/clips/1/approve", {}),
    ("post_json", "{scene}/clips/still", {"motion": "push_in"}),
]


@pytest.mark.parametrize(("method", "path", "body"), CROSS_TENANT)
def test_other_users_scene_endpoints_are_404(board, bob, method, path, body):
    keyframe(board, approved=True)
    b_client, _ = bob
    full = path.format(
        pid=board["pid"], scene=f"/projects/{board['pid']}/scenes/{board['scenes'][0]['scene_id']}"
    )

    call = getattr(b_client, method)
    resp = call(full, body) if method != "get_json" else call(full)

    assert resp.status_code == 404
    assert not GenerationJob.objects.filter(project_id=board["pid"]).exists()
    assert SceneKeyframe.objects.filter(project_id=board["pid"]).count() == 1


def test_fake_provider_videos_do_not_use_the_real_daily_budget(board, settings):
    settings.VIDEO_DAILY_SECONDS_CAP = 7
    c = board["client"]
    first = c.post_json(url(board, "/clips/generate", 2), {"resolution": "480p"}).json()
    GenerationJob.objects.filter(pk=first["id"]).update(
        status="succeeded", provider="fake", cost_usd="0.30"
    )

    assert c.get_json(f"/projects/{board['pid']}/scenes").json()["budget"]["used_today"] == 0


# --- short cuts and stills ---------------------------------------------------------------------


def test_a_short_cut_generates_the_models_minimum_and_records_the_cut(board, alice):
    c, user = board["client"], board["user"]
    short = scene(seconds=2)
    sb = studio_services.create_version(
        project_id=board["pid"], source="edited", content={"title": "T", "scenes": [short]}
    )
    Storyboard.objects.filter(project_id=board["pid"]).update(approved_at=None)
    Storyboard.objects.filter(pk=sb.pk).update(approved_at=timezone.now())
    SceneKeyframe.objects.create(
        project_id=board["pid"],
        scene_id=short["scene_id"],
        version=1,
        source="generated",
        asset=asset(board["pid"], user),
        approved_at=timezone.now(),
    )

    resp = c.post_json(
        f"/projects/{board['pid']}/scenes/{short['scene_id']}/clips/generate",
        {"resolution": "480p"},
    )

    job = GenerationJob.objects.get(pk=resp.json()["id"])
    assert resp.status_code == 202
    assert job.input["cut_seconds"] == 2 and job.input["duration"] == 5
    assert job.input["estimate_usd"] == 0.25


def test_still_scenes_render_locally_from_the_approved_keyframe(board, started, settings):
    settings.VIDEO_DAILY_SECONDS_CAP = 0  # stills never touch the video budget
    c = board["client"]
    no_kf = c.post_json(url(board, "/clips/still", 4), {"motion": "push_in"})
    kf = keyframe(board, scene_index=4, approved=True)

    resp = c.post_json(url(board, "/clips/still", 4), {"motion": "pan_left"})

    assert no_kf.status_code == 400 and "keyframe" in no_kf.json()["detail"].lower()
    assert resp.status_code == 202, resp.content
    job = GenerationJob.objects.get(pk=resp.json()["id"])
    assert job.kind == "still" and job.input["motion"] == "pan_left"
    assert job.input["keyframe_id"] == kf.pk and job.input["duration"] == 2.5
    assert started[-1] == (job.pk, "still")


def test_still_render_is_only_for_still_scenes_and_known_motions(board):
    keyframe(board, approved=True)
    c = board["client"]

    wrong_mode = c.post_json(url(board, "/clips/still", 0), {"motion": "push_in"})
    bad_motion = c.post_json(url(board, "/clips/still", 4), {"motion": "spin"})

    assert wrong_mode.status_code == 400 and bad_motion.status_code == 422


def test_still_scenes_cannot_use_the_video_model(board):
    keyframe(board, scene_index=4, approved=True)

    resp = board["client"].post_json(url(board, "/clips/generate", 4), {"resolution": "480p"})

    assert resp.status_code == 400 and "still" in resp.json()["detail"].lower()


def test_switching_a_scene_to_still_does_not_make_its_keyframe_outdated(board):
    kf = keyframe(board)
    SceneKeyframe.objects.filter(pk=kf.pk).update(
        scene_spec={**kf.scene_spec, "generation_mode": "still"}
    )

    row = board["client"].get_json(f"/projects/{board['pid']}/scenes").json()["scenes"][0]

    assert row["keyframe"]["outdated"] is False
