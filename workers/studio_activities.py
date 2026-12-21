"""Studio activities (sync, ORM allowed, run on the worker's thread pool after django.setup()).

Dispatch on GenerationJob.kind. Every activity is safe to retry:
- studio_generate only reads the DB (its inputs are the job's frozen snapshot);
- studio_persist is keyed on the job, so a retry never duplicates concepts or versions;
- settle_usage overwrites the job's usage and emits an event carrying the job's idempotency key.
"""

import functools
import logging
from dataclasses import asdict
from decimal import Decimal

from adgen_shared.scenes import cut_problem
from adgen_shared.studio import (
    ConceptSet,
    ConceptSetDraft,
    StoryboardContent,
    StoryboardDraft,
    concept_set_from_llm,
    draft_to_content,
    duration_problem,
    out_of_scope_changes,
)
from adgen_shared.temporal import (
    STUDIO_GENERATE_ACTIVITY,
    STUDIO_MARK_FINISHED_ACTIVITY,
    STUDIO_MARK_RUNNING_ACTIVITY,
    STUDIO_PERSIST_ACTIVITY,
    STUDIO_RESERVE_BUDGET_ACTIVITY,
    STUDIO_SETTLE_USAGE_ACTIVITY,
)
from asgiref.sync import async_to_sync
from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone
from temporalio import activity
from temporalio.exceptions import ApplicationError

from core.events import publish_event
from studio.models import Concept, GenerationJob, Storyboard
from studio.services import create_version
from workers.llm import prompts
from workers.llm.base import LLMError, complete_validated, get_llm_provider

log = logging.getLogger(__name__)
Kind = GenerationJob.Kind


def emit(name: str, payload: dict) -> None:
    async_to_sync(publish_event)(name, payload)


def _job_updated(job: GenerationJob, result: dict | None = None) -> None:
    """Progress events are hints for the UI (it refetches); never fail a job over one."""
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
                "result": result,
            },
        )
    except Exception:  # noqa: BLE001
        log.warning("Could not publish studio.job.updated for job %s", job.pk, exc_info=True)


def _db(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        close_old_connections()
        try:
            return fn(*args, **kwargs)
        finally:
            close_old_connections()

    return wrapper


@activity.defn(name=STUDIO_MARK_RUNNING_ACTIVITY)
@_db
def studio_mark_running(job_id: int) -> None:
    job = GenerationJob.objects.get(pk=job_id)
    if job.status == GenerationJob.Status.QUEUED:
        job.status = GenerationJob.Status.RUNNING
        job.started_at = timezone.now()
        job.save(update_fields=["status", "started_at"])
    _job_updated(job)


@activity.defn(name=STUDIO_RESERVE_BUDGET_ACTIVITY)
def reserve_budget(job_id: int) -> None:
    """Credits seam (M5): will place a credit hold before the paid call. No-op for now."""


def _check_storyboard(content: StoryboardContent, data: dict) -> StoryboardContent:
    problem = duration_problem(content, data["brief"]["duration_seconds"])
    if problem:
        raise ValueError(problem)
    unrenderable = [
        f"scene {i + 1}: {problem}"
        for i, scene in enumerate(content.scenes)
        if (problem := cut_problem(scene.generation_mode, scene.duration_seconds))
    ]
    if unrenderable:
        raise ValueError("; ".join(unrenderable))
    allowed = {a["id"] for a in data["assets"]}
    for scene in content.scenes:
        if scene.asset_id is not None and scene.asset_id not in allowed:
            raise ValueError(f"asset_id {scene.asset_id} is not one of the listed assets")
    return content


def _plan(job: GenerationJob):
    data = job.input
    common = {"brief": data["brief"], "brand_kit": data["brand_kit"], "assets": data["assets"]}
    if job.kind == Kind.CONCEPTS:
        return prompts.concepts_prompt(**common), ConceptSetDraft, concept_set_from_llm
    if job.kind == Kind.STORYBOARD:
        prompt = prompts.storyboard_prompt(
            **common, concept=data["concept"], aspect_ratio=data["aspect_ratio"]
        )
        return prompt, StoryboardDraft, lambda d: _check_storyboard(draft_to_content(d), data)

    old = StoryboardContent.model_validate(data["storyboard"])
    known = [str(s.scene_id) for s in old.scenes]
    scope = data["scope_scene_ids"]

    def validate(draft):
        content = _check_storyboard(draft_to_content(draft, known), data)
        if scope and (changed := out_of_scope_changes(old, content, scope)):
            raise ValueError(f"Scenes outside the requested scope were changed: {changed}")
        return content

    prompt = prompts.refine_prompt(
        **common,
        storyboard=data["storyboard"],
        instructions=data["instructions"],
        scope=scope,
        aspect_ratio=data["aspect_ratio"],
    )
    return prompt, StoryboardDraft, validate


@activity.defn(name=STUDIO_GENERATE_ACTIVITY)
@_db
def studio_generate(job_id: int) -> dict:
    job = GenerationJob.objects.get(pk=job_id)
    prompt, schema, validate = _plan(job)
    llm = get_llm_provider()
    meta = {"provider": llm.name, "model": llm.model, "prompt_version": prompt.version}
    try:
        result = complete_validated(
            llm, system=prompt.system, user=prompt.user, schema=schema, validate=validate
        )
    except LLMError as exc:
        raise ApplicationError(
            str(exc), {**meta, "usage": asdict(exc.usage)}, type=exc.code, non_retryable=True
        ) from exc
    return {
        **meta,
        "model": result.model,
        "usage": asdict(result.usage),
        "output": result.output.model_dump(mode="json"),
    }


@activity.defn(name=STUDIO_PERSIST_ACTIVITY)
@_db
def studio_persist(job_id: int, generated: dict) -> dict:
    job = GenerationJob.objects.get(pk=job_id)
    if job.kind == Kind.CONCEPTS:
        with transaction.atomic():
            existing = list(Concept.objects.filter(job=job).values_list("id", flat=True))
            if not existing:
                concepts = ConceptSet.model_validate(generated["output"]).concepts
                created = Concept.objects.bulk_create(
                    Concept(project_id=job.project_id, job=job, index=i, **c.model_dump())
                    for i, c in enumerate(concepts)
                )
                existing = [c.pk for c in created]
        return {"concept_ids": existing}

    board = Storyboard.objects.filter(job=job).first()
    if board is None:
        content = StoryboardContent.model_validate(generated["output"]).model_dump(mode="json")
        if job.kind == Kind.STORYBOARD:
            board = create_version(
                project_id=job.project_id,
                content=content,
                source=Storyboard.Source.GENERATED,
                concept_id=job.input["concept_id"],
                job=job,
                user=job.created_by,
            )
        else:
            parent = Storyboard.objects.filter(pk=job.input["source_storyboard_id"]).first()
            board = create_version(
                project_id=job.project_id,
                content=content,
                source=Storyboard.Source.REFINED,
                parent=parent,
                concept_id=parent.concept_id if parent else None,
                job=job,
                user=job.created_by,
                note=job.input["instructions"][:500],
            )
    return {"storyboard_version": board.version}


@activity.defn(name=STUDIO_SETTLE_USAGE_ACTIVITY)
@_db
def settle_usage(job_id: int, info: dict) -> None:
    """Credits seam (M5): records what the call cost and emits `generation.usage` (the future
    ledger consumer dedupes on idempotency_key)."""
    job = GenerationJob.objects.get(pk=job_id)
    for field in ("provider", "model", "prompt_version"):  # keep what earlier steps recorded
        if info.get(field):
            setattr(job, field, info[field])
    job.usage = info.get("usage") or {}
    fields = ["provider", "model", "prompt_version", "usage"]
    cost = info.get("cost_usd")
    if info.get("cost_basis") == "price_table":  # images/TTS: Azure reports no per-call cost
        cost = (
            job.usage.get("images", 0) * settings.PRICE_IMAGE_USD
            + job.usage.get("characters", 0) / 1000 * settings.PRICE_TTS_PER_1K_CHARS_USD
        )
    if cost is not None:  # media jobs; LLM token costs are priced in M5
        job.cost_usd = Decimal(str(round(float(cost), 4)))
        fields.append("cost_usd")
    job.save(update_fields=fields)
    emit(
        "generation.usage",
        {
            "idempotency_key": job.idempotency_key,
            "job_id": job.pk,
            "project_id": job.project_id,
            "user_id": job.created_by_id,
            "kind": job.kind,
            "provider": job.provider,
            "model": job.model,
            "usage": job.usage,
            "scene_id": str(job.scene_id) if job.scene_id else None,
            "cost_usd": float(job.cost_usd) if job.cost_usd is not None else None,
            "cost_basis": info.get("cost_basis", "tokens"),
        },
    )


@activity.defn(name=STUDIO_MARK_FINISHED_ACTIVITY)
@_db
def studio_mark_finished(
    job_id: int,
    status: str,
    error_code: str = "",
    error_message: str = "",
    result: dict | None = None,
) -> None:
    job = GenerationJob.objects.get(pk=job_id)
    job.status = status
    job.phase = ""
    job.error_code = error_code
    job.error_message = error_message[:2000]
    job.finished_at = job.finished_at or timezone.now()
    job.save(update_fields=["status", "phase", "error_code", "error_message", "finished_at"])
    _job_updated(job, result)


ALL_ACTIVITIES = [
    studio_mark_running,
    reserve_budget,
    studio_generate,
    studio_persist,
    settle_usage,
    studio_mark_finished,
]
