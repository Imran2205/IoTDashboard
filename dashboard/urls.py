from django.urls import path

from .views import dashboard_home

urlpatterns = [
    path("<slug:company_url_code>/dashboard/", dashboard_home, name="dashboard-home"),
]
