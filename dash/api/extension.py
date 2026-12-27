from datetime import date, timedelta
from functools import wraps
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.db.models import Sum
from django.http import HttpResponse, JsonResponse
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from accounts.ratelimit import too_many
from competitors.models import Change, Competitor, MonitoredPage, site_hosts
from tracker.access import can_edit, sites_for
from tracker.analytics import indexing, tracking
from tracker.analytics.dates import DateRange
from tracker.analytics.state import parse_filter
from tracker.api import views
from tracker.api.common import BadInput, body, error, get_site, one_answer
from tracker.indexing.status import LABELS, inspect_link
from tracker.mcp import auth, tools
from tracker.models import GscPageDay, IndexPage, Note
from tracker.notify.page_alerts import sentence

PER_MINUTE, PER_DAY = 60, 2000
RANGES = ("7d", "28d", "3m")
METRICS = ("clicks", "impressions", "ctr", "position")
TABS = ("top", "growing", "falling")
ROWS = 5
MANY = 500
HERE = "This page"
NOTES = 5
LONGEST = 2000
LOOK_BACK = timedelta(days=120)
TRACKING = {"gclid", "gbraid", "wbraid", "fbclid", "msclkid", "dclid", "yclid", "mc_cid", "mc_eid", "_ga", "_gl", "srsltid"}


def _limited(key):
    if too_many("extension-minute", key.pk, PER_MINUTE, 60):
        return 60
    return 3600 if too_many("extension-day", key.pk, PER_DAY, 86400) else 0


def _answer(request, fn, method):
    if request.method != method:
        resp = error(405, "method", f"Use {method}.")
        resp["Allow"] = method
        return resp
    # the key decides, never cookies
    key = auth.authenticate(request)
    if key is None:
        resp = error(401, "key", "This key does not work. Make a new one in Rank by Data.")
        resp["WWW-Authenticate"] = 'Bearer error="invalid_token"'
        return resp
    wait = _limited(key)
    if wait:
        resp = error(429, "too_many", "Too many requests. Try again later.")
        resp["Retry-After"] = str(wait)
        return resp
    try:
        with one_answer(method):
            return JsonResponse({"ok": True, **fn(request)})
    except BadInput as e:
        return error(e.status, e.code, str(e), **e.extra)
    except (tools.ToolError, tools.BadParams) as e:
        return error(400, "invalid", str(e))


def keyed(method):
    def deco(fn):
        @csrf_exempt
        @wraps(fn)
        def view(request):
            origin = request.headers.get("Origin", "")
            ours = origin in settings.EXTENSION_ORIGINS
            if origin and not ours:
                resp = error(403, "origin", "This extension is not allowed here.")
            elif ours and request.method == "OPTIONS":
                resp = HttpResponse(status=204)
                resp["Access-Control-Allow-Methods"] = method
                resp["Access-Control-Allow-Headers"] = "authorization, content-type"
                resp["Access-Control-Max-Age"] = "600"
            else:
                resp = _answer(request, fn, method)
            if ours:
                resp["Access-Control-Allow-Origin"] = origin
            resp["Vary"] = "Origin"
            return resp

        return view

    return deco


def _wide(site):
    return site.gsc_property.startswith("sc-domain:")


def _page_url(site, raw):
    try:
        if len(raw) > LONGEST:
            raise ValueError
        p = urlsplit(raw)
        host, port = (p.hostname or "").lower(), p.port
    except ValueError:
        raise BadInput("Send the page's address.") from None
    bare = site.domain.removeprefix("www.")
    ours = host in site_hosts(site.domain) or (_wide(site) and host.endswith(f".{bare}"))
    if p.scheme not in ("http", "https") or not ours:
        raise BadInput(f"That page is not on {site.label}.", code="other_site")
    query = "&".join(q for q in p.query.split("&") if q and not _is_tracking(q.split("=")[0].lower()))
    return p.scheme, f"{host}:{port}" if port else host, p.path or "/", query


def _is_tracking(name):
    return name in TRACKING or name.startswith("utm_")


def _names(parts, query):
    scheme, host, where, _ = parts
    other = host.removeprefix("www.") if host.startswith("www.") else f"www.{host}"
    paths = [where, where.rstrip("/") or "/"] if where.endswith("/") else [where, f"{where}/"]
    tail = f"?{query}" if query else ""
    schemes = [scheme, "http" if scheme == "https" else "https"]
    return list(dict.fromkeys(f"{s}://{h}{p}{tail}" for s in schemes for h in (host, other) for p in paths))


def _find(site, raw):
    parts = _page_url(site, raw)
    groups = [_names(parts, q) for q in dict.fromkeys((parts[3], ""))]
    shown = dict(GscPageDay.objects.filter(site=site, page__in=sum(groups, []), date__gte=timezone.localdate() - LOOK_BACK)
                 .order_by().values_list("page").annotate(n=Sum("impressions")))
    for names in groups:
        have = [n for n in names if shown.get(n)]
        if have:
            return max(have, key=shown.get), names
    return groups[0][0], groups[0]


def _numbers(b):
    if b["unavailable"]:
        return {"empty": b["unavailable"]["message"]}
    before = (b["totals"]["prev"] or {}) if b["comparable"] else {}
    return {"empty": None, "range": b["range"], "compare": b["compare"], "comparable": bool(before),
            "totals": {m: {"now": b["totals"]["cur"][m], "before": before.get(m)} for m in METRICS},
            "days": [x["start"] for x in b["buckets"]], "days_before": [x["start"] for x in b["prev_buckets"] or []],
            "now": b["series"]["cur"], "before": b["series"]["prev"] or {}}


def _query(r):
    return {"query": r["label"], "clicks": r["cur"]["clicks"], "impressions": r["cur"]["impressions"],
            "position": r["cur"]["position"], "change": r["change"]["abs"] if r["change"] else None}


def _queries(request, site, params):
    rows = {}
    for tab in ("all", "decaying"):
        b = tools.call(request, views.expand, params={**params, "tab": tab, "sm": "clicks", "per": MANY, "page": 1},
                       domain=site.domain, section="queries")
        rows[tab] = b.get("rows") or []
    # biggest click change first
    moved = {r["key"]: r for r in rows["all"] + rows["decaying"] if r["change"] and r["change"]["abs"]}
    moved = sorted(moved.values(), key=lambda r: r["change"]["abs"])
    picked = {"top": rows["all"][:ROWS], "falling": [r for r in moved if r["change"]["abs"] < 0][:ROWS],
              "growing": [r for r in reversed(moved) if r["change"]["abs"] > 0][:ROWS]}
    return {name: [_query(r) for r in picked[name]] for name in TABS}


def _notes(request, site, page, rng):
    latest = Note.objects.filter(site=site).select_related("content_group").order_by("-date", "-id")[:50]
    if page:
        window = DateRange(date.fromisoformat(rng["start"]), date.fromisoformat(rng["end"]))
        on_page = tracking.Visibility(site, "google", [parse_filter(f"page:equals:{page}")], window, request.user)
        latest = [n for n in latest if n.scope == "site" or on_page(n)]
    return [{"date": n.date, "title": n.title, "text": n.description[:300],
             "on": HERE if page and n.scope == "pages" else tracking.note_scope(n).label()} for n in latest[:NOTES]]


def _last_change(site, names):
    own = Competitor.objects.filter(site=site, is_own_site=True).first()
    pages = MonitoredPage.objects.filter(competitor=own, removed_at=None) if own else MonitoredPage.objects.none()
    found = Change.objects.filter(competitor=own).exclude(triage_label=Change.AUTOMATED) if own else Change.objects.none()
    found = found.exclude(kind=Change.LINKS)
    if names:
        pages, found = pages.filter(url__in=names), found.filter(page__url__in=names)
    last = found.select_related("page", "competitor").order_by("-detected_at", "-id").first()
    return {"watched": pages.exists(),
            "last": {"at": last.detected_at, "text": sentence(last), "url": last.page.url} if last else None}


def _index(site, names):
    off = indexing.unavailable(site)
    if off:
        return {"off": True}
    if not names:
        s = indexing.summary(site)
        return {"off": False, "indexed": s["counts"]["indexed"], "checked": s["progress"]["inspected"],
                "pages": s["pages"]["active"], "pct": s["index_pct"]}
    row = IndexPage.objects.filter(site=site, active=True, url__in=names).select_related("latest").first()
    if row is None:
        return {"off": False, "status": None}
    seen = row.latest
    status = seen.status if seen else "pending"
    return {"off": False, "status": status, "label": LABELS.get(status, status),
            "says": seen.coverage_state if seen else "", "crawled": seen.last_crawl if seen else None,
            "checked": seen.checked_at if seen else None}


def _link(page, site, **params):
    return reverse(f"dash:{page}", args=[site.domain]) + (f"?{urlencode(params)}" if params else "")


@keyed("GET")
def sites(request):
    rows = sites_for(request.user).filter(platform="").order_by("domain")
    return {"can_write": request.api_key.allows("change"),
            "sites": [{"domain": s.domain, "subdomains": _wide(s)} for s in rows]}


@keyed("GET")
def summary(request):
    site = get_site(request.user, request.GET.get("site", "").lower())
    span = request.GET.get("range") or "28d"
    if span not in RANGES:
        raise BadInput(f"Use one of {', '.join(RANGES)}.")
    page, names = _find(site, request.GET["page"]) if request.GET.get("page") else (None, [])
    params = {"range": span, **({"f": [f"page:equals:{page}"]} if page else {})}
    b = tools.call(request, views.SECTION_VIEWS["chart"], params=params, domain=site.domain)
    numbers = _numbers(b)
    return {
        "site": site.domain, "page": page, "range": span, "numbers": numbers,
        "queries": {k: [] for k in TABS} if numbers["empty"] else _queries(request, site, params),
        "notes": _notes(request, site, page, b["range"]),
        "can_note": request.api_key.allows("change") and can_edit(request.user, site),
        "changes": _last_change(site, names), "index": _index(site, names),
        "links": {"open": _link("performance", site, range=span, **({"f": f"page:equals:{page}"} if page else {})),
                  "notes": _link("notes", site), "indexing": _link("indexing", site),
                  "changes": _link("competitors", site),
                  "inspect": inspect_link(site.gsc_property, page) if page else ""},
    }


@keyed("POST")
def notes(request):
    data = body(request)
    site = get_site(request.user, str(data.get("site") or "").lower())
    if not request.api_key.allows("change"):
        raise BadInput("This key can only read. Use a key that can read and change.", code="read_only", status=403)
    if not can_edit(request.user, site):
        raise BadInput("You can only look at this site.", code="read_only", status=403)
    try:
        day = date.fromisoformat(str(data.get("date"))).isoformat()
    except ValueError:
        raise BadInput("Pick a date.") from None
    note = {"domain": site.domain, "title": str(data.get("title") or ""), "date": day, "scope": "site",
            "description": str(data.get("text") or "")}
    if data.get("page"):
        note |= {"scope": "pages", "pages": [_find(site, str(data["page"]))[0]]}
    # checks and log of the MCP tool
    out = tools.run(request, "create_note", note)
    if out["isError"]:
        raise BadInput(out["content"][0]["text"])
    made = out["structuredContent"]["note"]
    return {"note": {"date": made["date"], "title": made["title"], "text": made["description"],
                     "on": HERE if data.get("page") else made["scope_label"]}}


urlpatterns = [
    path("extension/sites/", sites),
    path("extension/summary/", summary),
    path("extension/notes/", notes),
]
