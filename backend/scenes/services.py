"""Scene operations shared by the API and the Temporal activities (M3).

Scenes always come from the project's *approved* storyboard. Keyframes and clips are keyed by the
storyboard's stable scene_id, so they survive moving approval to a later storyboard version.
"""

from datetime import timedelta
from decimal import Decimal

from adgen_shared.scenes import (
    KEYFRAME_MODES,
    KEYFRAME_SIZE,
    MAX_REFERENCE_IMAGES,
    RESOLUTIONS,
    STILL_MOTIONS,
    cut_problem,
    generated_seconds,
)
from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import IntegerField, Max, Q, Sum
from django.db.models.fields.json import KT
from django.db.models.functions import Cast
from django.utils import timezone

from assets.models import Asset
from projects.models import Project
from scenes.models import SceneClip, SceneKeyframe
from studio.models import GenerationJob, Storyboard
from studio.services import StudioError, check_daily_job_cap

VIDEO_CAP_LOCK = 7_301_001  # pg advisory lock id: serialises daily video-seconds checks


class NoApprovedStoryboard(StudioError):
    status = 409

    def __init__(self):
        super().__init__("Approve a storyboard version first; scenes come from it.")


class SceneNotFound(StudioError):
    status = 404

    def __init__(self):
        super().__init__("That scene is not in the approved storyboard.")


class SceneJobActive(StudioError):
    status = 409

    def __init__(self):
        super().__init__("A generation is already running for this scene.")


class VideoBudgetExceeded(StudioError):
    status = 429

    def __init__(self, remaining: int, needed: int):
        super().__init__(
            f"Daily video limit reached: {remaining}s left today, this clip needs {needed}s."
        )


def approved_storyboard(project: Project) -> Storyboard | None:
    return Storyboard.objects.filter(project=project, approved_at__isnull=False).first()


def approved_scene(project: Project, scene_id) -> tuple[Storyboard, dict]:
    board = approved_storyboard(project)
    if board is None:
        raise NoApprovedStoryboard()
    for scene in board.content["scenes"]:
        if scene["scene_id"] == str(scene_id):
            return board, scene
    raise SceneNotFound()


def spec_of(scene: dict) -> dict:
    """The scene fields a keyframe depends on (for the 'outdated' check)."""
    return {k: scene.get(k) for k in ("shot_prompt", "camera", "generation_mode")}


def brand_snapshot(project: Project) -> dict:
    kit = project.brand_kit
    refs = list(
        kit.reference_assets.filter(status=Asset.Status.READY, deleted_at__isnull=True)
        .order_by("id")
        .values_list("id", flat=True)[:MAX_REFERENCE_IMAGES]
    )
    if kit.logo_as_reference and kit.logo_id:
        refs.append(kit.logo_id)
    return {
        "tone_notes": kit.tone_notes,
        "colors": list(kit.colors),
        "claims": list(kit.claims),
        "reference_asset_ids": refs,
        "logo_included": bool(kit.logo_as_reference and kit.logo_id),
    }


# --- budget ------------------------------------------------------------------------------------


def video_seconds_used_today() -> int:
    """Seconds of video requested in the last 24h, across all users (global spend ceiling).
    Failed jobs that cost nothing (provider failure, start failure) and fake-provider jobs do
    not count."""
    since = timezone.now() - timedelta(days=1)
    jobs = GenerationJob.objects.filter(kind=GenerationJob.Kind.VIDEO, created_at__gte=since)
    jobs = jobs.exclude(
        Q(status=GenerationJob.Status.FAILED) & (Q(cost_usd__isnull=True) | Q(cost_usd=0))
    ).exclude(provider="fake")  # offline dev runs never spend real money
    total = jobs.aggregate(s=Sum(Cast(KT("input__duration"), output_field=IntegerField())))["s"]
    return int(total or 0)


def video_budget() -> dict:
    cap = settings.VIDEO_DAILY_SECONDS_CAP
    used = video_seconds_used_today()
    return {"video_seconds_cap": cap, "used_today": used, "remaining": max(0, cap - used)}


def prices() -> dict:
    return {
        "image_usd": float(settings.PRICE_IMAGE_USD),
        "video_per_second_usd": {
            "480p": float(settings.PRICE_VIDEO_PER_SECOND_480P_USD),
            "768p": float(settings.PRICE_VIDEO_PER_SECOND_768P_USD),
        },
    }


def video_estimate_usd(duration: int, resolution: str) -> Decimal:
    rate = prices()["video_per_second_usd"][resolution]
    return Decimal(str(round(rate * duration, 4)))


# --- jobs --------------------------------------------------------------------------------------


def create_scene_job(
    *,
    project: Project,
    user,
    kind: str,
    scene_id,
    keyframe: SceneKeyframe | None = None,
    instructions: str = "",
    resolution: str = "480p",
    motion: str = "push_in",
) -> GenerationJob:
    """Validate and record a scene job (queued). Starting the workflow is the caller's job."""
    check_daily_job_cap(user)
    board, scene = approved_scene(project, scene_id)
    data = {
        "scene": scene,
        "storyboard_version": board.version,
        "aspect_ratio": settings.MVP_ASPECT_RATIO,
        "brand": brand_snapshot(project),
    }

    if kind in (GenerationJob.Kind.KEYFRAME, GenerationJob.Kind.KEYFRAME_REFINE):
        if scene["generation_mode"] not in KEYFRAME_MODES:
            raise StudioError("Only keyframe-first and still scenes use keyframes.")
        data["size"] = list(KEYFRAME_SIZE)
        if kind == GenerationJob.Kind.KEYFRAME_REFINE:
            if keyframe is None:
                raise StudioError("Choose the keyframe version to refine.")
            data.update(source_keyframe_id=keyframe.pk, instructions=instructions)
        return _create(project, user, kind, scene_id, data)

    mode = scene["generation_mode"]
    cut = float(scene["duration_seconds"])
    if mode == "uploaded_footage":
        raise StudioError("This scene uses your uploaded footage; nothing to generate.")
    if problem := cut_problem(mode, cut):
        raise StudioError(f"{problem} Edit the storyboard to fix it.")

    if kind == GenerationJob.Kind.STILL:
        if mode != "still":
            raise StudioError("Only still scenes are rendered from the keyframe.")
        if motion not in STILL_MOTIONS:
            raise StudioError(f"Motion must be one of {', '.join(STILL_MOTIONS)}.")
        keyframe = _approved_keyframe(project, scene_id)
        data.update(
            keyframe_id=keyframe.pk,
            motion=motion,
            cut_seconds=cut,
            duration=generated_seconds(mode, cut),
            estimate_usd=0,
        )
        return _create(project, user, kind, scene_id, data)

    # video
    if mode == "still":
        raise StudioError("Still scenes are rendered from the keyframe, not the video model.")
    if resolution not in RESOLUTIONS:
        raise StudioError(f"Resolution must be one of {', '.join(RESOLUTIONS)}.")
    approved_kf = _approved_keyframe(project, scene_id) if mode == "image_to_video" else None
    duration = int(generated_seconds(mode, cut))  # trimmed back to the cut in assembly (M4)
    data.update(
        keyframe_id=approved_kf.pk if approved_kf else None,
        resolution=resolution,
        cut_seconds=cut,
        duration=duration,
        estimate_usd=float(video_estimate_usd(duration, resolution)),
    )
    with transaction.atomic():
        with connection.cursor() as cursor:  # serialise budget checks across API processes
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [VIDEO_CAP_LOCK])
        budget = video_budget()
        if duration > budget["remaining"]:
            raise VideoBudgetExceeded(budget["remaining"], duration)
        return _create(project, user, kind, scene_id, data)


def _approved_keyframe(project, scene_id) -> SceneKeyframe:
    keyframe = SceneKeyframe.objects.filter(
        project=project, scene_id=scene_id, approved_at__isnull=False
    ).first()
    if keyframe is None:
        raise StudioError("Approve a keyframe for this scene first.")
    return keyframe


def _create(project, user, kind, scene_id, data) -> GenerationJob:
    try:
        with transaction.atomic():
            job = GenerationJob.objects.create(
                project=project, kind=kind, scene_id=scene_id, input=data, created_by=user
            )
    except IntegrityError as exc:  # one_active_job_per_scene
        raise SceneJobActive() from exc
    job.workflow_id = f"studio-job-{job.pk}"
    job.save(update_fields=["workflow_id"])
    return job


# --- versions ----------------------------------------------------------------------------------


def next_version(model, project_id: int, scene_id) -> int:
    latest = model.objects.filter(project_id=project_id, scene_id=scene_id).aggregate(
        v=Max("version")
    )["v"]
    return (latest or 0) + 1


def add_keyframe(*, project_id: int, scene_id, **fields) -> SceneKeyframe:
    with transaction.atomic():
        Project.objects.select_for_update().only("id").get(pk=project_id)
        return SceneKeyframe.objects.create(
            project_id=project_id,
            scene_id=scene_id,
            version=next_version(SceneKeyframe, project_id, scene_id),
            **fields,
        )


def add_clip(*, project_id: int, scene_id, **fields) -> SceneClip:
    with transaction.atomic():
        Project.objects.select_for_update().only("id").get(pk=project_id)
        return SceneClip.objects.create(
            project_id=project_id,
            scene_id=scene_id,
            version=next_version(SceneClip, project_id, scene_id),
            **fields,
        )


def approve(model, obj) -> None:
    """Move the scene's single approved checkpoint to `obj`."""
    with transaction.atomic():
        model.objects.filter(
            project_id=obj.project_id, scene_id=obj.scene_id, approved_at__isnull=False
        ).exclude(pk=obj.pk).update(approved_at=None)
        if obj.approved_at is None:
            obj.approved_at = timezone.now()
            obj.save(update_fields=["approved_at"])
