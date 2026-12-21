"""Per-scene keyframes and clips (M3).

Both are immutable, append-only versions keyed by the storyboard's stable `scene_id`, so they
survive moving approval to a later storyboard version. One approved version per scene each.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from assets.models import Asset
from projects.models import Project
from studio.models import GenerationJob


class SceneKeyframe(models.Model):
    class Source(models.TextChoices):
        GENERATED = "generated"
        REFINED = "refined"
        UPLOADED = "uploaded"
        RESTORED = "restored"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="keyframes")
    scene_id = models.UUIDField()
    version = models.PositiveIntegerField()
    source = models.CharField(max_length=20, choices=Source.choices)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL)
    prompt = models.TextField(blank=True)  # exactly what was sent to the image model
    scene_spec = models.JSONField(default=dict, blank=True)  # scene fields it was built from
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="+")
    job = models.ForeignKey(
        GenerationJob, null=True, blank=True, on_delete=models.SET_NULL, related_name="keyframes"
    )
    job_attempt = models.PositiveSmallIntegerField(default=0)  # QC retry number within the job
    qc = models.JSONField(default=dict, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "scene_id", "version"], name="unique_keyframe_version"
            ),
            models.UniqueConstraint(
                fields=["job", "job_attempt"],
                condition=Q(job__isnull=False),
                name="one_keyframe_per_job_attempt",
            ),
            models.UniqueConstraint(
                fields=["project", "scene_id"],
                condition=Q(approved_at__isnull=False),
                name="one_approved_keyframe_per_scene",
            ),
        ]

    def __str__(self) -> str:
        return f"keyframe v{self.version} of scene {self.scene_id}"


class SceneClip(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="clips")
    scene_id = models.UUIDField()
    version = models.PositiveIntegerField()
    keyframe = models.ForeignKey(
        SceneKeyframe, null=True, blank=True, on_delete=models.SET_NULL, related_name="clips"
    )
    prompt = models.TextField(blank=True)
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="+")
    job = models.ForeignKey(
        GenerationJob, null=True, blank=True, on_delete=models.SET_NULL, related_name="clips"
    )
    duration_seconds = models.FloatField()  # length of the generated/rendered file
    cut_seconds = models.FloatField(null=True, blank=True)  # length used in the edit (M4 trims)
    resolution = models.CharField(max_length=10)  # 480p | 768p | still
    cost_usd = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    qc = models.JSONField(default=dict, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "scene_id", "version"], name="unique_clip_version"
            ),
            models.UniqueConstraint(
                fields=["project", "scene_id"],
                condition=Q(approved_at__isnull=False),
                name="one_approved_clip_per_scene",
            ),
        ]

    def __str__(self) -> str:
        return f"clip v{self.version} of scene {self.scene_id}"
