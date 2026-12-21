"""Concept & storyboard studio (M2).

Checkpoints: storyboards are immutable, append-only versions. Editing, refining or restoring
always creates a new version (restore copies an old version forward), so nothing is ever lost.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from projects.models import Project


class Brief(models.Model):
    project = models.OneToOneField(Project, on_delete=models.CASCADE, related_name="brief")
    objective = models.TextField()
    audience = models.CharField(max_length=500, blank=True)
    platform = models.CharField(max_length=60, blank=True)
    duration_seconds = models.PositiveSmallIntegerField()
    key_message = models.CharField(max_length=500, blank=True)
    cta = models.CharField(max_length=200, blank=True)
    mandatory_points = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Brief for {self.project}"

    def snapshot(self) -> dict:
        return {
            "objective": self.objective,
            "audience": self.audience,
            "platform": self.platform,
            "duration_seconds": self.duration_seconds,
            "key_message": self.key_message,
            "cta": self.cta,
            "mandatory_points": list(self.mandatory_points),
            "notes": self.notes,
        }


class GenerationJob(models.Model):
    """One AI generation step, run by one short Temporal workflow (id: studio-job-<pk>)."""

    class Kind(models.TextChoices):
        CONCEPTS = "concepts"
        STORYBOARD = "storyboard"
        REFINE = "refine"
        KEYFRAME = "keyframe"
        KEYFRAME_REFINE = "keyframe_refine"
        VIDEO = "video"
        STILL = "still"  # keyframe + camera move, rendered locally (no video model)
        RENDER = "render"  # final ad assembly (M4)

    SCENE_KINDS = ("keyframe", "keyframe_refine", "video", "still")

    class Status(models.TextChoices):
        QUEUED = "queued"
        RUNNING = "running"
        SUCCEEDED = "succeeded"
        FAILED = "failed"

    ACTIVE = (Status.QUEUED, Status.RUNNING)

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="generation_jobs")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    scene_id = models.UUIDField(null=True, blank=True)  # set for per-scene jobs (M3)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    phase = models.CharField(max_length=40, blank=True)  # human-readable progress step
    workflow_id = models.CharField(max_length=200, blank=True)
    input = models.JSONField(default=dict)  # snapshot of everything the step was generated from
    prompt_version = models.CharField(max_length=40, blank=True)
    provider = models.CharField(max_length=40, blank=True)
    model = models.CharField(max_length=120, blank=True)
    usage = models.JSONField(default=dict, blank=True)
    provider_job_id = models.CharField(max_length=200, blank=True)  # async providers (video)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    error_code = models.CharField(max_length=40, blank=True)
    error_message = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            # Storyboard-level work is serialised per project; scenes run independently.
            models.UniqueConstraint(
                fields=["project"],
                condition=Q(status__in=["queued", "running"], scene_id__isnull=True),
                name="one_active_job_per_project",
            ),
            models.UniqueConstraint(
                fields=["project", "scene_id"],
                condition=Q(status__in=["queued", "running"], scene_id__isnull=False),
                name="one_active_job_per_scene",
            ),
        ]
        indexes = [models.Index(fields=["created_by", "created_at"])]

    def __str__(self) -> str:
        return f"{self.kind} job {self.pk} ({self.status})"

    @property
    def idempotency_key(self) -> str:
        return f"studio-job-{self.pk}"


class Concept(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="concepts")
    job = models.ForeignKey(GenerationJob, on_delete=models.PROTECT, related_name="concepts")
    index = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=120)
    hook = models.CharField(max_length=500)
    angle = models.TextField()
    emotion = models.CharField(max_length=120, blank=True)
    cta = models.CharField(max_length=200, blank=True)
    rationale = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-job_id", "index"]
        constraints = [
            models.UniqueConstraint(fields=["job", "index"], name="one_concept_per_job_index")
        ]

    def __str__(self) -> str:
        return self.title

    def as_prompt_data(self) -> dict:
        return {
            "title": self.title,
            "hook": self.hook,
            "angle": self.angle,
            "emotion": self.emotion,
            "cta": self.cta,
        }


class Storyboard(models.Model):
    class Source(models.TextChoices):
        GENERATED = "generated"
        EDITED = "edited"
        REFINED = "refined"
        RESTORED = "restored"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="storyboards")
    version = models.PositiveIntegerField()
    concept = models.ForeignKey(
        Concept, null=True, blank=True, on_delete=models.SET_NULL, related_name="storyboards"
    )
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children"
    )
    source = models.CharField(max_length=20, choices=Source.choices)
    job = models.OneToOneField(
        GenerationJob, null=True, blank=True, on_delete=models.SET_NULL, related_name="storyboard"
    )
    content = models.JSONField()  # validated by adgen_shared.studio.StoryboardContent
    note = models.CharField(max_length=500, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "version"], name="unique_storyboard_version"
            ),
            models.UniqueConstraint(
                fields=["project"],
                condition=Q(approved_at__isnull=False),
                name="one_approved_storyboard_per_project",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.project} storyboard v{self.version}"
