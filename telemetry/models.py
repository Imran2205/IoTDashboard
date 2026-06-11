from django.db import models
from django.utils import timezone


class Company(models.Model):
    name = models.CharField(max_length=120, unique=True)
    license_code = models.CharField(max_length=128)
    url_code = models.SlugField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "companies"
        indexes = [
            models.Index(fields=["name", "license_code"]),
            models.Index(fields=["url_code", "is_active"]),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def dashboard_path(self) -> str:
        return f"/{self.url_code}/dashboard/"


class MachineReading(models.Model):
    company = models.ForeignKey(
        Company,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="readings",
    )
    machine_id = models.CharField(max_length=64, db_index=True)
    rpm = models.PositiveIntegerField()
    online = models.BooleanField(null=True, blank=True)
    stopped = models.BooleanField(default=False)
    run_time_seconds = models.PositiveIntegerField(null=True, blank=True)
    stop_time_seconds = models.PositiveIntegerField(null=True, blank=True)
    # Keeps future ESP fields flexible without schema changes.
    extra_data = models.JSONField(default=dict, blank=True)
    recorded_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-recorded_at"]
        indexes = [
            models.Index(fields=["company", "machine_id", "-recorded_at"]),
            models.Index(fields=["company", "recorded_at"]),
            models.Index(fields=["company", "machine_id", "recorded_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.machine_id} @ {self.rpm} rpm"
