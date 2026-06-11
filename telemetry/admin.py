from django.contrib import admin

from .models import Company, MachineReading


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "url_code", "license_code", "is_active", "dashboard_path")
    list_filter = ("is_active",)
    search_fields = ("name", "url_code", "license_code")
    readonly_fields = ("created_at", "dashboard_path")


@admin.register(MachineReading)
class MachineReadingAdmin(admin.ModelAdmin):
    list_select_related = ("company",)
    list_display = (
        "company",
        "machine_id",
        "rpm",
        "online",
        "stopped",
        "run_time_seconds",
        "stop_time_seconds",
        "recorded_at",
    )
    list_filter = ("company", "online", "stopped", "recorded_at")
    search_fields = ("machine_id", "company__name", "company__url_code")
    readonly_fields = ("recorded_at",)
    ordering = ("-recorded_at",)
