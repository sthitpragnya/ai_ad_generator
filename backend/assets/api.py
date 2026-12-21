from datetime import datetime
from typing import Annotated

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Router, Schema, Status
from ninja.errors import HttpError
from ninja.pagination import paginate
from pydantic import Field, StringConstraints

from assets import storage
from assets.models import Asset
from assets.validation import (
    UploadRejected,
    bytes_match_type,
    check_size,
    resolve_kind,
    sanitize_filename,
)
from brandkits.models import BrandKit
from projects.api import get_project_or_404

router = Router(tags=["assets"])


class UploadIn(Schema):
    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    content_type: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True)]
    size: int = Field(gt=0)
    kind: Asset.Kind | None = None


class AssetOut(Schema):
    id: int
    kind: str
    origin: str
    original_filename: str
    content_type: str
    size_bytes: int
    status: str
    version: int
    created_at: datetime


class UploadOut(Schema):
    asset: AssetOut
    upload_url: str


class DownloadOut(Schema):
    url: str


def _live_assets(request, project_id: int):
    project = get_project_or_404(request, project_id)
    return project, Asset.objects.filter(project=project, deleted_at__isnull=True)


def _asset_or_404(request, project_id: int, asset_id: int) -> Asset:
    _, qs = _live_assets(request, project_id)
    return get_object_or_404(qs, pk=asset_id)


@router.post("/{int:project_id}/assets/uploads", response={201: UploadOut})
def start_upload(request, project_id: int, data: UploadIn):
    project = get_project_or_404(request, project_id)
    try:
        kind = resolve_kind(data.content_type, data.kind)
        check_size(kind, data.size)
    except UploadRejected as exc:
        raise HttpError(400, str(exc)) from exc

    with transaction.atomic():
        asset = Asset.objects.create(
            project=project,
            kind=kind,
            original_filename=data.filename,
            content_type=data.content_type,
            size_bytes=data.size,
            created_by=request.auth,
        )
        asset.storage_key = (
            f"workspaces/{project.workspace_id}/projects/{project.pk}/assets/{asset.pk}/"
            f"{sanitize_filename(data.filename)}"
        )
        asset.save(update_fields=["storage_key"])
    return Status(201, {"asset": asset, "upload_url": storage.upload_url(asset.storage_key)})


def _fail(asset: Asset, reason: str):
    asset.status = Asset.Status.FAILED
    asset.save(update_fields=["status"])
    storage.delete(asset.storage_key)
    raise HttpError(400, reason)


@router.post("/{int:project_id}/assets/{int:asset_id}/complete", response=AssetOut)
def complete_upload(request, project_id: int, asset_id: int):
    asset = _asset_or_404(request, project_id, asset_id)
    if asset.status == Asset.Status.READY:
        return asset
    if asset.status == Asset.Status.FAILED:
        raise HttpError(400, "This upload failed validation; start a new upload.")

    info = storage.blob_info(asset.storage_key)
    if info is None:
        raise HttpError(409, "The file has not been uploaded yet.")
    if info.size != asset.size_bytes:
        _fail(asset, "Uploaded file size does not match the declared size.")
    if info.content_type.lower() != asset.content_type:
        _fail(asset, "Uploaded file type does not match the declared type.")
    if not bytes_match_type(asset.content_type, storage.read_head(asset.storage_key)):
        _fail(asset, f"File contents are not a valid {asset.content_type} file.")

    asset.status = Asset.Status.READY
    asset.save(update_fields=["status"])
    return asset


@router.get("/{int:project_id}/assets", response=list[AssetOut])
@paginate
def list_assets(
    request,
    project_id: int,
    kind: Asset.Kind | None = None,
    status: Asset.Status | None = None,
    origin: str = "upload",
):
    """Creator uploads by default; `origin=generated` or `origin=all` for keyframes/clips."""
    _, qs = _live_assets(request, project_id)
    if origin != "all":
        qs = qs.filter(origin=origin)
    if kind:
        qs = qs.filter(kind=kind)
    if status:
        qs = qs.filter(status=status)
    return qs


@router.get("/{int:project_id}/assets/{int:asset_id}/download", response=DownloadOut)
def download(request, project_id: int, asset_id: int):
    asset = _asset_or_404(request, project_id, asset_id)
    if asset.status != Asset.Status.READY:
        raise HttpError(409, "The asset is not ready.")
    return {"url": storage.download_url(asset.storage_key, asset.original_filename)}


@router.delete("/{int:project_id}/assets/{int:asset_id}", response={204: None})
def delete_asset(request, project_id: int, asset_id: int):
    asset = _asset_or_404(request, project_id, asset_id)
    if BrandKit.objects.filter(logo=asset).exists():
        raise HttpError(409, "This asset is the brand kit logo; choose another logo first.")
    asset.deleted_at = timezone.now()
    asset.save(update_fields=["deleted_at"])
    return Status(204, None)
