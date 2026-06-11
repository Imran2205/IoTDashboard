from django.shortcuts import get_object_or_404, render

from telemetry.models import Company


def dashboard_home(request, company_url_code):
    company = get_object_or_404(Company, url_code=company_url_code, is_active=True)
    return render(
        request,
        "dashboard/index.html",
        {
            "company": company,
        },
    )
