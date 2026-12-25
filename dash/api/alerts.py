from collections import defaultdict
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Max
from django.http import JsonResponse
from django.urls import path
from django.utils import timezone

from competitors.models import Competitor
from tracker import setup_status
from tracker.analytics.dates import google_days
from tracker.api.common import BadInput, api, body, get_site
from tracker.keyword_actions import sites_with_data
from tracker.models import (
    AlertEvent, AlertSetting, ContentGroup, EmailPref, IndexSetting, Keyword, TopicCluster,
)
from teams import tasks
from tracker.notify import alerts, page_alerts
from tracker.notify.api import clean_setting, email_preview, save_prefs
from tracker.notify.models import PageAlert, PageAlertSetting
from tracker.sitechoice import visible_sites
from uptime import mails as site_mails

RECENT = 12
SMALL = 50
TODAY = 3
LINES = (3, 2, 2)
MAILS = {"weekly": "weekly_indexing", "drops": "drop_alerts", "pages": "page_changes"}


def _window(through):
    start, cur_start, end = alerts.windows(through)
    return {"cur": {"start": cur_start.isoformat(), "end": end.isoformat()},
            "prev": {"start": start.isoformat(), "end": (cur_start - timedelta(days=1)).isoformat()}}


def _drops(setting, clicks=None):
    through = alerts.latest_date(setting.site)
    if through is None:
        return {"window": None, "drops": [], "steady": [], "small": [], "small_total": 0}
    watched = alerts.watched(setting, through, clicks)
    falls = alerts.keyword_falls(setting, through) if setting.tracked_keywords else []
    small = [{**row, **n} for row, s, n in falls if s]
    lost = lambda r: r["after"] - r["before"]  # noqa: E731
    big = sorted((r for r in watched if r["change_pct"] is not None),
                 key=lambda r: (alerts.KIND_ORDER[r["kind"]], lost(r)))
    return {"window": _window(through), "drops": big + [{**row, **n} for row, s, n in falls if not s],
            "steady": [r for r in watched if r["change_pct"] is None], "small": small[:SMALL],
            "small_total": len(small)}


def _events(events):
    numbers = alerts.keyword_numbers(events)
    none = {"clicks": None, "impressions": None}
    return [{**alerts.event_json(e), "domain": e.site.domain, "key": e.key, **numbers.get(e.pk, none)} for e in events]


def _email(user):
    pref = EmailPref.objects.filter(user=user).first() or EmailPref(user=user)
    setup = setup_status.email(user)
    return {"ready": setup["ready"], "env": setup.get("env") or [], "address": user.email,
            "weekly": pref.wants("weekly_indexing"),
            "drops": pref.wants("drop_alerts"), "pages": page_alerts.wants(user)}


def _save_email(request, data):
    user = request.user
    now = _email(user)
    for key in MAILS:
        if key in data and not isinstance(data[key], bool):
            raise BadInput(f"{key} must be true or false.")
    on = {name: data.get(key, now[key]) for key, name in MAILS.items()}
    on["tasks"], on["site_checks"] = tasks.wants(user), site_mails.allowed(user)
    out = {"mode": "all" if all(on.values()) else "custom" if any(on.values()) else "none", **on}
    if "address" in data:
        out["email"] = data["address"]
    save_prefs(request, user, out)


def _part(data, key):
    value = data.get(key) or {}
    if not isinstance(value, dict):
        raise BadInput(f"{key} must be an object.")
    return value


def _setting(user, site):
    found = AlertSetting.objects.filter(user=user, site=site).select_related("rule").first()
    found = found or AlertSetting(user=user)
    found.site = site
    return found


@api(("GET", "PUT"))
def site_alerts(request, domain):
    site, user = get_site(request.user, domain), request.user
    if request.method == "PUT":
        data = body(request)
        values, email = clean_setting(_part(data, "setting")), dict(_part(data, "email"))
        pages = page_alerts.clean(_part(data, "pages"))
        # turning a site on needs the email too
        if values.get("enabled"):
            email["drops"] = True
        if pages.get("enabled"):
            email["pages"] = True
        with transaction.atomic():
            if values:
                alerts.save_setting(user, site, values)
            if pages:
                page_alerts.save_setting(user, site, pages)
            if email:
                _save_email(request, email)
    setting = _setting(user, site)
    seen = AlertEvent.objects.filter(user=user, site=site)
    return JsonResponse({
        "ok": True, "setting": alerts.setting_json(setting), "limits": alerts.LIMITS,
        "rules": {"quiet_days": alerts.QUIET_DAYS, "top_position": alerts.TOP_POSITION},
        "counts": {"groups": ContentGroup.objects.filter(site=site, priority=True).count(),
                   "clusters": TopicCluster.objects.filter(site=site, priority=True).count(),
                   "keywords": Keyword.objects.filter(site=site).count()},
        **_drops(setting), "events": _more(request, seen, RECENT), "pages": _pages(request, site),
        "email": _email(user), "index_enabled": IndexSetting.objects.filter(site=site, enabled=True).exists(),
    })


@api(("GET",))
def site_events(request, domain):
    site = get_site(request.user, domain)
    if request.GET.get("kind") == "pages":
        return JsonResponse({"ok": True, **_page_alerts(request, [site])})
    return JsonResponse({"ok": True, **_more(request, AlertEvent.objects.filter(user=request.user, site=site))})


def _pages(request, site):
    setting = PageAlertSetting.objects.filter(user=request.user, site=site).first()
    setting = setting or page_alerts.start(request.user, site)
    return {"setting": page_alerts.setting_json(setting), **page_alerts.tracking(site),
            "new": page_alerts.unseen(request.user, site).count(), "events": _page_alerts(request, [site], RECENT)}


def _page_alerts(request, sites, limit=25):
    start = _offset(request)
    qs = PageAlert.objects.filter(user=request.user, site__in=sites).select_related("site").order_by("-created", "-id")
    on = set(PageAlertSetting.objects.filter(user=request.user, enabled=True).values_list("site_id", flat=True))
    return {"total": qs.count(), "items": [page_alerts.alert_json(a, a.site_id in on) for a in qs[start:start + limit]]}


# not read yet, worst first
def _new(request, site=None):
    user, mine = request.user, page_alerts.unseen(request.user, site)
    if request.method == "POST":
        data = body(request)
        one, upto = data.get("id"), data.get("upto")
        pick = one if upto is None else upto
        if isinstance(pick, bool) or not isinstance(pick, int):
            raise BadInput("Pick an alert first.")
        if upto is None and not PageAlert.objects.filter(
                pk=one, user=user, site__in=[site] if site else visible_sites(user)).exists():
            raise BadInput("Alert not found.", code="not_found", status=404)
        mine.filter(**{"pk__lte" if upto is not None else "pk": pick}).update(read_at=timezone.now())
    total, last = mine.aggregate(n=Count("pk"), last=Max("pk")).values()
    rows = mine.select_related("site").order_by("rank", "-created", "-pk")[:TODAY] if total else ()
    items = [{**page_alerts.alert_json(a), **page_alerts.top(a, most)} for a, most in zip(rows, LINES)]
    return JsonResponse({"ok": True, "total": total, "last": last, "items": items})


@api(("GET", "POST"))
def site_new(request, domain):
    return _new(request, get_site(request.user, domain))


@api(("GET", "POST"))
def all_new(request):
    return _new(request)


def _offset(request):
    try:
        return min(max(0, int(request.GET.get("offset") or 0)), 10**6)
    except ValueError:
        return 0


def _more(request, qs, limit=25):
    start = _offset(request)
    qs = qs.select_related("site").order_by("-window_end", "id")
    return {"total": qs.count(), "items": _events(qs[start:start + limit])}


@api(("GET", "PUT"))
def all_alerts(request):
    user = request.user
    if request.method == "PUT":
        _save_email(request, _part(body(request), "email"))
    shown = list(visible_sites(user).filter(active=True).order_by("domain")
                 .select_related("google_conn__owner", "bing_conn__owner"))
    have = sites_with_data(shown)
    shown = [s for s in shown if s.pk in have]
    settings = {s.site_id: s for s in AlertSetting.objects.filter(user=user, site__in=shown).select_related("rule")}
    pages = {s.site_id: s for s in PageAlertSetting.objects.filter(user=user, site__in=shown)}
    watched = Competitor.objects.filter(site__in=shown, is_own_site=True, active=True)
    watched = set(watched.values_list("site", flat=True))
    seen = AlertEvent.objects.filter(user=user, site__in=shown)
    counts = dict(seen.order_by().values_list("site").annotate(n=Count("id")))
    google_days([s.pk for s in shown])
    ends, clicks, rows = defaultdict(list), {}, []
    for site in shown:
        ends[alerts.latest_date(site)].append(site)
    for through, sites in ends.items():
        if through:
            clicks.update(alerts.site_clicks(sites, through))
    for site in shown:
        setting = settings.get(site.pk) or AlertSetting(user=user)
        setting.site = site
        found = _drops(setting, clicks.get(site.pk))
        if found["window"]:
            rows.append({"domain": site.domain, "setting": alerts.setting_json(setting), "window": found["window"],
                         "drops": found["drops"], "small_total": found["small_total"],
                         "events": counts.get(site.pk, 0),
                         "pages": {**page_alerts.setting_json(pages.get(site.pk) or page_alerts.start(user, site)),
                                   "own": site.pk in watched}})
    return JsonResponse({"ok": True, "sites": rows, "events": _more(request, seen, RECENT), "email": _email(user),
                         "pages": {"new": page_alerts.unseen(user).count(),
                                   "events": _page_alerts(request, visible_sites(user), RECENT)}})


@api(("GET",))
def all_events(request):
    if request.GET.get("kind") == "pages":
        return JsonResponse({"ok": True, **_page_alerts(request, visible_sites(request.user))})
    qs = AlertEvent.objects.filter(user=request.user, site__in=visible_sites(request.user))
    return JsonResponse({"ok": True, **_more(request, qs)})


@api(("GET",))
def all_preview(request, kind):
    return _preview(request, kind)


@api(("GET",))
def site_preview(request, domain, kind):
    get_site(request.user, domain)
    request.GET = request.GET.copy()
    request.GET["site"] = domain
    return _preview(request, kind)


def _preview(request, kind):
    page = email_preview(request, kind)
    return page if page.status_code != 200 else JsonResponse({"ok": True, "html": page.content.decode()})


urlpatterns = [
    path("alerts/", all_alerts, name="alerts_all"),
    path("alerts/more/", all_events, name="alerts_all_more"),
    path("alerts/new/", all_new, name="alerts_all_new"),
    path("alerts/preview/<str:kind>/", all_preview, name="alerts_all_preview"),
    path("s/<str:domain>/alerts/preview/<str:kind>/", site_preview, name="alerts_preview"),
    path("s/<str:domain>/alerts/", site_alerts, name="alerts"),
    path("s/<str:domain>/alerts/more/", site_events, name="alerts_more"),
    path("s/<str:domain>/alerts/new/", site_new, name="alerts_new"),
]
