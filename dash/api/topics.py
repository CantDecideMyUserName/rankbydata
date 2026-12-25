from django.urls import path

from tracker.analytics.opps import topics
from tracker.api.common import api
from tracker.api.opps import report_json
from tracker.api.views import choice, number


def _kind(qd):
    return choice(qd, "kind", tuple(topics.KINDS), "topics")


@api(("GET",))
def board(request, domain):
    return report_json(request, domain, "topics", topics.board, {"kind": _kind(request.GET)})


@api(("GET",))
def outside(request, domain):
    qd = request.GET
    return report_json(request, domain, "topics-outside", topics.outside, {
        "kind": _kind(qd), "search": qd.get("search", "").strip()[:300],
        "sort": choice(qd, "sort", tuple(topics.ORDERS), "impressions"), "every": qd.get("every") == "1",
        "page": number(qd, "page", 1, 1, 10 ** 6), "per": number(qd, "per", 25, 1, 200)})


urlpatterns = [
    path("s/<str:domain>/topics/", board),
    path("s/<str:domain>/topics/outside/", outside),
]
