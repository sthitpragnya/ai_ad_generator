"""Server-side asset creation for generated media (keyframes, clips)."""

from django.db import transaction

from assets import storage
from assets.models import Asset
from assets.validation import sanitize_filename


def _key(project, asset_id: int, filename: str) -> str:
    return (
        f"workspaces/{project.workspace_id}/projects/{project.pk}/assets/{asset_id}/"
        f"{sanitize_filename(filename)}"
    )


def create_generated_asset(
    *, project, kind, filename, content_type, user=None, data=None, path=None
) -> Asset:
    """Store bytes (or a local file) as a ready, generated, project-scoped asset."""
    with transaction.atomic():
        asset = Asset.objects.create(
            project=project,
            kind=kind,
            origin=Asset.Origin.GENERATED,
            original_filename=filename,
            content_type=content_type,
            size_bytes=0,
            status=Asset.Status.PENDING,
            created_by=user,
        )
        asset.storage_key = _key(project, asset.pk, filename)
        asset.save(update_fields=["storage_key"])
    if data is not None:
        storage.put_bytes(asset.storage_key, data, content_type)
        size = len(data)
    else:
        size = storage.put_file(asset.storage_key, path, content_type)
    asset.size_bytes = size
    asset.status = Asset.Status.READY
    asset.save(update_fields=["size_bytes", "status"])
    return asset
