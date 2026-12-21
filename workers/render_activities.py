"""Final-ad activities (M4): voice lines (TTS queue) and assembly (render queue).

Paid-call safety: voice lines are cached per project by `line_key` (text, voice, instructions,
style, model), so retries and re-renders never synthesize the same line twice. Assembly is keyed
on the job: a retry after the render was stored returns it.
"""

import logging
import tempfile
from pathlib import Path

import imageio_ffmpeg
from adgen_shared.temporal import (
    RENDER_ASSEMBLE_ACTIVITY,
    RENDER_PREPARE_ACTIVITY,
    TTS_LINE_ACTIVITY,
)
from adgen_shared.timeline import RenderOptions, TimelineScene, build_timeline
from django.db import IntegrityError
from renders.models import Render, VoiceLine
from renders.services import add_render, line_key
from temporalio import activity

from assets import storage
from assets.models import Asset
from assets.services import create_generated_asset
from studio.models import GenerationJob
from workers.llm.base import LLMError
from workers.media import assemble
from workers.media.base import get_tts_provider
from workers.scene_activities import _db, _non_retryable

log = logging.getLogger(__name__)


def _lines(job: GenerationJob) -> list[dict]:
    """The job's distinct VO lines with their cache keys."""
    opts = job.input["options"]
    seen, out = set(), []
    for scene in job.input["scenes"]:
        text = " ".join(scene["vo_line"].split())
        if not text:
            continue
        key = line_key(text, opts)
        if key not in seen:
            seen.add(key)
            out.append({"key": key, "text": text})
    return out


@activity.defn(name=RENDER_PREPARE_ACTIVITY)
@_db
def render_prepare(job_id: int) -> list[dict]:
    """The voice lines this render still has to synthesize (not in the project's cache)."""
    job = GenerationJob.objects.get(pk=job_id)
    lines = _lines(job)
    cached = set(
        VoiceLine.objects.filter(
            project_id=job.project_id, key__in=[line["key"] for line in lines]
        ).values_list("key", flat=True)
    )
    return [line for line in lines if line["key"] not in cached]


@activity.defn(name=TTS_LINE_ACTIVITY)
@_db
def tts_line(job_id: int, key: str, text: str) -> dict:
    """Synthesize one line and cache it; returns the characters billed (0 when cached)."""
    job = GenerationJob.objects.select_related("project").get(pk=job_id)
    if VoiceLine.objects.filter(project_id=job.project_id, key=key).exists():
        return {"characters": 0, "provider": "", "model": ""}
    opts = job.input["options"]
    tts = get_tts_provider()
    try:
        result = tts.synthesize(
            text=text,
            voice=opts["voice"],
            instructions=opts["voice_instructions"],
            style=opts.get("voice_style", ""),
        )
    except LLMError as exc:
        raise _non_retryable(exc, text=text) from exc
    asset = create_generated_asset(
        project=job.project,
        kind=Asset.Kind.AUDIO,
        filename=f"vo-{key[:12]}.wav",
        content_type="audio/wav",
        data=result.wav,
        user=job.created_by,
    )
    try:
        VoiceLine.objects.create(
            project_id=job.project_id,
            key=key,
            text=text,
            voice=opts["voice"],
            instructions=opts["voice_instructions"],
            style=opts.get("voice_style", ""),
            asset=asset,
            duration_seconds=result.seconds,
            job=job,
        )
    except IntegrityError:  # a parallel render cached it first; keep theirs
        pass
    return {
        "characters": result.usage.get("characters", len(text)),
        "provider": result.provider,
        "model": result.model,
    }


def _download(asset_id: int, path: Path) -> Path:
    asset = Asset.objects.get(pk=asset_id)
    storage.download_to(asset.storage_key, path)
    return path


def _seconds(path: Path) -> float:
    return imageio_ffmpeg.count_frames_and_secs(str(path))[1]


@activity.defn(name=RENDER_ASSEMBLE_ACTIVITY)
@_db
def render_assemble(job_id: int) -> dict:
    job = GenerationJob.objects.select_related("project").get(pk=job_id)
    existing = Render.objects.filter(job=job).first()
    if existing:
        return {"render_id": existing.pk, "version": existing.version}
    data = job.input
    opts = data["options"]
    voice = {
        line.key: line
        for line in VoiceLine.objects.filter(
            project_id=job.project_id, key__in=[x["key"] for x in _lines(job)]
        ).select_related("asset")
    }

    with tempfile.TemporaryDirectory(prefix="render-") as tmp:
        work = Path(tmp)
        scenes, clip_names, durations, line_files = [], [], {}, {}
        for i, s in enumerate(data["scenes"]):
            name = f"clip{i}.mp4"
            _download(s["asset_id"], work / name)
            clip_names.append(name)
            text = " ".join(s["vo_line"].split())
            if text:
                key = line_key(text, opts)
                line = voice.get(key)
                if line is None:
                    raise RuntimeError(f"Voice line for scene {i + 1} is missing from the cache")
                durations[s["scene_id"]] = line.duration_seconds
                line_files[s["scene_id"]] = line
            scenes.append(
                TimelineScene(
                    scene_id=s["scene_id"],
                    cut=s["cut"],
                    clip_seconds=_seconds(work / name),
                    vo_line=text,
                    title=s["title"],
                )
            )
        timeline = build_timeline(scenes, RenderOptions(**opts), durations)
        activity.heartbeat()

        voice_names = []
        for i, placement in enumerate(timeline.voice):
            name = f"vo{i}.wav"
            storage.download_to(line_files[placement.scene_id].asset.storage_key, work / name)
            voice_names.append(name)

        inputs = assemble.RenderInputs(clips=clip_names, voice=voice_names)
        logo = None
        if data["brand"].get("logo_asset_id"):
            logo_asset = Asset.objects.filter(pk=data["brand"]["logo_asset_id"]).first()
            if logo_asset and logo_asset.content_type in ("image/png", "image/jpeg", "image/webp"):
                logo = storage.read_bytes(logo_asset.storage_key)
        if timeline.end_card:
            (work / "card.png").write_bytes(
                assemble.end_card_png(
                    cta=opts["end_card_cta"], colors=data["brand"]["colors"], logo=logo
                )
            )
            inputs.end_card = "card.png"
        if timeline.cues:
            (work / "subs.ass").write_text(assemble.build_ass(timeline.cues), encoding="utf-8")
            inputs.subtitles = "subs.ass"
        if opts.get("logo_watermark") and logo:
            (work / "logo.png").write_bytes(assemble.logo_png(logo))
            inputs.logo = "logo.png"
        if opts.get("music_asset_id"):
            music = Asset.objects.get(pk=opts["music_asset_id"])
            suffix = Path(music.original_filename).suffix or ".audio"
            _download(music.pk, work / f"music{suffix}")
            inputs.music = f"music{suffix}"

        out = assemble.run_render(
            timeline,
            inputs,
            work,
            "ad.mp4",
            music_volume_db=opts.get("music_volume_db", -18),
            heartbeat=activity.heartbeat,
        )
        asset = create_generated_asset(
            project=job.project,
            kind=Asset.Kind.VIDEO,
            filename=f"ad-{job.project_id}-job{job.pk}.mp4",
            content_type="video/mp4",
            path=out,
            user=job.created_by,
        )
    render = add_render(
        project_id=job.project_id,
        storyboard_id=data["storyboard_id"],
        job=job,
        options=opts,
        timeline=timeline.model_dump(),
        asset=asset,
        duration_seconds=timeline.total_seconds,
        created_by=job.created_by,
    )
    return {"render_id": render.pk, "version": render.version, "warnings": timeline.warnings}


ALL_RENDER_ACTIVITIES = [render_prepare, tts_line, render_assemble]
