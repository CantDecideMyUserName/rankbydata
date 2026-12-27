import copy
from contextlib import contextmanager
from dataclasses import replace

from django.http import QueryDict

from tracker.api.engine import load

from .errors import StateError

SPLITS = {"google": ("queries", "pages", "countries", "devices"),
          "bing": ("queries", "pages"),
          "ga4": ("pages", "sources", "countries", "devices")}
SPLIT_METRICS = {"google": ("clicks", "impressions", "ctr", "position"),
                 "bing": ("clicks", "impressions", "ctr", "position"),
                 "ga4": ("sessions", "engaged", "eng_rate", "key_events", "revenue", "users")}
MAX_SPLIT = 500
ADDITIVE = ("clicks", "impressions", "sessions", "engaged", "key_events", "revenue", "event_count", "views")
SIDES = ("a", "b")
CAPPED = "Each filter shows its top 50,000 rows."


def _raws(qd, key):
    if hasattr(qd, "getlist"):
        return [r for r in qd.getlist(key) if r]
    v = qd.get(key) or []
    return [r for r in ([v] if isinstance(v, str) else v) if r]


def parse_sides(eng, qd):
    sides, warnings = [], []
    for key in ("f1", "f2"):
        q = QueryDict(mutable=True)
        q.setlist("f", _raws(qd, key))
        st = eng.state.parse_state(q)
        sides.append(tuple(st.filters))
        warnings += [w for w in st.warnings if w not in warnings]
    return sides[0], sides[1], warnings


def side_state(state, side):
    have = {f.raw for f in state.filters}
    return replace(state, filters=state.filters + tuple(f for f in side if f.raw not in have), compare="off")


def _round(v, metric):
    if metric in ("ctr", "eng_rate"):
        return round(v, 4)
    if metric == "position":
        return round(v, 1)
    if isinstance(v, float):
        r = round(v, 2)
        return int(r) if r == int(r) else r
    return v


def diff(a, b, metric):
    if a is None or b is None:
        return {"abs": None, "pct": None, "better": None}
    d = _round(a - b, metric)
    pct = round((a - b) / b * 100, 1) if b else None
    if not d:
        better = None
    elif metric == "position":
        better = "a" if d < 0 else "b"
    else:
        better = "a" if d > 0 else "b"
    return {"abs": d, "pct": pct, "better": better}


@contextmanager
def _blame(name, side):
    raws = {f.raw for f in side}
    try:
        yield
    except StateError as e:
        raw = getattr(e, "raw", None)
        if raw is None or raw in raws:
            e.side = name
        raise


def _contexts(eng, site, state, a, b, user):
    if not a or not b:
        raise ValueError("Pick two filters to compare.")
    out = {}
    for name, side in zip(SIDES, (a, b)):
        with _blame(name, side):
            out[name] = eng.context.build_context(site, side_state(state, side), user=user)
    return out


def _chips(ctx, side):
    raws = [f.raw for f in side]
    by = {c["f"]: c for c in ctx.filters.chips}
    return [by[r] for r in raws if r in by]


def _labels(ctxs, sides):
    return {n: ", ".join(c["label"] for c in _chips(ctxs[n], sides[n])) for n in SIDES}


def merge_lists(*lists):
    out = []
    for xs in lists:
        out += [x for x in xs or () if x not in out]
    return out


def _align(chart, buckets):
    cur = chart["series"]["cur"]
    if chart["buckets"] == buckets:
        return cur
    # match on bucket start
    at = {b["start"]: i for i, b in enumerate(chart["buckets"])}
    return {m: [vals[at[b["start"]]] if b["start"] in at else None for b in buckets] for m, vals in cur.items()}


def summary(site, source, state, a, b, user=None):
    eng = load(source)
    sides = {"a": a, "b": b}
    ctxs = _contexts(eng, site, state, a, b, user)
    charts = {}
    for name in SIDES:
        with _blame(name, sides[name]):
            charts[name] = eng.sections.chart(ctxs[name])
    ok = [n for n in SIDES if not charts[n].get("unavailable")]
    head = charts[ok[0]] if ok else charts["a"]
    buckets = head.get("buckets") or []
    totals = {n: charts[n]["totals"]["cur"] if n in ok else None for n in SIDES}
    metrics = list((totals["a"] or totals["b"] or {}).keys())
    return {
        "section": "compare", "source": source,
        "range": head["range"], "compare": None,
        "labels": _labels(ctxs, sides),
        "filters": {n: [f.raw for f in sides[n]] for n in SIDES},
        "chips": {n: _chips(ctxs[n], sides[n]) for n in SIDES},
        "live": {n: bool(charts[n].get("live")) for n in SIDES},
        "sources": {n: charts[n].get("source") for n in SIDES},
        "unavailable": {n: charts[n].get("unavailable") for n in SIDES},
        "buckets": buckets,
        "series": {n: _align(charts[n], buckets) if n in ok else None for n in SIDES},
        "totals": totals,
        "diff": {m: diff((totals["a"] or {}).get(m), (totals["b"] or {}).get(m), m) for m in metrics},
        "warnings": merge_lists(charts["a"].get("warnings"), charts["b"].get("warnings")),
    }


def _engine_run(S, ctx, section, fn):
    msgs = getattr(S, "_BREAKDOWN", None)
    if msgs is not None and section in ("countries", "devices"):
        return S._run(ctx, section, fn, msgs)
    return S._run(ctx, section, fn)


def side_rows(eng, ctx, section, metric):
    # every row, one pass
    S = eng.sections
    box = {}

    def fn(data):
        spec, entries, _, capped, _, _ = S._expand_rows(ctx, data, section, "all", metric, None, None, "")
        light = copy.copy(spec)
        light.make = lambda key: {}
        box["spec"] = spec
        box["capped"] = capped
        box["rows"] = {k: S._row(ctx, light, k, c, p, metric)["cur"] for k, c, p in entries}
        return spec.source, {}

    out = _engine_run(S, ctx, section, fn)
    return out, box


def _value(cur, metric):
    if cur is None:
        return 0 if metric in ADDITIVE else None
    return cur.get(metric)


def merge_rows(sides, metric, limit):
    va, vb = sides["a"][1], sides["b"][1]
    keys = list(va) + [k for k in vb if k not in va]
    by = "impressions" if metric == "position" else metric

    def label(k):
        return (sides["a"][0] if k in va else sides["b"][0]).label(k)

    def order(k):
        both = [c for c in (va.get(k), vb.get(k)) if c is not None]
        xs = [c[by] for c in both if c.get(by) is not None]
        best = max(xs) if xs else None
        # bigger rows first on ties
        size = max((c.get("impressions") or c.get("sessions") or 0 for c in both), default=0)
        return (best is None, -(best or 0), -size, str(label(k)).lower())

    keys.sort(key=order)
    rows = []
    for k in keys[:limit]:
        spec = sides["a"][0] if k in va else sides["b"][0]
        row = {x: v for x, v in spec.make(k).items() if x not in ("cur", "prev", "change")}
        a, b = va.get(k), vb.get(k)
        row.update({"a": a, "b": b, "diff": diff(_value(a, metric), _value(b, metric), metric)})
        rows.append(row)
    return len(keys), rows


def split(site, source, state, a, b, section, metric, limit=10, user=None):
    if section not in SPLITS[source]:
        raise ValueError(f"Unknown section {section}.")
    eng = load(source)
    limit = max(1, min(MAX_SPLIT, int(limit)))
    sides = {"a": a, "b": b}
    ctxs = _contexts(eng, site, state, a, b, user)
    outs, boxes = {}, {}
    for name in SIDES:
        with _blame(name, sides[name]):
            outs[name], boxes[name] = side_rows(eng, ctxs[name], section, metric)
    resp = {
        "section": f"compare_{section}", "source": source, "metric": metric,
        "range": outs["a"]["range"], "labels": _labels(ctxs, sides),
        "live": {n: bool(outs[n].get("live")) for n in SIDES},
        "unavailable": None,
        "warnings": merge_lists(outs["a"].get("warnings"), outs["b"].get("warnings")),
    }
    for name in SIDES:
        u = outs[name].get("unavailable")
        if u:
            resp["unavailable"] = {**u, "side": name}
            return resp
    capped = any(boxes[n].get("capped") for n in SIDES)
    total, rows = merge_rows({n: (boxes[n]["spec"], boxes[n]["rows"]) for n in SIDES}, metric, limit)
    resp.update({"total_rows": total, "capped": capped, "rows": rows})
    if capped:
        resp["warnings"].append(CAPPED)
    return resp
