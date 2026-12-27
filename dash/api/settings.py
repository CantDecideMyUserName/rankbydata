import re
from datetime import timedelta

from django.db.models import Max, Min
from django.http import JsonResponse
from django.urls import path, reverse

from aisearch.sync import TYPES as AI_TYPES
from tracker.access import is_admin
from tracker.analytics.bing.context import data_bounds as bing_bounds
from tracker.analytics.dates import data_bounds as google_bounds
from tracker.analytics.ga4.context import data_bounds as ga4_bounds
from tracker.analytics.sections import SEARCH_TYPE_LABELS
from tracker.api.common import BadInput, api, body, get_site
from tracker.models import ClarityConnection, ClarityDay, GscTypeSiteDay
from tracker.running import open_runs
from tracker.site_settings import save_site
from tracker.sources import creds
from tracker.trash import actions as trash

from .connection import row_json

NAMES = {"gsc": "Search Console", "bing": "Bing", "ga4": "Analytics", "clarity": "Clarity"}
PARTS = {
    "": "main numbers", "site": "totals", "country": "countries", "device": "devices",
    "types": "images, news and Discover", "ai": "Google AI answers",
    "ai_disc": "AI in Discover", "query_page": "queries by page", "query_pages": "queries by page",
    "pages": "pages", "url": "pages", "events": "key events", "notfound": "pages not found", "source": "sources",
}
RUNS = 200
SYNCS = 15
GAP = timedelta(minutes=30)
ABOUT = 1000
NOT_DONE = "This sync did not finish. The next one gets what is missing."


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def shown_error(user, text, name):
    # some services answer with a web page
    if "<" in (text or ""):
        code = re.match(r"\d{3}\b", text)
        return f"{name} did not answer{f' ({code[0]})' if code else ''}."
    return text if is_admin(user) else creds.public_error(text)


def general_json(user, site):
    return {"ok": True, "domain": site.domain, "name": site.name, "active": site.active,
            "added": _iso(site.created), "about": site.brand_summary, "connections": row_json(user, site)}


@api(("GET", "PATCH"))
def general(request, domain):
    site = get_site(request.user, domain)
    if request.method == "PATCH":
        data = body(request)
        if "name" in data and not (isinstance(data["name"], str) and data["name"].strip()):
            raise BadInput("Give the site a name.")
        if "active" in data:
            if not is_admin(request.user):
                raise BadInput("Not found.", code="not_found", status=404)
            if not isinstance(data["active"], bool):
                raise BadInput("active must be true or false.")
        if "about" in data:
            if not isinstance(data["about"], str) or len(data["about"]) > ABOUT:
                raise BadInput(f"Use {ABOUT} characters at most.")
            site.brand_summary = data["about"].strip()
            site.save(update_fields=["brand_summary"])
        save_site(request.user, site, {k: data[k] for k in ("name", "active") if k in data})
    return JsonResponse(general_json(request.user, site))


@api(("POST",))
def to_trash(request, domain):
    trash.trash(request.user, get_site(request.user, domain))
    return JsonResponse({"ok": True, "next": reverse("dash:sites")})


def _stored(site):
    kinds = GscTypeSiteDay.objects.filter(site=site, impressions__gt=0).values_list("search_type", flat=True)
    kinds = [SEARCH_TYPE_LABELS[t] for t in SEARCH_TYPE_LABELS if t == "web" or t in set(kinds.distinct().order_by())]
    clarity = ClarityDay.objects.filter(site=site, dim="site").aggregate(a=Min("date"), b=Max("date"))
    rows = [("google", "Search Console", bool(site.gsc_property), google_bounds(site), ", ".join(kinds)),
            ("bing", "Bing", bool(site.bing_site_url), bing_bounds(site), "Queries and pages, by week"),
            ("ga4", "Analytics", bool(site.ga4_property), ga4_bounds(site), "Sessions, pages, sources, key events"),
            ("clarity", "Clarity", ClarityConnection.objects.filter(site=site).exists(),
             (clarity["a"], clarity["b"]), "Sessions, scrolling, clicks that go nowhere")]
    if site.platform:
        rows = rows[:1]
    return [{"source": key, "label": label, "connected": on, "holds": holds,
             "first": first.isoformat() if first else None, "last": last.isoformat() if first else None,
             "days": (last - first).days + 1 if first else 0}
            for key, label, on, (first, last), holds in rows]


def _run_state(run):
    if run.finished:
        return "done" if run.ok else "failed"
    return "running" if run.live else "failed"


def _sync_json(user, runs):
    # one sync reads several reports
    runs = [r for r in runs if r.dataset not in AI_TYPES or _run_state(r) != "failed"] or runs
    states = {_run_state(r) for r in runs}
    bad = next((r for r in runs if _run_state(r) == "failed"), None)
    first, last = [r.start_date for r in runs if r.start_date], [r.end_date for r in runs if r.end_date]
    parts = dict.fromkeys(PARTS.get(r.dataset, r.dataset.replace("_", " ")) for r in reversed(runs))
    name = NAMES.get(runs[0].source, runs[0].source)
    return {"source": name, "parts": list(parts), "started": _iso(runs[-1].started),
            "first": min(first).isoformat() if first else None, "last": max(last).isoformat() if last else None,
            "rows": sum(r.rows for r in runs), "state": next(k for k in ("running", "failed", "done") if k in states),
            "error": (shown_error(user, bad.error, name) or NOT_DONE) if bad else ""}


def _syncs(user, site):
    groups, live = [], set(open_runs().filter(site=site).values_list("pk", flat=True))
    for run in site.runs.order_by("-started", "-id")[:RUNS]:
        run.live = run.pk in live
        near = groups and groups[-1][-1]
        if near and near.source == run.source and near.started - run.started < GAP:
            groups[-1].append(run)
        else:
            groups.append([run])
    return [_sync_json(user, g) for g in groups[:SYNCS]]


@api(("GET",))
def data(request, domain):
    site = get_site(request.user, domain)
    return JsonResponse({"ok": True, "waiting": site.backfill_pending, "active": site.active, "stored": _stored(site),
                         "syncs": _syncs(request.user, site)})


urlpatterns = [
    path("s/<str:domain>/settings/general/", general, name="settings_general"),
    path("s/<str:domain>/settings/trash/", to_trash, name="settings_trash"),
    path("s/<str:domain>/settings/data/", data, name="settings_data"),
]
