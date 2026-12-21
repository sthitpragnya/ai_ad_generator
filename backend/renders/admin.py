from django.contrib import admin

from renders.models import Render, RenderSettings, VoiceLine


@admin.register(Render)
class RenderAdmin(admin.ModelAdmin):
    list_display = ("id", "project", "version", "duration_seconds", "final_at", "created_at")
    readonly_fields = [f.name for f in Render._meta.fields]


@admin.register(VoiceLine)
class VoiceLineAdmin(admin.ModelAdmin):
    list_display = ("id", "project", "voice", "text", "duration_seconds")
    readonly_fields = [f.name for f in VoiceLine._meta.fields]


admin.site.register(RenderSettings)
