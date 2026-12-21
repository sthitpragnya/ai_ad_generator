"""Scene activities (M3): keyframes (MAI image), clips (OpenRouter video), vision QC.

Paid-call safety:
- keyframe_generate is keyed on (job, attempt): a retry after the image was stored returns it.
- video_submit saves the provider job id right after the 202 and never resubmits when one exists;
  a lost submit response is SubmitUncertain (non-retryable) so it can't be paid for twice.
- video_store is keyed on the job: a retry never stores a second clip.
QC is advisory: provider errors during QC record an "unchecked" report instead of failing a job.
"""

import functools
import logging
import tempfile
from dataclasses import asdict
from pathlib import Path

from adgen_shared.scenes import MAX_QC_RETRIES, QCDraft, qc_from_llm
from adgen_shared.temporal import (
    JOB_PHASE_ACTIVITY,
    KEYFRAME_GENERATE_ACTIVITY,
    KEYFRAME_QC_ACTIVITY,
    STILL_RENDER_ACTIVITY,
    VIDEO_QC_ACTIVITY,
    VIDEO_STATUS_ACTIVITY,
    VIDEO_STORE_ACTIVITY,
    VIDEO_SUBMIT_ACTIVITY,
)
from django.db import close_old_connections
from temporalio import activity
from temporalio.exceptions import ApplicationError

from assets import storage
from assets.models import Asset
from assets.services import create_generated_asset
from scenes.models import SceneClip, SceneKeyframe
from scenes.services import add_clip, add_keyframe, spec_of
from studio.models import GenerationJob
from workers.llm.base import LLMError, complete_validated
from workers.media import frames
from workers.media import prompts as media_prompts
from workers.media.base import get_image_provider, get_video_provider, get_vision_llm
from workers.studio_activities import emit  # noqa: F401  (re-exported; tests patch it here)

log = logging.getLogger(__name__)


def _db(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        close_old_connections()
        try:
            return fn(*args, **kwargs)
        finally:
            close_old_connections()

    return wrapper


def _non_retryable(exc: LLMError, **details) -> ApplicationError:
    return ApplicationError(str(exc), details, type=exc.code, non_retryable=True)


def _publish(job: GenerationJob) -> None:
    try:
        emit(
            "studio.job.updated",
            {
                "project_id": job.project_id,
                "job_id": job.pk,
                "kind": job.kind,
                "scene_id": str(job.scene_id) if job.scene_id else None,
                "status": job.status,
                "phase": job.phase,
                "error_code": job.error_code,
                "result": None,
            },
        )
    except Exception:  # noqa: BLE001 - progress hints never fail a job
        log.warning("Could not publish phase for job %s", job.pk, exc_info=True)


@activity.defn(name=JOB_PHASE_ACTIVITY)
@_db
def job_phase(job_id: int, phase: str) -> None:
    job = GenerationJob.objects.get(pk=job_id)
    job.phase = phase
    job.save(update_fields=["phase"])
    _publish(job)


# --- keyframes ---------------------------------------------------------------------------------


def _image_bytes(asset_id: int) -> bytes:
    return storage.read_bytes(Asset.objects.only("storage_key").get(pk=asset_id).storage_key)


@activity.defn(name=KEYFRAME_GENERATE_ACTIVITY)
@_db
def keyframe_generate(job_id: int, attempt: int, feedback: str = "") -> dict:
    job = GenerationJob.objects.select_related("project").get(pk=job_id)
    existing = SceneKeyframe.objects.filter(job=job, job_attempt=attempt).first()
    if existing:
        return {"keyframe_id": existing.pk, "version": existing.version}

    data = job.input
    scene, brand = data["scene"], data["brand"]
    width, height = data["size"]
    provider = get_image_provider()
    previous = SceneKeyframe.objects.filter(job=job, job_attempt=attempt - 1).first()

    if job.kind == GenerationJob.Kind.KEYFRAME_REFINE and attempt == 0:
        source = SceneKeyframe.objects.get(pk=data["source_keyframe_id"], project=job.project)
        prompt = media_prompts.keyframe_edit_prompt(data["instructions"])
        call = functools.partial(
            provider.edit, prompt=prompt, images=[_image_bytes(source.asset_id)]
        )
        parent, kf_source = source, SceneKeyframe.Source.REFINED
    else:
        refs = [_image_bytes(i) for i in brand.get("reference_asset_ids", [])]
        prompt = media_prompts.keyframe_prompt(
            scene, brand, data["aspect_ratio"], has_references=bool(refs), feedback=feedback
        )
        if refs:
            call = functools.partial(provider.edit, prompt=prompt, images=refs)
        else:
            call = functools.partial(provider.generate, prompt=prompt)
        parent = previous
        kf_source = (
            SceneKeyframe.Source.REFINED
            if job.kind == GenerationJob.Kind.KEYFRAME_REFINE
            else SceneKeyframe.Source.GENERATED
        )
        if parent is None and job.kind == GenerationJob.Kind.KEYFRAME_REFINE:
            parent = SceneKeyframe.objects.filter(pk=data.get("source_keyframe_id")).first()

    try:
        result = call(width=width, height=height)
    except LLMError as exc:
        raise _non_retryable(exc, images=attempt) from exc

    asset = create_generated_asset(
        project=job.project,
        kind=Asset.Kind.IMAGE,
        filename=f"keyframe-{job.pk}-{attempt}.png",
        content_type="image/png",
        data=result.png,
        user=job.created_by,
    )
    keyframe = add_keyframe(
        project_id=job.project_id,
        scene_id=job.scene_id,
        source=kf_source,
        parent=parent,
        prompt=prompt,
        scene_spec=spec_of(scene),
        asset=asset,
        job=job,
        job_attempt=attempt,
        created_by=job.created_by,
    )
    return {
        "keyframe_id": keyframe.pk,
        "version": keyframe.version,
        "provider": result.provider,
        "model": result.model,
    }


def _run_qc(images: list[bytes], scene: dict, brand: dict, subject: str) -> dict:
    vision = get_vision_llm()
    try:
        result = complete_validated(
            vision,
            system=media_prompts.QC_SYSTEM,
            user=media_prompts.qc_prompt(scene, brand, subject),
            schema=QCDraft,
            validate=qc_from_llm,
            images=images,
        )
    except LLMError as exc:
        log.warning("QC could not run: %s", exc)
        return {
            "passes": None,
            "score": None,
            "issues": [],
            "summary": f"QC unavailable: {exc}",
            "usage": asdict(exc.usage),
        }
    return {**result.output.model_dump(), "usage": asdict(result.usage), "model": result.model}


@activity.defn(name=KEYFRAME_QC_ACTIVITY)
@_db
def keyframe_qc(job_id: int, keyframe_id: int, attempt: int) -> dict:
    job = GenerationJob.objects.get(pk=job_id)
    keyframe = SceneKeyframe.objects.select_related("asset").get(pk=keyframe_id)
    if keyframe.qc.get("passes") is not None or keyframe.qc.get("checked"):
        return keyframe.qc  # already reviewed (activity retry)
    still = frames.to_jpeg(storage.read_bytes(keyframe.asset.storage_key), max_side=1024)
    report = _run_qc([still], job.input["scene"], job.input["brand"], "this keyframe")
    report.update(
        checked=True,
        attempt=attempt,
        flagged=report["passes"] is False and attempt >= MAX_QC_RETRIES,
        prompt_version=media_prompts.QC_PROMPT_VERSION,
    )
    keyframe.qc = report
    keyframe.save(update_fields=["qc"])
    return report


# --- video -------------------------------------------------------------------------------------


@activity.defn(name=VIDEO_SUBMIT_ACTIVITY)
@_db
def video_submit(job_id: int) -> str:
    job = GenerationJob.objects.get(pk=job_id)
    if job.provider_job_id:  # submitted on an earlier attempt: never pay twice
        return job.provider_job_id
    data = job.input
    first_frame = None
    if data.get("keyframe_id"):
        keyframe = SceneKeyframe.objects.select_related("asset").get(pk=data["keyframe_id"])
        first_frame = storage.read_bytes(keyframe.asset.storage_key)
    provider = get_video_provider()
    try:
        provider_job_id = provider.submit(
            prompt=media_prompts.video_prompt(data["scene"]),
            duration=data["duration"],
            resolution=data["resolution"],
            aspect_ratio=data["aspect_ratio"],
            first_frame=first_frame,
        )
    except LLMError as exc:
        raise _non_retryable(exc) from exc
    job.provider_job_id = provider_job_id
    job.provider = provider.name
    job.model = provider.model
    job.save(update_fields=["provider_job_id", "provider", "model"])
    return provider_job_id


@activity.defn(name=VIDEO_STATUS_ACTIVITY)
@_db
def video_status(job_id: int) -> dict:
    job = GenerationJob.objects.only("provider_job_id").get(pk=job_id)
    try:
        status = get_video_provider().status(job.provider_job_id)
    except LLMError as exc:
        raise _non_retryable(exc) from exc
    return asdict(status)


@activity.defn(name=VIDEO_STORE_ACTIVITY)
@_db
def video_store(job_id: int, cost_usd: float | None) -> dict:
    job = GenerationJob.objects.select_related("project").get(pk=job_id)
    existing = SceneClip.objects.filter(job=job).first()
    if existing:
        return {"clip_id": existing.pk, "version": existing.version}
    data = job.input
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "clip.mp4"
        with path.open("wb") as fh:
            get_video_provider().download(job.provider_job_id, fh)
        asset = create_generated_asset(
            project=job.project,
            kind=Asset.Kind.VIDEO,
            filename=f"clip-{job.pk}.mp4",
            content_type="video/mp4",
            path=path,
            user=job.created_by,
        )
    clip = add_clip(
        project_id=job.project_id,
        scene_id=job.scene_id,
        keyframe_id=data.get("keyframe_id"),
        prompt=media_prompts.video_prompt(data["scene"]),
        asset=asset,
        job=job,
        duration_seconds=data["duration"],
        cut_seconds=data.get("cut_seconds"),
        resolution=data["resolution"],
        cost_usd=None if cost_usd is None else round(cost_usd, 4),
        created_by=job.created_by,
    )
    return {"clip_id": clip.pk, "version": clip.version}


@activity.defn(name=VIDEO_QC_ACTIVITY)
@_db
def video_qc(job_id: int, clip_id: int) -> dict:
    job = GenerationJob.objects.get(pk=job_id)
    clip = SceneClip.objects.select_related("asset").get(pk=clip_id)
    if clip.qc.get("checked"):
        return clip.qc
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "clip.mp4"
        storage.download_to(clip.asset.storage_key, path)
        stills = frames.extract_frames(path, count=4)
    report = _run_qc(
        stills, job.input["scene"], job.input["brand"], "these 4 frames sampled from one video clip"
    )
    report.update(
        checked=True,
        frames=len(stills),
        flagged=report["passes"] is False,
        prompt_version=media_prompts.QC_PROMPT_VERSION,
    )
    clip.qc = report
    clip.save(update_fields=["qc"])
    return report


@activity.defn(name=STILL_RENDER_ACTIVITY)
@_db
def still_render(job_id: int) -> dict:
    """Approved keyframe + slow camera move → MP4 with ffmpeg. Local and free; idempotent."""
    job = GenerationJob.objects.select_related("project").get(pk=job_id)
    existing = SceneClip.objects.filter(job=job).first()
    if existing:
        return {"clip_id": existing.pk, "version": existing.version}
    data = job.input
    keyframe = SceneKeyframe.objects.select_related("asset").get(pk=data["keyframe_id"])
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "still.mp4"
        frames.render_still(
            storage.read_bytes(keyframe.asset.storage_key),
            seconds=data["duration"],
            motion=data["motion"],
            path=path,
        )
        asset = create_generated_asset(
            project=job.project,
            kind=Asset.Kind.VIDEO,
            filename=f"still-{job.pk}.mp4",
            content_type="video/mp4",
            path=path,
            user=job.created_by,
        )
    clip = add_clip(
        project_id=job.project_id,
        scene_id=job.scene_id,
        keyframe=keyframe,
        prompt=f"still: {data['motion']}",
        asset=asset,
        job=job,
        duration_seconds=data["duration"],
        cut_seconds=data["cut_seconds"],
        resolution="still",
        cost_usd=0,
        created_by=job.created_by,
    )
    return {"clip_id": clip.pk, "version": clip.version}


ALL_SCENE_ACTIVITIES = [
    still_render,
    job_phase,
    keyframe_generate,
    keyframe_qc,
    video_submit,
    video_status,
    video_store,
    video_qc,
]
