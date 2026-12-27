import hashlib
import json
import logging
from dataclasses import replace
from datetime import timedelta

from django.db.models import F, OuterRef, Subquery

from moved.join import moves_of, versions
from tracker.analytics.context import build_context
from tracker.analytics.data import Data
from tracker.analytics.dates import google_days, last_ended, own_days
from tracker.analytics.filters import CompiledFilters, memo, pages_of
from tracker.analytics.sections import _compiled
from tracker.analytics.state import ViewState
from tracker.models import ContentGroup, GscQueryPageDay, GscSiteDay, Site, SyncRun

from . import formula
from .models import SiteScore

log = logging.getLogger(__name__)
KEEP = timedelta(days=90)
MONTH = timedelta(days=28)
DAY = timedelta(days=1)
# no clicks for this long
SILENT = timedelta(days=10)
OFF = "Google Search Console is not connected."
EMPTY = "No Google data yet."
LATER = "Counted after the next sync."
NO_STAR = "Not set"
NAMES = {"year": "Last 12 months", "quarter": "Last 3 months", "month": "Last 28 days", "week": "Last 7 days"}
MONTHS = {"year": 15, "quarter": 4}


# synced fine, but nothing came
def last_day(site, through):
    run = SyncRun.objects.filter(site=site, source="gsc", dataset="", ok=True, finished__isnull=False).first()
    ended = last_ended(run.started) if run else through
    return ended - 2 * DAY if ended - through >= SILENT else through


def span(first, last):
    return [first + DAY * i for i in range((last - first).days + 1)]


def groups_of(site_ids):
    out = {}
    rows = ContentGroup.objects.filter(site__in=site_ids, priority=True).order_by("pk")
    for g in rows:
        out.setdefault(g.site_id, []).append(g)
    return out


def digest(groups, moved=""):
    if not groups:
        return ""
    said = [[g.pk, g.rules] for g in groups] + ([moved] if moved else [])
    return hashlib.sha1(json.dumps(said, sort_keys=True).encode()).hexdigest()


def rules_of(site_ids):
    groups = groups_of(site_ids)
    moved = versions(groups) if groups else {}
    return {pk: digest(found, moved.get(pk, "")) for pk, found in groups.items()}


# clicks of starred pages by day
def starred_days(site, groups, first, last):
    state = ViewState(range_id="custom", start=first, end=last, compare="off")
    ctx = build_context(site, state, compile=lambda *a: CompiledFilters())
    rules = [(qp, pp) for _, qp, pp in _compiled(ctx, groups, [], "Section")]
    by_page, by_query = [pp for qp, pp in rules if qp is None], [r for r in rules if r[0] is not None]
    pages, name = set(), moves_of(site).name
    if by_query:
        recent = GscQueryPageDay.objects.filter(site=site, date__gt=last - KEEP, date__lte=last)
        pages = pages_of(recent, by_query, name)
    test = memo(lambda p: name(p) in pages or any(pp(p) for pp in by_page))
    data, out = Data(replace(ctx, filters=CompiledFilters(page=test), memo={})), {}
    for day, _, clicks, *_ in data.stream("page_day"):
        out[day] = out.get(day, 0) + clicks
    return out


# the last day, and what any day scored
def measure(site):
    first, through, _ = own_days(site)
    if not first or not site.gsc_property:
        return None
    day = last_day(site, through)
    first = max(first, day - MONTH - DAY * (formula.LOOK_BACK - 1))
    clicks = dict(GscSiteDay.objects.filter(site=site, date__gte=first, date__lte=day).values_list("date", "clicks"))
    groups = groups_of([site.pk]).get(site.pk, [])
    rules, starred = digest(groups, moves_of(site).version), {}
    if groups and first <= through:
        starred = starred_days(site, groups, first, through)

    def upto(end):
        days = span(first, end)
        missing = [d not in clicks for d in days]
        mine = formula.judge([clicks.get(d, 0) for d in days], missing, first.weekday())
        theirs = (formula.judge([starred.get(d, 0) for d in days], missing, first.weekday()) if groups
                  else formula.Result(reason=NO_STAR))
        return {"now": mine.score, "trend": mine.trend, "reason": mine.reason,
                "parts": {"lengths": mine.lengths, "seasonal": mine.seasonal, "evened": mine.evened},
                "starred": theirs.score, "starred_trend": theirs.trend, "starred_reason": theirs.reason,
                "rules": rules, "version": formula.VERSION}

    return first, day, upto


def count(site):
    found = measure(site)
    # removed meanwhile, files remain
    if found is None or not Site.objects.filter(pk=site.pk).exists():
        return None
    first, day, upto = found
    row, _ = SiteScore.objects.update_or_create(site=site, day=day, defaults=upto(day))
    # last month, to compare with
    old = day - MONTH
    if old > first and not SiteScore.objects.filter(site=site, day=old, version=formula.VERSION).exists():
        SiteScore.objects.update_or_create(site=site, day=old, defaults=upto(old))
    SiteScore.objects.filter(site=site, day__lt=day - KEEP).delete()
    # data removed or read again
    SiteScore.objects.filter(site=site, day__gt=day).delete()
    return row


# a sync never stops here
def count_safely(site, say=log.warning):
    try:
        return count(site)
    except Exception as e:
        log.exception("score of site %s", site.pk)
        say(f"{site.domain}: score not counted, {type(e).__name__}")
        return None


def newest(site_ids):
    last = SiteScore.objects.filter(site=OuterRef("site")).order_by("-day").values("day")[:1]
    rows = SiteScore.objects.filter(site__in=site_ids).annotate(last=Subquery(last))
    out = {r.site_id: r for r in rows.filter(day=F("last"))}
    old = SiteScore.objects.filter(site__in=out, day__in={r.day - MONTH for r in out.values()})
    old = {x[:3]: x[3] for x in old.values_list("site", "day", "version", "now")}
    for r in out.values():
        r.before = old.get((r.site_id, r.day - MONTH, r.version))
    return out


def short(site, row, rules, has_data):
    if row is None:
        why = OFF if not site.gsc_property else LATER if has_data else EMPTY
        return {"now": None, "starred": None, "trend": None, "reason": why, "before": None, "day": None}
    return {"now": row.now, "starred": row.starred if row.rules == rules else None, "trend": row.trend or None,
            "reason": row.reason, "before": row.before, "day": row.day.isoformat()}


# one short answer per site
def for_sites(sites, has_data=None):
    ids = [s.pk for s in sites]
    rows = newest(ids)
    rules = rules_of(rows)
    if has_data is None:
        has_data = google_days([i for i in ids if i not in rows])
    return {s.pk: short(s, rows.get(s.pk), rules.get(s.pk, ""), s.pk in has_data) for s in sites}


def lengths(row):
    out = []
    for key, name in NAMES.items():
        got = row.parts.get("lengths", {}).get(key)
        out.append({"key": key, "name": name, **(
            {"percent": round(100 * got["share"]), "clicks": got["clicks"], "best": got["best"], "note": ""} if got
            else {"percent": None, "clicks": None, "best": None, "note": f"After {MONTHS.get(key, 2)} months of data"})})
    return out


def full(site, row, rules):
    out = short(site, row, rules, row is None and bool(own_days(site)[0]))
    fresh = row is not None and row.rules == rules
    out["starred"] = {"now": out["starred"], "trend": (row.starred_trend or None) if fresh else None,
                      "reason": row.starred_reason if fresh else LATER if rules else NO_STAR}
    scored = row is not None and row.now is not None
    out["lengths"] = lengths(row) if scored else []
    out["same_weeks_last_year"] = scored and row.parts.get("seasonal", False)
    out["days_evened_out"] = row.parts.get("evened", 0) if scored else 0
    return out


# counts when needed, saves nothing
def for_site(site):
    rules = rules_of([site.pk]).get(site.pk, "")
    row = newest([site.pk]).get(site.pk)
    if row is None or row.rules != rules or row.version != formula.VERSION:
        found = measure(site)
        if found:
            first, day, upto = found
            row = SiteScore(site=site, day=day, **upto(day))
            row.before = upto(day - MONTH)["now"] if day - MONTH > first else None
    return full(site, row, rules)
