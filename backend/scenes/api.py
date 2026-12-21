"""Scenes API (M3), under /projects/{id}/scenes: per-scene keyframes and clips.

Scenes come from the approved storyboard. Keyframes and clips are append-only versions with one
approved checkpoint each; generation endpoints return 202 with a job (progress over the project
WebSocket, the board endpoint is the source of truth after a reconnect).
"""

import functools
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from adgen_shared.scenes import KEYFRAME_MODES, cut_problem, generated_seconds
from django.shortcuts import get_object_or_404
from ninja import Router, Schema, Status
from ninja.errors import HttpError
from pydantic import StringConstraints

from assets.models import Asset
from core.auth import GenerationUserThrottle
from projects.api import get_project_or_404
from scenes import services
from scenes.models import SceneClip, SceneKeyframe
from studio.api import JobOut
from studio.models import GenerationJob
from studio.services import StudioError, launch

router = Router(tags=["scenes"])
generation_throttle = [GenerationUserThrottle()]
SCENE = "/{int:project_id}/scenes/{uuid:scene_id}"


def _errors(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except StudioError as exc:
            raise HttpError(exc.status, exc.message) from exc

    return wrapper


# --- schemas -----------------------------------------------------------------------------------


class KeyframeOut(Schema):
    id: int
    version: int
    source: str
    parent_version: int | None
    asset_id: int
    prompt: str
    qc: dict
    approved: bool
    outdated: bool
    created_at: datetime


class ClipOut(Schema):
    id: int
    version: int
    keyframe_version: int | None
    asset_id: int
    duration_seconds: float
    cut_seconds: float | None
    resolution: str
    cost_usd: float | None
    qc: dict
    approved: bool
    created_at: datetime

    @staticmethod
    def resolve_keyframe_version(obj: SceneClip) -> int | None:
        return obj.keyframe.version if obj.keyframe_id else None

    @staticmethod
    def resolve_approved(obj: SceneClip) -> bool:
        return obj.approved_at is not None


class SceneRow(Schema):
    index: int
    scene: dict
    needs_keyframe: bool
    video_problem: str | None
    generate_seconds: float | None
    keyframe: KeyframeOut | None
    keyframe_count: int
    clip: ClipOut | None
    clip_count: int
    active_job: JobOut | None


class BoardOut(Schema):
    storyboard_version: int
    budget: dict
    prices: dict
    scenes: list[SceneRow]


class RefineIn(Schema):
    instructions: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]


class UploadIn(Schema):
    asset_id: int


class ClipIn(Schema):
    resolution: Literal["480p", "768p"] = "480p"


class StillIn(Schema):
    motion: Literal["push_in", "pull_out", "pan_left", "pan_right"] = "push_in"


# --- helpers -----------------------------------------------------------------------------------


def _outdated(keyframe: SceneKeyframe, scene: dict) -> bool:
    """The picture depends on the shot and camera text, not on the scene's generation mode."""
    if not keyframe.scene_spec:
        return False
    current = services.spec_of(scene)
    return any(keyframe.scene_spec.get(k) != current.get(k) for k in ("shot_prompt", "camera"))


def _pick(versions: list):
    """The approved version if any, else the newest (lists are newest first)."""
    return next((v for v in versions if v.approved_at), versions[0] if versions else None)


def _scene_or_404(project, scene_id: UUID) -> dict:
    try:
        return services.approved_scene(project, scene_id)[1]
    except services.SceneNotFound as exc:
        raise HttpError(404, exc.message) from exc


def _keyframe_or_404(project, scene_id: UUID, version: int) -> SceneKeyframe:
    return get_object_or_404(
        SceneKeyframe.objects.select_related("parent"),
        project=project,
        scene_id=scene_id,
        version=version,
    )


def _keyframe_out(keyframe: SceneKeyframe, scene: dict) -> dict:
    return {
        "id": keyframe.pk,
        "version": keyframe.version,
        "source": keyframe.source,
        "parent_version": keyframe.parent.version if keyframe.parent_id else None,
        "asset_id": keyframe.asset_id,
        "prompt": keyframe.prompt,
        "qc": keyframe.qc,
        "approved": keyframe.approved_at is not None,
        "outdated": _outdated(keyframe, scene),
        "created_at": keyframe.created_at,
    }


# --- board -------------------------------------------------------------------------------------


@router.get("/{int:project_id}/scenes", response=BoardOut)
@_errors
def scene_board(request, project_id: int):
    project = get_project_or_404(request, project_id)
    board = services.approved_storyboard(project)
    if board is None:
        raise services.NoApprovedStoryboard()
    keyframes, clips, jobs = {}, {}, {}
    for kf in SceneKeyframe.objects.filter(project=project).select_related("parent"):
        keyframes.setdefault(str(kf.scene_id), []).append(kf)
    for clip in SceneClip.objects.filter(project=project).select_related("keyframe"):
        clips.setdefault(str(clip.scene_id), []).append(clip)
    for job in GenerationJob.objects.filter(
        project=project, scene_id__isnull=False, status__in=GenerationJob.ACTIVE
    ):
        jobs[str(job.scene_id)] = job

    rows = []
    for i, scene in enumerate(board.content["scenes"]):
        sid = scene["scene_id"]
        kf = _pick(keyframes.get(sid, []))
        rows.append(
            {
                "index": i,
                "scene": scene,
                "needs_keyframe": scene["generation_mode"] in KEYFRAME_MODES,
                "video_problem": (
                    problem := cut_problem(scene["generation_mode"], scene["duration_seconds"])
                ),
                "generate_seconds": None
                if problem or scene["generation_mode"] == "uploaded_footage"
                else generated_seconds(scene["generation_mode"], scene["duration_seconds"]),
                "keyframe": _keyframe_out(kf, scene) if kf else None,
                "keyframe_count": len(keyframes.get(sid, [])),
                "clip": _pick(clips.get(sid, [])),
                "clip_count": len(clips.get(sid, [])),
                "active_job": jobs.get(sid),
            }
        )
    return {
        "storyboard_version": board.version,
        "budget": services.video_budget(),
        "prices": services.prices(),
        "scenes": rows,
    }


# --- keyframes ---------------------------------------------------------------------------------


@router.get(f"{SCENE}/keyframes", response=list[KeyframeOut])
@_errors
def list_keyframes(request, project_id: int, scene_id: UUID):
    project = get_project_or_404(request, project_id)
    scene = _scene_or_404(project, scene_id)
    qs = SceneKeyframe.objects.filter(project=project, scene_id=scene_id).select_related("parent")
    return [_keyframe_out(kf, scene) for kf in qs]


@router.post(f"{SCENE}/keyframes/generate", response={202: JobOut}, throttle=generation_throttle)
@_errors
def generate_keyframe(request, project_id: int, scene_id: UUID):
    project = get_project_or_404(request, project_id)
    job = services.create_scene_job(
        project=project, user=request.auth, kind=GenerationJob.Kind.KEYFRAME, scene_id=scene_id
    )
    return Status(202, launch(job))


@router.post(
    f"{SCENE}/keyframes/{{int:version}}/refine",
    response={202: JobOut},
    throttle=generation_throttle,
)
@_errors
def refine_keyframe(request, project_id: int, scene_id: UUID, version: int, data: RefineIn):
    project = get_project_or_404(request, project_id)
    source = _keyframe_or_404(project, scene_id, version)
    job = services.create_scene_job(
        project=project,
        user=request.auth,
        kind=GenerationJob.Kind.KEYFRAME_REFINE,
        scene_id=scene_id,
        keyframe=source,
        instructions=data.instructions,
    )
    return Status(202, launch(job))


@router.post(f"{SCENE}/keyframes/upload", response={201: KeyframeOut})
@_errors
def upload_keyframe(request, project_id: int, scene_id: UUID, data: UploadIn):
    project = get_project_or_404(request, project_id)
    scene = _scene_or_404(project, scene_id)
    if scene["generation_mode"] not in KEYFRAME_MODES:
        raise HttpError(400, "Only keyframe-first and still scenes use keyframes.")
    image = Asset.objects.filter(
        pk=data.asset_id,
        project=project,
        kind=Asset.Kind.IMAGE,
        status=Asset.Status.READY,
        deleted_at__isnull=True,
    ).first()
    if image is None:
        raise HttpError(400, "Choose a ready image uploaded to this project.")
    keyframe = services.add_keyframe(
        project_id=project.pk,
        scene_id=scene_id,
        source=SceneKeyframe.Source.UPLOADED,
        asset=image,
        scene_spec=services.spec_of(scene),
        created_by=request.auth,
    )
    return Status(201, _keyframe_out(keyframe, scene))


@router.post(f"{SCENE}/keyframes/{{int:version}}/restore", response={201: KeyframeOut})
@_errors
def restore_keyframe(request, project_id: int, scene_id: UUID, version: int):
    project = get_project_or_404(request, project_id)
    scene = _scene_or_404(project, scene_id)
    source = _keyframe_or_404(project, scene_id, version)
    keyframe = services.add_keyframe(
        project_id=project.pk,
        scene_id=scene_id,
        source=SceneKeyframe.Source.RESTORED,
        parent=source,
        asset=source.asset,
        prompt=source.prompt,
        scene_spec=source.scene_spec,
        qc=source.qc,
        created_by=request.auth,
    )
    keyframe = SceneKeyframe.objects.select_related("parent").get(pk=keyframe.pk)
    return Status(201, _keyframe_out(keyframe, scene))


@router.post(f"{SCENE}/keyframes/{{int:version}}/approve", response=KeyframeOut)
@_errors
def approve_keyframe(request, project_id: int, scene_id: UUID, version: int):
    project = get_project_or_404(request, project_id)
    scene = _scene_or_404(project, scene_id)
    keyframe = _keyframe_or_404(project, scene_id, version)
    services.approve(SceneKeyframe, keyframe)
    return _keyframe_out(keyframe, scene)


# --- clips -------------------------------------------------------------------------------------


@router.get(f"{SCENE}/clips", response=list[ClipOut])
@_errors
def list_clips(request, project_id: int, scene_id: UUID):
    project = get_project_or_404(request, project_id)
    _scene_or_404(project, scene_id)
    return SceneClip.objects.filter(project=project, scene_id=scene_id).select_related("keyframe")


@router.post(f"{SCENE}/clips/generate", response={202: JobOut}, throttle=generation_throttle)
@_errors
def generate_clip(request, project_id: int, scene_id: UUID, data: ClipIn):
    project = get_project_or_404(request, project_id)
    job = services.create_scene_job(
        project=project,
        user=request.auth,
        kind=GenerationJob.Kind.VIDEO,
        scene_id=scene_id,
        resolution=data.resolution,
    )
    return Status(202, launch(job))


@router.post(f"{SCENE}/clips/still", response={202: JobOut}, throttle=generation_throttle)
@_errors
def render_still(request, project_id: int, scene_id: UUID, data: StillIn):
    """Still scenes: the approved keyframe with a slow camera move, rendered with ffmpeg."""
    project = get_project_or_404(request, project_id)
    job = services.create_scene_job(
        project=project,
        user=request.auth,
        kind=GenerationJob.Kind.STILL,
        scene_id=scene_id,
        motion=data.motion,
    )
    return Status(202, launch(job))


@router.post(f"{SCENE}/clips/{{int:version}}/approve", response=ClipOut)
@_errors
def approve_clip(request, project_id: int, scene_id: UUID, version: int):
    project = get_project_or_404(request, project_id)
    _scene_or_404(project, scene_id)
    clip = get_object_or_404(
        SceneClip.objects.select_related("keyframe"),
        project=project,
        scene_id=scene_id,
        version=version,
    )
    services.approve(SceneClip, clip)
    return clip
