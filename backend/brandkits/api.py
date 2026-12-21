from datetime import datetime

from adgen_shared.schemas import BrandKitIn
from django.db import transaction
from ninja import Router, Schema
from ninja.errors import HttpError

from assets.models import Asset
from brandkits.models import BrandKit
from projects.api import get_project_or_404

router = Router(tags=["brand kit"])

LOGO_ERROR = "The logo must be a ready image or logo asset uploaded to this project."


class BrandKitOut(Schema):
    product_url: str | None
    colors: list[str]
    claims: list[str]
    tone_notes: str
    logo_asset_id: int | None
    reference_asset_ids: list[int]
    logo_as_reference: bool
    updated_at: datetime

    @staticmethod
    def resolve_reference_asset_ids(obj: BrandKit) -> list[int]:
        return sorted(obj.reference_assets.values_list("id", flat=True))

    @staticmethod
    def resolve_product_url(obj: BrandKit) -> str | None:
        return obj.product_url or None

    @staticmethod
    def resolve_logo_asset_id(obj: BrandKit) -> int | None:
        return obj.logo_id


def _resolve_logo(project, asset_id: int | None) -> Asset | None:
    if asset_id is None:
        return None
    logo = Asset.objects.filter(
        pk=asset_id,
        project=project,
        deleted_at__isnull=True,
        status=Asset.Status.READY,
        kind__in=[Asset.Kind.IMAGE, Asset.Kind.LOGO],
    ).first()
    if logo is None:
        raise HttpError(400, LOGO_ERROR)
    return logo


REFERENCE_ERROR = "Reference images must be ready images uploaded to this project."


def _resolve_references(project, ids: list[int]) -> list[Asset]:
    wanted = set(ids)
    found = list(
        Asset.objects.filter(
            pk__in=wanted,
            project=project,
            deleted_at__isnull=True,
            status=Asset.Status.READY,
            kind=Asset.Kind.IMAGE,
            origin=Asset.Origin.UPLOAD,
        )
    )
    if len(found) != len(wanted):
        raise HttpError(400, REFERENCE_ERROR)
    return found


@router.get("/{int:project_id}/brand-kit", response=BrandKitOut)
def get_brand_kit(request, project_id: int):
    return get_project_or_404(request, project_id).brand_kit


@router.put("/{int:project_id}/brand-kit", response=BrandKitOut)
def put_brand_kit(request, project_id: int, data: BrandKitIn):
    project = get_project_or_404(request, project_id)
    kit = project.brand_kit
    kit.product_url = str(data.product_url) if data.product_url else ""
    kit.colors = data.colors
    kit.claims = data.claims
    kit.tone_notes = data.tone_notes
    kit.logo = _resolve_logo(project, data.logo_asset_id)
    references = _resolve_references(project, data.reference_asset_ids)
    kit.logo_as_reference = data.logo_as_reference
    with transaction.atomic():
        kit.save()
        kit.reference_assets.set(references)
    return kit
