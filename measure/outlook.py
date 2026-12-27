from datetime import timedelta

from django.db.models import Sum

from moved.join import moves_of
from tracker.analytics.dates import add_months, data_bounds, month_end
from tracker.analytics.filters import compile_rules, quiet, url_path
from tracker.analytics.membership import cached_pred, field_rules
from tracker.analytics.rx import SlowRegex
from tracker.api.common import BadInput
from tracker.models import GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay

from . import forecast as F

AHEAD = (3, 6, 12)
METRICS = ("clicks", "impressions")
DAY = timedelta(days=1)
CHUNK, MANY = 400, 4000
CHECK_DAYS = 90
# high is this times low
TOO_WIDE = 8


def missing(text):
    return BadInput(text, code="not_found", status=404)


def _add(days, rows, first):
    for d, c, i in rows:
        k = (d - first).days
        if 0 <= k < len(days["clicks"]):
            days["clicks"][k] += c or 0
            days["impressions"][k] += i or 0


def _members(site, field, rules, pred, through):
    model = {"query": GscQueryDay, "page": GscPageDay}[field]
    test = quiet(cached_pred(site, field, field_rules(rules, field), pred, through))
    if field == "page" and (moves := moves_of(site)):
        mine, test = test, lambda page: mine(moves.name(page))
    return [k for k in model.objects.filter(site=site).values_list(field, flat=True).distinct() if test(k)], test


def _ruled(site, item, first, through, days):
    query, page = compile_rules(item.rules)
    if query is None and page is None:
        return
    span = {"site": site, "date__gte": first, "date__lte": through}
    if query and page:
        asks = _members(site, "query", item.rules, query, through)[1]
        lands = _members(site, "page", item.rules, page, through)[1]
        rows = GscQueryPageDay.objects.filter(**span).values_list("date", "clicks", "impressions", "query", "page")
        _add(days, (r[:3] for r in rows.iterator() if asks(r[3]) and lands(r[4])), first)
        return
    field, model = ("query", GscQueryDay) if query else ("page", GscPageDay)
    names, test = _members(site, field, item.rules, query or page, through)
    if len(names) > MANY:
        rows = model.objects.filter(**span).values_list("date", "clicks", "impressions", field)
        return _add(days, (r[:3] for r in rows.iterator() if test(r[3])), first)
    for n in range(0, len(names), CHUNK):
        rows = model.objects.filter(**span, **{f"{field}__in": names[n:n + CHUNK]}).order_by()
        _add(days, rows.values_list("date").annotate(Sum("clicks"), Sum("impressions")), first)


def target(site, of):
    kind, _, value = of.partition(":")
    if not of:
        return {"kind": "site", "label": "Whole site"}, None
    if kind in ("topic", "section"):
        rows = site.clusters if kind == "topic" else site.content_groups
        item = rows.filter(pk=int(value)).first() if value.isdecimal() and len(value) < 19 else None
        if item is None:
            raise missing("This topic or section is gone. Pick another one.")
        return {"kind": kind, "id": item.pk, "label": item.name}, item
    if kind == "page" and value:
        if not GscPageDay.objects.filter(site=site, page__in=moves_of(site).reach([value])).exists():
            raise missing("Google has no numbers for this page.")
        return {"kind": "page", "label": url_path(value), "url": value}, value
    raise BadInput("Pick the whole site, a topic, a section or a page.")


def series(site, what, item, first, through):
    days = {m: [0] * ((through - first).days + 1) for m in METRICS}
    span = {"site": site, "date__gte": first, "date__lte": through}
    if what["kind"] in ("topic", "section"):
        try:
            _ruled(site, item, first, through, days)
        except SlowRegex:
            raise BadInput("The rules of this one are too slow. Make them simpler in Topics.") from None
        return days
    if item is None:
        rows = GscSiteDay.objects.filter(**span)
    else:
        rows = GscPageDay.objects.filter(**span, page__in=moves_of(site).reach([item]))
    _add(days, rows.values_list("date", "clicks", "impressions"), first)
    return days


def _sum(values, first, a, b):
    lo, hi = (a - first).days, (b - first).days + 1
    return sum(values[lo:hi]) if 0 <= lo and hi <= len(values) else None


def _parts(made, first, a, b):
    return {k: round(_sum(made[k], first, a, b)) for k in ("line", "low", "high")}


def _months(start, end):
    out = []
    while start <= end:
        out.append((start, min(month_end(start), end)))
        start = out[-1][1] + DAY
    return out


def _wide(made):
    return sum(made["high"]) > TOO_WIDE * max(1, sum(made["low"]))


def one(first, values, through, days, end, whole):
    began, known = F.trimmed(first, values)
    out = {"days": len(known), "since": began.isoformat() if known else None, "why": F.refuse(known, days)}
    if out["why"] == "horizon":
        out["opens"] = (through + timedelta(days=days - len(known))).isoformat()
    if out["why"] == "short":
        out["opens"] = (through + timedelta(days=max(days, F.MIN_DAYS) - len(known))).isoformat()
    if out["why"]:
        return out, None
    made = F.forecast(began, known, days, whole)
    if _wide(made):
        return {**out, "why": "uneven"}, None
    out.update(yearly=made["yearly"], **{k: round(sum(made[k])) for k in ("line", "low", "high")})
    out["before"] = sum(values[-days:]) if len(known) >= days else None
    tried = F.check(first, values, CHECK_DAYS, whole)
    if tried:
        tried["from"] = (through - timedelta(days=CHECK_DAYS - 1)).isoformat()
        tried["guesses"] = {k: {**g, "total": round(g["total"])} for k, g in tried["guesses"].items()}
    out["check"] = tried
    return out, made


def outlook(site, of, ahead):
    what, item = target(site, of)
    first, through = data_bounds(site)
    if first is None:
        return {"ok": True, "of": what, "ahead": ahead, "through": None}
    end = add_months(through, ahead)
    days, ahead_from = (end - through).days, through + DAY
    values = series(site, what, item, first, through)
    out = {"ok": True, "of": what, "ahead": ahead, "through": through.isoformat(), "days": days,
           "end": end.isoformat(), "metrics": {}}
    made = {}
    for m in METRICS:
        out["metrics"][m], made[m] = one(first, values[m], through, days, end, what["kind"] == "site")
    if not any(made.values()):
        return out
    weeks = min(len(values["clicks"]) // 7, max(13, days // 7))
    starts = [through - timedelta(days=7 * k - 1) for k in range(weeks, 0, -1)]
    out["past"] = [{"start": s.isoformat(), "end": (s + 6 * DAY).isoformat(),
                    **{m: _sum(values[m], first, s, s + 6 * DAY) for m in METRICS}} for s in starts]
    out["next"] = [{"start": s.isoformat(), "end": (s + 6 * DAY).isoformat(),
                    **{m: _parts(made[m], ahead_from, s, s + 6 * DAY) for m in METRICS if made[m]}}
                   for s in (ahead_from + timedelta(days=7 * k) for k in range(days // 7))]
    out["months"] = [{"start": a.isoformat(), "end": b.isoformat(),
                      "last_year": {m: _year_ago(values[m], first, a, b) for m in METRICS},
                      **{m: _parts(made[m], ahead_from, a, b) for m in METRICS if made[m]}}
                     for a, b in _months(ahead_from, end)]
    return out


def _year_ago(values, first, a, b):
    whole = b == month_end(b)
    a, b = add_months(a, -12), add_months(b, -12)
    return _sum(values, first, a, month_end(b) if whole else b)


