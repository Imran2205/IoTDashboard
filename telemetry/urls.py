from django.urls import path

from . import views

urlpatterns = [
    path("ingest/", views.ingest_reading, name="telemetry-ingest"),
    path("<slug:company_url_code>/latest/", views.latest_readings, name="telemetry-latest"),
    path(
        "<slug:company_url_code>/export-csv/",
        views.export_csv,
        name="telemetry-export-csv",
    ),
    path(
        "<slug:company_url_code>/export-daily-summary/",
        views.export_daily_summary_csv,
        name="telemetry-export-daily-summary",
    ),
]
