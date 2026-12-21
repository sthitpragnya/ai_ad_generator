"""Final ad API (M4), under /projects/{id}: render settings, the render plan, render jobs and
versions. Rendering returns 202 with a job; progress arrives over the project WebSocket."""

import functools
from datetime import datetime
from typing import Annotated

from adgen_shared.timeline import TRANSITIONS, Transition
from django.shortcuts import get_object_or_404
from ninja import Field, Router, Schema, Status
from ninja.errors import HttpError
from pydantic import StringConstraints

from assets.models import Asset
from core.auth import GenerationUserThrottle
from projects.api import get_project_or_404
from renders import services, voices
from renders.models import Render
from scenes.services import approved_storyboard
from studio.api import JobOut
from studio.services import StudioError, launch

router = Router(tags=["renders"])
generation_throttle = [GenerationUserThrottle()]


def _errors(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except StudioError as exc:
            raise HttpError(exc.status, exc.message) from exc

    return wrapper


class RenderSettingsIn(Schema):
    voice: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""
    voice_style: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] = ""
    voice_instructions: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = (
        ""
    )
    default_transition: Transition = "cut"
    transition_seconds: float = Field(0.3, ge=0.2, le=0.5)
    transition_overrides: dict[str, Transition] = {}
    captions: bool = True
    titles: bool = True
    end_card: bool = True
    end_card_cta: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    end_card_seconds: float = Field(1.5, ge=1, le=4)
    logo_watermark: bool = False
    music_asset_id: int | None = None
    music_volume_db: float = Field(-18, ge=-40, le=0)


class RenderOut(Schema):
    id: int
    version: int
    asset_id: int
    duration_seconds: float
    final: bool
    warnings: list[str]
    storyboard_version: int | None
    created_at: datetime

    @staticmethod
    def resolve_final(obj: Render) -> bool:
        return obj.final_at is not None

    @staticmethod
    def resolve_warnings(obj: Render) -> list[str]:
        return list(obj.timeline.get("warnings", []))

    @staticmethod
    def resolve_storyboard_version(obj: Render) -> int | None:
        return obj.storyboard.version if obj.storyboard_id else None


class RenderDetailOut(RenderOut):
    timeline: dict
    options: dict


def _render_or_404(project, version: int) -> Render:
    return get_object_or_404(
        Render.objects.select_related("storyboard"), project=project, version=version
    )


@router.get("/{int:project_id}/renders/plan")
@_errors
def render_plan(request, project_id: int):
    project = get_project_or_404(request, project_id)
    body = services.plan(project)
    body["options"]["transitions"] = list(TRANSITIONS)
    return body


@router.put("/{int:project_id}/render-settings")
@_errors
def save_render_settings(request, project_id: int, data: RenderSettingsIn):
    project = get_project_or_404(request, project_id)
    board = approved_storyboard(project)
    known = {s["scene_id"] for s in board.content["scenes"]} if board else set()
    if unknown := set(data.transition_overrides) - known:
        raise HttpError(400, f"Transition overrides name unknown scene ids: {sorted(unknown)}")
    music = None
    if data.music_asset_id is not None:
        music = Asset.objects.filter(
            pk=data.music_asset_id,
            project=project,
            kind=Asset.Kind.AUDIO,
            status=Asset.Status.READY,
            deleted_at__isnull=True,
        ).first()
        if music is None:
            raise HttpError(400, "Music must be a ready audio file uploaded to this project.")
    choices = {c["id"]: c for c in voices.options()}
    if data.voice not in choices:
        raise HttpError(400, f"Unknown voice {data.voice!r} for the configured text-to-speech.")
    if data.voice_style and data.voice_style not in choices[data.voice]["styles"]:
        raise HttpError(400, f"The {data.voice} voice has no {data.voice_style!r} style.")
    rs = services.get_settings(project)
    for field in services.SETTINGS_FIELDS:
        setattr(rs, field, getattr(data, field))
    rs.music_asset = music
    rs.save()
    return services.settings_snapshot(rs)


@router.post("/{int:project_id}/renders", response={202: JobOut}, throttle=generation_throttle)
@_errors
def start_render(request, project_id: int):
    project = get_project_or_404(request, project_id)
    job = services.create_render_job(project=project, user=request.auth)
    return Status(202, launch(job))


@router.get("/{int:project_id}/renders", response=list[RenderOut])
def list_renders(request, project_id: int):
    project = get_project_or_404(request, project_id)
    return Render.objects.filter(project=project).select_related("storyboard")


@router.get("/{int:project_id}/renders/{int:version}", response=RenderDetailOut)
def get_render(request, project_id: int, version: int):
    return _render_or_404(get_project_or_404(request, project_id), version)


@router.post("/{int:project_id}/renders/{int:version}/final", response=RenderOut)
def mark_final(request, project_id: int, version: int):
    render = _render_or_404(get_project_or_404(request, project_id), version)
    services.mark_final(render)
    return render
