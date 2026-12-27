from django.http import JsonResponse
from django.urls import path

from score import store
from tracker.api.common import api, get_site


@api(("GET",))
def score(request, domain):
    return JsonResponse({"ok": True, **store.for_site(get_site(request.user, domain))})


urlpatterns = [path("s/<str:domain>/score/", score, name="score")]
