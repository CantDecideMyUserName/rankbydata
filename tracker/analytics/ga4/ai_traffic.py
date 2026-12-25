from collections import defaultdict
from datetime import timedelta

from django.db.models import Max

from tracker.analytics.dates import DateRange
from tracker.analytics.filters import priority_page_predicate
from tracker.models import Ga4EventDay, Ga4SourceDay

from . import sections as ga4
from .data import GA4_EVENTS, GA4_MAIN, Unavailable, merge_into
from .filters import AI_RE, g_and, gf, is_ai, page_url

AI_ONLY = gf("sessionSource", "PARTIAL_REGEXP", "(?i)" + AI_RE)
CHANNEL = "AI Assistant"
LOOK_BACK = timedelta(days=365)
MAX_PAGES = 500
METRICS = ("sessions", "engaged", "eng_rate", "key_events", "revenue")


def _metrics(agg):
    m = ga4.metrics_of("main", agg)
    return {k: m[k] for k in METRICS}


def _last_visit(site):
    names = [s for s in Ga4SourceDay.objects.filter(site=site).values_list("source", flat=True).distinct() if is_ai(s)]
    last = Ga4SourceDay.objects.filter(site=site, source__in=names, sessions__gt=0).aggregate(d=Max("date"))["d"]
    return last.isoformat() if last else None


def overview(ctx):
    def fn(data):
        src, outs = ga4._ai_days(ctx, data)
        # overlapping periods hold equal days
        by_who, every = defaultdict(dict), {}
        for rows in outs:
            for (d, who), agg in rows.items():
                by_who[who][d] = agg
        for days in by_who.values():
            for d, agg in days.items():
                merge_into(every, d, agg)
        dates = data.data_dates() | set(every)
        ai = {}
        for who, days in by_who.items():
            if who:
                for d, agg in days.items():
                    merge_into(ai, d, agg)
        prev_buckets = [DateRange(b.start, b.end) if b else None for b in ctx.prev_buckets or []]

        def numbers(days):
            out = {"cur": _metrics(ga4._sum(days, dates, ctx.range)), "prev": None}
            if ctx.compare is not None:
                out["prev"] = _metrics(ga4._sum(days, dates, ctx.compare))
            return out

        def series(days, buckets):
            rows = [ga4._sum(days, dates, b) for b in buckets]
            got = [_metrics(a) if a is not None else {} for a in rows]
            return {m: [g.get(m) for g in got] for m in METRICS}

        rows = []
        for who, label, _ in ga4.ASSISTANTS:
            days = by_who.get(who, {})
            row = {"id": who, "label": label, **numbers(days)}
            if row["cur"]["sessions"] or (row["prev"] or {}).get("sessions"):
                row["series"] = series(days, ctx.buckets)
                row["before"] = series(days, prev_buckets) if ctx.compare is not None else None
                rows.append(row)
        rows.sort(key=lambda r: (r["id"] == "other", -r["cur"]["sessions"], -(r["prev"] or {}).get("sessions", 0)))
        total, everyone = numbers(ai), numbers(every)

        def share(k):
            part, whole = total[k], everyone[k]
            return round(part["sessions"] / whole["sessions"], 4) if whole and whole["sessions"] else None

        return src, {
            "rows": rows, "total": total, "share": {"cur": share("cur"), "prev": share("prev")},
            "buckets": ga4._buckets(ctx),
            "prev_buckets": ga4._prev_buckets(ctx) if ctx.compare is not None else None,
            "series": {"cur": series(ai, ctx.buckets),
                       "prev": series(ai, prev_buckets) if ctx.compare is not None else None},
            "last": None if total["cur"]["sessions"] else _last_visit(ctx.site),
        }

    return ga4._run(ctx, "ai-traffic", fn)


def _page_periods(ctx, data):
    periods = data.periods()
    start = ctx.range.start - LOOK_BACK
    if ctx.earliest:
        start = max(start, ctx.earliest)
    end = ctx.range.start - ga4.ONE_DAY
    return periods + [DateRange(start, end)] if start <= end else periods


def _stored_pages(data, periods):
    # needs the page and channel columns
    if not data.stored_ok("page_day"):
        return None
    try:
        outs = data.scan("page_day", lambda f, d: f["page"] if f["channel"] == CHANNEL else None, periods)
    except Unavailable:
        return None
    return [{(p, ""): agg for p, agg in rows.items()} for rows in outs]


def pages(ctx):
    def fn(data):
        periods = _page_periods(ctx, data)
        gone, src = None, "live"
        try:
            outs = data.live(["page", "source"], GA4_MAIN,
                             lambda f, d: (f["page"], ga4.assistant(f["source"]) or "other"), extra=AI_ONLY,
                             periods=periods)
        except Unavailable as e:
            outs, src = _stored_pages(data, periods), "page_day"
            if outs is None:
                raise
            gone = {"code": e.code, "message": e.message or ga4.MESSAGES.get(e.code, e.code)}
        compared = ctx.compare is not None
        asked = 2 if compared else 1
        cur, prev = outs[0], outs[1] if compared else {}
        seen = {p for (p, _), a in outs[asked].items() if a[0]} if len(outs) > asked else None
        totals, before, who = {}, {}, defaultdict(dict)
        for store, rows in ((totals, cur), (before, prev)):
            for (p, w), agg in rows.items():
                merge_into(store, p, agg)
        for (p, w), agg in cur.items():
            if w and agg[0]:
                who[p][w] = {"cur": _metrics(agg), "prev": _metrics(prev.get((p, w))) if compared else None}
        for (p, w), agg in prev.items():
            if w and agg[0] and w not in who[p]:
                who[p][w] = {"cur": _metrics(None), "prev": _metrics(agg)}
        order = sorted(set(totals) | set(before),
                       key=lambda p: (-(totals.get(p) or [0])[0], -(before.get(p) or [0])[0], p))
        rows, starred = [], priority_page_predicate(ctx.site, ctx.range)
        for p in order:
            now, url = _metrics(totals.get(p)), page_url(ctx.site.domain, p)
            rows.append({
                "key": p, "label": ga4.page_label(p), "url": url, "filter": ga4.page_filter(p),
                "cur": now, "prev": _metrics(before.get(p)) if compared else None, "who": who[p],
                "priority": bool(url and starred(url)),
                "new": seen is not None and p.startswith("/") and p not in seen and now["sessions"] > 0,
            })
        return src, {"rows": rows[:MAX_PAGES], "total_rows": len(rows), "new_rows": sum(r["new"] for r in rows),
                     "since": periods[-1].start.isoformat() if seen is not None else None,
                     "by_assistant": gone is None, "unavailable": gone}

    return ga4._run(ctx, "ai-traffic-pages", fn)


def events(ctx):
    def fn(data):
        data.need_connected()
        known = Ga4EventDay.objects.filter(site=ctx.site, is_key_event=True).exists()
        out = {"has_key_events": known, "rows": []}
        if data.stored_ok("source_day"):
            _, days = ga4._ai_days(ctx, data)
            if not any(agg[2] for rows in days for (_, who), agg in rows.items() if who):
                return "source_day", out
        outs = data.live(["event", "source"], GA4_EVENTS,
                         lambda f, d: (f["event"], ga4.assistant(f["source"]) or "other"),
                         extra=g_and([AI_ONLY, ga4.KEY_ONLY]))
        folded, who = [], defaultdict(dict)
        for n, rows in enumerate(outs):
            store = defaultdict(int)
            for (name, w), agg in rows.items():
                store[name] += int(round(agg[0] or 0))
                if n == 0 and agg[0]:
                    who[name][w] = int(round(agg[0]))
            folded.append(store)
        compared = ctx.compare is not None
        for name in sorted(set().union(*folded), key=lambda k: (-folded[0].get(k, 0), k)):
            out["rows"].append({"key": name, "label": name, "cur": folded[0].get(name, 0),
                                "prev": folded[1].get(name, 0) if compared else None, "who": who[name]})
        return "live", out

    return ga4._run(ctx, "ai-traffic-events", fn)
