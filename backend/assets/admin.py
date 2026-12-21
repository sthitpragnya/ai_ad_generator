from django.contrib import admin

from assets.models import Asset


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = (
        "original_filename",
        "kind",
        "status",
        "project",
        "size_bytes",
        "created_at",
        "deleted_at",
    )
    list_filter = ("kind", "status")
    search_fields = ("original_filename", "project__name", "storage_key")
    raw_id_fields = ("project", "created_by")
    readonly_fields = ("storage_key", "size_bytes", "content_type", "created_at")
