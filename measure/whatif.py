from datetime import timedelta

from django.db.models import F as Col
from django.db.models import FloatField, Sum
from django.http import QueryDict

from tracker.analytics.dates import data_bounds
from tracker.analytics.opps import benchmark as B
from tracker.analytics.opps import ctr as R
from tracker.api.common import BadInput
from tracker.api.opps import report_data
from tracker.models import GscQueryDay

DAYS = 28
CHUNK = 400
# impressions the usual rate counts for
LEAN = 500
OWN = 200
# same report as Opportunities, Low CTR
ASK = {"pmin": 1, "pmax": B.MAX_POSITION, "mi": 10, "per": 1}


def rates(user, site):
    found = report_data(user, site, QueryDict("range=3m&cmp=off"), "ctr", R.ctr_report, dict(ASK))
    return curve(found.get("curve") or [])


# never better further down
def curve(points):
    seen = {p["position"]: (p["clicks"], p["impressions"]) for p in points}
    usual = sum(seen.get(n, (0, 0))[1] * r for n, r in B.CTR.items())
    own = sum(c for c, _ in seen.values()) / usual if usual else 1
    blocks = []
    for n in range(1, B.MAX_POSITION + 1):
        c, i = seen.get(n, (0, 0))
        blocks.append([c + LEAN * own * B.CTR[n], i + LEAN, 1])
        while len(blocks) > 1 and blocks[-1][0] / blocks[-1][1] > blocks[-2][0] / blocks[-2][1]:
            c2, i2, k = blocks.pop()
            blocks[-1] = [blocks[-1][0] + c2, blocks[-1][1] + i2, blocks[-1][2] + k]
    out = [c / i for c, i, k in blocks for _ in range(k)]
    return {n: {"rate": round(out[n - 1], 5), "impressions": seen.get(n, (0, 0))[1],
                "own": seen.get(n, (0, 0))[1] >= OWN} for n in range(1, B.MAX_POSITION + 1)}


def _at(table, position):
    n = min(B.MAX_POSITION, max(1, position))
    a, b = int(n), min(B.MAX_POSITION, int(n) + 1)
    return table[a]["rate"] + (table[b]["rate"] - table[a]["rate"]) * (n - a)


def _numbers(site, texts):
    _, through = data_bounds(site)
    first, out = through - timedelta(days=DAYS - 1), {}
    for n in range(0, len(texts), CHUNK):
        rows = (GscQueryDay.objects.filter(site=site, date__gte=first, date__lte=through, query__in=texts[n:n + CHUNK])
                .order_by().values_list("query")
                .annotate(c=Sum("clicks"), i=Sum("impressions"),
                          w=Sum(Col("position") * Col("impressions"), output_field=FloatField())))
        out.update({q: (c, i, w / i) for q, c, i, w in rows if i})
    return out, first, through


# often seen, still below the top
def example(site):
    _, through = data_bounds(site)
    rows = (GscQueryDay.objects.filter(site=site, date__gte=through - timedelta(days=DAYS - 1), date__lte=through)
            .order_by().values_list("query")
            .annotate(c=Sum("clicks"), i=Sum("impressions"),
                      w=Sum(Col("position") * Col("impressions"), output_field=FloatField()))
            .order_by("-i", "query")[:50])
    rows = [(q, w / i) for q, _, i, w in rows if i]
    return next((q for q, p in rows if 3 < p <= B.MAX_POSITION), rows[0][0] if rows else None)


def move(user, site, texts, to):
    if not 1 <= to <= 10:
        raise BadInput("Pick a position from 1 to 10.")
    seen, first, through = _numbers(site, texts)
    table, rows = rates(user, site), []
    for q in texts:
        if q not in seen:
            continue
        c, i, p = seen[q]
        up = p > to
        more = i * max(0, _at(table, to) - _at(table, p)) if up else 0
        rows.append({"query": q, "clicks": c, "impressions": i, "position": round(p, 1), "up": up,
                     "likely": min(max(c, i), round(c + more))})
    rows.sort(key=lambda r: (r["clicks"] - r["likely"], -r["impressions"], r["query"]))
    return {"ok": True, "to": to, "days": DAYS, "start": first.isoformat(), "end": through.isoformat(),
            "clicks": sum(r["clicks"] for r in rows), "likely": sum(r["likely"] for r in rows),
            "moved": sum(r["up"] for r in rows), "there": sum(not r["up"] for r in rows),
            "unseen": len(texts) - len(rows), "rows": rows[:50], "total_rows": len(rows),
            "rates": [{"position": n, **v} for n, v in table.items()]}
