from django.contrib import admin

from studio.models import Brief, Concept, GenerationJob, Storyboard


@admin.register(GenerationJob)
class GenerationJobAdmin(admin.ModelAdmin):
    list_display = ("id", "project", "kind", "status", "provider", "model", "created_at")
    list_filter = ("kind", "status", "provider")
    readonly_fields = [f.name for f in GenerationJob._meta.fields]


@admin.register(Storyboard)
class StoryboardAdmin(admin.ModelAdmin):
    list_display = ("id", "project", "version", "source", "approved_at", "created_at")
    readonly_fields = [f.name for f in Storyboard._meta.fields]


admin.site.register(Brief)
admin.site.register(Concept)
