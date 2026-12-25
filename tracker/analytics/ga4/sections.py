import math
import re
from collections import Counter
from dataclasses import replace
from datetime import timedelta

from django.db.models import Q, Sum

from tracker.analytics.context import comparable
from tracker.analytics.dates import (
    PRESETS, DateRange, comparison_range, default_granularity, preset_label, preset_range, resolve_range,
)
from tracker.analytics.errors import StateError
from tracker.analytics.filters import compile_rules, memo, priority_page_predicate, validate_rules
from tracker.analytics.rx import SlowRegex
from tracker.models import ContentGroup, Ga4CountryDay, Ga4DeviceDay, Ga4EventDay, Ga4SiteDay, Ga4SourceDay, SavedFilter
from tracker.sources import ga4 as ga4src

from .data import (
    GA4_EVENTS, GA4_MAIN, GA4_NOTFOUND, LIVE_DIMS, NOT_SYNCED, NOTFOUND_DIMS, Data, Unavailable, merge_into,
)
from .filters import country_name, device_label, gf, is_ai, page_url, split_sm
from .state import CHART_METRICS, METRICS, state_to_query

EXPAND_SECTIONS = ("groups", "pages", "sources", "countries", "devices", "events", "notfound")
EXPORT_SECTIONS = EXPAND_SECTIONS + ("chart", "ai")
SORTS = ("label",) + METRICS + ("change",)
TABS = ("all", "growing", "decaying")
ONE_DAY = timedelta(days=1)
MAX_ROWS = 50000
NO_COMPARISON = "This report is only available when a comparison period is selected."
MESSAGES = {
    "not_connected": "Connect Google Analytics under Account, Connections.",
    "not_synced": NOT_SYNCED,
    "live_error": "GA4 did not return the data. Try again later.",
}
KIND = {"groups": "main", "pages": "main", "sources": "main", "countries": "main", "devices": "main",
        "events": "events", "notfound": "notfound"}
KIND_METRICS = {"main": ("sessions", "engaged", "eng_rate", "key_events", "revenue", "users"),
                "events": ("event_count", "users"), "notfound": ("sessions", "views")}
DEFAULT = {"main": "sessions", "events": "event_count", "notfound": "sessions"}
CHART_TABLES = ("source_day", "page_day", "country_day", "device_day")
CHANNEL_NOTES = {"preset:organic": "Organic here means GA4's Organic Search channel.",
                 "preset:social": "Social Media here means GA4's social channels."}
USERS_DAY = "Users can't be added up, so the chart shows them per day only."
USERS_FILTER = "Users per day can't be shown with these filters."
TOTALS_FAIL = "Google Analytics totals did not load. Showing the sum of days."
EVENT_USERS_FAIL = "Users per event did not load. Try again later."
ASSISTANTS = (
    ("chatgpt", "ChatGPT", r"chatgpt|openai"),
    ("perplexity", "Perplexity", r"perplexity"),
    ("gemini", "Gemini", r"gemini|bard"),
    ("copilot", "Copilot", r"copilot"),
    ("claude", "Claude", r"claude|anthropic"),
    ("deepseek", "DeepSeek", r"deepseek"),
    ("grok", "Grok", r"grok"),
    ("mistral", "Mistral", r"mistral"),
    ("meta", "Meta AI", r"meta\.ai"),
    ("other", "Other AI", r""),
)
_ASSIST = [(i, re.compile(rx, re.I)) for i, _, rx in ASSISTANTS if rx]


def assistant(source):
    if not is_ai(source):
        return None
    return next((i for i, rx in _ASSIST if rx.search(source)), "other")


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


def _clamp(value, lo, hi, default):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


def _num(v, nd=2):
    if v is None:
        return None
    r = round(float(v), nd)
    return int(r) if r == int(r) else r


def _users(u, n):
    return int(round(u)) if u is not None and n == 1 else None


def metrics_of(kind, a):
    if kind == "events":
        if a is None:
            return {"event_count": 0, "users": None}
        return {"event_count": int(round(a[0] or 0)), "users": _users(a[1], a[-1])}
    if kind == "notfound":
        if a is None:
            return {"sessions": 0, "views": 0}
        return {"sessions": int(round(a[0] or 0)), "views": int(round(a[1] or 0))}
    if a is None:
        return {"sessions": 0, "engaged": 0, "eng_rate": None, "key_events": 0, "revenue": 0, "users": None}
    s, e = int(round(a[0] or 0)), int(round(a[1] or 0))
    return {"sessions": s, "engaged": e, "eng_rate": round(e / s, 4) if s else None, "key_events": _num(a[2]),
            "revenue": _num(a[3]), "users": _users(a[4], a[-1])}


def change(cur, prev, metric="sessions"):
    if cur is None or prev is None:
        a = None
    else:
        a = round(cur - prev, 4) if metric == "eng_rate" else _num(cur - prev)
    pct = round((cur - prev) / prev * 100, 1) if cur is not None and prev not in (None, 0) else None
    better = None if not a else a > 0
    return {"abs": a, "pct": pct, "better": better, "new": prev in (None, 0) and (cur or 0) > 0}


def _run(ctx, section, fn):
    out = {"section": section, "live": False, "source": None, "range": _range_info(ctx),
           "compare": _compare_info(ctx), "notice": None, "unavailable": None, "warnings": list(ctx.warnings),
           "comparable": comparable(ctx.compare, ctx.range, ctx.earliest)}
    data = Data(ctx)
    try:
        source, payload = fn(data)
        out["source"] = source
        out.update(payload)
    except Unavailable as u:
        out["unavailable"] = {"code": u.code, "message": u.message or MESSAGES.get(u.code, u.code)}
        out["source"] = "live" if u.code == "live_error" else "unavailable"
    except SlowRegex:
        raise StateError("This regex is too slow. Make it simpler.") from None
    out["live"] = data.went_live
    out["warnings"] += [w for w in data.warnings if w not in out["warnings"]]
    return out


def _metric(kind, metric):
    return metric if metric in KIND_METRICS[kind] else DEFAULT[kind]


def _base(kind, a):
    if a is None:
        return 0
    m = metrics_of(kind, a)
    if kind == "notfound":
        return m["sessions"] + m["views"]
    return m[DEFAULT[kind]]


def rank(ctx, kind, items, tab, metric):
    if tab == "all":
        rows = []
        for x in items:
            b = _base(kind, x[1])
            if b > 0:
                v = metrics_of(kind, x[1])[metric]
                rows.append(((v is None, -(v or 0), -b), x))
        rows.sort(key=lambda t: t[0])
        return [x for _, x in rows], None
    if ctx.compare is None:
        return [], NO_COMPARISON
    out = []
    for x in items:
        _, cur, prev = x
        vc, vp = metrics_of(kind, cur)[metric] or 0, metrics_of(kind, prev)[metric] or 0
        bc, bp = _base(kind, cur), _base(kind, prev)
        if tab == "growing" and vc > vp:
            out.append(((0, -vc, -bc) if vp == 0 else (1, -(vc - vp) / vp, -bc), x))
        elif tab == "decaying" and vc < vp:
            out.append((((vc - vp) / vp, -vp, -bp), x))
    out.sort(key=lambda t: t[0])
    return [x for _, x in out], None


def merge(outs):
    cur = outs[0]
    prev = outs[1] if len(outs) > 1 else None
    keys = list(cur)
    if prev:
        keys += [k for k in prev if k not in cur]
    return [(k, cur.get(k), prev.get(k) if prev is not None else None) for k in keys]


class Spec:
    def __init__(self, source, items, make, kind="main", label=None, extra=None):
        self.source = source
        self.items = items
        self.make = make
        self.kind = kind
        self.label = label or (lambda k: str(k))
        self.extra = extra or {}


def _row(ctx, spec, key, cur, prev, metric):
    row = spec.make(key)
    row["cur"] = metrics_of(spec.kind, cur)
    if ctx.compare is None:
        row["prev"] = row["change"] = None
    else:
        row["prev"] = metrics_of(spec.kind, prev)
        row["change"] = change(row["cur"][metric], row["prev"][metric], metric)
    return row


def _prio(ctx):
    if "prio" not in ctx.memo:
        pred = priority_page_predicate(ctx.site, ctx.range)
        domain = ctx.site.domain
        ctx.memo["prio"] = memo(lambda p: bool(page_url(domain, p)) and pred(page_url(domain, p)))
    return ctx.memo["prio"]


def _channel_note(ctx, data, src):
    if src != "page_day":
        return False
    hits = [CHANNEL_NOTES[a.raw] for a in ctx.filters.atoms if a.raw in CHANNEL_NOTES]
    for msg in hits:
        data.warn(msg)
    return bool(hits)


def _pages_keyed(ctx, data):
    src, outs = data.keyed("page_day", ["page"], GA4_MAIN, lambda f, d: f["page"])
    _channel_note(ctx, data, src)
    return src, outs


def spec_pages(ctx, data):
    src, outs = _pages_keyed(ctx, data)
    domain, prio = ctx.site.domain, _prio(ctx)

    def make(p):
        return {"key": p, "label": page_label(p), "url": page_url(domain, p), "filter": page_filter(p),
                "priority": prio(p)}

    return Spec(src, merge(outs), make, label=page_label)


NO_PATH = "(no path)"


def page_label(p):
    return p or NO_PATH


def page_filter(p):
    return f"page:equals:{p}" if p else "page:regex:^$"


def _folders(paths):
    segs = set()
    for p in paths:
        if p.startswith("/"):
            k = p.find("/", 1)
            if k > 1:
                segs.add(p[1:k])
    return segs


def _folder_of(p, segs):
    if not p.startswith("/"):
        return None
    k = p.find("/", 1)
    seg = p[1:k] if k > 1 else p[1:].split("?")[0]
    return seg if seg in segs else None


def _auto_label(p, segs):
    if not p.startswith("/"):
        return page_label(p)
    seg = _folder_of(p, segs)
    return "/" if seg is None else f"/{seg}/"


def _auto_filter(label, segs):
    if label == "/":
        if not segs:
            return "page:regex:^/"
        alt = "|".join(re.escape(s) for s in sorted(segs))
        return f"page:regex:^/(?!({alt})(/|$))"
    if not label.startswith("/"):
        return page_filter("" if label == NO_PATH else label)
    return f"page:regex:^/{re.escape(label[1:-1])}(/|$)"


def _group_preds(ctx, data):
    domain = ctx.site.domain
    out = []
    for g in ContentGroup.objects.filter(site=ctx.site):
        errors = validate_rules(g.rules)
        if errors:
            data.warn(f"Section {g.name} was skipped: {errors[0]}")
            continue
        rules = [r for r in g.rules if r.get("field") == "page"]
        if not rules:
            data.warn(f"Section {g.name} was skipped: GA4 has no queries.")
            continue
        _, pp = compile_rules(rules)
        out.append((g, memo(lambda p, pp=pp: bool(page_url(domain, p)) and pp(page_url(domain, p)))))
    return out


def spec_groups(ctx, data):
    src, outs = _pages_keyed(ctx, data)
    groups = list(ContentGroup.objects.filter(site=ctx.site))
    if groups:
        preds = _group_preds(ctx, data)
        folded = []
        for rows in outs:
            store = {}
            for p, a in rows.items():
                for g, t in list(preds):
                    try:
                        hit = t(p)
                    except SlowRegex:
                        data.warn(f"Section {g.name} was skipped: its regex is too slow.")
                        preds.remove((g, t))
                        continue
                    if hit:
                        merge_into(store, g.id, a)
            folded.append(store)
        live = [g for g, _ in preds]
        by_id = {g.id: g for g in live}

        def make(gid):
            g = by_id[gid]
            return {"id": g.id, "auto": False, "key": g.name, "label": g.name, "filter": f"group:{g.id}",
                    "priority": g.priority}

        prev = folded[1] if len(folded) > 1 else None
        items = [(g.id, folded[0].get(g.id), prev.get(g.id) if prev is not None else None) for g in live]
        return Spec(src, items, make, label=lambda gid: by_id[gid].name, extra={"auto": False})
    segs = _folders([p for rows in outs for p in rows])
    folded = []
    for rows in outs:
        store = {}
        for p, a in rows.items():
            merge_into(store, _auto_label(p, segs), a)
        folded.append(store)

    def make(label):
        return {"id": None, "auto": True, "key": label, "label": label, "filter": _auto_filter(label, segs),
                "priority": False}

    return Spec(src, merge(folded), make, extra={"auto": True})


def spec_sources(ctx, data):
    src, outs = data.keyed("source_day", ["source", "medium"], GA4_MAIN,
                           lambda f, d: f"{f['source']} / {f['medium']}")

    def make(k):
        ai = is_ai(split_sm(k)[0])
        return {"key": k, "label": k, "filter": f"source:equals:{k}", "priority": False, "ai": ai,
                "group": "AI" if ai else ""}

    return Spec(src, merge(outs), make)


def spec_countries(ctx, data):
    src, outs = data.keyed("country_day", ["country"], GA4_MAIN, lambda f, d: f["country"])

    def make(c):
        return {"key": c, "label": country_name(c), "code": c, "iso2": "" if c == "ZZ" else c.lower(),
                "filter": f"country:include:{c}", "priority": False}

    return Spec(src, merge(outs), make, label=country_name)


def spec_devices(ctx, data):
    src, outs = data.keyed("device_day", ["device"], GA4_MAIN, lambda f, d: f["device"])

    def make(d):
        return {"key": d, "label": device_label(d), "code": d, "filter": f"device:include:{d}", "priority": False}

    return Spec(src, merge(outs), make, label=device_label)


KEY_ONLY = gf("isKeyEvent", "EXACT", "true", cs=True)


def spec_events(ctx, data, key_only=True):
    data.need_connected()
    flags = {}

    def kf(f, d):
        name = f["event"]
        flags[name] = flags.get(name, False) or bool(f.get("key"))
        return name if f.get("key") or not key_only else None

    extra = KEY_ONLY if key_only else None
    if data.stored_ok("event_day"):
        src = "event_day"
        outs = data.scan("event_day", kf)
        try:
            louts = data.live(["event", "key"], GA4_EVENTS, kf, extra=extra)
        except Unavailable:
            louts = None
            data.warn(EVENT_USERS_FAIL)
        for n, rows in enumerate(outs):
            lrows = louts[n] if louts else {}
            for k, a in rows.items():
                la = lrows.get(k)
                rows[k] = [a[0], la[1] if la and la[-1] == 1 else None, 1]
    else:
        src, outs = "live", data.live(["event", "key"], GA4_EVENTS, kf, extra=extra)

    def make(name):
        return {"key": name, "label": name, "is_key_event": flags.get(name, False),
                "filter": f"event:include:{name}", "priority": False}

    return Spec(src, merge(outs), make, kind="events", extra={"key_only": key_only})


def spec_notfound(ctx, data):
    src, outs = data.keyed("notfound_day", ["page", "title", "sm"], GA4_NOTFOUND,
                           lambda f, d: (f["page"], f["title"], f["sm"]), dimmap=NOTFOUND_DIMS,
                           extra=ga4src.NOT_FOUND_FILTER)
    titles, sms, ai = {}, {}, Counter()
    folded = []
    for n, rows in enumerate(outs):
        store = {}
        for (p, t, sm), a in rows.items():
            merge_into(store, p, a)
            if n == 0:
                titles.setdefault(p, Counter())[t] += (a[0] or 0) + (a[1] or 0)
                sms.setdefault(p, Counter())[sm] += (a[0] or 0) + (a[1] or 0)
                if is_ai(split_sm(sm)[0]):
                    ai[p] += a[0] or 0
        folded.append(store)
    domain = ctx.site.domain

    def make(p):
        top_sm = sms[p].most_common(1)[0][0] if p in sms else ""
        ai_src = next((split_sm(s)[0] for s, _ in sms.get(p, Counter()).most_common() if is_ai(split_sm(s)[0])), "")
        return {"key": p, "label": page_label(p), "url": page_url(domain, p), "filter": page_filter(p),
                "priority": False,
                "title": titles[p].most_common(1)[0][0] if p in titles else "", "source_medium": top_sm,
                "ai_sessions": ai.get(p, 0), "ai": bool(ai_src), "group": ai_src}

    return Spec(src, merge(folded), make, kind="notfound", label=page_label)


SPECS = {"groups": spec_groups, "pages": spec_pages, "sources": spec_sources, "countries": spec_countries,
         "devices": spec_devices, "events": spec_events, "notfound": spec_notfound}


def _spec(ctx, data, section, key_only=True):
    if section == "events":
        return spec_events(ctx, data, key_only)
    return SPECS[section](ctx, data)


def _list_section(ctx, section, tab, metric, limit, key_only=True):
    tab = tab if tab in TABS else "all"
    kind = KIND[section]
    metric = _metric(kind, metric)
    limit = _clamp(limit, 1, 100, 10)

    def fn(data):
        spec = _spec(ctx, data, section, key_only)
        ranked, notice = rank(ctx, kind, spec.items, tab, metric)
        rows = [_row(ctx, spec, k, c, p, metric) for k, c, p in ranked[:limit]]
        payload = {"tab": tab, "metric": metric, "total_rows": len(ranked), "rows": rows, "notice": notice}
        payload.update(spec.extra)
        return spec.source, payload

    return _run(ctx, section, fn)


def groups(ctx, tab="all", metric="sessions", limit=10):
    return _list_section(ctx, "groups", tab, metric, limit)


def pages(ctx, tab="all", metric="sessions", limit=10):
    return _list_section(ctx, "pages", tab, metric, limit)


def sources(ctx, tab="all", metric="sessions", limit=10):
    return _list_section(ctx, "sources", tab, metric, limit)


def countries(ctx, tab="all", metric="sessions", limit=10):
    return _list_section(ctx, "countries", tab, metric, limit)


def devices(ctx, tab="all", metric="sessions", limit=10):
    return _list_section(ctx, "devices", tab, metric, limit)


def events(ctx, tab="all", metric="event_count", limit=10, key_only=True):
    return _list_section(ctx, "events", tab, metric, limit, key_only)


def notfound(ctx, tab="all", metric="sessions", limit=10):
    return _list_section(ctx, "notfound", tab, metric, limit)


def _days(ctx, data):
    data.need_connected()
    kf = lambda f, d: d  # noqa: E731
    if ctx.filters.empty:
        table = "site_day" if data.has_rows("site_day") else "source_day"
    else:
        table = next((t for t in CHART_TABLES if data.stored_ok(t)), None)
    if table:
        outs = data.scan(table, kf)
        if table == "page_day":
            _channel_note(ctx, data, table)
    else:
        outs = data.live(["date"], GA4_MAIN, kf)
        table = "live"
    days = {}
    for rows in reversed(outs):
        days.update(rows)
    return table, days


def _sum(days, dates, r):
    if r is None:
        return None
    store, seen = {}, False
    d = r.start
    while d <= r.end:
        seen = seen or d in dates
        if d in days:
            merge_into(store, 0, days[d])
        d += ONE_DAY
    if 0 not in store and seen:
        return [0, 0, 0, 0, 0, 1]
    return store.get(0)


def _series(aggs):
    out = {m: [] for m in CHART_METRICS}
    for a in aggs:
        vals = metrics_of("main", a) if a is not None else {}
        for m in CHART_METRICS:
            out[m].append(vals.get(m))
    return out


def _live_totals(ctx, data, src):
    _, python = ctx.filters.split(LIVE_DIMS)
    # channel presets have no exact push
    if python or (src == "page_day" and any(a.raw in CHANNEL_NOTES for a in ctx.filters.atoms)):
        return None
    try:
        rows = data.live_rows([], GA4_MAIN, mark=False)
    except Unavailable:
        data.warn(TOTALS_FAIL)
        return None
    out = [[0, 0, 0, 0, 0, 1] for _ in data.periods()]
    for idx, _, vals in rows:
        out[idx] = [*vals, 1]
    return out


def _buckets(ctx):
    return [{"start": _iso(b.start), "end": _iso(b.end), "partial": b.partial} for b in ctx.buckets]


def _prev_buckets(ctx):
    return [{"start": _iso(b.start), "end": _iso(b.end)} if b else {"start": None, "end": None}
            for b in ctx.prev_buckets]


def chart(ctx):
    def fn(data):
        src, days = _days(ctx, data)
        dates = data.data_dates() | set(days)
        cur_b = [_sum(days, dates, b) for b in ctx.buckets]
        totals = [_sum(days, dates, p) for p in data.periods()]
        live = _live_totals(ctx, data, src)
        if live:
            totals = live
        series = _series(cur_b)
        if "users" in ctx.state.metrics:
            if ctx.granularity != "day":
                data.warn(USERS_DAY)
            elif any(cur_b) and all(v is None for v in series["users"]):
                data.warn(USERS_FILTER)
        cur_m = metrics_of("main", totals[0])
        payload = {
            "buckets": _buckets(ctx), "prev_buckets": None,
            "series": {"cur": series, "prev": None},
            "totals": {"cur": cur_m, "prev": None, "change": None},
            "totals_source": "live" if live else src,
        }
        if ctx.compare is not None:
            payload["prev_buckets"] = _prev_buckets(ctx)
            pbs = [DateRange(b.start, b.end) if b else None for b in ctx.prev_buckets]
            payload["series"]["prev"] = _series([_sum(days, dates, b) for b in pbs])
            prev_m = metrics_of("main", totals[1])
            payload["totals"]["prev"] = prev_m
            payload["totals"]["change"] = {m: change(cur_m[m], prev_m[m], m) for m in CHART_METRICS}
        return src, payload

    return _run(ctx, "chart", fn)


def _ai_days(ctx, data):
    def kf(f, d):
        return d, assistant(f["source"]) or ""

    return data.keyed("source_day", ["date", "source"], GA4_MAIN, kf)


def ai(ctx):
    ids = [i for i, _, _ in ASSISTANTS]
    labels = {i: label for i, label, _ in ASSISTANTS}

    def fn(data):
        src, outs = _ai_days(ctx, data)
        days = {}
        for rows in reversed(outs):
            fresh = {}
            for (d, who), a in rows.items():
                slot = fresh.setdefault(d, {})
                slot[who] = (slot.get(who, 0) or 0) + (a[0] or 0)
            days.update(fresh)
        dates = data.data_dates() | set(days)

        def sums(r):
            if r is None:
                return None
            out, seen = {i: 0 for i in ids}, False
            out["all"] = 0
            d = r.start
            while d <= r.end:
                seen = seen or d in dates
                for who, v in days.get(d, {}).items():
                    out["all"] += v
                    if who:
                        out[who] += v
                d += ONE_DAY
            if not seen:
                return None
            out["total"] = sum(out[i] for i in ids)
            return {k: int(round(v)) for k, v in out.items()}

        cur_t = sums(ctx.range) or {**{i: 0 for i in ids}, "all": 0, "total": 0}
        prev_t = sums(ctx.compare) if ctx.compare is not None else None
        shown = [i for i in ids if cur_t[i] or (prev_t and prev_t[i])]
        keys = ["total"] + shown

        def series(ranges):
            out = {k: [] for k in keys}
            for r in ranges:
                s = sums(r)
                for k in keys:
                    out[k].append(None if s is None else s[k])
            return out

        share = lambda t: round(t["total"] / t["all"], 4) if t and t["all"] else None  # noqa: E731
        payload = {
            "metric": "sessions",
            "assistants": [{"id": i, "label": labels[i]} for i in shown],
            "buckets": _buckets(ctx), "prev_buckets": None,
            "series": {"cur": series(ctx.buckets), "prev": None},
            "totals": {"cur": cur_t, "prev": prev_t},
            "share": {"cur": share(cur_t), "prev": share(prev_t)},
            "change": None,
        }
        if ctx.compare is not None:
            payload["prev_buckets"] = _prev_buckets(ctx)
            payload["series"]["prev"] = series([DateRange(b.start, b.end) if b else None for b in ctx.prev_buckets])
            pt = prev_t or {k: 0 for k in keys}
            payload["change"] = {k: change(cur_t[k], pt[k]) for k in keys}
        return src, payload

    return _run(ctx, "ai", fn)


def _sort_entries(ctx, spec, entries, sort, desc, metric):
    kind = spec.kind
    if sort == "label":
        keyf = lambda e: spec.label(e[0]).lower()  # noqa: E731
    elif sort == "change":
        prop = "pct" if ctx.state.change == "pct" else "abs"
        if ctx.compare is None:
            keyf = lambda e: None  # noqa: E731
        else:
            def keyf(e):
                return change(metrics_of(kind, e[1])[metric], metrics_of(kind, e[2])[metric], metric)[prop]
    else:
        keyf = lambda e: metrics_of(kind, e[1]).get(sort)  # noqa: E731
    keyed = [(keyf(e), e) for e in entries]
    have = [x for x in keyed if x[0] is not None]
    have.sort(key=lambda x: x[0], reverse=desc)
    return [e for _, e in have] + [e for v, e in keyed if v is None]


def _expand_rows(ctx, data, section, tab, metric, sort, desc, search):
    spec = _spec(ctx, data, section)
    ranked, notice = rank(ctx, spec.kind, spec.items, tab, metric)
    capped = len(ranked) > MAX_ROWS
    entries = ranked[:MAX_ROWS]
    if search:
        s = search.lower()
        entries = [e for e in entries if s in spec.label(e[0]).lower()]
    sorts = ("label", "change") + KIND_METRICS[spec.kind]
    if sort not in sorts and tab != "all":
        return spec, entries, notice, capped, None, None
    sort = sort if sort in sorts else metric
    if desc is None:
        desc = sort != "label"
    if tab != "all" or sort != metric or not desc:
        entries = _sort_entries(ctx, spec, entries, sort, desc, metric)
    return spec, entries, notice, capped, sort, desc


def expand(ctx, section, tab="all", metric="sessions", sort=None, desc=None, search="", page=1, per=100):
    if section not in EXPAND_SECTIONS:
        raise StateError(f"Unknown section {section}.")
    tab = tab if tab in TABS else "all"
    kind = KIND[section]
    metric = _metric(kind, metric)
    per = _clamp(per, 1, 500, 100)
    search = (search or "").strip()

    def fn(data):
        spec, entries, notice, capped, s, d = _expand_rows(ctx, data, section, tab, metric, sort, desc, search)
        pages_n = max(1, math.ceil(len(entries) / per))
        pg = _clamp(page, 1, pages_n, 1)
        chunk = entries[(pg - 1) * per: pg * per]
        payload = {"tab": tab, "metric": metric, "sort": s, "dir": None if d is None else ("desc" if d else "asc"),
                   "search": search, "page": pg, "per": per, "pages": pages_n, "total_rows": len(entries),
                   "capped": capped, "columns": ["label", *KIND_METRICS[kind], "change"],
                   "rows": [_row(ctx, spec, k, c, p, metric) for k, c, p in chunk], "notice": notice}
        payload.update(spec.extra)
        return spec.source, payload

    return _run(ctx, section, fn)


FIRST_COLUMN = {"groups": "Section", "pages": "Landing page", "sources": "Source / medium",
                "countries": "Country", "devices": "Device", "events": "Event", "notfound": "Page"}
HEADS = {
    "main": ["Sessions", "Engaged sessions", "Eng. rate", "Key events", "Revenue", "Users"],
    "events": ["Event count", "Users"],
    "notfound": ["Sessions", "Views"],
}


def _cells(kind, m):
    return [m[k] for k in KIND_METRICS[kind]]


def export_rows(ctx, section, tab="all", metric="sessions", sort=None, desc=None, search=""):
    if section not in EXPORT_SECTIONS:
        raise StateError(f"Unknown section {section}.")
    if section == "chart":
        return _export_chart(ctx)
    if section == "ai":
        return _export_ai(ctx)
    tab = tab if tab in TABS else "all"
    kind = KIND[section]
    metric = _metric(kind, metric)
    has_cmp = ctx.compare is not None
    header = [FIRST_COLUMN[section]]
    if section == "events":
        header.append("Key event")
    if section == "notfound":
        header += ["Title", "Source / medium", "AI sessions"]
    header += HEADS[kind] + ([f"Previous {h[0].lower()}{h[1:]}" for h in HEADS[kind]] if has_cmp else [])
    data = Data(ctx)
    try:
        spec, entries, _, _, _, _ = _expand_rows(ctx, data, section, tab, metric, sort, desc, (search or "").strip())
    except Unavailable:
        return header, []

    def rows():
        for key, cur, prev in entries:
            info = spec.make(key)
            line = [info["label"]]
            if section == "events":
                line.append(info["is_key_event"])
            if section == "notfound":
                line += [info["title"], info["source_medium"], info["ai_sessions"]]
            line += _cells(kind, metrics_of(kind, cur))
            if has_cmp:
                line += _cells(kind, metrics_of(kind, prev))
            yield line

    return header, rows()


def _export_chart(ctx):
    out = chart(ctx)
    has_cmp = ctx.compare is not None
    header = ["Date"] + HEADS["main"]
    if has_cmp:
        header += ["Previous date"] + [f"Previous {h[0].lower()}{h[1:]}" for h in HEADS["main"]]
    if out["unavailable"]:
        return header, []
    keys = KIND_METRICS["main"]
    cur, prev = out["series"]["cur"], out["series"]["prev"]
    lines = []
    for n, b in enumerate(out["buckets"]):
        line = [b["start"]] + [cur[k][n] for k in keys]
        if has_cmp:
            line += [out["prev_buckets"][n]["start"] or ""] + [prev[k][n] for k in keys]
        lines.append(line)
    return header, lines


def _export_ai(ctx):
    out = ai(ctx)
    header = ["Date", "AI sessions"]
    if out["unavailable"]:
        return header, []
    shown = out["assistants"]
    header += [a["label"] for a in shown]
    s = out["series"]["cur"]
    return header, [[b["start"], s["total"][n]] + [s[a["id"]][n] for a in shown] for n, b in enumerate(out["buckets"])]


def csv_cell(head, value):
    if value is None:
        return ""
    h = head.lower()
    if isinstance(value, bool):
        return None
    if "eng. rate" in h and isinstance(value, (int, float)):
        return f"{value * 100:.2f}%"
    if ("revenue" in h or "key events" in h) and isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".") if not value.is_integer() else str(int(value))
    return None


def _saved_list(ctx):
    user = ctx.user
    if user is None or not getattr(user, "is_authenticated", False):
        return []
    qs = SavedFilter.objects.filter(user=user).filter(Q(site=ctx.site) | Q(site__isnull=True)).select_related("site")
    return [{"id": sf.id, "name": sf.name, "site": sf.site.domain if sf.site else None, "params": sf.params}
            for sf in qs]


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
    span = {"site": site, "date__gte": ctx.range.start, "date__lte": ctx.range.end}
    codes = (Ga4CountryDay.objects.filter(site=site).values("country").annotate(s=Sum("sessions"))
             .order_by("-s", "-country").values_list("country", flat=True))
    devices = (Ga4DeviceDay.objects.filter(site=site).values("device").annotate(s=Sum("sessions"))
               .order_by("-s", "-device").values_list("device", flat=True))
    srcs = (Ga4SourceDay.objects.filter(**span).values("source", "medium").annotate(s=Sum("sessions"))
            .order_by("-s", "source", "medium").values_list("source", "medium")[:50])
    ev = {}
    for name, key, n in (Ga4EventDay.objects.filter(**span).values("event_name", "is_key_event")
                         .annotate(n=Sum("event_count")).values_list("event_name", "is_key_event", "n")):
        k, c = ev.get(name, (False, 0))
        ev[name] = (k or key, c + (n or 0))
    events = sorted(ev.items(), key=lambda x: (not x[1][0], -x[1][1], x[0]))
    return {
        "site": {"domain": site.domain, "name": site.name, "gsc": bool(site.gsc_property),
                 "bing": bool(site.bing_site_url), "ga4": bool(site.ga4_property)},
        "connected": bool(site.ga4_property),
        "has_revenue": Ga4SiteDay.objects.filter(site=site, revenue__gt=0).exists(),
        "has_key_events": Ga4EventDay.objects.filter(site=site, is_key_event=True).exists(),
        "through": _iso(ctx.through),
        "earliest": _iso(ctx.earliest),
        "min_date": _iso(ctx.floor),
        "query": state_to_query(canon),
        "state": {"range": state.range_id, "start": _iso(state.start), "end": _iso(state.end), "g": ctx.granularity,
                  "cmp": state.compare, "cstart": _iso(state.cstart), "cend": _iso(state.cend),
                  "mw": state.match_weekdays, "chg": state.change, "trend": state.trend, "m": list(state.metrics),
                  "f": [f.raw for f in state.filters]},
        "range": _range_info(ctx),
        "compare": _compare_info(ctx),
        "granularities": ctx.granularities,
        "presets": presets,
        "compare_options": compare_options,
        "chips": ctx.filters.chips,
        "groups": [{"id": g.id, "name": g.name, "priority": g.priority}
                   for g in ContentGroup.objects.filter(site=site)],
        "saved_filters": _saved_list(ctx),
        "countries": [{"code": c, "iso2": "" if c == "ZZ" else c.lower(), "name": country_name(c)} for c in codes],
        "devices": [{"code": d, "label": device_label(d)} for d in devices],
        "sources": [f"{s} / {m}" for s, m in srcs],
        "events": [{"name": n, "is_key_event": k} for n, (k, _) in events],
        "warnings": list(ctx.warnings),
    }
