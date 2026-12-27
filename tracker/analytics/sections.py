import math
import re
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from urllib.parse import quote_plus

from django.db.models import Count, Q, Sum

from aisearch.sync import TYPES as AI_TYPES
from moved.join import moves_of
from tracker.models import (
    ContentGroup, GscCountryDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, GscTypeSiteDay, Keyword,
    SavedFilter, Site, TopicCluster,
)

from .context import comparable
from .countries import COUNTRIES, DEVICE_LABELS, country_info, device_label
from .data import MAX_ROWS, Data, Unavailable, add_into, among, live_client
from .dates import (
    PRESETS, comparison_range, data_bounds, default_granularity, preset_label, preset_range, resolve_range,
    unfinished_day,
)
from .errors import StateError
from .filters import (
    brand_key, brand_predicate, compile_rules, memo, priority_page_predicate, url_path, validate_rules,
)
from .membership import cached_pred, field_rules
from .rx import SlowRegex, check
from .sources import UNAVAILABLE, choose_source, unavailable_code
from .state import METRICS, state_to_query

EXPAND_SECTIONS = ("clusters", "groups", "queries", "pages", "countries", "devices",
                   "new_queries", "new_pages", "tracked")
EXPORT_SECTIONS = EXPAND_SECTIONS + ("chart", "branded", "counting")
TABS = ("all", "growing", "decaying")
SORTS = ("label", "clicks", "impressions", "ctr", "position", "change")
COLUMNS = ["label", "clicks", "impressions", "ctr", "position", "change"]
NO_COMPARISON = "This report is only available when a comparison period is selected."
SEARCH_TYPE_LABELS = {"web": "Web", "ai": "AI answers", "ai_disc": "AI in Discover", "discover": "Discover", "news": "News",
                      "image": "Image", "video": "Video"}
COUNT_BUCKETS = ("total", "1-3", "4-10", "11-20", "21+")
PREVIEW_DAYS = 486
MESSAGES = {
    "no_brand": "Define your brand's keywords to enable this report",
    "no_clusters": "Group queries by topic and track clicks, impressions and rankings for each cluster.",
    "slow_brand": "Your brand pattern is too slow. Make it simpler in settings.",
    "not_synced": "This report needs data that is not synced yet. Try again after the next sync.",
    "no_comparison": NO_COMPARISON,
    "non_web": "This report is only available for Web search.",
    "non_web_filter": "Query, country and device filters only work with Web search.",
    "live_range": "Reports with country or device filters cover the last 16 months only.",
    "live_error": "Google did not return the data. Try again later.",
}
AI_MESSAGES = {
    "ai": {
        "non_web": "Google does not share queries for AI answers.",
        "non_web_filter": "Google does not share queries or positions for AI answers, so these filters do not work here.",
    },
    "ai_disc": {
        "non_web": "Google does not share queries for AI in Discover.",
        "non_web_filter": "Google does not share queries, positions or devices for AI in Discover, so these filters do not "
                          "work here.",
        "no_devices": "Google does not share devices for AI in Discover.",
    },
}
LIVE_RANGE_BREAKDOWN = "Country and device breakdowns with query or page filters cover the last 16 months only."
_HOST = re.compile(r"^https?://[^/]+")


def _iso(d):
    return d.isoformat() if d else None


def _range_info(ctx):
    r = ctx.range
    return {"start": _iso(r.start), "end": _iso(r.end), "days": r.days, "granularity": ctx.granularity}


def _compare_info(ctx):
    c = ctx.compare
    if c is None:
        return None
    return {"mode": ctx.state.compare, "start": _iso(c.start), "end": _iso(c.end), "days": c.days}


def _metric(metric, allowed=METRICS):
    return metric if metric in allowed else "clicks"


def _clamp(value, lo, hi, default):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


def _run(ctx, section, fn, code_messages=None):
    out = {"section": section, "live": False, "source": None, "range": _range_info(ctx),
           "compare": _compare_info(ctx), "notice": None, "unavailable": None, "warnings": list(ctx.warnings),
           "comparable": False if ctx.short else comparable(ctx.compare, ctx.range, ctx.earliest)}
    data = Data(ctx)
    try:
        source, payload = fn(data)
        out["source"] = source
        out.update(payload)
    except Unavailable as u:
        msg = u.message or (code_messages or {}).get(u.code) or MESSAGES.get(u.code, u.code)
        out["unavailable"] = {"code": u.code, "message": msg}
        out["source"] = "live" if data.live or u.code in ("live_range", "live_error") else UNAVAILABLE
    out["live"] = data.live
    out["warnings"] += [w for w in [*ctx.warnings, *data.warnings] if w not in out["warnings"]]
    return out


def _refused(ctx, need=None):
    code, own = unavailable_code(ctx), AI_MESSAGES.get(ctx.state.search_type, {})
    if need == "device" and code == "non_web" and "no_devices" in own:
        code = "no_devices"
    return Unavailable(code, own.get(code))


def _need(ctx, need, data):
    src = choose_source(ctx, need)
    if src == UNAVAILABLE:
        raise _refused(ctx, need)
    return data.cover(src)


def _web_only(ctx):
    if ctx.state.search_type != "web":
        raise _refused(ctx)


def val(agg, metric):
    if agg is None:
        return 0 if metric in ("clicks", "impressions") else None
    c, i, pw, pi = agg
    if metric == "clicks":
        return c
    if metric == "impressions":
        return i
    if metric == "ctr":
        return c / i if i else None
    return pw / pi if pi else None


def metrics_of(agg):
    c, i, pw, pi = agg if agg is not None else (0, 0, 0.0, 0)
    return {"clicks": c, "impressions": i, "ctr": round(c / i, 4) if i else None,
            "position": round(pw / pi, 1) if pi else None}


def change(cur, prev, metric="clicks"):
    if cur is None or prev is None:
        a = None
    else:
        a = cur - prev
        if metric == "ctr":
            a = round(a, 4)
        elif metric == "position" or isinstance(a, float):
            a = round(a, 1)
    pct = round((cur - prev) / prev * 100, 1) if cur is not None and prev not in (None, 0) else None
    better = None if not a else (a < 0 if metric == "position" else a > 0)
    return {"abs": a, "pct": pct, "better": better, "new": prev in (None, 0) and (cur or 0) > 0}


def _row(ctx, spec, key, cur, prev, metric):
    row = spec.make(key)
    row["cur"] = metrics_of(cur)
    if ctx.compare is None:
        row["prev"] = row["change"] = None
    else:
        row["prev"] = metrics_of(prev)
        row["change"] = change(row["cur"][metric], row["prev"][metric], metric)
    return row


def _all_key(metric):
    if metric == "position":
        def key(x):
            v = val(x[1], metric)
            return (v is None, v or 0, -x[1][1])
    else:
        def key(x):
            v = val(x[1], metric)
            return (v is None, -(v or 0), -x[1][1])
    return key


def rank(ctx, items, tab, metric):
    if tab == "all":
        rows = [x for x in items if x[1] is not None and x[1][1] > 0]
        rows.sort(key=_all_key(metric))
        return rows, None
    if ctx.compare is None:
        return [], ctx.short or NO_COMPARISON
    out = []
    for x in items:
        _, cur, prev = x
        vc, vp = val(cur, metric), val(prev, metric)
        ci = cur[1] if cur else 0
        pi = prev[1] if prev else 0
        if metric == "position":
            if vc is None or vp is None:
                continue
            pct = (vc - vp) / vp
            if tab == "growing" and vc < vp:
                out.append(((pct, -ci), x))
            elif tab == "decaying" and vc > vp:
                out.append(((-pct, -pi), x))
            continue
        vc, vp = vc or 0, vp or 0
        if tab == "growing" and vc > vp:
            out.append(((0, -vc, -ci) if vp == 0 else (1, -(vc - vp) / vp, -ci), x))
        elif tab == "decaying" and vc < vp:
            out.append((((vc - vp) / vp, -vp, -pi), x))
    out.sort(key=lambda t: t[0])
    return [x for _, x in out], None


def merge(cur, prev):
    keys = list(cur)
    if prev:
        keys += [k for k in prev if k not in cur]
    return [(k, cur.get(k), prev.get(k) if prev is not None else None) for k in keys]


class Spec:
    def __init__(self, source, items, make, label=None, section=None, extra=None):
        self.source = source
        self.items = items
        self.make = make
        self.label = label or (lambda k: make(k)["label"])
        self.section = section
        self.extra = extra or {}


def serp(q):
    return f"https://www.google.com/search?q={quote_plus(q)}&pws=0"


def _clusters(ctx):
    if "clusters" not in ctx.memo:
        ctx.memo["clusters"] = list(TopicCluster.objects.filter(site=ctx.site))
    return ctx.memo["clusters"]


def _groups(ctx):
    if "groups" not in ctx.memo:
        ctx.memo["groups"] = list(ContentGroup.objects.filter(site=ctx.site))
    return ctx.memo["groups"]


# old pages follow the new
def _by_new(ctx, pred):
    moves = Data(ctx).moves
    return pred if pred is None or not moves else memo(lambda page: pred(moves.name(page)))


def _compiled(ctx, objs, warnings, kind):
    through = ctx.through if ctx.state.search_type == "web" else None
    out = []
    for o in objs:
        errors = validate_rules(o.rules)
        if errors:
            warnings.append(f"{kind} {o.name} was skipped: {errors[0]}")
            continue
        qp, pp = compile_rules(o.rules)
        try:
            qp = cached_pred(ctx.site, "query", field_rules(o.rules, "query"), qp, through, ctx.memo)
            pp = cached_pred(ctx.site, "page", field_rules(o.rules, "page"), pp, through, ctx.memo)
        except SlowRegex:
            warnings.append(f"{kind} {o.name} was skipped: its regex is too slow.")
            continue
        out.append((o, qp, _by_new(ctx, pp)))
    return out


def priority_query(ctx):
    if "prio_q" not in ctx.memo:
        preds = [qp for c, qp, pp in _compiled(ctx, [c for c in _clusters(ctx) if c.priority], [], "") if qp is not None]
        ctx.memo["prio_q"] = memo(lambda q: any(p(q) for p in preds)) if preds else (lambda q: False)
    return ctx.memo["prio_q"]


def priority_page(ctx):
    if "prio_p" not in ctx.memo:
        ctx.memo["prio_p"] = priority_page_predicate(ctx.site, ctx.range, ctx.state.search_type, Data(ctx).moves)
    return ctx.memo["prio_p"]


def tracked_set(ctx):
    if "tracked" not in ctx.memo:
        ctx.memo["tracked"] = set(Keyword.objects.filter(site=ctx.site).values_list("text", flat=True))
    return ctx.memo["tracked"]


def _query_make(ctx):
    prio, tracked = priority_query(ctx), tracked_set(ctx)

    def make(q):
        return {"key": q, "label": q, "filter": f"query:equals:{q}", "priority": prio(q),
                "tracked": q in tracked, "serp": serp(q)}

    return make


# redirected pages counted here
def _old_pages(ctx, data, olds):
    out = [{"key": p, "label": url_path(p), "url": p, "filter": f"page:equals:{p}",
            "added": _iso(data.moves.added[p]), "cur": metrics_of(cur),
            "prev": metrics_of(prev) if ctx.compare else None} for p, (cur, prev) in olds.items()]
    before = lambda r: r["prev"] or {"clicks": 0, "impressions": 0}  # noqa: E731
    return sorted(out, key=lambda r: (-r["cur"]["clicks"] - before(r)["clicks"],
                                      -r["cur"]["impressions"] - before(r)["impressions"], r["key"]))


def _page_make(ctx, data):
    olds = data.olds

    def make(p):
        row = {"key": p, "label": url_path(p), "url": p, "filter": f"page:equals:{p}",
               "priority": priority_page(ctx)(p)}
        if p in olds:
            row["old"] = _old_pages(ctx, data, olds[p])
        return row

    return make


def spec_queries(ctx, data):
    _web_only(ctx)
    src = _need(ctx, "query", data)
    cur, prev = data.keyed(src, ("query",))
    return Spec(src, merge(cur, prev), _query_make(ctx), label=lambda q: q)


def spec_pages(ctx, data):
    src = _need(ctx, "page", data)
    cur, prev = data.keyed(src, ("page",))
    return Spec(src, merge(cur, prev), _page_make(ctx, data), label=url_path)


def spec_countries(ctx, data):
    src = _need(ctx, "country", data)
    cur, prev = data.keyed(src, ("country",))

    def make(code):
        iso2, name = country_info(code)
        return {"key": code, "label": name, "code": code, "iso2": iso2, "filter": f"country:include:{code}",
                "priority": False}

    return Spec(src, merge(cur, prev), make, label=lambda c: country_info(c)[1])


def spec_devices(ctx, data):
    src = _need(ctx, "device", data)
    cur, prev = data.keyed(src, ("device",))

    def make(code):
        return {"key": code, "label": device_label(code), "code": code, "filter": f"device:include:{code}",
                "priority": False}

    return Spec(src, merge(cur, prev), make, label=device_label)


def _fold_members(rows, members, stores):
    for key, a in rows.items():
        for slot, test in members:
            if test(key):
                add_into(stores, slot, *a)


def _rule_rows(ctx, data, src, compiled, kind):
    q_only = [(o, qp) for o, qp, pp in compiled if pp is None]
    p_only = [(o, pp) for o, qp, pp in compiled if qp is None]
    both = [(o, qp, pp) for o, qp, pp in compiled if qp is not None and pp is not None]
    cur, prev = {}, ({} if ctx.compare is not None else None)
    used = []
    primary = "query" if kind == "cluster" else "page"
    simple = q_only if primary == "query" else p_only
    other = p_only if primary == "query" else q_only
    if simple:
        c, p = data.keyed(src, (primary,))
        used.append(src)
        members = [(o.id, t) for o, t in simple]
        _fold_members(c, members, cur)
        if prev is not None:
            _fold_members(p, members, prev)
    mixed = both + [(o, t, None) for o, t in other]
    if mixed:
        mixed_src = data.cover("query_page_day") if src in ("query_day", "page_day") else src
        if ctx.state.search_type != "web":
            data.warnings.append("Groups with query rules need Web search data and were skipped.")
        else:
            c, p = data.keyed(mixed_src, ("query", "page"))
            used.append(mixed_src)
            members = []
            for o, t1, t2 in mixed:
                if t2 is None:
                    t = t1
                    if primary == "query":
                        members.append((o.id, lambda k, t=t: t(k[1])))
                    else:
                        members.append((o.id, lambda k, t=t: t(k[0])))
                else:
                    members.append((o.id, lambda k, a=t1, b=t2: a(k[0]) and b(k[1])))
            _fold_members(c, members, cur)
            if prev is not None:
                _fold_members(p, members, prev)
    return "+".join(dict.fromkeys(used)) or src, cur, prev


def spec_clusters(ctx, data):
    _web_only(ctx)
    clusters = _clusters(ctx)
    if not clusters:
        raise Unavailable("no_clusters")
    src = _need(ctx, "query", data)
    compiled = _compiled(ctx, clusters, data.warnings, "Topic")
    source, cur, prev = _rule_rows(ctx, data, src, compiled, "cluster")
    by_id = {o.id: o for o, _, _ in compiled}

    def make(cid):
        o = by_id[cid]
        return {"id": o.id, "auto": False, "key": o.name, "label": o.name, "filter": f"cluster:{o.id}",
                "priority": o.priority}

    items = [(o.id, cur.get(o.id), prev.get(o.id) if prev is not None else None) for o, _, _ in compiled]
    return Spec(source, items, make, label=lambda cid: by_id[cid].name)


def _rest(url):
    m = _HOST.match(url)
    return url[m.end():] if m else url


def _folders(pages):
    segs = set()
    for p in pages:
        r = _rest(p)
        k = r.find("/", 1) if r.startswith("/") else -1
        if k > 1:
            segs.add(r[1:k])
    return segs


def _folder_of(page, segs):
    r = _rest(page)
    if not r.startswith("/"):
        return None
    k = r.find("/", 1)
    seg = r[1:k] if k > 1 else r[1:]
    return seg if seg in segs and (k > 1 or "?" not in r) else None


def _auto_group_filter(seg, segs):
    if seg is not None:
        return f"page:regex:^https?://[^/]+/{re.escape(seg)}(/|$)"
    if not segs:
        return "page:regex:^https?://"
    alt = "|".join(re.escape(s) for s in sorted(segs))
    return f"page:not_regex:^https?://[^/]+/({alt})(/|$)"


def spec_groups(ctx, data):
    src = _need(ctx, "page", data)
    groups = _groups(ctx)
    if groups:
        compiled = _compiled(ctx, groups, data.warnings, "Section")
        source, cur, prev = _rule_rows(ctx, data, src, compiled, "group")
        by_id = {o.id: o for o, _, _ in compiled}

        def make(gid):
            o = by_id[gid]
            return {"id": o.id, "auto": False, "key": o.name, "label": o.name, "filter": f"group:{o.id}",
                    "priority": o.priority}

        items = [(o.id, cur.get(o.id), prev.get(o.id) if prev is not None else None) for o, _, _ in compiled]
        return Spec(source, items, make, label=lambda gid: by_id[gid].name, extra={"auto": False})
    pc, pp = data.keyed(src, ("page",))
    name = data.moves.name
    segs = _folders(name(p) for p in [*pc, *(pp or {})])
    cur, prev = {}, ({} if pp is not None else None)
    for rows, store in ((pc, cur), (pp, prev)):
        for page, a in (rows or {}).items():
            seg = _folder_of(name(page), segs)
            add_into(store, "/" if seg is None else f"/{seg}/", *a)

    def make(label):
        seg = None if label == "/" else label[1:-1]
        return {"id": None, "auto": True, "key": label, "label": label, "filter": _auto_group_filter(seg, segs),
                "priority": False}

    return Spec(src, merge(cur, prev), make, label=lambda k: k, extra={"auto": True})


def spec_new(ctx, data, kind):
    if kind != "pages" or ctx.state.search_type not in AI_TYPES:
        _web_only(ctx)
    if ctx.compare is None:
        raise Unavailable("no_comparison", ctx.short)
    dim = "page" if kind == "pages" else "query"
    src = _need(ctx, dim, data)
    cur, prev = data.keyed(src, (dim,))
    items = []
    for k, a in cur.items():
        p = prev.get(k)
        if a[1] > 0 and (p is None or p[1] == 0):
            items.append((k, a, p))
    items.sort(key=lambda x: (-x[1][1], -x[1][0]))
    if dim == "query":
        return Spec(src, items, _query_make(ctx), label=lambda q: q, extra={"kind": kind})
    return Spec(src, items, _page_make(ctx, data), label=url_path, extra={"kind": kind})


def spec_tracked(ctx, data):
    _web_only(ctx)
    src = _need(ctx, "query", data)
    kws = list(Keyword.objects.filter(site=ctx.site).select_related("group"))
    qpred = ctx.filters.query
    if qpred is not None:
        kws = [k for k in kws if qpred(k.text)]
    by_text = {k.text: k for k in kws}
    cur, prev = data.keyed(src, ("query",))
    prio = priority_query(ctx)
    items = [(k.text, cur.get(k.text), prev.get(k.text) if prev is not None else None) for k in kws]

    def make(text):
        k = by_text[text]
        return {"key": text, "label": text, "group": k.group.name if k.group else "", "volume": k.volume,
                "tracked": True, "filter": f"query:equals:{text}",
                "priority": bool(k.group and k.group.priority) or prio(text), "serp": serp(text)}

    return Spec(src, items, make, label=lambda t: t)


def rank_tracked(ctx, items, tab, metric):
    if tab != "all":
        return rank(ctx, items, tab, metric)
    ranked, _ = rank(ctx, items, "all", metric)
    seen = {x[0] for x in ranked}
    rest = sorted((x for x in items if x[0] not in seen), key=lambda x: x[0])
    return ranked + rest, None


SPECS = {
    "clusters": spec_clusters, "groups": spec_groups, "queries": spec_queries, "pages": spec_pages,
    "countries": spec_countries, "devices": spec_devices, "tracked": spec_tracked,
}


def _ranked(ctx, data, section, tab, metric):
    if section in ("new_queries", "new_pages"):
        spec = spec_new(ctx, data, section[4:])
        return spec, spec.items, None
    spec = SPECS[section](ctx, data)
    if section == "tracked":
        ranked, notice = rank_tracked(ctx, spec.items, tab, metric)
    else:
        ranked, notice = rank(ctx, spec.items, tab, metric)
    return spec, ranked, notice


def _list_section(ctx, section, tab, metric, limit, messages=None):
    tab = tab if tab in TABS else "all"
    metric = _metric(metric)
    limit = _clamp(limit, 1, 100, 10)

    def fn(data):
        spec, ranked, notice = _ranked(ctx, data, section, tab, metric)
        rows = [_row(ctx, spec, k, c, p, metric) for k, c, p in ranked[:limit]]
        payload = {"tab": tab, "metric": metric, "total_rows": len(ranked), "rows": rows, "notice": notice}
        payload.update(spec.extra)
        return spec.source, payload

    return _run(ctx, section, fn, messages)


_BREAKDOWN = {"live_range": LIVE_RANGE_BREAKDOWN}


def clusters(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "clusters", tab, metric, limit)


def groups(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "groups", tab, metric, limit)


def queries(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "queries", tab, metric, limit)


def pages(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "pages", tab, metric, limit)


def countries(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "countries", tab, metric, limit, _BREAKDOWN)


def devices(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "devices", tab, metric, limit, _BREAKDOWN)


def tracked(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "tracked", tab, metric, limit)


def new_rankings(ctx, kind="queries", metric="clicks", limit=10):
    kind = "pages" if kind == "pages" else "queries"
    metric = _metric(metric)
    limit = _clamp(limit, 1, 100, 10)

    def fn(data):
        spec = spec_new(ctx, data, kind)
        rows = [_row(ctx, spec, k, c, p, metric) for k, c, p in spec.items[:limit]]
        return spec.source, {"kind": kind, "metric": metric, "total_rows": len(spec.items), "rows": rows}

    return _run(ctx, "new", fn)


def drops(ctx, kind="pages", limit=8, drop_pct=30, min_clicks=10):
    kind = "queries" if kind == "queries" else "pages"

    def big(row):
        c = row["change"]
        return row["prev"]["clicks"] >= min_clicks and c["pct"] is not None and c["pct"] <= -drop_pct

    def fn(data):
        spec, entries, _, _, _, _ = _expand_rows(ctx, data, kind, "decaying", "clicks", "change", False, "")
        rows = [_row(ctx, spec, k, c, p, "clicks") for k, c, p in entries[:limit]]
        n = sum(big({"prev": metrics_of(p), "change": change(val(c, "clicks"), val(p, "clicks"))}) for _, c, p in entries)
        return spec.source, {"kind": kind, "total_rows": len(entries), "big": n,
                             "rows": [{**r, "big": big(r)} for r in rows]}

    return _run(ctx, "drops", fn)


def _per_day(data, source, dims=()):
    days = {}
    for d, _, c, i, pw, pi in data.stream(source, dims):
        add_into(days, d, c, i, pw, pi)
    return days


def _sum_days(days, start, end):
    if (end - start).days > len(days):
        # far dates cost seconds
        inside = [d for d in days if start <= d <= end]
        if not inside:
            return None
        start, end = min(inside), max(inside)
    total = None
    d = start
    while d <= end:
        a = days.get(d)
        if a is not None:
            if total is None:
                total = [0, 0, 0.0, 0]
            total[0] += a[0]
            total[1] += a[1]
            total[2] += a[2]
            total[3] += a[3]
        d += timedelta(days=1)
    return total


def _has_data(dates, start, end):
    if start is None:
        return False
    d = start
    while d <= end:
        if d in dates:
            return True
        d += timedelta(days=1)
    return False


def _series(aggs):
    out = {"clicks": [], "impressions": [], "ctr": [], "position": []}
    for a in aggs:
        if a is None:
            for k in out:
                out[k].append(None)
            continue
        m = metrics_of(a)
        for k in out:
            out[k].append(m[k])
    return out


def _bucket_aggs(days, dates, ranges):
    out = []
    for r in ranges:
        if r is None or not _has_data(dates, r.start, r.end):
            out.append(None)
        else:
            out.append(_sum_days(days, r.start, r.end) or [0, 0, 0.0, 0])
    return out


def chart(ctx):
    def fn(data):
        src = choose_source(ctx, None)
        if src == UNAVAILABLE:
            raise _refused(ctx)
        src = data.cover(src)
        days = _per_day(data, src)
        dates = data.data_dates() | set(days)
        cur_b = _bucket_aggs(days, dates, ctx.buckets)
        cur_t = _sum_days(days, ctx.range.start, ctx.range.end)
        payload = {
            "buckets": [{"start": _iso(b.start), "end": _iso(b.end), "partial": b.partial} for b in ctx.buckets],
            "prev_buckets": None,
            "series": {"cur": _series(cur_b), "prev": None},
            "totals": {"cur": metrics_of(cur_t), "prev": None, "change": None},
        }
        if ctx.compare is not None:
            pbs = ctx.prev_buckets
            payload["prev_buckets"] = [{"start": _iso(b.start), "end": _iso(b.end)} if b else
                                       {"start": None, "end": None} for b in pbs]
            payload["series"]["prev"] = _series(_bucket_aggs(days, dates, pbs))
            cur_m = payload["totals"]["cur"]
            prev_m = metrics_of(_sum_days(days, ctx.compare.start, ctx.compare.end))
            payload["totals"]["prev"] = prev_m
            payload["totals"]["change"] = {m: change(cur_m[m], prev_m[m], m) for m in METRICS}
        return src, payload

    return _run(ctx, "chart", fn)


def _branded_days(ctx, data, metric):
    _web_only(ctx)
    brand = brand_predicate(ctx.site)
    if brand is None:
        raise Unavailable("no_brand")
    try:
        brand = cached_pred(ctx.site, "query", brand_key(ctx.site), brand, ctx.through, ctx.memo)
    except SlowRegex:
        raise Unavailable("slow_brand") from None
    src = _need(ctx, "branded", data)
    q_level = "query" in ctx.filters.levels
    if src == "live":
        tot_src, row_src = (None if q_level else "live"), "live"
    elif "+" in src:
        tot_src, row_src = src.split("+")
    else:
        tot_src, row_src = None, src
    mi = 0 if metric == "clicks" else 1
    totals = defaultdict(int)
    if tot_src:
        for d, _, c, i, pw, pi in data.stream(tot_src, ()):
            totals[d] += (c, i)[mi]
    b, nb = defaultdict(int), defaultdict(int)
    try:
        if row_src == "live":
            for d, q, *a in data.stream(row_src, ("query",)):
                (b if brand(q) else nb)[d] += a[mi]
        else:
            for store, rows in zip((b, nb), data.split_days(row_src, "query", brand)):
                for d, _, *a in rows:
                    store[d] = a[mi]
    except SlowRegex:
        raise Unavailable("slow_brand") from None
    days = {}
    for d in set(totals) | set(b) | set(nb):
        vb, vn = b.get(d, 0), nb.get(d, 0)
        anon = max(0, totals.get(d, 0) - vb - vn) if tot_src else 0
        days[d] = (vb, vn, anon, totals[d] if tot_src else vb + vn)
    return src, days


def _sum_tuple(days, start, end, width):
    out = [0] * width
    d = start
    while d <= end:
        a = days.get(d)
        if a is not None:
            for k in range(width):
                out[k] += a[k]
        d += timedelta(days=1)
    return out


def branded(ctx, metric="clicks"):
    metric = _metric(metric, ("clicks", "impressions"))
    keys = ("branded", "non_branded", "anonymized")

    def fn(data):
        src, days = _branded_days(ctx, data, metric)
        dates = data.data_dates() | set(days)

        def series(ranges):
            out = {k: [] for k in keys}
            for r in ranges:
                if r is None or not _has_data(dates, r.start, r.end):
                    vals = [None] * 3
                else:
                    vals = _sum_tuple(days, r.start, r.end, 3)
                for k, v in zip(keys, vals):
                    out[k].append(v)
            return out

        def totals(r):
            t = _sum_tuple(days, r.start, r.end, 4)
            return dict(zip(keys + ("total",), t))

        def share(t):
            return {k: (round(t[k] / t["total"], 4) if t["total"] else None) for k in keys}

        cur_t = totals(ctx.range)
        payload = {
            "metric": metric,
            "buckets": [{"start": _iso(b.start), "end": _iso(b.end), "partial": b.partial} for b in ctx.buckets],
            "series": {"cur": series(ctx.buckets), "prev": None},
            "totals": {"cur": cur_t, "prev": None},
            "share": {"cur": share(cur_t), "prev": None},
            "change": None,
        }
        if ctx.compare is not None:
            prev_t = totals(ctx.compare)
            payload["prev_buckets"] = [{"start": _iso(b.start), "end": _iso(b.end)} if b else
                                       {"start": None, "end": None} for b in ctx.prev_buckets]
            payload["series"]["prev"] = series(ctx.prev_buckets)
            payload["totals"]["prev"] = prev_t
            payload["share"]["prev"] = share(prev_t)
            payload["change"] = {k: change(cur_t[k], prev_t[k], metric) for k in keys}
        else:
            payload["prev_buckets"] = None
        return src, payload

    return _run(ctx, "branded", fn)


def _bucket_index(p):
    if p is None:
        return None
    if p <= 3:
        return 1
    if p <= 10:
        return 2
    if p <= 20:
        return 3
    return 4


def _count_days(ctx, data):
    _web_only(ctx)
    src = _need(ctx, "query", data)
    counts = defaultdict(lambda: [0, 0, 0, 0, 0])
    f = ctx.filters
    if src == "query_day":
        qs = GscQueryDay.objects.filter(site=ctx.site, impressions__gt=0).filter(data.span_q())
        if f.positions or f.position:
            qs = qs.filter(f.pos_q())
        if f.query is not None:
            qs = among(qs, "query", filter(f.query, data.keys(src, "query")))
        rows = qs.order_by().values("date").annotate(
            n=Count("id"), b1=Count("id", filter=Q(position__lte=3)),
            b2=Count("id", filter=Q(position__gt=3, position__lte=10)),
            b3=Count("id", filter=Q(position__gt=10, position__lte=20)),
            b4=Count("id", filter=Q(position__gt=20)),
        )
        for r in rows:
            counts[r["date"]] = [r["n"], r["b1"], r["b2"], r["b3"], r["b4"]]
        return src, counts
    agg = {}
    for d, q, c, i, pw, pi in data.stream(src, ("query",)):
        add_into(agg, (d, q), c, i, pw, pi)
    for (d, q), (c, i, pw, pi) in agg.items():
        if i > 0:
            row = counts[d]
            row[0] += 1
            b = _bucket_index(pw / pi if pi else None)
            if b:
                row[b] += 1
    return src, counts


def _mean_counts(counts, dates, start, end):
    total, n = [0] * 5, 0
    d = start
    while d <= end:
        if d in dates:
            n += 1
            row = counts.get(d)
            if row:
                for k in range(5):
                    total[k] += row[k]
        d += timedelta(days=1)
    if not n:
        return None
    return [t / n for t in total]


def query_counting(ctx):
    def fn(data):
        src, counts = _count_days(ctx, data)
        dates = data.data_dates() | set(counts)
        daily = ctx.granularity == "day"

        def series(ranges):
            out = {k: [] for k in COUNT_BUCKETS}
            for r in ranges:
                m = None if r is None else _mean_counts(counts, dates, r.start, r.end)
                for k, key in enumerate(COUNT_BUCKETS):
                    if m is None:
                        out[key].append(None)
                    else:
                        out[key].append(int(round(m[k])) if daily else round(m[k], 1))
            return out

        def avg(r):
            m = _mean_counts(counts, dates, r.start, r.end)
            return {key: (round(m[k], 1) if m else None) for k, key in enumerate(COUNT_BUCKETS)}

        cur_avg = avg(ctx.range)
        payload = {
            "buckets": [{"start": _iso(b.start), "end": _iso(b.end), "partial": b.partial} for b in ctx.buckets],
            "prev_buckets": None,
            "series": {"cur": series(ctx.buckets), "prev": None},
            "avg": {"cur": cur_avg, "prev": None},
            "change": None,
        }
        if ctx.compare is not None:
            prev_avg = avg(ctx.compare)
            payload["prev_buckets"] = [{"start": _iso(b.start), "end": _iso(b.end)} if b else
                                       {"start": None, "end": None} for b in ctx.prev_buckets]
            payload["series"]["prev"] = series(ctx.prev_buckets)
            payload["avg"]["prev"] = prev_avg
            payload["change"] = {k: change(cur_avg[k], prev_avg[k], "count") for k in COUNT_BUCKETS}
        return src, payload

    return _run(ctx, "counting", fn)


def _sort_entries(ctx, spec, entries, sort, desc, metric):
    if sort == "label":
        keyf = lambda e: spec.label(e[0]).lower()  # noqa: E731
    elif sort == "change":
        prop = "pct" if ctx.state.change == "pct" else "abs"
        if ctx.compare is None:
            keyf = lambda e: None  # noqa: E731
        else:
            def keyf(e):
                cur, prev = metrics_of(e[1]), metrics_of(e[2])
                return change(cur[metric], prev[metric], metric)[prop]
    else:
        keyf = lambda e: val(e[1], sort)  # noqa: E731
    keyed = [(keyf(e), e) for e in entries]
    have = [x for x in keyed if x[0] is not None]
    have.sort(key=lambda x: x[0], reverse=desc)
    return [e for _, e in have] + [e for v, e in keyed if v is None]


def _expand_rows(ctx, data, section, tab, metric, sort, desc, search):
    spec, ranked, notice = _ranked(ctx, data, section, tab, metric)
    capped = len(ranked) > MAX_ROWS
    entries = ranked[:MAX_ROWS]
    if search:
        s = search.lower()
        entries = [e for e in entries if s in spec.label(e[0]).lower()]
    if sort not in SORTS and (tab != "all" or section.startswith("new_")):
        # keep the card's order
        return spec, entries, notice, capped, None, None
    sort = sort if sort in SORTS else metric
    if desc is None:
        desc = sort not in ("label", "position")
    if tab != "all" or sort != metric or desc != (metric != "position"):
        entries = _sort_entries(ctx, spec, entries, sort, desc, metric)
    return spec, entries, notice, capped, sort, desc


def expand(ctx, section, tab="all", metric="clicks", sort=None, desc=None, search="", page=1, per=100):
    if section not in EXPAND_SECTIONS:
        raise StateError(f"Unknown section {section}.")
    tab = tab if tab in TABS else "all"
    metric = _metric(metric)
    per = _clamp(per, 1, 500, 100)
    search = (search or "").strip()
    name = "new" if section.startswith("new_") else section

    def fn(data):
        spec, entries, notice, capped, s, d = _expand_rows(ctx, data, section, tab, metric, sort, desc, search)
        pages_n = max(1, math.ceil(len(entries) / per))
        pg = _clamp(page, 1, pages_n, 1)
        chunk = entries[(pg - 1) * per: pg * per]
        cols = COLUMNS if section != "tracked" else ["label", "group", "volume"] + COLUMNS[1:]
        direction = None if d is None else ("desc" if d else "asc")
        payload = {"tab": tab, "metric": metric, "sort": s, "dir": direction, "search": search,
                   "page": pg, "per": per, "pages": pages_n, "total_rows": len(entries), "capped": capped,
                   "columns": cols, "rows": [_row(ctx, spec, k, c, p, metric) for k, c, p in chunk],
                   "notice": notice}
        if name == "new":
            payload["kind"] = section[4:]
        else:
            payload.update(spec.extra)
        return spec.source, payload

    return _run(ctx, name, fn, _BREAKDOWN if section in ("countries", "devices") else None)


FIRST_COLUMN = {
    "queries": "Query", "pages": "Page", "countries": "Country", "devices": "Device",
    "clusters": "Topic", "groups": "Section", "tracked": "Keyword",
    "new_queries": "Query", "new_pages": "Page",
}


def _pct(v):
    return "" if v is None else f"{v * 100:.2f}%"


def _pos(v):
    return "" if v is None else f"{v:.1f}"


def _cells(m):
    return [m["clicks"], m["impressions"], _pct(m["ctr"]), _pos(m["position"])]


def _prev_header():
    return ["Previous clicks", "Previous impressions", "Previous CTR", "Previous position"]


def export_rows(ctx, section, tab="all", metric="clicks", sort=None, desc=None, search=""):
    if section not in EXPORT_SECTIONS:
        raise StateError(f"Unknown section {section}.")
    has_cmp = ctx.compare is not None
    if section == "chart":
        return _export_chart(ctx)
    if section == "branded":
        return _export_branded(ctx, metric)
    if section == "counting":
        return _export_counting(ctx)
    tab = tab if tab in TABS else "all"
    metric = _metric(metric)
    header = [FIRST_COLUMN[section]] + (["Group"] if section == "tracked" else [])
    header += ["Clicks", "Impressions", "CTR", "Position"] + (_prev_header() if has_cmp else [])
    data = Data(ctx)
    try:
        spec, entries, _, _, _, _ = _expand_rows(ctx, data, section, tab, metric, sort, desc, (search or "").strip())
    except Unavailable:
        return header, []

    def rows():
        for key, cur, prev in entries:
            if section in ("pages", "new_pages"):
                first = [key]
            else:
                first = [spec.label(key)]
            if section == "tracked":
                first.append(spec.make(key)["group"])
            line = first + _cells(metrics_of(cur))
            if has_cmp:
                line += _cells(metrics_of(prev))
            yield line

    return header, rows()


def _export_chart(ctx):
    out = chart(ctx)
    has_cmp = ctx.compare is not None
    header = ["Date", "Clicks", "Impressions", "CTR", "Position"]
    if has_cmp:
        header += ["Previous date"] + _prev_header()
    if out["unavailable"]:
        return header, []
    cur = out["series"]["cur"]
    prev = out["series"]["prev"]
    lines = []
    for n, b in enumerate(out["buckets"]):
        line = [b["start"], cur["clicks"][n], cur["impressions"][n], _pct(cur["ctr"][n]), _pos(cur["position"][n])]
        if has_cmp:
            pb = out["prev_buckets"][n]
            line += [pb["start"] or "", prev["clicks"][n], prev["impressions"][n], _pct(prev["ctr"][n]),
                     _pos(prev["position"][n])]
        lines.append(["" if v is None else v for v in line])
    return header, lines


def _export_branded(ctx, metric):
    out = branded(ctx, metric)
    header = ["Date", "Branded", "Non-branded", "Anonymized"]
    if out["unavailable"]:
        return header, []
    s = out["series"]["cur"]
    return header, [[b["start"]] + ["" if s[k][n] is None else s[k][n] for k in ("branded", "non_branded", "anonymized")]
                    for n, b in enumerate(out["buckets"])]


def _export_counting(ctx):
    out = query_counting(ctx)
    header = ["Date", "Total", "1-3", "4-10", "11-20", "21+"]
    if out["unavailable"]:
        return header, []
    s = out["series"]["cur"]
    return header, [[b["start"]] + ["" if s[k][n] is None else s[k][n] for k in COUNT_BUCKETS]
                    for n, b in enumerate(out["buckets"])]


def _live_earliest():
    try:
        return live_client().live_earliest()
    except Exception:
        return date.today() - timedelta(days=486)


def meta(ctx):
    site, state = ctx.site, ctx.state
    raw = resolve_range(state, ctx.through, ctx.floor)
    canon = replace(state, granularity=None if ctx.granularity == default_granularity(raw) else ctx.granularity,
                    warnings=())
    presets = []
    for p in PRESETS:
        if p["id"] == "custom":
            presets.append({**p, "start": None, "end": None})
            continue
        r = preset_range(p["id"], ctx.through)
        presets.append({"id": p["id"], "label": preset_label(p["id"], ctx.through), "group": p["group"],
                        "start": _iso(r.start), "end": _iso(r.end)})
    compare_options = []
    for mode, label in (("off", "Disabled"), ("prev", "Previous Period"), ("yoy", "Year Over Year"),
                        ("pm", "Previous Month"), ("custom", "Custom")):
        r = None
        if mode in ("prev", "yoy", "pm"):
            r = comparison_range(replace(state, compare=mode), ctx.range)
        elif mode == "custom" and state.compare == "custom":
            r = ctx.compare
        compare_options.append({"id": mode, "label": label, "start": _iso(r.start) if r else None,
                                "end": _iso(r.end) if r else None})
    # zero rows exist for empty types
    types = set(GscTypeSiteDay.objects.filter(site=site, impressions__gt=0).order_by()
                .values_list("search_type", flat=True).distinct())
    web = GscSiteDay.objects.filter(site=site).exists()
    user = ctx.user
    saved = []
    if user is not None and getattr(user, "is_authenticated", False):
        for sf in SavedFilter.objects.filter(user=user).filter(Q(site=site) | Q(site__isnull=True)).select_related("site"):
            saved.append({"id": sf.id, "name": sf.name, "site": sf.site.domain if sf.site else None,
                          "params": sf.params})
    codes = list(GscCountryDay.objects.filter(site=site).values("country")
                 .annotate(i=Sum("impressions")).order_by("-i", "-country").values_list("country", flat=True))
    if not codes:
        codes = sorted(COUNTRIES, key=lambda c: COUNTRIES[c][1])
    return {
        "site": {"domain": site.domain, "name": site.name, "gsc": bool(site.gsc_property),
                 "bing": bool(site.bing_site_url), "ga4": bool(site.ga4_property)},
        "through": _iso(ctx.through),
        "unfinished": _iso(unfinished_day(site, state.search_type)),
        "earliest": _iso(ctx.earliest),
        "min_date": _iso(ctx.floor),
        "live_earliest": _iso(_live_earliest()),
        "query": state_to_query(canon),
        "state": {"range": state.range_id, "start": _iso(state.start), "end": _iso(state.end), "g": ctx.granularity,
                  "cmp": state.compare, "cstart": _iso(state.cstart), "cend": _iso(state.cend),
                  "mw": state.match_weekdays, "chg": state.change, "trend": state.trend, "m": list(state.metrics),
                  "type": state.search_type, "f": [f.raw for f in state.filters]},
        "range": _range_info(ctx),
        "compare": _compare_info(ctx),
        "granularities": ctx.granularities,
        "presets": presets,
        "compare_options": compare_options,
        "search_types": [{"id": t, "label": SEARCH_TYPE_LABELS[t], "has_data": web if t == "web" else t in types}
                         for t in SEARCH_TYPE_LABELS],
        "chips": ctx.filters.chips,
        "clusters": [{"id": c.id, "name": c.name, "priority": c.priority} for c in _clusters(ctx)],
        "groups": [{"id": g.id, "name": g.name, "priority": g.priority} for g in _groups(ctx)],
        "saved_filters": saved,
        "brand_configured": brand_predicate(site) is not None,
        "countries": [{"code": c, "iso2": country_info(c)[0], "name": country_info(c)[1]} for c in codes],
        "devices": [{"code": k, "label": v} for k, v in DEVICE_LABELS.items()],
        "warnings": list(ctx.warnings),
    }


def preview_rules(site, kind, rules, days=PREVIEW_DAYS):
    _, through = data_bounds(site)
    start = through - timedelta(days=days - 1)
    if kind == "brand":
        spec = rules if isinstance(rules, dict) else {}
        kw = spec.get("brand_keywords", "")
        if isinstance(kw, (list, tuple)):
            kw = ",".join(str(k) for k in kw)
        tmp = Site(brand_keywords=kw or "", brand_regex=spec.get("brand_regex") or "")
        if tmp.brand_regex:
            try:
                check(tmp.brand_regex)
            except re.error as e:
                raise StateError(f"Brand regex is not valid ({e.msg})") from None
        pred = brand_predicate(tmp)
        qp, pp, unit = (pred or (lambda q: False)), None, "queries"
    elif kind in ("cluster", "group"):
        errors = validate_rules(rules)
        if errors:
            raise StateError(errors[0])
        qp, pp = compile_rules(rules)
        unit = "queries" if kind == "cluster" else "pages"
    else:
        raise StateError(f"Unknown kind {kind}.")
    span = {"site": site, "date__gte": start, "date__lte": through}
    totals, moves = {}, moves_of(site)
    if unit == "queries" and pp is None:
        rows = GscQueryDay.objects.filter(**span).values_list("query").annotate(c=Sum("clicks"), i=Sum("impressions"))
        for q, c, i in rows.order_by().iterator(chunk_size=20000):
            if qp is None or qp(q):
                totals[q] = (c, i)
    elif unit == "pages" and qp is None:
        rows = GscPageDay.objects.filter(**span).values_list("page").annotate(c=Sum("clicks"), i=Sum("impressions"))
        for p, c, i in moves.fold(rows.order_by().iterator(chunk_size=20000), 0, 1):
            if pp is None or pp(p):
                totals[p] = (c, i)
    else:
        rows = GscQueryPageDay.objects.filter(**span).values_list("query", "page").annotate(
            c=Sum("clicks"), i=Sum("impressions"))
        for q, p, c, i in moves.fold(rows.order_by().iterator(chunk_size=20000), 1, 2):
            if (qp is None or qp(q)) and (pp is None or pp(p)):
                k = q if unit == "queries" else p
                t = totals.get(k, (0, 0))
                totals[k] = (t[0] + c, t[1] + i)
    sample = sorted(totals, key=lambda k: (-totals[k][0], -totals[k][1], k))[:10]
    warnings = [] if totals else [f"These expressions do not match any {unit}"]
    return {"matches": len(totals), "unit": unit, "sample": sample, "warnings": warnings}
