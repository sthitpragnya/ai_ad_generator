"""Final-ad operations (M4) shared by the API and the render activities."""

from adgen_shared.timeline import RenderOptions, TimelineScene, estimate_timeline, voice_key
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from assets.models import Asset
from projects.models import Project
from renders import voices
from renders.models import Render, RenderSettings, VoiceLine
from scenes.models import SceneClip
from scenes.services import NoApprovedStoryboard, approved_storyboard
from studio.models import Brief, GenerationJob
from studio.services import JobAlreadyActive, StudioError, check_daily_job_cap


class ScenesNotReady(StudioError):
    status = 409

    def __init__(self, missing: list[str]):
        super().__init__("Not every scene is ready: " + "; ".join(missing))


SETTINGS_FIELDS = (
    "voice",
    "voice_instructions",
    "voice_style",
    "default_transition",
    "transition_seconds",
    "transition_overrides",
    "captions",
    "titles",
    "end_card",
    "end_card_cta",
    "end_card_seconds",
    "logo_watermark",
    "music_volume_db",
)


def get_settings(project: Project) -> RenderSettings:
    """The project's render settings, created on first use from the brief and brand kit."""
    existing = RenderSettings.objects.filter(project=project).select_related("music_asset").first()
    if existing:
        return existing
    brief = Brief.objects.filter(project=project).first()
    try:
        obj, _ = RenderSettings.objects.get_or_create(
            project=project,
            defaults={
                "voice_instructions": (project.brand_kit.tone_notes or "")[:500],
                "end_card_cta": brief.cta if brief else "",
            },
        )
    except IntegrityError:  # concurrent first use
        obj = RenderSettings.objects.get(project=project)
    return obj


def settings_snapshot(rs: RenderSettings) -> dict:
    """The saved settings, with the voice/style made valid for the current TTS setup."""
    data = {f: getattr(rs, f) for f in SETTINGS_FIELDS}
    data["voice"], data["voice_style"] = voices.resolve(rs.voice, rs.voice_style)
    data["music_asset_id"] = rs.music_asset_id
    return data


def tts_model() -> str:
    return voices.model()


def line_key(text: str, options: dict) -> str:
    return voice_key(
        text,
        options["voice"],
        options["voice_instructions"],
        tts_model(),
        options.get("voice_style", ""),
    )


def scene_rows(project: Project) -> tuple:
    """(approved storyboard, per-scene readiness rows) for the final ad."""
    board = approved_storyboard(project)
    if board is None:
        raise NoApprovedStoryboard()
    clips = {
        str(c.scene_id): c
        for c in SceneClip.objects.filter(project=project, approved_at__isnull=False)
    }
    footage_ids = {
        s["asset_id"] for s in board.content["scenes"] if s["generation_mode"] == "uploaded_footage"
    }
    footage = {
        a.pk: a
        for a in Asset.objects.filter(
            pk__in=footage_ids,
            project=project,
            kind=Asset.Kind.VIDEO,
            status=Asset.Status.READY,
            deleted_at__isnull=True,
        )
    }
    rows = []
    for i, scene in enumerate(board.content["scenes"]):
        sid = scene["scene_id"]
        row = {
            "index": i,
            "scene_id": sid,
            "cut": float(scene["duration_seconds"]),
            "vo_line": scene.get("vo_line", ""),
            "title": scene.get("on_screen_text", ""),
            "generation_mode": scene["generation_mode"],
            "ready": False,
            "problem": "",
            "asset_id": None,
            "clip_seconds": None,
            "clip_version": None,
        }
        if scene["generation_mode"] == "uploaded_footage":
            asset = footage.get(scene.get("asset_id"))
            if asset:
                row.update(ready=True, asset_id=asset.pk)
            else:
                row["problem"] = "its uploaded footage is missing or not a ready video"
        elif clip := clips.get(sid):
            row.update(
                ready=True,
                asset_id=clip.asset_id,
                clip_seconds=clip.duration_seconds,
                clip_version=clip.version,
            )
        else:
            row["problem"] = "no approved clip yet"
        rows.append(row)
    return board, rows


def _timeline_scenes(rows: list[dict]) -> list[TimelineScene]:
    return [
        TimelineScene(
            scene_id=r["scene_id"],
            cut=r["cut"],
            clip_seconds=r["clip_seconds"] if r["clip_seconds"] is not None else r["cut"],
            vo_line=r["vo_line"],
            title=r["title"],
        )
        for r in rows
    ]


def plan(project: Project) -> dict:
    """Readiness, the current settings, an estimated timeline, and the TTS estimate."""
    board, rows = scene_rows(project)
    rs = get_settings(project)
    snapshot = settings_snapshot(rs)
    timeline = estimate_timeline(_timeline_scenes(rows), RenderOptions(**snapshot))
    lines = {" ".join(r["vo_line"].split()) for r in rows if r["vo_line"].strip()}
    keys = {line_key(t, snapshot): t for t in lines}
    cached = set(
        VoiceLine.objects.filter(project=project, key__in=keys).values_list("key", flat=True)
    )
    chars = sum(len(t) for k, t in keys.items() if k not in cached)
    return {
        "storyboard_version": board.version,
        "scenes": rows,
        "ready": all(r["ready"] for r in rows),
        "settings": snapshot,
        "timeline": timeline.model_dump(),
        "options": {
            "tts_backend": voices.backend()[0],
            "voices": voices.options(),
        },
        "tts": {
            "uncached_characters": chars,
            "estimate_usd": round(chars / 1000 * settings.PRICE_TTS_PER_1K_CHARS_USD, 4),
        },
    }


def create_render_job(*, project: Project, user) -> GenerationJob:
    check_daily_job_cap(user)
    board, rows = scene_rows(project)
    missing = [f"scene {r['index'] + 1} has {r['problem']}" for r in rows if not r["ready"]]
    if missing:
        raise ScenesNotReady(missing)
    rs = get_settings(project)
    kit = project.brand_kit
    data = {
        "storyboard_id": board.pk,
        "storyboard_version": board.version,
        "options": settings_snapshot(rs),
        "scenes": [
            {k: r[k] for k in ("scene_id", "cut", "vo_line", "title", "asset_id", "clip_seconds")}
            for r in rows
        ],
        "brand": {"colors": list(kit.colors), "logo_asset_id": kit.logo_id},
    }
    try:
        with transaction.atomic():
            job = GenerationJob.objects.create(
                project=project, kind=GenerationJob.Kind.RENDER, input=data, created_by=user
            )
    except IntegrityError as exc:  # one_active_job_per_project
        raise JobAlreadyActive() from exc
    job.workflow_id = f"studio-job-{job.pk}"
    job.save(update_fields=["workflow_id"])
    return job


def add_render(*, project_id: int, **fields) -> Render:
    with transaction.atomic():
        Project.objects.select_for_update().only("id").get(pk=project_id)
        latest = Render.objects.filter(project_id=project_id).aggregate(v=Max("version"))["v"]
        return Render.objects.create(project_id=project_id, version=(latest or 0) + 1, **fields)


def mark_final(render: Render) -> None:
    with transaction.atomic():
        Render.objects.filter(project_id=render.project_id, final_at__isnull=False).exclude(
            pk=render.pk
        ).update(final_at=None)
        if render.final_at is None:
            render.final_at = timezone.now()
            render.save(update_fields=["final_at"])
