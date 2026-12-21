from django.conf import settings
from django.db import models

from projects.models import Project


class Asset(models.Model):
    """A creator-supplied file. Immutable: a replacement is a new row (new version)."""

    class Kind(models.TextChoices):
        IMAGE = "image", "Image"
        LOGO = "logo", "Logo"
        VIDEO = "video", "Video"
        AUDIO = "audio", "Audio"

    class Origin(models.TextChoices):
        UPLOAD = "upload", "Uploaded by the creator"
        GENERATED = "generated", "Generated (keyframe or clip)"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending upload"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed validation"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="assets")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    origin = models.CharField(max_length=10, choices=Origin.choices, default=Origin.UPLOAD)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    size_bytes = models.BigIntegerField()
    storage_key = models.CharField(max_length=512, db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["project", "deleted_at", "kind"])]

    def __str__(self) -> str:
        return f"{self.original_filename} ({self.kind}, {self.status})"
