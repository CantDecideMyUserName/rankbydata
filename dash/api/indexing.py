from django.http import JsonResponse
from django.urls import path

from tracker.analytics import indexing as idx
from tracker.api.common import api, get_site
from tracker.models import IndexDay


@api(("GET",))
def reasons(request, domain):
    site = get_site(request.user, domain)
    days = IndexDay.objects.filter(site=site)
    first = days.order_by("date").values_list("date", flat=True).first()
    return JsonResponse({"ok": True, "rows": idx.reasons(site), "days": days.count(),
                         "first_day": first.isoformat() if first else None})


urlpatterns = [path("s/<str:domain>/indexing/reasons/", reasons, name="indexing_reasons")]
