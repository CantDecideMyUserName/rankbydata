from collections import defaultdict
from datetime import timedelta

from moved.join import moves_of
from tracker.analytics import sections as S
from tracker.analytics.data import add_into
from tracker.analytics.dates import DateRange, own_days
from tracker.analytics.filters import url_path
from tracker.models import GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, OppAction

from . import common as C
from .action import _filter, row_json
from .plan import on_page, page_key

DAY = timedelta(days=1)
WEEK, LONGEST = 7, 28
# a week plus Google's delay
READY = timedelta(days=10)
STATES = ("waiting", "partial", "complete", "no_before")
CHUNK = 200


def _on_page(row):
    return on_page(row.kind, row.key)


def _key(row):
    return page_key(row.key) if _on_page(row) else row.key


def measured_days(done_on, through):
    if through is None:
        return 0
    return max(0, min(LONGEST, WEEK * ((through - done_on).days // WEEK)))


def windows(done_on, n):
    return DateRange(done_on + DAY, done_on + timedelta(days=n)), DateRange(done_on - timedelta(days=n - 1), done_on)


def _span(plans):
    return min(p["compare"].start for p in plans), max(p["range"].end for p in plans)


def _chunks(plans):
    plans = sorted(plans, key=lambda p: p["row"].done_on)
    for k in range(0, len(plans), CHUNK):
        yield plans[k:k + CHUNK]


# same sums as the chart
def _daily(site, model, col, plans):
    out, moves = defaultdict(dict), moves_of(site) if col == "page" else None
    for part in _chunks(plans):
        (lo, hi), asked = _span(part), {_key(p["row"]) for p in part}
        qs = model.objects.filter(site=site, date__gte=lo, date__lte=hi,
                                  **{f"{col}__in": moves.reach(asked) if moves else asked})
        for key, d, c, i, pos in qs.order_by().values_list(col, "date", "clicks", "impressions", "position"):
            # old pages keep their own
            for name in {key, moves.name(key)} & asked if moves else (key,):
                add_into(out[name], d, c, i, pos * i, i)
    return out


def _main_pages(site, plans):
    out, keys, name = {}, defaultdict(lambda: defaultdict(list)), moves_of(site).name
    for part in _chunks(plans):
        lo, hi = _span(part)
        qs = GscQueryPageDay.objects.filter(site=site, date__gte=lo, date__lte=hi, query__in={_key(p["row"]) for p in part})
        for q, page, d, c, i in qs.order_by().values_list("query", "page", "date", "clicks", "impressions"):
            keys[q][name(page)].append((d, c, i))
    for p in plans:
        best = None
        for page, days in keys.get(_key(p["row"]), {}).items():
            hits = [(c, i) for d, c, i in days if p["compare"].start <= d <= p["range"].end]
            size = (sum(c for c, _ in hits), sum(i for _, i in hits))
            if hits and (best is None or size > best[0] or (size == best[0] and page < best[1])):
                best = (size, page)
        out[p["row"].id] = best[1] if best else None
    return out


def _clicks(days, dates, r):
    return [None if a is None else a[0] for a in S._bucket_aggs(days, dates, [DateRange(d, d) for d in _days(r)])]


def _days(r):
    return [r.start + timedelta(days=k) for k in range(r.days)]


def _plan(row, through):
    n = measured_days(row.done_on, through)
    now, before = windows(row.done_on, n or WEEK)
    return {"row": row, "days": n, "range": now, "compare": before}


def _item(p, days, dates, first, page):
    row, n = p["row"], p["days"]
    key = _key(row) if _on_page(row) else page
    out = {**row_json(row), "query": None if _on_page(row) else row.key,
           "page": {"key": key, "label": url_path(key)} if key else None,
           "filter": _filter(row.kind, row.key), "state": "waiting", "days": n,
           "ready": (row.done_on + READY).isoformat(), "range": None, "compare": None, "before": None, "after": None,
           "change": None, "series": None}
    if not n:
        return out
    now, before = p["range"], p["compare"]
    a, b = S.metrics_of(S._sum_days(days, before.start, before.end)), S.metrics_of(S._sum_days(days, now.start, now.end))
    known = bool(a["impressions"]) and first is not None and before.start >= first
    out.update(state=("complete" if n == LONGEST else "partial") if known else "no_before", ready=None,
               range=_iso(now), compare=_iso(before), after=b,
               series={"before": _clicks(days, dates, before), "after": _clicks(days, dates, now)})
    if known:
        out.update(before=a, change={m: S.change(b[m], a[m], m) for m in S.METRICS})
    return out


def _iso(r):
    return {"start": r.start.isoformat(), "end": r.end.isoformat()}


# a page and its queries once
def _totals(items):
    known = [i for i in items if i["before"]]
    pages = {i["page"]["key"] for i in known if i["query"] is None}
    seen, before, after, n = set(), 0, 0, 0
    for i in known:
        if i["filter"] in seen or (i["query"] and i["page"] and i["page"]["key"] in pages):
            continue
        seen.add(i["filter"])
        before, after, n = before + i["before"]["clicks"], after + i["after"]["clicks"], n + 1
    return {"tasks": n, "before": before, "after": after, "change": S.change(after, before)}


def _measure(site, rows):
    first, through, _ = own_days(site)
    plans = [_plan(r, through) for r in rows]
    ready = [p for p in plans if p["days"]]
    by_page = [p for p in ready if _on_page(p["row"])]
    by_query = [p for p in ready if not _on_page(p["row"])]
    stores = {True: _daily(site, GscPageDay, "page", by_page), False: _daily(site, GscQueryDay, "query", by_query)}
    pages = _main_pages(site, by_query)
    dates = set()
    if ready:
        lo, hi = _span(ready)
        dates = set(GscSiteDay.objects.filter(site=site, date__gte=lo, date__lte=hi).values_list("date", flat=True))
    return through, [_item(p, stores[_on_page(p["row"])].get(_key(p["row"]), {}), dates, first,
                           pages.get(p["row"].id)) for p in plans]


def measure(site, rows):
    return _measure(site, rows)[1]


def results(site, kind="all", page=1, per=100):
    rows = list(OppAction.objects.filter(site=site, status="done").order_by("-done_on", "-updated", "-id"))
    kinds = dict.fromkeys(C.ACTION_KINDS, 0)
    for r in rows:
        kinds[r.kind] += 1
    through, items = _measure(site, [r for r in rows if kind in ("all", r.kind)])
    counts = {"total": len(items), **{s: sum(i["state"] == s for i in items) for s in STATES}}
    moved = [i["change"]["clicks"]["abs"] for i in items if i["change"]]
    counts.update(up=sum(m > 0 for m in moved), down=sum(m < 0 for m in moved), kinds=kinds)
    chunk, pg = C.paginate(items, page, per)
    return {"through": through.isoformat() if through else None, "params": {"kind": kind}, "counts": counts,
            "clicks": _totals(items), "pagination": pg, "items": chunk}
