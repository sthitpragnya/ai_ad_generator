"""RenderWorkflow end to end on compose Temporal with fake TTS and real ffmpeg (no paid calls).
Voice lines go to the test's own queue, never the shared `tts` queue a dev worker listens on."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import imageio_ffmpeg
import pytest
from asgiref.sync import sync_to_async
from django.conf import settings
from temporalio.client import Client
from temporalio.worker import Worker

from workers import scene_activities, studio_activities
from workers.render_activities import ALL_RENDER_ACTIVITIES
from workers.scene_activities import ALL_SCENE_ACTIVITIES
from workers.scene_workflows import RenderWorkflow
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
    monkeypatch.setattr(studio_activities, "emit", lambda n, p: sent.append((n, p)))
    monkeypatch.setattr(scene_activities, "emit", lambda n, p: sent.append((n, p)))
    return sent


def scene(cut, vo="", title=""):
    return {
        "scene_id": str(uuid.uuid4()),
        "duration_seconds": cut,
        "shot_prompt": "Cola bottle on ice",
        "camera": "",
        "vo_line": vo,
        "on_screen_text": title,
        "generation_mode": "image_to_video",
        "asset_id": None,
    }


@sync_to_async
def project_with_clips(*scenes, approve=True):
    """An approved storyboard whose scenes each have an approved 5s fake clip."""
    import tempfile
    from pathlib import Path

    from django.utils import timezone

    from accounts.models import AllowedEmail
    from accounts.services import register_user
    from assets.models import Asset
    from assets.services import create_generated_asset
    from projects.services import create_project
    from scenes.services import add_clip
    from studio.models import Brief
    from studio.services import create_version
    from workers.media import frames
    from workers.media.fake import FakeImage

    email = f"{uuid.uuid4().hex[:8]}@test.dev"
    AllowedEmail.objects.create(email=email)
    user = register_user(email=email, password="correct-horse-battery-9")
    project = create_project(workspace=user.workspace_memberships.get().workspace, name="P")
    Brief.objects.create(project=project, objective="Cola", duration_seconds=5, cta="Grab a Coke")
    board = create_version(
        project_id=project.pk, source="generated", user=user,
        content={"title": "T", "scenes": list(scenes)},
    )  # fmt: skip
    board.approved_at = timezone.now()
    board.save()
    still = FakeImage().generate(prompt="x", width=864, height=1536).png
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "c.mp4"
        frames.make_test_video(still, seconds=5, path=path)
        for s in scenes:
            asset = create_generated_asset(
                project=project, kind=Asset.Kind.VIDEO, filename="c.mp4",
                content_type="video/mp4", path=path,
            )  # fmt: skip
            add_clip(
                project_id=project.pk, scene_id=s["scene_id"], asset=asset,
                duration_seconds=5, cut_seconds=s["duration_seconds"], resolution="480p",
                approved_at=timezone.now() if approve else None,
            )  # fmt: skip
    return user, project


@sync_to_async
def enqueue(project, user):
    from renders.services import create_render_job

    return create_render_job(project=project, user=user)


@sync_to_async
def reload(pk):
    from studio.models import GenerationJob

    return GenerationJob.objects.get(pk=pk)


@sync_to_async
def renders_of(project):
    from renders.models import Render

    return list(Render.objects.filter(project=project).select_related("asset"))


@sync_to_async
def voice_lines(project):
    from renders.models import VoiceLine

    return list(VoiceLine.objects.filter(project=project))


async def run(job):
    client = await Client.connect(settings.TEMPORAL_ADDRESS, namespace=settings.TEMPORAL_NAMESPACE)
    queue = f"test-{uuid.uuid4()}"
    async with Worker(
        client,
        task_queue=queue,
        workflows=[RenderWorkflow],
        activities=[*ALL_ACTIVITIES, *ALL_SCENE_ACTIVITIES, *ALL_RENDER_ACTIVITIES],
        activity_executor=ThreadPoolExecutor(max_workers=4),
    ):
        return await client.execute_workflow(
            "RenderWorkflow", args=[job.pk, queue], id=f"test-{uuid.uuid4()}", task_queue=queue
        )


async def test_render_synthesizes_voice_assembles_and_stores_a_version(events):
    from assets import storage

    user, project = await project_with_clips(
        scene(1.5, vo="Generation after generation", title="90s vibes"),
        scene(1.0),
        scene(1.5, vo="Grab a Coke"),
    )
    job = await enqueue(project, user)

    result = await run(job)

    job = await reload(job.pk)
    assert result["status"] == "succeeded", job.error_message
    [render] = await renders_of(project)
    assert render.version == 1 and render.job_id == job.pk
    assert render.duration_seconds == pytest.approx(4.0 + 1.5)  # cuts + end card
    assert len(render.timeline["voice"]) == 2 and render.timeline["end_card"]
    assert render.asset.kind == "video" and render.asset.origin == "generated"
    assert len(await voice_lines(project)) == 2
    chars = len("Generation after generation") + len("Grab a Coke")
    assert job.usage == {"characters": chars}
    assert job.cost_usd == Decimal(
        str(round(chars / 1000 * settings.PRICE_TTS_PER_1K_CHARS_USD, 4))
    )
    path = __import__("pathlib").Path(f"render-{job.pk}.mp4")
    try:
        storage.download_to(render.asset.storage_key, path)
        _, secs = imageio_ffmpeg.count_frames_and_secs(str(path))
        assert secs == pytest.approx(5.5, abs=0.1)
    finally:
        path.unlink(missing_ok=True)
    phases = [p["phase"] for n, p in events if n == "studio.job.updated"]
    assert "voiceover" in phases and "rendering" in phases


async def test_a_second_render_reuses_cached_voice_lines():
    user, project = await project_with_clips(scene(2.0, vo="Grab a Coke"), scene(2.0))
    await run(await enqueue(project, user))
    job = await enqueue(project, user)

    result = await run(job)

    job = await reload(job.pk)
    assert result["status"] == "succeeded"
    assert job.usage == {"characters": 0} and job.cost_usd == Decimal("0")
    assert len(await voice_lines(project)) == 1
    assert [r.version for r in await renders_of(project)] == [2, 1]


async def test_a_rejected_voice_line_fails_the_job_with_a_readable_message():
    user, project = await project_with_clips(scene(2.0, vo="Nope [[tts_fail]]"))
    job = await enqueue(project, user)

    result = await run(job)

    job = await reload(job.pk)
    assert result["status"] == "failed" and job.status == "failed"
    assert "speech service rejected" in job.error_message
    assert await renders_of(project) == []
