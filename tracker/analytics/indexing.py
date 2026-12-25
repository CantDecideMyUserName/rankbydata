import re
from datetime import datetime, time as dtime, timedelta, timezone as dt_timezone
from math import ceil

from django.db.models import Count, Min, Q, Sum
from django.utils import timezone

from ..indexing import rotation
from ..indexing.advice import advice
from ..indexing.status import IDS, LABELS, NOT_INDEXED, PENDING, STATUSES, inspect_link
from ..models import ContentGroup, GscPageDay, IndexDay, IndexInspection, IndexPage, IndexSetting, IndexSitemap
from .dates import last_full_day, preset_range
from .filters import compile_rules, url_path, validate_rules
from .rx import SlowRegex

RISK_DAYS = 90
RECENT_DAYS = 30
CLICK_DAYS = 28
RANGES = ("7d", "28d", "3m", "6m", "12m", "all")
SORTS = ("url", "status", "last_crawl", "rich", "inspected", "clicks", "impressions")
DESC_FIRST = ("last_crawl", "inspected", "clicks", "impressions")
PER, MAX_PER = 100, 500
LIST_MAX = 20
SORT_RANK = {s: i for i, s in enumerate(["error", "crawled", "discovered", "unknown", "excluded", "indexed", "pending"])}
FIELDS = ("id", "url", "first_seen", "sitemap_lastmod", "latest__status", "latest__coverage_state", "latest__verdict",
          "latest__last_crawl", "latest__rich_results", "latest__checked_at", "latest__inspected_at")
STATE = ("verdict", "indexing_state", "robots_state", "page_fetch_state", "google_canonical", "user_canonical")
CHANGE_LABELS = {"coverage_state": "Coverage", "verdict": "Verdict", "indexing_state": "Indexing allowed",
                 "robots_state": "robots.txt", "page_fetch_state": "Page fetch", "google_canonical": "Google canonical",
                 "user_canonical": "Your canonical", "rich_results": "Rich results"}
OFF = {"code": "not_enabled", "message": "Index checks are off for this site."}
NOT_CONNECTED = {"code": "not_connected", "message": "This site has no Search Console property."}


class ParamError(ValueError):
    pass


def _stamp(dt):
    return dt.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _day(dt):
    return timezone.localdate(dt).isoformat() if dt else None


def _bounds(start, end):
    tz = timezone.get_current_timezone()
    lo = datetime.combine(start, dtime.min).replace(tzinfo=tz)
    hi = datetime.combine(end + timedelta(days=1), dtime.min).replace(tzinfo=tz)
    return lo, hi


def label_of(url):
    return url_path(url)


def get_setting(site):
    return IndexSetting.objects.filter(site=site).first()


def is_on(site, setting=None):
    setting = setting if setting is not None else get_setting(site)
    return bool(setting and setting.enabled and site.gsc_property)


def unavailable(site, setting=None):
    if not site.gsc_property:
        return NOT_CONNECTED
    if not is_on(site, setting):
        return OFF
    return None


def range_of(site, range_id, today=None):
    today = today or timezone.localdate()
    if range_id not in RANGES:
        raise ParamError("Pick a range: 7d, 28d, 3m, 6m, 12m or all.")
    if range_id == "all":
        first = IndexDay.objects.filter(site=site).aggregate(m=Min("date"))["m"]
        return min(first or today, today), today
    rng = preset_range(range_id, today)
    return rng.start, rng.end


def click_range(site):
    end = last_full_day(site)
    return (end - timedelta(days=CLICK_DAYS - 1), end) if end else (None, None)


def traffic(site):
    start, end = click_range(site)
    if not end:
        return {}
    rows = (GscPageDay.objects.filter(site=site, date__gte=start, date__lte=end)
            .values("page").annotate(c=Sum("clicks"), i=Sum("impressions")))
    return {r["page"]: (r["c"] or 0, r["i"] or 0) for r in rows}


def _quiet(pred):
    dead = []

    def test(s):
        if dead:
            return False
        try:
            return pred(s)
        except SlowRegex:
            dead.append(True)
            return False

    return test


def page_pred(group):
    if validate_rules(group.rules):
        return None
    try:
        _, p = compile_rules(group.rules)
    except (ValueError, re.error):
        return None
    return _quiet(p) if p else None


def priority_pred(site):
    preds = [p for p in (page_pred(g) for g in ContentGroup.objects.filter(site=site, priority=True)) if p]
    if not preds:
        return lambda url: False
    return lambda url: any(p(url) for p in preds)


def _baseline(site):
    return IndexPage.objects.filter(site=site).aggregate(m=Min("first_seen"))["m"]


def _published(first_seen, lastmod, base):
    # first scan pages go by lastmod
    if base is not None and first_seen <= base:
        return lastmod
    return min(first_seen, lastmod) if lastmod else first_seen


class Rows:
    def __init__(self, site, now=None):
        self.site = site
        self.now = now or timezone.now()
        self.risk_cut = self.now - timedelta(days=RISK_DAYS)
        self.recent_cut = self.now - timedelta(days=RECENT_DAYS)
        self.base = _baseline(site)
        self.traffic = traffic(site)
        self.priority = priority_pred(site)

    def row(self, r):
        status = r["latest__status"] or "pending"
        crawl = r["latest__last_crawl"]
        clicks, impressions = self.traffic.get(r["url"], (0, 0))
        published = _published(r["first_seen"], r["sitemap_lastmod"], self.base)
        return {
            "url": r["url"], "label": label_of(r["url"]), "status": status,
            "coverage_state": r["latest__coverage_state"] or "", "verdict": r["latest__verdict"] or "",
            "last_crawl": _stamp(crawl), "rich_results": r["latest__rich_results"] or {},
            "last_inspected": _stamp(r["latest__checked_at"]), "since": _stamp(r["latest__inspected_at"]),
            "first_seen": _stamp(r["first_seen"]), "clicks": clicks, "impressions": impressions,
            "priority": self.priority(r["url"]),
            "at_risk": status == "indexed" and crawl is not None and crawl <= self.risk_cut,
            "recent": status not in ("indexed", "pending") and published is not None and published >= self.recent_cut,
            "inspect_url": inspect_link(self.site.gsc_property, r["url"]),
        }

    def all(self, qs=None):
        qs = qs if qs is not None else IndexPage.objects.filter(site=self.site, active=True)
        return [self.row(r) for r in qs.values(*FIELDS)]


def _sorted(rows, sort, direction):
    key = {
        "url": lambda r: r["label"].lower(),
        "status": lambda r: (SORT_RANK.get(r["status"], 9), r["coverage_state"]),
        "last_crawl": lambda r: r["last_crawl"],
        "rich": lambda r: (r["rich_results"] or {}).get("verdict") or None,
        "inspected": lambda r: r["last_inspected"],
        "clicks": lambda r: r["clicks"],
        "impressions": lambda r: r["impressions"],
    }[sort]
    base = sorted(rows, key=lambda r: (-r["impressions"], r["label"]))
    have = [r for r in base if key(r) is not None]
    rest = [r for r in base if key(r) is None]
    have.sort(key=key, reverse=direction == "desc")
    return have + rest


def _param(params, name):
    v = params.get(name)
    return v.strip() if isinstance(v, str) else ("" if v is None else str(v))


def _flag(params, name):
    return _param(params, name).lower() in ("1", "true", "yes", "on")


def _int(params, name, default, lo, hi):
    raw = _param(params, name)
    if not raw:
        return default
    try:
        n = int(raw)
    except ValueError:
        raise ParamError(f"{name} must be a whole number.") from None
    return max(lo, min(hi, n))


def _status_filter(rows, st):
    if st == "all":
        return rows
    if st == "not_indexed":
        return [r for r in rows if r["status"] in NOT_INDEXED]
    return [r for r in rows if r["status"] == st]


def parse_pages(params):
    st = _param(params, "st") or "all"
    if st not in ("all", "not_indexed", "pending", *IDS):
        raise ParamError("Unknown status.")
    sort = _param(params, "sort") or "status"
    if sort not in SORTS:
        raise ParamError("Unknown sort.")
    direction = _param(params, "dir") or ("desc" if sort in DESC_FIRST else "asc")
    if direction not in ("asc", "desc"):
        raise ParamError("dir must be asc or desc.")
    group = _param(params, "group")
    if group and not group.isdigit():
        raise ParamError("Unknown section.")
    return {"st": st, "reason": _param(params, "reason"), "q": _param(params, "q").lower(),
            "recent": _flag(params, "recent"),
            "risk": _flag(params, "risk"), "priority": _flag(params, "priority"), "group": group, "sort": sort,
            "dir": direction, "page": _int(params, "page", 1, 1, 10 ** 6), "per": _int(params, "per", PER, 1, MAX_PER)}


def filter_pages(site, params, now=None):
    p = parse_pages(params)
    rows = Rows(site, now).all()
    counts = {"all": len(rows), "not_indexed": sum(r["status"] in NOT_INDEXED for r in rows),
              "recent": sum(r["recent"] for r in rows), "risk": sum(r["at_risk"] for r in rows),
              "priority": sum(r["priority"] for r in rows),
              "status": {s: sum(r["status"] == s for r in rows) for s in IDS + ["pending"]}}
    warnings = []
    out = _status_filter(rows, p["st"])
    if p["reason"]:
        out = [r for r in out if r["coverage_state"] == p["reason"]]
    if p["q"]:
        out = [r for r in out if p["q"] in r["url"].lower()]
    if p["recent"]:
        out = [r for r in out if r["recent"]]
    if p["risk"]:
        out = [r for r in out if r["at_risk"]]
    if p["priority"]:
        out = [r for r in out if r["priority"]]
    if p["group"]:
        group = ContentGroup.objects.filter(site=site, pk=int(p["group"])).first()
        if group is None:
            raise ParamError("Section not found.")
        pred = page_pred(group)
        if pred is None:
            warnings.append(f"{group.name} has no page rules, so no pages match.")
        out = [r for r in out if pred and pred(r["url"])]
    return p, counts, _sorted(out, p["sort"], p["dir"]), warnings


def pages(site, params, now=None):
    p, counts, rows, warnings = filter_pages(site, params, now)
    total = len(rows)
    n_pages = max(1, ceil(total / p["per"]))
    page = min(p["page"], n_pages)
    lo = (page - 1) * p["per"]
    return {"counts": counts, "sort": p["sort"], "dir": p["dir"], "warnings": warnings,
            "pagination": {"page": page, "per": p["per"], "pages": n_pages, "total": total},
            "rows": rows[lo:lo + p["per"]]}


def reasons(site, now=None):
    groups = {}
    for r in Rows(site, now).all():
        if r["status"] not in ("indexed", "pending"):
            groups.setdefault((r["status"], r["coverage_state"]), []).append(r)
    out = []
    for (status, coverage), rows in groups.items():
        rows.sort(key=lambda r: (-r["impressions"], not r["priority"], r["label"]))
        out.append({"status": status, "coverage_state": coverage, "count": len(rows),
                    "impressions": sum(r["impressions"] for r in rows), **advice(status, coverage),
                    "pages": [{"url": r["url"], "label": r["label"]} for r in rows[:3]]})
    out.sort(key=lambda r: (r["planned"], -r["count"], r["title"]))
    return out


def _cadence(active, setting):
    cap = rotation.daily_cap(setting)
    if not active or not cap:
        return None
    return max(1, ceil(active / cap))


def _sitemap_errors(site):
    custom = IndexSitemap.objects.filter(site=site, origin="custom").exists()
    qs = IndexSitemap.objects.filter(site=site, selected=True).exclude(last_error="")
    qs = qs.filter(origin="custom") if custom else qs.exclude(origin="custom")
    return [{"url": s.url, "status": s.last_status, "error": s.last_error} for s in qs.order_by("url")]


def _sitemap_count(site):
    qs = IndexSitemap.objects.filter(site=site, selected=True)
    custom = IndexSitemap.objects.filter(site=site, origin="custom")
    return qs.filter(origin="custom").count() if custom.exists() else qs.exclude(origin="custom").count()


def _counts(site):
    counts = {s: 0 for s in IDS}
    counts["pending"] = 0
    for r in IndexPage.objects.filter(site=site, active=True).values("latest__status").annotate(n=Count("id")):
        key = r["latest__status"] or "pending"
        counts[key] = counts.get(key, 0) + r["n"]
    return counts


def _pct(a, b):
    return round(a * 100 / b, 1) if b else None


def summary(site, now=None):
    now = now or timezone.now()
    stored = get_setting(site)
    setting = stored or IndexSetting(site=site)
    counts = _counts(site)
    active = sum(counts.values())
    inspected = active - counts["pending"]
    states = [{"status": r["latest__status"], "coverage_state": r["latest__coverage_state"], "count": r["n"]}
              for r in IndexPage.objects.filter(site=site, active=True, latest__isnull=False)
              .values("latest__status", "latest__coverage_state").annotate(n=Count("id"))
              .order_by("-n", "latest__coverage_state")]
    capped = bool(stored and stored.discovered_at and active >= setting.max_pages and IndexPage.objects.filter(
        site=site, active=False, last_seen_in_sitemap__gte=stored.discovered_at).exists())
    cap = rotation.daily_cap(setting)
    used = rotation.quota_used(setting, now)
    return {
        "enabled": is_on(site, stored), "unavailable": unavailable(site, stored),
        "pages": {"active": active, "max_pages": setting.max_pages, "capped": capped,
                  "sitemaps": _sitemap_count(site)},
        "progress": {"inspected": inspected, "pending": counts["pending"], "pct": _pct(inspected, active) or 0},
        "counts": counts, "index_pct": _pct(counts["indexed"], inspected), "states": states,
        "quota": {"limit": cap, "used": used, "left": rotation.quota_left(setting, now),
                  "day": rotation.quota_day(now).isoformat()},
        "cadence_days": _cadence(active, setting),
        "last_run": _stamp(setting.last_run), "last_error": setting.last_error,
        "discovered_at": _stamp(setting.discovered_at), "sitemap_errors": _sitemap_errors(site),
    }


def chart(site, start, end):
    days = [{"date": d.date.isoformat(), "total": d.total, "counts": d.counts}
            for d in IndexDay.objects.filter(site=site, date__gte=start, date__lte=end).order_by("date")]
    return {"range": {"start": start.isoformat(), "end": end.isoformat(), "days": (end - start).days + 1},
            "statuses": STATUSES + [PENDING], "days": days}


def _crit_q():
    return (Q(previous_status="indexed") & ~Q(status="indexed")) | (~Q(previous_status="indexed") & Q(status="indexed"))


MOVE_FIELDS = ("id", "page_id", "page__url", "inspected_at", "status", "previous_status", "coverage_state",
               "rich_results") + STATE


def _previous(items):
    ids = {m["page_id"] for m in items}
    hist = {}
    for r in (IndexInspection.objects.filter(page_id__in=ids).order_by("page_id", "inspected_at", "id")
              .values("id", "page_id", "inspected_at", "status", "coverage_state", "rich_results", *STATE)):
        hist.setdefault(r["page_id"], []).append(r)
    out = {}
    for m in items:
        prev = None
        for r in hist.get(m["page_id"], []):
            if r["id"] == m["id"]:
                break
            prev = r
        out[m["id"]] = prev
    return out


def _changes(m, prev):
    if not prev:
        return []
    out = [CHANGE_LABELS[k] for k in ("coverage_state",) + STATE if (m[k] or "") != (prev[k] or "")]
    if ((m["rich_results"] or {}).get("verdict") or "") != ((prev["rich_results"] or {}).get("verdict") or ""):
        out.append(CHANGE_LABELS["rich_results"])
    return out


def _move_rows(items):
    prev = _previous(items)
    out = []
    for m in items:
        p = prev.get(m["id"])
        before, after = m["previous_status"], m["status"]
        out.append({
            "date": _day(m["inspected_at"]), "url": m["page__url"], "label": label_of(m["page__url"]),
            "before": before, "before_label": (p and p["coverage_state"]) or LABELS.get(before, before),
            "after": after, "after_label": m["coverage_state"] or LABELS.get(after, after),
            "critical": (before == "indexed") != (after == "indexed"),
            "lost": before == "indexed" and after != "indexed", "changes": _changes(m, p),
        })
    return out


def _moves(site, start, end):
    lo, hi = _bounds(start, end)
    return (IndexInspection.objects.filter(page__site=site, inspected_at__gte=lo, inspected_at__lt=hi)
            .exclude(previous_status=""))


def movements(site, start, end, critical_only=True, page=1, per=100):
    qs = _moves(site, start, end)
    if critical_only:
        qs = qs.filter(_crit_q())
    total = qs.count()
    n_pages = max(1, ceil(total / per))
    page = max(1, min(page, n_pages))
    lo = (page - 1) * per
    items = list(qs.order_by("-inspected_at", "-id").values(*MOVE_FIELDS)[lo:lo + per])
    return {"pagination": {"page": page, "per": per, "pages": n_pages, "total": total}, "rows": _move_rows(items)}


def _left(start, end):
    lo, hi = _bounds(start, end)
    return IndexInspection.objects.filter(inspected_at__gte=lo, inspected_at__lt=hi,
                                          previous_status="indexed").exclude(status="indexed")


def left_google(site, start, end, limit=3):
    qs = _left(start, end).filter(page__site=site)
    total = qs.count()
    items = list(qs.order_by("-inspected_at", "-id").values(*MOVE_FIELDS)[:limit]) if total else []
    return {"total": total, "items": _move_rows(items)}


def left_google_by_site(site_ids, start, end):
    return dict(_left(start, end).filter(page__site_id__in=list(site_ids)).order_by()
                .values("page__site_id").annotate(n=Count("id")).values_list("page__site_id", "n"))


def history(site, url):
    page = IndexPage.objects.filter(site=site, url=url).select_related("sitemap", "latest").first()
    if page is None:
        return None
    rows = [{"from": _stamp(r.inspected_at), "to": _stamp(r.checked_at), "checks": r.checks, "status": r.status,
             "coverage_state": r.coverage_state, "verdict": r.verdict, "indexing_state": r.indexing_state,
             "robots_state": r.robots_state, "page_fetch_state": r.page_fetch_state,
             "last_crawl": _stamp(r.last_crawl), "google_canonical": r.google_canonical,
             "user_canonical": r.user_canonical, "rich_results": r.rich_results}
            for r in page.inspections.order_by("-inspected_at", "-id")]
    return {"url": page.url, "label": label_of(page.url), "first_seen": _stamp(page.first_seen),
            "sitemap": page.sitemap.url if page.sitemap else None, "active": page.active,
            "status": page.latest.status if page.latest else "pending",
            "advice": advice(page.latest.status, page.latest.coverage_state) if page.latest else None,
            "inspect_url": inspect_link(site.gsc_property, page.url), "rows": rows}


def _not_indexed_since(page_ids):
    out = {}
    for r in (IndexInspection.objects.filter(page_id__in=page_ids).order_by("page_id", "-inspected_at", "-id")
              .values("page_id", "status", "inspected_at")):
        pid = r["page_id"]
        if out.get(pid, (None, False))[1]:
            continue
        if r["status"] == "indexed":
            out[pid] = (out.get(pid, (None, False))[0], True)
        else:
            out[pid] = (r["inspected_at"], False)
    return {pid: v[0] for pid, v in out.items()}


def _why(days):
    if days <= 0:
        return "Not indexed at the latest check."
    return f"Not indexed for {days} day{'' if days == 1 else 's'}."


def action_items(site, limit=10):
    setting = get_setting(site)
    if not is_on(site, setting):
        return {"enabled": False, "total": 0, "items": []}
    qs = IndexPage.objects.filter(site=site, active=True, latest__status__in=NOT_INDEXED)
    ids = {}
    rows = []
    for r in qs.values(*FIELDS):
        ids[r["url"]] = r["id"]
        rows.append(r)
    built = Rows(site)
    items = [built.row(r) for r in rows]
    items.sort(key=lambda x: (not x["priority"], -x["impressions"], -(_ts(x["first_seen"]))))
    top = items[:limit]
    since = _not_indexed_since([ids[x["url"]] for x in top])
    today = timezone.localdate()
    out = []
    for x in top:
        when = since.get(ids[x["url"]])
        days = (today - timezone.localdate(when)).days if when else 0
        out.append({"url": x["url"], "label": x["label"], "status": x["status"],
                    "status_label": x["coverage_state"] or LABELS[x["status"]], "since": _day(when),
                    "status_title": (advice(x["status"], x["coverage_state"]) or {}).get("title"),
                    "impressions": x["impressions"], "clicks": x["clicks"], "priority": x["priority"],
                    "why": _why(days), "inspect_url": x["inspect_url"]})
    return {"enabled": True, "total": len(items), "items": out}


def _ts(stamp):
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").timestamp() if stamp else 0


def index_pct_by_site(site_ids):
    ids = list(site_ids)
    if not ids:
        return {}
    runs = dict(IndexSetting.objects.filter(site_id__in=ids, enabled=True).exclude(site__gsc_property="")
                .values_list("site_id", "last_run"))
    if not runs:
        return {}
    out = {}
    for r in (IndexPage.objects.filter(site_id__in=list(runs), active=True).values("site_id")
              .annotate(total=Count("id"), inspected=Count("latest"),
                        indexed=Count("id", filter=Q(latest__status="indexed")),
                        missing=Count("id", filter=Q(latest__status__in=NOT_INDEXED)))):
        if not r["inspected"]:
            continue
        out[r["site_id"]] = {"pct": _pct(r["indexed"], r["inspected"]), "indexed": r["indexed"],
                             "missing": r["missing"], "total": r["inspected"], "pending": r["total"] - r["inspected"],
                             "as_of": _day(runs[r["site_id"]])}
    return out


def _clip(items):
    return items[:LIST_MAX]


def weekly_digest(site, start, end):
    setting = get_setting(site)
    head = {"domain": site.domain, "name": site.name}
    if not is_on(site, setting):
        return {**head, "enabled": False}
    rows = Rows(site).all()
    counts = _counts(site)
    inspected = sum(counts.values()) - counts["pending"]
    before = IndexDay.objects.filter(site=site, date__lt=start).order_by("-date").first()
    change = counts["indexed"] - (before.counts or {}).get("indexed", 0) if before else 0
    moves = _moves(site, start, end)
    # recovered pages are not lost
    items = list(moves.filter(previous_status="indexed").exclude(status="indexed")
                 .exclude(page__latest__status="indexed").order_by("-inspected_at", "-id")
                 .values(*MOVE_FIELDS, "page__latest__status", "page__latest__coverage_state"))
    lost, seen = [], set()
    for raw, m in zip(items, _move_rows(items)):
        if m["url"] not in seen:
            seen.add(m["url"])
            now_label = raw["page__latest__coverage_state"] or LABELS.get(raw["page__latest__status"] or "", "")
            lost.append({"url": m["url"], "label": m["label"], "before": m["before_label"],
                         "after": now_label or m["after_label"], "date": m["date"]})
    gained = moves.filter(status="indexed").exclude(previous_status="indexed")
    base = _baseline(site)
    lo, hi = _bounds(start, end)
    first = IndexInspection.objects.filter(page__site=site, inspected_at__gte=lo, inspected_at__lt=hi,
                                           previous_status="", status="indexed")
    # old pages tracked late
    fresh = Q(page__sitemap_lastmod__isnull=True) | Q(page__sitemap_lastmod__gte=lo - timedelta(days=RECENT_DAYS))
    first = first.filter(fresh, page__first_seen__gt=base) if base else first.none()
    new, seen = [], set()
    still = (gained | first).filter(page__latest__status="indexed")
    for r in still.order_by("-inspected_at", "-id").values("page__url", "inspected_at"):
        if r["page__url"] not in seen:
            seen.add(r["page__url"])
            new.append({"url": r["page__url"], "label": label_of(r["page__url"]), "date": _day(r["inspected_at"])})
    risk = sorted((r for r in rows if r["at_risk"]), key=lambda r: r["last_crawl"])
    recent = sorted((r for r in rows if r["recent"]), key=lambda r: r["first_seen"], reverse=True)
    return {
        **head, "enabled": True, "index_pct": _pct(counts["indexed"], inspected), "indexed": counts["indexed"],
        "total": inspected, "indexed_change": change,
        "deindexed": _clip(lost), "deindexed_total": len(lost),
        "newly_indexed": _clip(new), "newly_indexed_total": len(new),
        "at_risk": _clip([{"url": r["url"], "label": r["label"], "last_crawl": r["last_crawl"][:10]} for r in risk]),
        "at_risk_total": len(risk),
        "recent_not_indexed": _clip([{"url": r["url"], "label": r["label"], "first_seen": r["first_seen"][:10],
                                      "coverage_state": r["coverage_state"] or LABELS[r["status"]]} for r in recent]),
        "recent_not_indexed_total": len(recent),
    }


def mcp_overview(site):
    s = summary(site)
    rows = Rows(site).all()
    risk = sorted((r for r in rows if r["at_risk"]), key=lambda r: r["last_crawl"])
    return {"enabled": s["enabled"], "total": s["pages"]["active"], "index_pct": s["index_pct"],
            "counts": s["counts"], "states": s["states"], "at_risk_total": len(risk), "at_risk": risk[:LIST_MAX],
            "last_run": s["last_run"]}


def mcp_status(site, url=None, status=None, limit=100):
    if status and status not in ("not_indexed", "pending", *IDS):
        raise ParamError("Unknown status. Use indexed, crawled, discovered, unknown, excluded, error, "
                         "not_indexed or pending.")
    rows = Rows(site).all()
    if url:
        exact = [r for r in rows if r["url"] == url]
        rows = exact or [r for r in rows if url.lower() in r["url"].lower()]
    if status:
        rows = _status_filter(rows, status)
    limit = max(1, min(int(limit or 100), 1000))
    return _sorted(rows, "status", "asc")[:limit]
