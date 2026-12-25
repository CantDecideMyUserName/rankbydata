from collections import Counter, defaultdict
from datetime import timedelta

from django.db.models import Max, Min, Sum

from tracker.analytics.dates import DateRange, preset_range
from tracker.api.common import BadInput

from .catalogue import BY_ID, COMPANIES, PURPOSES
from .engine import KEEP_PAGES, today
from .models import FAKE, REAL, SOURCES, BotDay, BotPage

DAY = timedelta(days=1)
RANGES = ("7d", "28d", "3m", "6m", "12m", "16m")
SHOWN = 200
# not read by people
NOT_PAGES = (".txt", ".xml", ".xml.gz")


def answer(status):
    # 499: the bot left first
    if status < 200 or status >= 499:
        return "failed"
    if status < 300 or status == 304:
        return "ok"
    if status < 400:
        return "moved"
    if status in (404, 410):
        return "gone"
    return "refused"


def _range(params, through):
    start, end = params.get("start"), params.get("end")
    if start and end:
        a, b = sorted((start, end))
        b = min(b, through)
        return DateRange(min(a, b), b)
    name = params.get("range") or "28d"
    if name not in RANGES:
        raise BadInput(f"range must be one of {', '.join(RANGES)}.")
    return preset_range(name, through)


def _sources(site):
    # newest numbers first
    last = dict(BotDay.objects.filter(site=site).values_list("source").annotate(d=Max("date")))
    return [{"id": k, "name": n} for k, n in SOURCES if k in last], max(last, key=lambda k: (last[k], k == SOURCES[0][0]), default=None)


def _counts(rows):
    out = {"visits": 0, "fakes": 0, "bots": set(), **dict.fromkeys(("ok", "moved", "gone", "refused", "failed"), 0)}
    for bot, proof, status, n in rows:
        if proof == FAKE:
            out["fakes"] += n
            continue
        out["visits"] += n
        out["bots"].add(bot)
        out[answer(status)] += n
    out["bots"] = len(out["bots"])
    return out


def _buckets(rng):
    # weeks when days get too thin
    step = 7 if rng.days > 100 else 1
    out, start = [], rng.start
    while start <= rng.end:
        out.append((start, min(rng.end, start + (step - 1) * DAY)))
        start += step * DAY
    return out, step


def _pages(site, source, rng, bot=None):
    pages, wrong, read = defaultdict(lambda: [0, Counter()]), defaultdict(Counter), defaultdict(set)
    found = BotPage.objects.filter(site=site, source=source, date__range=(rng.start, rng.end)).exclude(proof=FAKE)
    if bot:
        found = found.filter(bot=bot)
    for path, name, status, n in found.order_by().values_list("path", "bot", "status").annotate(n=Sum("visits")):
        if name not in BY_ID:
            continue
        if answer(status) in ("gone", "refused", "failed"):
            wrong[path, status][name] += n
        elif not path.lower().endswith(NOT_PAGES):
            pages[path][0] += n
            pages[path][1][name] += n
            read[name].add(path)
    top = sorted(pages.items(), key=lambda p: (-p[1][0], p[0]))
    bad = sorted(((p, s, sum(b.values()), b) for (p, s), b in wrong.items()), key=lambda r: (-r[2], r[0], r[1]))
    oldest = today() - (KEEP_PAGES - 1) * DAY
    return {
        "pages": {"total": len(top), "rows": [{"path": p, "visits": n, "bots": dict(b)} for p, (n, b) in top[:SHOWN]]},
        "wrong": {"total": len(bad), "rows": [{"path": p, "status": s, "kind": answer(s), "visits": n, "bots": dict(b)}
                                              for p, s, n, b in bad[:SHOWN]]},
        "pages_from": oldest.isoformat() if rng.start < oldest else None,
    }, {k: len(v) for k, v in read.items()}


def build(site, params):
    sources, best = _sources(site)
    source = params.get("source") if params.get("source") in [s["id"] for s in sources] else best
    if not source:
        return {"sources": [], "source": None, "total": None}
    base = BotDay.objects.filter(site=site, source=source)
    span = base.aggregate(a=Min("date"), b=Max("date"))
    rng = _range(params, span["b"])
    if params.get("bot"):
        if params["bot"] not in BY_ID:
            raise BadInput("This bot is not in the list.")
        return _pages(site, source, rng, params["bot"])[0]
    before = DateRange(rng.start - rng.days * DAY, rng.start - DAY)
    # no empty days in front
    rng = DateRange(min(max(rng.start, span["a"]), rng.end), rng.end)
    rows = list(base.filter(date__range=(rng.start, rng.end)).values_list("date", "bot", "proof", "status", "visits"))
    # only days that were counted
    old = list(base.filter(date__range=(before.start, before.end)).values_list("bot", "proof", "status", "visits")) \
        if span["a"] <= before.start else None
    buckets, step = _buckets(rng)
    was = Counter()
    for bot, proof, _, n in old or ():
        was[bot] += n if proof != FAKE else 0
    pages, read = _pages(site, source, rng)

    bots, fakes = {}, Counter()
    for date, bot, proof, status, n in rows:
        known = BY_ID.get(bot)
        if known is None:
            continue
        if proof == FAKE:
            fakes[bot] += n
            continue
        b = bots.setdefault(bot, {"id": bot, "name": known.name, "company": known.company, "purpose": known.purpose, "visits": 0,
                                  "real": 0, "last": "", "series": [0] * len(buckets), "codes": Counter(),
                                  "before": was[bot] if old is not None else None, "pages": read.get(bot, 0)})
        b["visits"] += n
        b["real"] += n if proof == REAL else 0
        b["last"] = max(b["last"], date.isoformat())
        b["series"][(date - rng.start).days // step] += n
        b["codes"][status] += n
    return {
        "sources": sources, "source": source, "range": {"start": rng.start.isoformat(), "end": rng.end.isoformat()},
        "first": span["a"].isoformat(), "last": span["b"].isoformat(), "step": step,
        "buckets": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in buckets],
        "purposes": {k: {"name": n, "text": t} for k, (n, t) in PURPOSES.items()}, "companies": COMPANIES,
        "total": _counts(r[1:] for r in rows), "before": _counts(old) if old is not None else None,
        "bots": sorted(bots.values(), key=lambda b: (-b["visits"], b["name"])),
        "fakes": [{"id": b, "name": BY_ID[b].name, "company": BY_ID[b].company, "visits": n} for b, n in fakes.most_common() if b in BY_ID],
        **pages}
