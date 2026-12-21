"""KeyframeWorkflow and VideoWorkflow end to end on compose Temporal with the fake media
providers (no paid calls). Blobs go to the per-session Azurite test container."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from asgiref.sync import sync_to_async
from django.conf import settings
from temporalio.client import Client
from temporalio.worker import Worker

from workers import scene_activities, studio_activities
from workers.scene_activities import ALL_SCENE_ACTIVITIES
from workers.scene_workflows import KeyframeWorkflow, StillWorkflow, VideoWorkflow
from workers.studio_activities import ALL_ACTIVITIES

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.integration]


@pytest.fixture(scope="module", autouse=True)
def _storage_container(django_db_blocker):
    from assets import storage

    with django_db_blocker.unblock():
        storage.ensure_container()


@pytest.fixture(autouse=True)
async def _close_async_orm_connections():
    yield
    from django.db import connections

    await sync_to_async(connections.close_all)()


@pytest.fixture(autouse=True)
def events(monkeypatch):
    sent = []

    def record(name, payload):
        sent.append((name, payload))

    monkeypatch.setattr(studio_activities, "emit", record)
    monkeypatch.setattr(scene_activities, "emit", record)
    return sent


def scene(shot="Cola bottle on a beach towel", seconds=5, mode="image_to_video"):
    return {
        "scene_id": str(uuid.uuid4()),
        "duration_seconds": seconds,
        "shot_prompt": shot,
        "camera": "slow push-in",
        "vo_line": "",
        "on_screen_text": "",
        "generation_mode": mode,
        "asset_id": None,
    }


@sync_to_async
def approved_project(*scenes):
    from django.utils import timezone

    from accounts.models import AllowedEmail
    from accounts.services import register_user
    from projects.services import create_project
    from studio.models import Brief
    from studio.services import create_version

    email = f"{uuid.uuid4().hex[:8]}@test.dev"
    AllowedEmail.objects.create(email=email)
    user = register_user(email=email, password="correct-horse-battery-9")
    project = create_project(workspace=user.workspace_memberships.get().workspace, name="P")
    Brief.objects.create(project=project, objective="Launch cola", duration_seconds=10)
    board = create_version(
        project_id=project.pk,
        source="generated",
        user=user,
        content={"title": "T", "scenes": list(scenes)},
    )
    board.approved_at = timezone.now()
    board.save()
    return user, project


@sync_to_async
def enqueue(project, user, kind, scene_id, **extra):
    from scenes import services

    return services.create_scene_job(
        project=project, user=user, kind=kind, scene_id=scene_id, **extra
    )


@sync_to_async
def approve_keyframe(keyframe):
    from django.utils import timezone

    keyframe.approved_at = timezone.now()
    keyframe.save()


@sync_to_async
def reload_job(pk):
    from studio.models import GenerationJob

    return GenerationJob.objects.get(pk=pk)


@sync_to_async
def keyframes(project, scene_id):
    from scenes.models import SceneKeyframe

    return list(
        SceneKeyframe.objects.filter(project=project, scene_id=scene_id).order_by("version")
    )


@sync_to_async
def clips(project, scene_id):
    from scenes.models import SceneClip

    return list(
        SceneClip.objects.filter(project=project, scene_id=scene_id).select_related("asset")
    )


async def run(workflow, job, **args):
    client = await Client.connect(settings.TEMPORAL_ADDRESS, namespace=settings.TEMPORAL_NAMESPACE)
    queue = f"test-{uuid.uuid4()}"
    async with Worker(
        client,
        task_queue=queue,
        workflows=[KeyframeWorkflow, VideoWorkflow, StillWorkflow],
        activities=[*ALL_ACTIVITIES, *ALL_SCENE_ACTIVITIES],
        activity_executor=ThreadPoolExecutor(max_workers=4),
    ):
        return await client.execute_workflow(
            workflow, args=[job.pk, *args.values()], id=f"test-{uuid.uuid4()}", task_queue=queue
        )


# --- keyframes ---------------------------------------------------------------------------------


async def test_keyframe_job_stores_a_generated_image_with_a_passing_qc(events):
    from assets import storage

    s = scene()
    user, project = await approved_project(s)
    job = await enqueue(project, user, "keyframe", s["scene_id"])

    result = await run("KeyframeWorkflow", job)

    job = await reload_job(job.pk)
    [kf] = await keyframes(project, s["scene_id"])
    assert result["status"] == "succeeded" and job.status == "succeeded"
    assert kf.version == 1 and kf.source == "generated" and kf.job_id == job.pk
    assert kf.qc["passes"] is True and kf.qc["attempt"] == 0
    assert s["shot_prompt"] in kf.prompt and kf.scene_spec["shot_prompt"] == s["shot_prompt"]
    asset = await sync_to_async(lambda: kf.asset)()
    assert asset.origin == "generated" and asset.kind == "image" and asset.status == "ready"
    assert storage.read_head(asset.storage_key, 8) == b"\x89PNG\r\n\x1a\n"
    assert job.usage["images"] == 1 and job.cost_usd == Decimal("0.0400")
    phases = [p["phase"] for n, p in events if n == "studio.job.updated"]
    assert "generating" in phases and "checking" in phases


async def test_a_failing_qc_retries_twice_then_flags_the_last_version():
    s = scene(shot="Melting bottle [[qc_fail]]")
    user, project = await approved_project(s)
    job = await enqueue(project, user, "keyframe", s["scene_id"])

    result = await run("KeyframeWorkflow", job)

    versions = await keyframes(project, s["scene_id"])
    job = await reload_job(job.pk)
    assert result["status"] == "succeeded"  # the job worked; QC is advisory
    assert [k.version for k in versions] == [1, 2, 3]
    assert [k.parent_id for k in versions] == [None, versions[0].pk, versions[1].pk]
    assert all(k.qc["passes"] is False for k in versions)
    assert versions[-1].qc["flagged"] is True and not versions[0].qc.get("flagged")
    assert "Simulated artifact" in versions[1].prompt  # QC notes fed into the retry prompt
    assert job.usage["images"] == 3


async def test_refining_a_keyframe_edits_it_into_a_new_child_version():
    s = scene()
    user, project = await approved_project(s)
    await run("KeyframeWorkflow", await enqueue(project, user, "keyframe", s["scene_id"]))
    [v1] = await keyframes(project, s["scene_id"])

    job = await enqueue(
        project,
        user,
        "keyframe_refine",
        s["scene_id"],
        keyframe=v1,
        instructions="Make the sky more orange",
    )
    await run("KeyframeWorkflow", job)

    v1, v2 = await keyframes(project, s["scene_id"])
    assert v2.source == "refined" and v2.parent_id == v1.pk
    assert "Make the sky more orange" in v2.prompt


async def test_an_image_content_filter_fails_the_job_without_a_keyframe():
    s = scene(shot="x [[content_filter]]")
    user, project = await approved_project(s)
    job = await enqueue(project, user, "keyframe", s["scene_id"])

    result = await run("KeyframeWorkflow", job)

    job = await reload_job(job.pk)
    assert result["status"] == "failed" and job.error_code == "content_filtered"
    assert await keyframes(project, s["scene_id"]) == []


# --- video -------------------------------------------------------------------------------------


async def _approved_keyframe(project, user, s):
    await run("KeyframeWorkflow", await enqueue(project, user, "keyframe", s["scene_id"]))
    [kf] = await keyframes(project, s["scene_id"])
    await approve_keyframe(kf)
    return kf


async def test_video_job_submits_polls_stores_the_clip_and_reports_actual_cost(events):
    from assets import storage

    s = scene(seconds=5)
    user, project = await approved_project(s)
    kf = await _approved_keyframe(project, user, s)
    job = await enqueue(project, user, "video", s["scene_id"], resolution="480p")

    result = await run("VideoWorkflow", job, poll_seconds=0.2)

    job = await reload_job(job.pk)
    [clip] = await clips(project, s["scene_id"])
    assert result["status"] == "succeeded" and job.provider_job_id.startswith("fake-ok-6-480p")
    assert clip.keyframe_id == kf.pk and clip.duration_seconds == 6 and clip.resolution == "480p"
    assert clip.cut_seconds == 5  # 5s cut + 0.5s handle → 6s generated
    assert clip.asset.origin == "generated" and clip.asset.kind == "video"
    assert storage.blob_info(clip.asset.storage_key).size > 0
    assert clip.qc["passes"] is True and clip.qc["frames"] == 4
    assert job.cost_usd == Decimal("0.3000") and clip.cost_usd == Decimal("0.3000")
    assert job.provider == "fake" and job.model == "fake-video-1"  # settle keeps submit's info
    usage = [p for n, p in events if n == "generation.usage" and p["job_id"] == job.pk]
    assert usage[-1]["cost_usd"] == 0.3 and usage[-1]["cost_basis"] == "provider_reported"


async def test_submit_is_not_repeated_when_the_job_already_has_a_provider_job_id(monkeypatch):
    from studio.models import GenerationJob

    s = scene(seconds=5)
    user, project = await approved_project(s)
    await _approved_keyframe(project, user, s)
    job = await enqueue(project, user, "video", s["scene_id"], resolution="480p")
    await GenerationJob.objects.filter(pk=job.pk).aupdate(provider_job_id="fake-ok-5-480p-abc")
    submitted = []
    monkeypatch.setattr(
        scene_activities,
        "get_video_provider",
        lambda: type(
            "Spy",
            (),
            {
                "name": "spy",
                "model": "spy",
                "submit": lambda self, **kw: submitted.append(kw),
                "status": lambda self, i: __import__(
                    "workers.media.base", fromlist=["x"]
                ).VideoStatus("completed", cost_usd=0.25),
                "download": lambda self, i, dest: dest.write(b"\x00" * 10) or 10,
            },
        )(),
    )

    result = await sync_to_async(scene_activities.video_submit)(job.pk)

    assert result == "fake-ok-5-480p-abc" and submitted == []


async def test_a_failed_provider_job_fails_the_clip_with_zero_cost():
    s = scene(shot="Spin [[video_fail]]", seconds=5)
    user, project = await approved_project(s)
    await _approved_keyframe(project, user, s)
    job = await enqueue(project, user, "video", s["scene_id"], resolution="480p")

    result = await run("VideoWorkflow", job, poll_seconds=0.2)

    job = await reload_job(job.pk)
    assert result["status"] == "failed" and job.error_code == "video_failed"
    assert "Simulated video failure" in job.error_message
    assert job.cost_usd == Decimal("0") and await clips(project, s["scene_id"]) == []


async def test_text_to_video_scenes_need_no_keyframe():
    s = scene(mode="text_to_video", seconds=6)
    user, project = await approved_project(s)
    job = await enqueue(project, user, "video", s["scene_id"], resolution="768p")

    result = await run("VideoWorkflow", job, poll_seconds=0.2)

    [clip] = await clips(project, s["scene_id"])
    assert result["status"] == "succeeded" and clip.keyframe_id is None
    assert clip.cost_usd == Decimal("0.7000")  # 6s cut → 7s generated × 0.10 (fake 768p)


async def test_store_clip_is_idempotent():
    s = scene(seconds=5)
    user, project = await approved_project(s)
    await _approved_keyframe(project, user, s)
    job = await enqueue(project, user, "video", s["scene_id"], resolution="480p")
    await run("VideoWorkflow", job, poll_seconds=0.2)

    await sync_to_async(scene_activities.video_store)(job.pk, 0.25)

    assert len(await clips(project, s["scene_id"])) == 1


async def test_still_job_renders_the_keyframe_with_motion_at_no_cost():
    import imageio_ffmpeg

    from assets import storage

    s = scene(seconds=2, mode="still")
    user, project = await approved_project(s)
    kf = await _approved_keyframe(project, user, s)
    job = await enqueue(project, user, "still", s["scene_id"], motion="push_in")

    result = await run("StillWorkflow", job)

    job = await reload_job(job.pk)
    [clip] = await clips(project, s["scene_id"])
    assert result["status"] == "succeeded" and job.cost_usd == Decimal("0")
    assert clip.keyframe_id == kf.pk and clip.resolution == "still"
    assert clip.duration_seconds == 2.5 and clip.cut_seconds == 2
    path = __import__("pathlib").Path(str(job.pk) + ".mp4")
    try:
        storage.download_to(clip.asset.storage_key, path)
        _, secs = imageio_ffmpeg.count_frames_and_secs(str(path))
        assert abs(secs - 2.5) < 0.1
    finally:
        path.unlink(missing_ok=True)


async def test_video_clip_records_the_cut_and_the_generated_length():
    s = scene(seconds=2)
    user, project = await approved_project(s)
    await _approved_keyframe(project, user, s)
    job = await enqueue(project, user, "video", s["scene_id"], resolution="480p")

    await run("VideoWorkflow", job, poll_seconds=0.2)

    [clip] = await clips(project, s["scene_id"])
    assert clip.duration_seconds == 5 and clip.cut_seconds == 2
