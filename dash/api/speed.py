from datetime import timedelta

from django.http import JsonResponse
from django.urls import path
from django.utils import timezone

from measure import crux, speed
from measure.models import SpeedRecord, SpeedSite
from tracker import access
from tracker.analytics.filters import url_path
from tracker.api.common import BadInput, api, get_site

DEVICES = {"phone": SpeedRecord.PHONE, "desktop": SpeedRecord.DESKTOP}
# weeks between two numbers
STEP = 4
# a check is lost after this
LOST = timedelta(hours=12)
AGAIN = timedelta(hours=20)
RANK = {"slow": 0, "middling": 1, "good": 2}


def _week_before(weeks):
    return weeks[-1 - STEP] if len(weeks) > STEP else None


def _now(weeks):
    if not weeks:
        return None
    last, old = weeks[-1], _week_before(weeks) or {}
    return {m: {"p75": last[m][0], "parts": last[m][1:], "rate": crux.rate(m, last[m][0]),
                "was": old[m][0] if m in old else None} for m in crux.METRICS if m in last}


def _series(weeks):
    return {"ends": [w["end"] for w in weeks], **{m: [w.get(m) for w in weeks] for m in crux.METRICS}}


def _worst(now):
    seen = [now[m]["rate"] for m in ("lcp", "inp", "cls") if m in now]
    return min(seen, key=RANK.get) if seen else None


def _part(row, newest):
    if row is None:
        return {"state": "none", "now": None, "pass": None, "until": None}
    if row.has_data and row.weeks:
        end = row.weeks[-1]["end"]
        now = _now(row.weeks)
        return {"state": "ok" if end == newest else "old", "now": now, "pass": crux.passes(row.weeks[-1]),
                "until": end, "worst": _worst(now)}
    return {"state": "none", "now": None, "pass": None, "until": row.weeks[-1]["end"] if row.weeks else None}


@api(("GET",))
def report(request, domain):
    site = get_site(request.user, domain)
    device = request.GET.get("device") or "phone"
    if device not in DEVICES:
        raise BadInput("Pick phone or desktop.")
    state = SpeedSite.objects.filter(site=site).first()
    rows = {}
    for r in SpeedRecord.objects.filter(site=site):
        rows.setdefault(r.url, {})[r.device] = r
    group = rows.pop("", {})
    whole, other = group.get(DEVICES[device]), any(r.has_data for d, r in group.items() if d != DEVICES[device])
    newest = max((r.weeks[-1]["end"] for g in rows.values() for r in g.values() if r.weeks), default="")
    newest = max(newest, whole.weeks[-1]["end"] if whole and whole.weeks else "")
    clicks, pages, none = speed.page_clicks(site), [], []
    for url, group in rows.items():
        now, before = clicks.get(url, (0, 0))
        row = group.get(DEVICES[device])
        item = {"url": url, "label": url_path(url), "clicks": now, "before": before,
                **_part(row, newest)}
        if item["now"]:
            item["lcp"] = [w["lcp"][0] if "lcp" in w else None for w in row.weeks[-26:]]
            pages.append(item)
        else:
            item["other"] = any(r.has_data for d, r in group.items() if d != DEVICES[device])
            none.append(item)
    # slow and losing clicks first
    for p in pages:
        p["both"] = p["worst"] not in (None, "good") and p["clicks"] < p["before"]
    pages.sort(key=lambda p: (not p["both"], p["clicks"] - p["before"] if p["both"] else -p["clicks"], p["url"]))
    none.sort(key=lambda p: (-p["clicks"], p["url"]))
    waiting = bool(state and state.asked and state.asked > timezone.now() - LOST)
    return JsonResponse({
        "ok": True, "device": device, "on": crux.ready(), "admin": access.is_admin(request.user),
        "can": access.can_edit(request.user, site), "waiting": waiting,
        "checked": state.checked.isoformat() if state and state.checked else None,
        "again": bool(state and state.checked and speed.has_new(state.checked)),
        "error": bool(state and state.error), "problem": state.error if state and access.is_admin(request.user) else "",
        "origin": state.origin if state else "", "split": state.split if state else {},
        "site": {**_part(whole, newest), "other": other,
                 "series": _series(whole.weeks) if whole else None},
        "limits": {k: list(v) for k, v in crux.LIMITS.items()}, "pages": pages, "none": none,
        "days": speed.DAYS, "step": STEP})


@api(("GET",))
def page(request, domain):
    site = get_site(request.user, domain)
    url = request.GET.get("url", "")[:700]
    rows = {r.device: r for r in SpeedRecord.objects.filter(site=site, url=url)} if url else {}
    if not rows:
        raise BadInput("This page was not checked.", code="not_found", status=404)
    return JsonResponse({"ok": True, "url": url, "label": url_path(url), "devices": {
        name: {**_part(rows.get(code), ""), "series": _series(rows[code].weeks) if code in rows else None}
        for name, code in DEVICES.items()}})


@api(("POST",))
def check(request, domain):
    site = get_site(request.user, domain)
    if not access.can_edit(request.user, site):
        raise BadInput("You can look at this site, not change it.", code="read_only", status=403)
    if not crux.ready():
        raise BadInput("Speed numbers are not switched on here.", code="off", status=409)
    if not site.active:
        raise BadInput("This site is switched off.", code="off", status=409)
    state = SpeedSite.objects.filter(site=site).first()
    if state and state.checked and state.checked > timezone.now() - AGAIN:
        raise BadInput("Checked in the last day. Google adds new numbers on Mondays.", code="wait", status=429)
    if not (state and state.asked and state.asked > timezone.now() - timedelta(minutes=10)):
        speed.ask(site)
    return JsonResponse({"ok": True, "waiting": True})


urlpatterns = [
    path("s/<str:domain>/speed/", report, name="speed"),
    path("s/<str:domain>/speed/page/", page, name="speed_page"),
    path("s/<str:domain>/speed/check/", check, name="speed_check"),
]
