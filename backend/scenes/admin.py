from django.contrib import admin

from scenes.models import SceneClip, SceneKeyframe


@admin.register(SceneKeyframe)
class SceneKeyframeAdmin(admin.ModelAdmin):
    list_display = ("id", "project", "scene_id", "version", "source", "approved_at")
    readonly_fields = [f.name for f in SceneKeyframe._meta.fields]


@admin.register(SceneClip)
class SceneClipAdmin(admin.ModelAdmin):
    list_display = ("id", "project", "scene_id", "version", "resolution", "cost_usd", "approved_at")
    readonly_fields = [f.name for f in SceneClip._meta.fields]
