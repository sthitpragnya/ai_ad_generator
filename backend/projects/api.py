from datetime import datetime
from typing import Annotated

from django.utils import timezone
from ninja import Router, Schema, Status
from ninja.pagination import paginate
from pydantic import StringConstraints

from core.tenancy import current_workspace, get_scoped_or_404, scoped
from projects.models import Project
from projects.services import create_project

router = Router(tags=["projects"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
LongText = Annotated[str, StringConstraints(max_length=5000)]


class ProjectIn(Schema):
    name: Name
    client_name: ShortText = ""
    description: LongText = ""


class ProjectPatch(Schema):
    name: Name | None = None
    client_name: ShortText | None = None
    description: LongText | None = None


class ProjectOut(Schema):
    id: int
    name: str
    client_name: str
    description: str
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


def get_project_or_404(request, project_id: int) -> Project:
    """Shared by every nested router (brand kit, assets): 404 for other workspaces' projects."""
    return get_scoped_or_404(Project.objects.all(), request, pk=project_id)


@router.get("", response=list[ProjectOut])
@paginate
def list_projects(request, include_archived: bool = False):
    qs = scoped(Project.objects.all(), request)
    return qs if include_archived else qs.filter(archived_at__isnull=True)


@router.post("", response={201: ProjectOut})
def create(request, data: ProjectIn):
    project = create_project(workspace=current_workspace(request), **data.model_dump())
    return Status(201, project)


@router.get("/{int:project_id}", response=ProjectOut)
def get_project(request, project_id: int):
    return get_project_or_404(request, project_id)


@router.patch("/{int:project_id}", response=ProjectOut)
def update_project(request, project_id: int, data: ProjectPatch):
    project = get_project_or_404(request, project_id)
    for field, value in data.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(project, field, value)
    project.save()
    return project


@router.post("/{int:project_id}/archive", response=ProjectOut)
def archive_project(request, project_id: int):
    project = get_project_or_404(request, project_id)
    if project.archived_at is None:
        project.archived_at = timezone.now()
        project.save(update_fields=["archived_at", "updated_at"])
    return project
