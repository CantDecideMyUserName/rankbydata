from collections import defaultdict
from datetime import timedelta

from django.db.models import Sum
from django.http import QueryDict

from moved.join import moves_of
from tracker.analytics import sections as S
from tracker.analytics.context import build_context
from tracker.analytics.data import Data, add_into
from tracker.analytics.state import parse_state
from tracker.models import DismissedSuggestion, GscQueryDay, GscQueryPageDay, Keyword, KeywordGroup

from . import benchmark as B
from . import common as C
from . import rules as R
from . import words as W

MIN_SEEN = 20
CHUNK = 400
WEEK = timedelta(days=7)
# newest days say which page ranks
PAGE_DAYS = 28
LAST_POSITION = 60
# too few to know the subject
FEW = 50


def _chunks(items):
    for n in range(0, len(items), CHUNK):
        yield items[n:n + CHUNK]


def _rows(ctx, texts):
    span = Data(ctx).span_q()
    for part in _chunks(texts):
        yield from (GscQueryDay.objects.filter(site=ctx.site, query__in=part).filter(span).order_by()
                    .values_list("query", "date", "clicks", "impressions", "position"))


def _pages(site, end, texts):
    days, best, moves = [end - timedelta(days=n) for n in range(PAGE_DAYS)], {}, moves_of(site)
    for part in _chunks(texts):
        rows = (GscQueryPageDay.objects.filter(site=site, date__in=days, query__in=part).order_by()
                .values_list("query", "page").annotate(c=Sum("clicks"), i=Sum("impressions")))
        for q, page, c, i in moves.fold(rows, 1, 2):
            best[q] = max(best.get(q, (-1, -1, "")), (c, i, page))
    return {q: {"key": p, "label": C.url_path(p)} for q, (_, _, p) in best.items()}


def _best(weeks):
    seen = [S.metrics_of(a)["position"] for a in weeks.values()]
    return min((p for p in seen if p is not None), default=None)


def board(ctx):
    kws = list(Keyword.objects.filter(site=ctx.site))
    texts, cur_r, cmp_r = [k.text for k in kws], ctx.range, ctx.compare
    cur, prev, days, weeks = {}, {}, defaultdict(dict), defaultdict(dict)
    for q, d, c, i, p in _rows(ctx, texts):
        a = (c, i, p * i, i)
        if cur_r.start <= d <= cur_r.end:
            add_into(cur, q, *a)
            add_into(days[q], d, *a)
            add_into(weeks[q], (d - cur_r.start) // WEEK, *a)
        if cmp_r and cmp_r.start <= d <= cmp_r.end:
            add_into(prev, q, *a)
    pages = _pages(ctx.site, cur_r.end, texts)
    dates = Data(ctx).data_dates()
    items = []
    for k in kws:
        line = S._bucket_aggs(days[k.text], dates, ctx.buckets) if k.text in days else []
        items.append({"id": k.pk, "text": k.text, "group": k.group_id, "volume": k.volume,
                      "cur": S.metrics_of(cur.get(k.text)),
                      "prev": S.metrics_of(prev.get(k.text)) if prev else None,
                      "best": _best(weeks[k.text]), "page": pages.get(k.text),
                      "series": [S.metrics_of(a)["position"] for a in line]})
    groups = KeywordGroup.objects.filter(site=ctx.site).values("id", "name", "priority")
    return {"range": {"start": cur_r.start.isoformat(), "end": cur_r.end.isoformat()},
            "compare": {"start": cmp_r.start.isoformat(), "end": cmp_r.end.isoformat()} if cmp_r and prev else None,
            "granularity": ctx.granularity,
            "buckets": [{"start": b.start.isoformat(), "end": b.end.isoformat()} for b in ctx.buckets],
            "items": items, "groups": sorted(groups, key=lambda g: (not g["priority"], g["name"].lower())),
            "warnings": list(ctx.warnings)}


# clicks now, and a part of what its rank usually brings
def _worth(row):
    _, c, i, pos = row
    return c + min(i * (B.expected_ctr(pos) or 0) / 5, 3 * c + 2)


# a word the site often shows for, or in the page address
def _about(rules, q, page):
    if rules.total < FEW:
        return True
    ws = [w for w in W.words(q) if w not in W.STOP]
    return any(rules.common(w) for w in ws) or bool(page and W.topic(q) & {W.stem(w) for w in W.path_words(page)})


# one spelling of each search, nothing tracked or hidden
def _found(ctx, limit):
    held = Keyword.objects.filter(site=ctx.site).values_list("text", flat=True)
    hidden = DismissedSuggestion.objects.filter(site=ctx.site).values_list("query", flat=True)
    skip, rules, best = {W.same(q) for q in [*held, *hidden]}, R.rules(ctx), {}
    queries, _ = Data(ctx).keyed("query_day", ("query",))
    for q, (c, i, pw, pi) in queries.items():
        pos = pw / pi if pi else None
        if i < MIN_SEEN or pos is None or pos > LAST_POSITION:
            continue
        key = W.same(q)
        if key in skip or rules.reason(q) not in ("word", None):
            continue
        best[key] = max(best.get(key, (0, 0, "")), (i, c, q, pos))
    rows = sorted(((q, c, i, pos) for i, c, q, pos in best.values()), key=lambda r: (-_worth(r), r[0]))
    pages, out = _pages(ctx.site, ctx.range.end, [r[0] for r in rows[:2 * limit]]), []
    for q, c, i, pos in rows[:2 * limit]:
        page = pages.get(q)
        address = page["key"] if page else ""
        if _about(rules, q, address) and not rules.reason(q, None, [address] if address else []):
            out.append((q, c, i, pos, page))
    return out[:limit]


def hidden(site):
    return list(DismissedSuggestion.objects.filter(site=site).order_by("id").values_list("id", flat=True))


def suggest(ctx, limit=100):
    return {"range": {"start": ctx.range.start.isoformat(), "end": ctx.range.end.isoformat()},
            "items": [{"query": q, "clicks": c, "impressions": i, "position": round(pos, 1), "page": page}
                      for q, c, i, pos, page in _found(ctx, limit)]}


def for_site(site, limit):
    ctx = build_context(site, parse_state(QueryDict("range=3m&cmp=off")), user=None)
    return [r[:4] for r in _found(ctx, limit)] if ctx.earliest else []
