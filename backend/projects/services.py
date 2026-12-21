from django.db import transaction

from brandkits.models import BrandKit
from projects.models import Project
from workspaces.models import Workspace


def create_project(
    *, workspace: Workspace, name: str, client_name: str = "", description: str = ""
) -> Project:
    """Create a project and its single brand kit atomically."""
    with transaction.atomic():
        project = Project.objects.create(
            workspace=workspace, name=name, client_name=client_name, description=description
        )
        BrandKit.objects.create(project=project)
    return project
