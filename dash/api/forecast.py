from django.http import JsonResponse
from django.urls import path

from measure import outlook as O
from measure import whatif
from tracker.api.common import BadInput, api, cache_key, cached, get_site


@api(("GET",))
def forecast(request, domain):
    site = get_site(request.user, domain)
    of, ahead = request.GET.get("of", "")[:700], request.GET.get("ahead", "3")
    if ahead not in map(str, O.AHEAD):
        raise BadInput("Pick 3, 6 or 12 months.")
    key = cache_key(site, request.user, "forecast", [of, ahead])
    return JsonResponse(cached(key, lambda: O.outlook(site, of, int(ahead))))


@api(("GET",))
def choices(request, domain):
    site = get_site(request.user, domain)
    items = [[k.text, k.group_id] for k in site.keywords.order_by("text")]
    return JsonResponse({
        "ok": True, "topics": list(site.clusters.values("id", "name")),
        "sections": list(site.content_groups.values("id", "name")),
        "groups": [{**g, "keywords": sum(x[1] == g["id"] for x in items)} for g in site.groups.values("id", "name")],
        "keywords": [t for t, _ in items], "top": whatif.example(site) if not items else None})


@api(("GET",))
def what_if(request, domain):
    site = get_site(request.user, domain)
    to, group = request.GET.get("to", ""), request.GET.get("group", "")
    if not to.isdecimal() or len(to) > 2:
        raise BadInput("Pick a position from 1 to 10.")
    if group:
        rows = site.keywords.all()
        if group != "all":
            found = site.groups.filter(pk=int(group)).first() if group.isdecimal() and len(group) < 19 else None
            if found is None:
                raise O.missing("This group is gone. Pick another one.")
            rows = rows.filter(group=found)
        texts = list(rows.values_list("text", flat=True))
        if not texts:
            raise BadInput("This group has no keywords yet.")
    else:
        text = " ".join(request.GET.get("keyword", "").lower().split())[:300]
        if not text:
            raise BadInput("Pick a keyword or a group.")
        texts = [text]
    return JsonResponse(whatif.move(request.user, site, texts, int(to)))


urlpatterns = [
    path("s/<str:domain>/forecast/", forecast, name="forecast"),
    path("s/<str:domain>/forecast/choices/", choices, name="forecast_choices"),
    path("s/<str:domain>/forecast/what-if/", what_if, name="forecast_what_if"),
]
