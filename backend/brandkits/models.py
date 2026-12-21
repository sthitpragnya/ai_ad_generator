from django.db import models

from assets.models import Asset
from projects.models import Project


class BrandKit(models.Model):
    """Exactly one per project: created with the project, never created or deleted on its own."""

    project = models.OneToOneField(Project, on_delete=models.CASCADE, related_name="brand_kit")
    product_url = models.URLField(max_length=2000, blank=True)
    colors = models.JSONField(default=list, blank=True)
    claims = models.JSONField(default=list, blank=True)
    tone_notes = models.TextField(blank=True)
    logo = models.ForeignKey(
        Asset, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # M3: product images used as references for every keyframe (max 4, validated in the API)
    reference_assets = models.ManyToManyField(Asset, blank=True, related_name="+")
    logo_as_reference = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Brand kit for {self.project}"
