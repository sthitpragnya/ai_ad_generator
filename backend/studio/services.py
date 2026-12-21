"""Studio domain operations shared by the API and the Temporal activities."""

import logging
from datetime import timedelta

from adgen_shared.temporal import JOB_WORKFLOWS
from asgiref.sync import async_to_sync
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone
from temporalio.common import WorkflowIDReusePolicy

from assets.models import Asset
from core.temporal import get_temporal_client
from projects.models import Project
from studio.models import Brief, Concept, GenerationJob, Storyboard


class StudioError(Exception):
    status = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NoBrief(StudioError):
    def __init__(self):
        super().__init__("Write the project brief first.")


class JobAlreadyActive(StudioError):
    status = 409

    def __init__(self):
        super().__init__("A generation is already running for this project. Wait for it to finish.")


class DailyJobCap(StudioError):
    status = 429

    def __init__(self, cap: int):
        super().__init__(f"Daily generation limit reached ({cap} per day). Try again tomorrow.")


class StaleVersion(StudioError):
    status = 409


class StartFailed(StudioError):
    status = 503

    def __init__(self):
        super().__init__("Could not start the generation. Please try again in a moment.")


log = logging.getLogger(__name__)


def check_daily_job_cap(user) -> None:
    """Per-user generation jobs per rolling 24h (all kinds: storyboard and scene jobs)."""
    cap = settings.STUDIO_MAX_JOBS_PER_USER_PER_DAY
    since = timezone.now() - timedelta(days=1)
    if GenerationJob.objects.filter(created_by=user, created_at__gte=since).count() >= cap:
        raise DailyJobCap(cap)


def project_snapshot(project: Project) -> dict:
    """Everything a generation step reads, frozen at enqueue time (reproducible, auditable)."""
    try:
        brief = Brief.objects.get(project_id=project.pk)  # never a stale cached relation
    except Brief.DoesNotExist as exc:
        raise NoBrief() from exc
    kit = project.brand_kit
    assets = Asset.objects.filter(
        project=project, status=Asset.Status.READY, deleted_at__isnull=True
    ).order_by("id")
    return {
        "brief": brief.snapshot(),
        "brand_kit": {
            "product_url": kit.product_url or None,
            "colors": list(kit.colors),
            "claims": list(kit.claims),
            "tone_notes": kit.tone_notes,
            "has_logo": kit.logo_id is not None,
        },
        "assets": [{"id": a.id, "kind": a.kind, "name": a.original_filename} for a in assets],
        "aspect_ratio": settings.MVP_ASPECT_RATIO,
    }


def create_job(
    *,
    project: Project,
    user,
    kind: str,
    concept: Concept | None = None,
    storyboard: Storyboard | None = None,
    instructions: str = "",
    scene_ids=(),
) -> GenerationJob:
    """Validate and record a job (status queued). Starting its workflow is the caller's job."""
    check_daily_job_cap(user)
    data = project_snapshot(project)
    if kind == GenerationJob.Kind.STORYBOARD:
        data["concept"] = concept.as_prompt_data()
        data["concept_id"] = concept.pk
    elif kind == GenerationJob.Kind.REFINE:
        known = {s["scene_id"] for s in storyboard.content["scenes"]}
        scope = [str(i) for i in scene_ids]
        if not set(scope) <= known:
            raise StudioError("Refine can only target scenes of this storyboard version.")
        data.update(
            storyboard=storyboard.content,
            source_storyboard_id=storyboard.pk,
            instructions=instructions,
            scope_scene_ids=scope,
        )

    try:
        with transaction.atomic():
            job = GenerationJob.objects.create(
                project=project, kind=kind, input=data, created_by=user
            )
    except IntegrityError as exc:  # one_active_job_per_project
        raise JobAlreadyActive() from exc
    job.workflow_id = f"studio-job-{job.pk}"
    job.save(update_fields=["workflow_id"])
    return job


def create_version(
    *,
    project_id: int,
    content: dict,
    source: str,
    user=None,
    parent: Storyboard | None = None,
    concept_id: int | None = None,
    job: GenerationJob | None = None,
    note: str = "",
) -> Storyboard:
    """Append the next storyboard version. The project row lock serialises version numbers."""
    with transaction.atomic():
        Project.objects.select_for_update().only("id").get(pk=project_id)
        latest = Storyboard.objects.filter(project_id=project_id).aggregate(v=Max("version"))["v"]
        return Storyboard.objects.create(
            project_id=project_id,
            version=(latest or 0) + 1,
            content=content,
            source=source,
            parent=parent,
            concept_id=concept_id,
            job=job,
            note=note,
            created_by=user,
        )


async def start_workflow(job: GenerationJob) -> None:
    workflow, queue = JOB_WORKFLOWS[job.kind]
    client = await get_temporal_client()
    await client.start_workflow(
        workflow,
        job.pk,
        id=job.workflow_id,
        task_queue=queue,
        id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
    )


def enqueue(**kwargs) -> GenerationJob:
    """create_job + start its workflow. A failed start marks the job failed (frees the slot)."""
    return launch(create_job(**kwargs))


def launch(job: GenerationJob) -> GenerationJob:
    try:
        async_to_sync(start_workflow)(job)
    except Exception as exc:
        log.exception("Could not start workflow for job %s", job.pk)
        job.status = GenerationJob.Status.FAILED
        job.error_code = "start_failed"
        job.error_message = "The generation could not be started."
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "error_code", "error_message", "finished_at"])
        raise StartFailed() from exc
    return job
