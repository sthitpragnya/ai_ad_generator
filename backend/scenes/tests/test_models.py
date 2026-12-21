import uuid

import pytest
from django.db import IntegrityError, transaction

pytestmark = pytest.mark.django_db


@pytest.fixture
def project(make_user):
    from projects.services import create_project

    user = make_user("a@test.dev")
    return create_project(workspace=user.workspace_memberships.get().workspace, name="P")


def job(project, **kw):
    from studio.models import GenerationJob

    return GenerationJob.objects.create(project=project, **{"kind": "keyframe", **kw})


def test_scene_jobs_for_different_scenes_can_run_in_parallel(project):
    job(project, scene_id=uuid.uuid4())
    job(project, scene_id=uuid.uuid4())
    job(project, kind="concepts")  # a storyboard-level job alongside scene jobs


def test_only_one_active_job_per_scene(project):
    scene = uuid.uuid4()
    job(project, scene_id=scene)
    with pytest.raises(IntegrityError), transaction.atomic():
        job(project, scene_id=scene, kind="video")
    job(project, scene_id=scene, status="succeeded")  # finished jobs don't count


def test_only_one_active_project_level_job(project):
    job(project, kind="concepts")
    with pytest.raises(IntegrityError), transaction.atomic():
        job(project, kind="refine")


def _asset(project, **kw):
    from assets.models import Asset

    return Asset.objects.create(
        project=project,
        kind="image",
        original_filename="k.png",
        content_type="image/png",
        size_bytes=1,
        storage_key=f"k/{uuid.uuid4()}",
        status="ready",
        **kw,
    )


def test_one_approved_keyframe_and_clip_per_scene(project):
    from django.utils import timezone

    from scenes.models import SceneClip, SceneKeyframe

    scene = uuid.uuid4()
    now = timezone.now()
    SceneKeyframe.objects.create(
        project=project,
        scene_id=scene,
        version=1,
        source="generated",
        asset=_asset(project),
        approved_at=now,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        SceneKeyframe.objects.create(
            project=project,
            scene_id=scene,
            version=2,
            source="generated",
            asset=_asset(project),
            approved_at=now,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        SceneKeyframe.objects.create(
            project=project, scene_id=scene, version=1, source="generated", asset=_asset(project)
        )

    SceneClip.objects.create(
        project=project,
        scene_id=scene,
        version=1,
        asset=_asset(project),
        duration_seconds=5,
        resolution="480p",
        approved_at=now,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        SceneClip.objects.create(
            project=project,
            scene_id=scene,
            version=2,
            asset=_asset(project),
            duration_seconds=5,
            resolution="480p",
            approved_at=now,
        )


def test_assets_default_to_uploaded_origin(project):
    assert _asset(project).origin == "upload"
