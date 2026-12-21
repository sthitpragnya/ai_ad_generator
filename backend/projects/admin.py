from django.contrib import admin

from brandkits.models import BrandKit
from projects.models import Project


class BrandKitInline(admin.StackedInline):
    model = BrandKit
    can_delete = False
    extra = 0


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ("name", "client_name", "workspace", "created_at", "archived_at")
    list_filter = ("archived_at",)
    search_fields = ("name", "client_name", "workspace__memberships__user__email")
    raw_id_fields = ("workspace",)
    inlines = [BrandKitInline]
