from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/telemetry/", include("telemetry.urls")),
    path("", include("home.urls")),
    path("", include("dashboard.urls")),
]
