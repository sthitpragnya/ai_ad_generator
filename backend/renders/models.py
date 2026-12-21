"""The finished ad (M4): render settings, cached voiceover lines, and rendered versions.

Renders are immutable, append-only versions (one marked final per project). Each snapshots the
settings and the resolved timeline it was rendered from.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from assets.models import Asset
from projects.models import Project
from studio.models import GenerationJob, Storyboard


class RenderSettings(models.Model):
    """One per project, so the Final ad form persists between renders."""

    project = models.OneToOneField(
        Project, on_delete=models.CASCADE, related_name="render_settings"
    )
    voice = models.CharField(max_length=60, blank=True)  # blank = the TTS setup's default voice
    voice_instructions = models.CharField(max_length=500, blank=True)  # OpenAI TTS only
    voice_style = models.CharField(max_length=40, blank=True)  # Azure Speech express-as style
    default_transition = models.CharField(max_length=20, default="cut")
    transition_seconds = models.FloatField(default=0.3)
    transition_overrides = models.JSONField(default=dict, blank=True)  # scene_id -> transition
    captions = models.BooleanField(default=True)
    titles = models.BooleanField(default=True)
    end_card = models.BooleanField(default=True)
    end_card_cta = models.CharField(max_length=200, blank=True)
    end_card_seconds = models.FloatField(default=1.5)
    logo_watermark = models.BooleanField(default=False)
    music_asset = models.ForeignKey(
        Asset, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    music_volume_db = models.FloatField(default=-18)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Render settings for {self.project}"


class VoiceLine(models.Model):
    """TTS cache: the same text, voice, instructions and deployment never pay twice."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="voice_lines")
    key = models.CharField(max_length=64)  # sha256 of (text, voice, instructions, deployment)
    text = models.TextField()
    voice = models.CharField(max_length=60)
    instructions = models.TextField(blank=True)
    style = models.CharField(max_length=40, blank=True)
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="+")
    duration_seconds = models.FloatField()
    job = models.ForeignKey(
        GenerationJob, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project", "key"], name="unique_voice_line_key")
        ]

    def __str__(self) -> str:
        return f"VO {self.text[:30]!r}"


class Render(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="renders")
    version = models.PositiveIntegerField()
    storyboard = models.ForeignKey(
        Storyboard, null=True, on_delete=models.SET_NULL, related_name="renders"
    )
    job = models.OneToOneField(
        GenerationJob, null=True, blank=True, on_delete=models.SET_NULL, related_name="render"
    )
    options = models.JSONField(default=dict)  # settings snapshot used for this render
    timeline = models.JSONField(default=dict)  # resolved edit list, incl. warnings
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="+")
    duration_seconds = models.FloatField()
    final_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(fields=["project", "version"], name="unique_render_version"),
            models.UniqueConstraint(
                fields=["project"],
                condition=Q(final_at__isnull=False),
                name="one_final_render_per_project",
            ),
        ]

    def __str__(self) -> str:
        return f"render v{self.version} of {self.project}"
