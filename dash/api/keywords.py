from datetime import timedelta

from django.http import JsonResponse
from django.urls import path

from tracker import keyword_actions as ka
from tracker.analytics.opps import keywords as K
from tracker.api.common import BadInput, api, body, get_site
from tracker.api.opps import report_data, report_json
from tracker.models import DismissedSuggestion, Keyword

MAX_LINES = 1000
MAX_LENGTH = 300
MAX_VOLUME = 999999999
ACTIONS = ("track", "hide", "show")


def _texts(value):
    lines = value.splitlines() if isinstance(value, str) else value
    if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines):
        raise BadInput("Send the keywords as text.")
    out = list(dict.fromkeys(" ".join(x.lower().split()) for x in lines if x.strip()))
    if not out:
        raise BadInput("Type at least one keyword.")
    if len(out) > MAX_LINES:
        raise BadInput(f"Add {MAX_LINES:,} keywords or fewer at a time.")
    if any(len(x) > MAX_LENGTH for x in out):
        raise BadInput(f"A keyword can have {MAX_LENGTH} letters at most.")
    return out


def _ids(data):
    ids = data.get("ids")
    ids = ka.clean_ids(ids) if isinstance(ids, list) else []
    if not ids:
        raise BadInput("Pick at least one keyword.")
    return ids


def _add(site, texts, group):
    had = set(Keyword.objects.filter(site=site, text__in=texts).values_list("text", flat=True))
    # tracked ones keep their group
    texts = [t for t in texts if t not in had]
    ka.add_keywords(site, "\n".join(texts), group)
    new = Keyword.objects.filter(site=site, text__in=texts)
    return {"ok": True, "added": list(new.values_list("id", flat=True)), "had": len(had)}


# removed ones come back whole
def _restore(site, items):
    if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
        raise BadInput("Send the keywords to bring back.")
    _texts([x.get("text") for x in items])
    groups = {g.pk: g for g in ka.group_rows(site)}
    for x in items:
        volume = x.get("volume")
        Keyword.objects.get_or_create(site=site, text=" ".join(x["text"].lower().split()), defaults={
            "group": groups.get(x.get("group")), "volume": volume if _whole(volume) else None})
    return {"ok": True}


def _whole(volume):
    return isinstance(volume, int) and not isinstance(volume, bool) and 0 <= volume <= MAX_VOLUME


@api(("GET", "POST", "PATCH", "DELETE"))
def tracked(request, domain):
    if request.method == "GET":
        return report_json(request, domain, "keywords", K.board)
    site, data = get_site(request.user, domain), body(request)
    if request.method == "DELETE":
        return JsonResponse({"ok": True, "removed": ka.delete_keywords(site, _ids(data))})
    if request.method == "POST" and "items" in data:
        return JsonResponse(_restore(site, data["items"]), status=201)
    group = ka.resolve_group(site, data.get("group"))
    if request.method == "PATCH":
        return JsonResponse({"ok": True, "moved": ka.move_keywords(site, _ids(data), group)})
    return JsonResponse(_add(site, _texts(data.get("keywords") or ""), group), status=201)


@api(("PATCH",))
def one(request, domain, pk):
    site, volume = get_site(request.user, domain), body(request).get("volume")
    if volume is not None and not _whole(volume):
        raise BadInput("Volume must be a whole number.")
    return JsonResponse({"ok": True, "volume": ka.set_volume(site, pk, volume).volume})


def _group(g):
    return {"ok": True, "item": {"id": g.pk, "name": g.name, "priority": g.priority}}


def _named(data, need):
    name, star = data.get("name"), data.get("priority")
    if (name is not None or need) and not isinstance(name, str):
        raise BadInput("Give the group a name.")
    if star is not None and not isinstance(star, bool):
        raise BadInput("priority must be true or false.")
    return name, star


@api(("POST",))
def groups(request, domain):
    site = get_site(request.user, domain)
    name, star = _named(body(request), True)
    return JsonResponse(_group(ka.add_group(site, name, bool(star))), status=201)


@api(("PATCH", "DELETE"))
def group(request, domain, pk):
    site = get_site(request.user, domain)
    if request.method == "DELETE":
        ka.delete_group(site, pk)
        return JsonResponse({"ok": True})
    return JsonResponse(_group(ka.update_group(site, pk, *_named(body(request), False))))


@api(("GET", "POST"))
def suggested(request, domain):
    site = get_site(request.user, domain)
    if request.method == "GET":
        return JsonResponse(report_data(request.user, site, request.GET, "keyword-ideas", K.suggest,
                                        material=K.hidden))
    data = body(request)
    if data.get("action") not in ACTIONS:
        raise BadInput("Send track, hide or show.")
    texts = _texts(data.get("queries") or [])
    if data["action"] == "track":
        return JsonResponse(_add(site, texts, ka.resolve_group(site, data.get("group"))), status=201)
    if data["action"] == "hide":
        ka.dismiss_suggestions(site, texts)
    else:
        DismissedSuggestion.objects.filter(site=site, query__in=texts).delete()
    return JsonResponse({"ok": True})


def _stat(s):
    if not s or not s.impressions:
        return None
    return {"clicks": s.clicks, "impressions": s.impressions, "position": round(s.position, 1)}


@api(("GET",))
def history(request, domain):
    site, source = get_site(request.user, domain), request.GET.get("source") or "google"
    if source not in ka.SOURCES:
        raise BadInput(f"Unknown source: {source}.")
    found = ka.keyword_detail(site, source, request.GET.get("q", "")[:MAX_LENGTH])
    k = found["keyword"]
    # Bing dates a week by its last day
    early = timedelta(days=3 if source == "bing" else 0)
    weeks = [{"start": (d - early).isoformat(), "cur": _stat(cur), "year_before": _stat(old)} for d, cur, old in found["weeks"]]
    group = {"id": k.group_id, "name": k.group.name} if k and k.group else None
    return JsonResponse({"ok": True, "query": found["query"], "weeks": weeks,
                         "tracked": {"id": k.pk, "volume": k.volume, "group": group} if k else None,
                         "groups": [{"id": g.pk, "name": g.name}
                                    for g in ka.group_rows(site).order_by("-priority", "name")]})


urlpatterns = [
    path("s/<str:domain>/tracked-keywords/", tracked),
    path("s/<str:domain>/tracked-keywords/<int:pk>/", one),
    path("s/<str:domain>/keyword-groups/", groups),
    path("s/<str:domain>/keyword-groups/<int:pk>/", group),
    path("s/<str:domain>/keyword-ideas/", suggested),
    path("s/<str:domain>/keyword-history/", history),
]
