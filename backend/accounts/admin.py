from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from accounts.models import AllowedEmail, User


@admin.register(AllowedEmail)
class AllowedEmailAdmin(admin.ModelAdmin):
    list_display = ("email", "is_active", "note", "invited_by", "created_at")
    list_filter = ("is_active",)
    search_fields = ("email", "note")
    readonly_fields = ("invited_by", "created_at")
    actions = ["deactivate", "activate"]

    def save_model(self, request, obj, form, change):
        if not change and obj.invited_by_id is None:
            obj.invited_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description="Deactivate (blocks login and ends sessions)")
    def deactivate(self, request, queryset):
        queryset.update(is_active=False)

    @admin.action(description="Activate")
    def activate(self, request, queryset):
        queryset.update(is_active=True)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = ("email", "is_active", "is_staff", "date_joined")
    search_fields = ("email",)
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("email", "password1", "password2")}),)
