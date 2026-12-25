from datetime import date, timedelta
from urllib.parse import urlencode

from django.http import JsonResponse, QueryDict
from django.utils import timezone

from competitors import feed
from prepared.store import hold_versions
from tracker import access
from tracker.analytics import indexing as idx
from tracker.analytics import overview as ov
from tracker.analytics import sections as S
from tracker.analytics import tracking as tr
from tracker.analytics.dates import own_days
from tracker.models import AlertEvent, AlertSetting
from tracker.notify import alerts

from .common import api, get_site
from .opps_action import action_data, results_data
from .views import PARAMS, section_data

WEEK = "range=7d&cmp=prev"
MONTH = "range=28d&cmp=prev"
NOTE_DAYS, ALERT_DAYS, LEFT_DAYS = 29, 14, 28
STALE_DAYS, DEAD_DAYS = 5, 28
ROWS, FEW, TOP_FIXES, RESULTS = 8, 3, 6, 6
FIX_SITES, SITE_FIXES = 5, 2
PLAN = {"tab": "todo", "kind": "all", "page": 1, "per": 1}
NO_SITE = {"code": "not_connected", "message": "Google is not connected for this site."}
NO_DATA = {"code": "not_synced", "message": "No Google data for this site yet."}
NO_WEEK = {"code": "no_previous", "message": "No earlier week to compare."}
CARD = ("domain", "name", "favourite", "through", "unfinished", "range", "compare", "comparable")
ZERO = {"clicks": 0, "impressions": 0, "ctr": None, "position": None}


def _iso(d):
    return d.isoformat() if d else None


def _chart(user, site, query):
    return section_data(user, site, QueryDict(query), "chart", "chart", PARAMS["chart"])


def _new(user, site, query):
    qd = QueryDict(f"{query}&kind=queries&sm=impressions&limit={FEW}")
    return section_data(user, site, qd, "new", "new_rankings", PARAMS["new"])


def _drops(user, site, kind, limits):
    return section_data(user, site, QueryDict(WEEK + "&chg=abs"), "drops", "drops",
                        lambda eng, qd: {"kind": kind, "limit": ROWS, **limits})


def _limits(user, site):
    s = alerts.setting_json(AlertSetting.objects.filter(user=user, site=site).first())
    return {"drop_pct": s["drop_pct"], "min_clicks": s["min_clicks"]}


def _brief(body):
    return {"unavailable": body["unavailable"], "total": body.get("total_rows", 0),
            **({"big": body["big"]} if "big" in body else {}), "rows": body.get("rows") or []}


def _fix(user, site, limit):
    plan = action_data(user, site, QueryDict(""), PLAN)
    todo = [i for i in plan.get("week") or [] if i["status"] == "todo"]
    items = sorted(todo, key=lambda i: -(i["score"] or 0))[:limit]
    return plan, {"unavailable": plan["unavailable"], "warnings": plan["warnings"], "range": plan["range"],
                  "todo": (plan.get("counts") or {}).get("todo", 0),
                  "items": sorted(items, key=lambda i: -(i["impact"] or 0))}


def _results(user, site):
    out = results_data(user, site, {"kind": "all", "page": 1, "per": 100})
    seen = [i for i in out["items"] if i["after"] and (i["before"] or i["after"]["impressions"])]
    return {"total": out["counts"]["total"], "waiting": out["counts"]["waiting"], "items": seen[:RESULTS]}


def _alerts(user, site, since):
    qs = AlertEvent.objects.filter(user=user, site=site).select_related("site").order_by("-window_end", "id")
    if since:
        qs = qs.filter(window_end__gte=since)
    return {"total": qs.count(), "items": [alerts.event_json(e) for e in qs[:FEW]]}


def _rivals(site):
    items = feed.items(site, feed.Filters({"date": "30", "status": "all"}), own=False)
    return {"total": len(items), "items": [{
        "id": it.change.id, "competitor": it.change.competitor.name, "url": it.change.page.url,
        "kind": it.change.kind, "kind_label": it.change.get_kind_display(), "summary": it.change.triage_summary,
        "pages": it.pages, "date": _iso(timezone.localdate(it.change.detected_at))} for it in feed.load(items[:FEW])]}


def _not_in_google(site, plan):
    box = plan.get("indexing") or idx.action_items(site)
    counts = idx._counts(site) if box["enabled"] else {"pending": 0}
    return {"enabled": box["enabled"], "total": box["total"], "checked": sum(counts.values()) - counts["pending"],
            "items": box["items"][:FEW]}


def _lost_queries(user, site, week, before):
    out = _brief(_new(user, site, urlencode({"range": "custom", **before, "cmp": "custom", "cstart": week["start"],
                                             "cend": week["end"]})))
    out["rows"] = [{**r, "cur": ZERO, "prev": r["cur"],
                    "change": S.change(0, r["cur"]["impressions"], "impressions")} for r in out["rows"]]
    return out


def _span(info):
    return {"start": info["start"], "end": info["end"]} if info else None


def _left_range():
    today = timezone.localdate()
    return today - timedelta(days=LEFT_DAYS - 1), today


@hold_versions()
def site_today(user, site):
    first, through, unfinished = own_days(site)
    gone = NO_SITE if not site.gsc_property else NO_DATA if through is None else None
    lately = through - timedelta(days=NOTE_DAYS) if through else None
    also = {"alerts": _alerts(user, site, lately), "left_google": idx.left_google(site, *_left_range(), FEW),
            "competitors": _rivals(site), "new_queries": None, "lost_queries": None, "not_in_google": None}
    out = {
        "site": {"domain": site.domain, "name": site.name, "gsc": bool(site.gsc_property),
                 "bing": bool(site.bing_site_url), "ga4": bool(site.ga4_property)},
        "date": _iso(timezone.localdate()), "through": _iso(through), "unfinished": _iso(unfinished),
        "earliest": _iso(first), "unavailable": gone, "week": None, "before": None, "comparable": False,
        "totals": None, "chart": None, "updates": [], "notes": [], "drops": None, "fix": None, "results": None,
        "also": also,
    }
    if gone:
        return out
    week, month = _chart(user, site, WEEK), _chart(user, site, MONTH)
    now, before, fair = _span(week["range"]), _span(week["compare"]), bool(week["comparable"])
    limits = _limits(user, site)
    plan, fix = _fix(user, site, TOP_FIXES)
    drops = {"limits": limits, "unavailable": None if fair else NO_WEEK, "pages": None, "queries": None}
    if fair:
        drops.update({k: _brief(_drops(user, site, k, limits)) for k in ("pages", "queries")})
        also.update(new_queries=_brief(_new(user, site, WEEK)), lost_queries=_lost_queries(user, site, now, before))
    also["not_in_google"] = _not_in_google(site, plan)
    out.update(
        week=now, before=before if fair else None, comparable=fair,
        totals=week["totals"] if fair else {**week["totals"], "prev": None, "change": None},
        chart={k: month[k] for k in ("range", "compare", "comparable", "buckets", "prev_buckets", "series", "totals")},
        updates=[tr.update_json(u) for u in tr.updates_during(lately, through)],
        notes=[tr.note_json(n, user) for n in tr.notes_in_range(site, lately, through, user=user)[0]],
        drops=drops, fix=fix, results=_results(user, site))
    return out


def _site_card(card, shared):
    fair = bool(card["comparable"])
    cur, prev = card["totals"]["cur"], card["totals"]["prev"]
    return {**{k: card[k] for k in CARD},
            "buckets": card["buckets"] or shared["buckets"],
            "prev_buckets": card["prev_buckets"] or shared["prev_buckets"], "series": card["series"],
            "totals": card["totals"] if fair else {"cur": cur, "prev": None, "change": None},
            "diff": cur["clicks"] - prev["clicks"] if fair else None}


# one page, one query, or many
def _reason(card):
    best = None
    for kind, part in (("page", card["pages"]), ("query", card["queries"])):
        row = (part["rows"] or [None])[0]
        if row and (best is None or -row["change"]["abs"] > best["lost"]):
            best = {"kind": kind, "label": row["label"], "filter": row["filter"], "lost": -row["change"]["abs"],
                    "total": part["total"]}
    if best:
        best["spread"] = best["lost"] < -card["diff"] / 2
    return best


def _sum(cards, which, metric):
    return sum(c["totals"][which][metric] or 0 for c in cards)


def _also(user, sites, cards, through):
    start, today = _left_range()
    lately = (through or today) - timedelta(days=DEAD_DAYS)
    names = {s.pk: d for d, s in sites.items()}
    events = (AlertEvent.objects.filter(user=user, site_id__in=names,
                                        fired_at__gte=timezone.now() - timedelta(days=ALERT_DAYS))
              .select_related("site").order_by("-fired_at", "-id"))
    checked = [(c["domain"], c["index"]) for c in cards if c["index"]]
    on = [c for c in cards if c["connected"]]
    well = [c for c in on if not c["unavailable"]]
    return {
        "updates": [tr.update_json(u) for u in tr.updates_during(lately, today)],
        "alerts": [{"domain": e.site.domain, **alerts.event_json(e)} for e in events],
        "left_google": sorted(({"domain": names[k], "total": n}
                               for k, n in idx.left_google_by_site(names, start, today).items()),
                              key=lambda x: (-x["total"], x["domain"])),
        "not_in_google": sorted(({"domain": d, "total": x["missing"], "checked": x["total"]}
                                 for d, x in checked if x["missing"]),
                                key=lambda x: (-x["total"], x["domain"])),
        "connection": [{"domain": c["domain"], "message": c["unavailable"]["message"]} for c in on if c["unavailable"]],
        "no_new_data": sorted(({"domain": c["domain"], "through": c["through"]} for c in well if c["through"]
                               and date.fromisoformat(c["through"]) < today - timedelta(days=STALE_DAYS)),
                              key=lambda x: (x["through"], x["domain"])),
        "not_connected": [c["domain"] for c in cards if not c["connected"]],
        "no_data": [c["domain"] for c in well if not c["through"]],
    }


@hold_versions()
def all_today(user):
    out = ov.overview(user, ov.parse_overview(QueryDict(WEEK), user))
    cards = [c for c in out["cards"] if not c["hidden"]]
    sites = {s.domain: s for s in access.sites_for(user).filter(domain__in=[c["domain"] for c in cards])}
    have = [c for c in cards if c["connected"] and not c["unavailable"] and c["through"] and c["range"] and c["totals"]]
    through = max((date.fromisoformat(c["through"]) for c in have), default=None)
    # long dead sites stay out
    shown = [_site_card(c, out) for c in have
             if date.fromisoformat(c["through"]) >= through - timedelta(days=DEAD_DAYS)]
    fair = [c for c in shown if c["comparable"]]
    down = sorted((c for c in fair if c["diff"] < 0), key=lambda c: (c["diff"], c["domain"]))
    up = sorted((c for c in fair if c["diff"] > 0), key=lambda c: (-c["diff"], c["domain"]))
    same = [c for c in shown if not c["diff"]]
    rest = sorted(down[FIX_SITES:] + up + same, key=lambda c: (-c["totals"]["cur"]["clicks"], c["domain"]))
    fix = [{"domain": c["domain"], "name": c["name"], **_fix(user, sites[c["domain"]], SITE_FIXES)[1]}
           for c in (down[:FIX_SITES] + rest)[:FIX_SITES]]
    for c in down:
        limits = _limits(user, sites[c["domain"]])
        c.update({k: _brief(_drops(user, sites[c["domain"]], k, limits)) for k in ("pages", "queries")})
        c["reason"] = _reason(c)
    both = {w: {m: _sum(fair, w, m) for m in ("clicks", "impressions")} for w in ("cur", "prev")}
    return {
        "date": _iso(timezone.localdate()), "through": _iso(through),
        "counts": {"sites": len(cards), "with_data": len(have), "shown": len(shown), "comparable": len(fair),
                   "up": len(up), "down": len(down)},
        "totals": {m: _sum(shown, "cur", m) for m in ("clicks", "impressions")},
        "like_for_like": {**both, "change": {m: S.change(both["cur"][m], both["prev"][m], m) for m in both["cur"]}}
        if fair else None,
        "down": down, "up": up, "same": same, "fix": fix, "also": _also(user, sites, cards, through),
    }


@api(("GET",))
def one(request, domain):
    return JsonResponse({"ok": True, **site_today(request.user, get_site(request.user, domain))})


@api(("GET",))
def every(request):
    return JsonResponse({"ok": True, **all_today(request.user)})
