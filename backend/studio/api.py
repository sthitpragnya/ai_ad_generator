"""Studio API (M2), nested under /projects/{id}: brief → concepts → storyboard versions.

Storyboard versions are append-only checkpoints: edit, refine and restore always create a new
version. Generation endpoints return 202 with a job; progress arrives over the project WebSocket
and the job endpoints are the source of truth after a reconnect.
"""

import functools
from datetime import datetime
from typing import Annotated
from uuid import UUID

from adgen_shared.studio import BriefIn, RefineRequest, StoryboardContent, duration_problem
from django.db import transaction
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Router, Schema, Status
from ninja.errors import HttpError
from pydantic import StringConstraints

from assets.models import Asset
from core.auth import GenerationUserThrottle
from projects.api import get_project_or_404
from projects.models import Project
from studio import services
from studio.models import Brief, Concept, GenerationJob, Storyboard

router = Router(tags=["studio"])
generation_throttle = [GenerationUserThrottle()]


def _studio_errors(fn):
    """Translate domain errors from the service layer into HTTP errors."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except services.StudioError as exc:
            raise HttpError(exc.status, exc.message) from exc

    return wrapper


# --- schemas -----------------------------------------------------------------------------------


class BriefOut(Schema):
    objective: str
    audience: str
    platform: str
    duration_seconds: int
    key_message: str
    cta: str
    mandatory_points: list[str]
    notes: str
    updated_at: datetime


class JobOut(Schema):
    id: int
    kind: str
    scene_id: UUID | None
    status: str
    phase: str
    error_code: str
    error_message: str
    usage: dict
    cost_usd: float | None
    storyboard_version: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @staticmethod
    def resolve_storyboard_version(obj: GenerationJob) -> int | None:
        board = Storyboard.objects.filter(job=obj).only("version").first()
        return board.version if board else None


class ConceptOut(Schema):
    id: int
    job_id: int
    index: int
    title: str
    hook: str
    angle: str
    emotion: str
    cta: str
    rationale: str
    created_at: datetime


class StoryboardMeta(Schema):
    id: int
    version: int
    source: str
    parent_version: int | None
    concept_id: int | None
    concept_title: str | None
    note: str
    approved: bool
    approved_at: datetime | None
    scene_count: int
    total_seconds: float
    created_at: datetime

    @staticmethod
    def resolve_parent_version(obj: Storyboard) -> int | None:
        return obj.parent.version if obj.parent_id else None

    @staticmethod
    def resolve_concept_title(obj: Storyboard) -> str | None:
        return obj.concept.title if obj.concept_id else None

    @staticmethod
    def resolve_approved(obj: Storyboard) -> bool:
        return obj.approved_at is not None

    @staticmethod
    def resolve_scene_count(obj: Storyboard) -> int:
        return len(obj.content["scenes"])

    @staticmethod
    def resolve_total_seconds(obj: Storyboard) -> float:
        return sum(s["duration_seconds"] for s in obj.content["scenes"])


class StoryboardOut(StoryboardMeta):
    content: dict
    duration_warning: str | None

    @staticmethod
    def resolve_duration_warning(obj: Storyboard) -> str | None:
        brief = Brief.objects.filter(project_id=obj.project_id).only("duration_seconds").first()
        if brief is None:
            return None
        return duration_problem(
            StoryboardContent.model_validate(obj.content), brief.duration_seconds
        )


class StoryboardEditIn(Schema):
    base_version: int
    content: StoryboardContent
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


# --- helpers -----------------------------------------------------------------------------------


def _version_or_404(project, version: int) -> Storyboard:
    return get_object_or_404(
        Storyboard.objects.select_related("parent", "concept"), project=project, version=version
    )


def _check_assets(project, content: StoryboardContent) -> None:
    wanted = {s.asset_id for s in content.scenes if s.asset_id is not None}
    if not wanted:
        return
    found = set(
        Asset.objects.filter(
            project=project, pk__in=wanted, status=Asset.Status.READY, deleted_at__isnull=True
        ).values_list("id", flat=True)
    )
    if wanted - found:
        raise HttpError(400, "Scenes can only use ready assets uploaded to this project.")


def _with_relations(board: Storyboard) -> Storyboard:
    return Storyboard.objects.select_related("parent", "concept").get(pk=board.pk)


# --- brief -------------------------------------------------------------------------------------


@router.get("/{int:project_id}/brief", response=BriefOut)
def get_brief(request, project_id: int):
    project = get_project_or_404(request, project_id)
    try:
        return Brief.objects.get(project=project)
    except Brief.DoesNotExist as exc:
        raise Http404("This project has no brief yet") from exc


@router.put("/{int:project_id}/brief", response=BriefOut)
def put_brief(request, project_id: int, data: BriefIn):
    project = get_project_or_404(request, project_id)
    brief, _ = Brief.objects.update_or_create(project=project, defaults=data.model_dump())
    return brief


# --- concepts ----------------------------------------------------------------------------------


@router.post(
    "/{int:project_id}/concepts/generate", response={202: JobOut}, throttle=generation_throttle
)
@_studio_errors
def generate_concepts(request, project_id: int):
    project = get_project_or_404(request, project_id)
    job = services.enqueue(project=project, user=request.auth, kind=GenerationJob.Kind.CONCEPTS)
    return Status(202, job)


@router.get("/{int:project_id}/concepts", response=list[ConceptOut])
def list_concepts(request, project_id: int):
    project = get_project_or_404(request, project_id)
    return Concept.objects.filter(project=project).order_by("-job_id", "index")[:200]


@router.post(
    "/{int:project_id}/concepts/{int:concept_id}/storyboard",
    response={202: JobOut},
    throttle=generation_throttle,
)
@_studio_errors
def storyboard_from_concept(request, project_id: int, concept_id: int):
    project = get_project_or_404(request, project_id)
    concept = get_object_or_404(Concept, pk=concept_id, project=project)
    job = services.enqueue(
        project=project, user=request.auth, kind=GenerationJob.Kind.STORYBOARD, concept=concept
    )
    return Status(202, job)


# --- storyboards -------------------------------------------------------------------------------


@router.get("/{int:project_id}/storyboards", response=list[StoryboardMeta])
def list_storyboards(request, project_id: int):
    project = get_project_or_404(request, project_id)
    return Storyboard.objects.filter(project=project).select_related("parent", "concept")


@router.get("/{int:project_id}/storyboards/{int:version}", response=StoryboardOut)
def get_storyboard(request, project_id: int, version: int):
    return _version_or_404(get_project_or_404(request, project_id), version)


@router.post("/{int:project_id}/storyboards", response={201: StoryboardOut})
def edit_storyboard(request, project_id: int, data: StoryboardEditIn):
    project = get_project_or_404(request, project_id)
    _check_assets(project, data.content)
    with transaction.atomic():
        Project.objects.select_for_update().only("id").get(pk=project.pk)  # serialise saves
        latest = Storyboard.objects.filter(project=project).aggregate(v=Max("version"))["v"]
        if latest != data.base_version:
            raise HttpError(
                409,
                f"Version {latest} was saved since you opened v{data.base_version}. "
                "Reload to see it before saving again.",
            )
        parent = _version_or_404(project, data.base_version)
        board = services.create_version(
            project_id=project.pk,
            content=data.content.model_dump(mode="json"),
            source=Storyboard.Source.EDITED,
            parent=parent,
            concept_id=parent.concept_id,
            user=request.auth,
            note=data.note,
        )
    return Status(201, _with_relations(board))


@router.post(
    "/{int:project_id}/storyboards/{int:version}/refine",
    response={202: JobOut},
    throttle=generation_throttle,
)
@_studio_errors
def refine_storyboard(request, project_id: int, version: int, data: RefineRequest):
    project = get_project_or_404(request, project_id)
    board = _version_or_404(project, version)
    job = services.enqueue(
        project=project,
        user=request.auth,
        kind=GenerationJob.Kind.REFINE,
        storyboard=board,
        instructions=data.instructions,
        scene_ids=data.scene_ids,
    )
    return Status(202, job)


@router.post("/{int:project_id}/storyboards/{int:version}/restore", response={201: StoryboardOut})
def restore_storyboard(request, project_id: int, version: int):
    project = get_project_or_404(request, project_id)
    source = _version_or_404(project, version)
    board = services.create_version(
        project_id=project.pk,
        content=source.content,
        source=Storyboard.Source.RESTORED,
        parent=source,
        concept_id=source.concept_id,
        user=request.auth,
        note=f"Restored from v{source.version}",
    )
    return Status(201, _with_relations(board))


@router.post("/{int:project_id}/storyboards/{int:version}/approve", response=StoryboardMeta)
def approve_storyboard(request, project_id: int, version: int):
    project = get_project_or_404(request, project_id)
    board = _version_or_404(project, version)
    with transaction.atomic():
        Storyboard.objects.filter(project=project, approved_at__isnull=False).exclude(
            pk=board.pk
        ).update(approved_at=None)
        if board.approved_at is None:
            board.approved_at = timezone.now()
            board.save(update_fields=["approved_at"])
    return board


# --- jobs --------------------------------------------------------------------------------------


@router.get("/{int:project_id}/jobs", response=list[JobOut])
def list_jobs(request, project_id: int, active: bool = False):
    project = get_project_or_404(request, project_id)
    qs = GenerationJob.objects.filter(project=project)
    if active:
        qs = qs.filter(status__in=GenerationJob.ACTIVE)
    return qs[:20]


@router.get("/{int:project_id}/jobs/{int:job_id}", response=JobOut)
def get_job(request, project_id: int, job_id: int):
    project = get_project_or_404(request, project_id)
    return get_object_or_404(GenerationJob, pk=job_id, project=project)
