from dataclasses import replace
from datetime import date, timedelta, timezone as dt_timezone

from django.db.models import F, FloatField, Sum
from django.utils import timezone

from tracker import profiles
from tracker.analytics import indexing as idx
from tracker.analytics.dates import add_months
from tracker.analytics.filters import compile_rules, url_path, validate_rules
from tracker.analytics.rx import SlowRegex
from tracker.analytics.sections import MESSAGES
from tracker.models import ContentGroup, GscPageDay, OppAction

from . import BY_ID, benchmark, cannibal, plan
from . import common as C
from .rules import HELP, reasons

WEEKLY_MIX = {"quick": 5, "decay": 2, "cannibal": 2, "project": 1}
EFFORT_WEIGHT = {"low": 1, "medium": 2, "high": 3}
TABS = ("todo", "done", "dismissed")
KINDS = ("all", "striking", "cannibal", "decay", "ctr")
BUCKETS = ("quick", "decay", "cannibal", "project")
STATUSES = ("done", "dismissed")
PRIORITY_BOOST = 1.5
STEPS = ("striking", "cannibal", "decay", "ctr", "new")
LABELS = {**dict(OppAction.KINDS), "striking": "Close to the top", "cannibal": "Competing pages",
          "decay": "Losing clicks", "ctr": "Low CTR", "lowvalue": "Almost no clicks"}
OLD_TITLES = {"striking": "Improve {}", "cannibal": "Make {} the one page for its queries",
              "ctr": "Rewrite the title of {}", "decay": "Update {}", "lowvalue": "Low value page {}"}
OLD_QUERY_TITLES = {"striking": 'Rank higher for "{}"', "cannibal": 'Pick one page for "{}"',
                    "ctr": 'Rewrite the title for "{}"'}
HOW = {
    "striking": "Impressions of each query x the CTR its better position usually gets, minus the clicks now.",
    "cannibal": "Impressions of each query x the CTR its better position usually gets, minus the clicks now.",
    "ctr": "Impressions of each query x the CTR your pages usually get at that position, minus the clicks now.",
    "decay": "Clicks 2 months ago, corrected for how often people search now, minus the clicks now, for 28 days.",
    "new": "Impressions of each query x the CTR position 6 usually gets, minus the clicks now.",
    "half": "Half of it is counted, because not every change works.",
}
# rows of a task in the list
SHOWN = 12
QUICK_KINDS = ("striking", "ctr")
STATUS_LABELS = {"todo": "To do", "done": "Done", "dismissed": "Dismissed"}
EFFORT_LABELS = {"low": "Low", "medium": "Medium", "high": "High"}
SUGGEST = {"improve": "Improve", "redirect": "Redirect", "remove": "Remove, noindex or merge"}
LOW_CLICKS, LOW_MONTHS = 5, 6
# cannibal's 10% competing share
REDIRECT_SHARE = 0.1
MAX_KEY = 2000
MAX_NOTE = 2000
FIRST_DAY = date(2000, 1, 1)
PLAN_HEADER = ["Status", "Type", "Title", "Query", "Page", "Likely extra clicks per 28 days", "Effort",
               "Confidence", "Score", "Priority", "Why", "What to do", "Queries"]
LOW_HEADER = ["Group", "Page", "Clicks", "Impressions", "Position", "Suggestion", "Redirect to"]


def score(impact, confidence, effort, priority=False):
    s = impact * confidence / EFFORT_WEIGHT[effort]
    return round(s * PRIORITY_BOOST if priority else s, 1)


def bucket_of(item):
    kind = item["kind"]
    if kind == "striking":
        return "project" if item.get("new_page") else "quick"
    return {"ctr": "quick", "decay": "decay", "cannibal": "cannibal"}.get(kind)


# items already sorted by score
def weekly(items, mix=None):
    left = dict(WEEKLY_MIX if mix is None else mix)
    week, taken = [], set()
    for it in items:
        b = bucket_of(it)
        if it.get("status", "todo") != "todo" or left.get(b, 0) <= 0:
            continue
        # one slot per query
        q = it.get("query") if it.get("kind") in QUICK_KINDS else None
        if q:
            if q in taken:
                continue
            taken.add(q)
        left[b] -= 1
        it["bucket"] = b
        week.append(it)
    order = {b: n for n, b in enumerate(BUCKETS)}
    week.sort(key=lambda it: order[it["bucket"]])
    return week


def _iso(dt):
    if dt is None:
        return None
    if timezone.is_naive(dt):
        return dt.isoformat()
    return dt.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def row_json(row):
    return {"id": row.id, "kind": row.kind, "key": row.key, "status": row.status, "note": row.note,
            "updated": _iso(row.updated), "done_on": row.done_on.isoformat() if row.done_on else None}


def _page(url):
    return {"key": url, "label": url_path(url)} if url else None


def _filter(kind, key):
    if plan.on_page(kind, key):
        return f"page:equals:{plan.page_key(key)}"
    return f"query:equals:{key}"


def _failure(u):
    return u.code, u.message or MESSAGES.get(u.code, u.code)


def _no_live_error(out):
    return not any(code == "live_error" for code, _ in out[2].values())


def _work_out(ctx):
    got = {"rate": None, "least": 1, "found": [], "gaps": [], "left": []}
    lost, failed = [], {}
    try:
        got = plan.find(ctx)
    except C.Unavailable as u:
        failed["queries"] = _failure(u)
    try:
        lost = plan.losing(ctx)
    except C.Unavailable as u:
        failed["decay"] = _failure(u)
    return got, lost, failed


def _sources(ctx):
    from tracker.api.computed import remember

    return remember(ctx, "plan", lambda: _work_out(ctx), keep=_no_live_error)


def _item(t, pq, pp):
    near = t["page"]
    prio = bool((near and pp(near)) or any(pq(r["query"]) for r in t["queries"]))
    return {
        "id": None, **t, "page": _page(near), "score": score(t["impact"], t["confidence"], t["effort"], prio),
        "priority": prio, "status": "todo", "note": "", "updated": None, "done_on": None, "bucket": None,
    }


# finished and skipped, any age
def _stub(row):
    on_page = plan.on_page(row.kind, row.key)
    page = plan.page_key(row.key) if on_page else None
    label = url_path(page) if on_page else row.key
    title = (OLD_TITLES if on_page else OLD_QUERY_TITLES).get(row.kind, "{}").format(label)
    return {
        **row_json(row), "title": title, "query": None if on_page else row.key, "page": _page(page), "clicks": None,
        "impressions": None, "position": None, "impact": None, "effort": None, "confidence": None, "score": None,
        "priority": False, "why": "", "new_page": False, "filter": _filter(row.kind, row.key), "bucket": None,
        "queries": [], "query_count": 0, "steps": [], "lost": None, "closest": None,
    }


class Plan:
    def __init__(self, ctx, warn):
        C.web_only(ctx)
        got, lost, failed = _sources(ctx)
        if "queries" in failed:
            raise C.Unavailable(*failed["queries"])
        if "decay" in failed:
            warn(f"{BY_ID['decay']['title']}: {failed['decay'][1]}")
        self.partial = any(code == "live_error" for code, _ in failed.values())
        rows = list(OppAction.objects.filter(site=ctx.site))
        found, self.left = plan.tasks(got, lost, rows, ctx.through, bool(ctx.site.platform))
        pq, pp = C.priority_query(ctx), C.priority_page(ctx)
        self.rate = got["rate"]
        self.items = [_item(t, pq, pp) for t in found] + [_stub(r) for r in rows]


def full_plan(ctx, warn=lambda text: None):
    return Plan(ctx, warn)


def _by_score(it):
    return (-(it["score"] or 0), -(it["impact"] or 0), it["kind"], it["key"])


def _listed(items, tab, kind):
    out = [i for i in items if i["status"] == tab and (kind == "all" or i["kind"] == kind)]
    if tab == "todo":
        return sorted(out, key=_by_score)
    return sorted(out, key=lambda i: i["updated"] or "", reverse=True)


def _benchmark():
    src = getattr(benchmark, "SOURCE", None) or {}
    if not src.get("name"):
        return None
    return {"name": src["name"], "url": src.get("url", ""), "published": src.get("published", "")}


# the page fetches the rest
def _brief(item):
    return {**item, "queries": item["queries"][:SHOWN]}


def task_queries(ctx, kind, key, page=1, per=100):
    def fn(data):
        item = next((i for i in full_plan(ctx, data.warn).items if (i["kind"], i["key"]) == (kind, key)), None)
        rows, pg = C.paginate(item["queries"] if item else [], page, per)
        return "reports", {"kind": kind, "key": key, "rows": rows, "pagination": pg}

    return C.run(ctx, "action", fn)


# the most seen of each reason
def _left(rows):
    out = reasons(r[4] for r in rows)
    for r in out["reasons"]:
        top = sorted((x for x in rows if x[4] == r["key"]), key=lambda x: (-x[2], x[0]))[:3]
        r["examples"] = [x[0] for x in top]
    return out


def left_out(ctx, reason="all", search="", page=1, per=100):
    def fn(data):
        left = full_plan(ctx, data.warn).left
        rows = [r for r in left if reason in ("all", r[4]) and search.lower() in r[0].lower()]
        chunk, pg = C.paginate(rows, page, per)
        return "reports", {"params": {"reason": reason, "search": search}, **reasons(r[4] for r in left),
                           "pagination": pg,
                           "rows": [{"query": q, "clicks": c, "impressions": i, "position": pos, "reason": why,
                                     "help": HELP[why], "page": _page(url)} for q, c, i, pos, why, url in chunk]}

    return C.run(ctx, "action", fn)


def action_report(ctx, tab="todo", kind="all", page=1, per=100):
    def fn(data):
        whole = full_plan(ctx, data.warn)
        items = whole.items
        todo = sorted((i for i in items if i["status"] == "todo"), key=_by_score)
        week = weekly(todo)
        listed = todo if tab == "todo" else _listed(items, tab, "all")
        kinds = dict.fromkeys(KINDS[1:], 0)
        for i in listed:
            kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
        if kind != "all":
            listed = [i for i in listed if i["kind"] == kind]
        rows, pg = C.paginate(listed, page, per)
        counts = {"todo": len(todo), "done": sum(i["status"] == "done" for i in items),
                  "dismissed": sum(i["status"] == "dismissed" for i in items), "kinds": kinds,
                  "steps": {k: sum(any(s["kind"] == k for s in i["steps"]) for i in todo) for k in STEPS}}
        return "reports", {"params": {"tab": tab, "kind": kind}, "counts": counts, "mix": dict(WEEKLY_MIX),
                           "extra": sum(i["impact"] for i in todo), "week": [_brief(i) for i in week], "pagination": pg,
                           "items": [_brief(i) for i in rows], "left_out": _left(whole.left),
                           "how": HOW, "rate": whole.rate, "benchmark": _benchmark(), "partial": whole.partial,
                           "indexing": idx.action_items(ctx.site)}

    return C.run(ctx, "action", fn)


def _window(ctx, months):
    return add_months(ctx.through, -months) + timedelta(days=1), ctx.through


# weaker page -> stronger page
def _weaker(ctx):
    only = replace(ctx, compare=None)
    _, conflicts, store = cannibal._conflicts(only, C.Data(only), 10, 10)
    brand = C.brand_test(ctx)
    lost = {}
    for c in conflicts:
        if c["impact"] <= 0 or (brand is not None and brand(c["query"])):
            continue
        strong, sa = max(c["pages"], key=lambda x: (x[1][0], x[1][1]))
        if not sa[0]:
            continue
        for p, a in c["pages"]:
            if p != strong:
                lost[(p, strong)] = lost.get((p, strong), 0) + a[1]
    best = {}
    for (p, strong), n in lost.items():
        have = best.get(p)
        if have is None or n > have[0] or (n == have[0] and strong < have[1]):
            best[p] = (n, strong)
    totals = dict.fromkeys(best, 0)
    for (_, p), a in store.items():
        if p in totals:
            totals[p] += a[1]
    return {p: strong for p, (n, strong) in best.items() if n >= REDIRECT_SHARE * totals[p]}


def _folders(pages):
    segs = set()
    for p in pages:
        path = p["label"].split("?")[0]
        k = path.find("/", 1)
        if path.startswith("/") and k > 1:
            segs.add(path[1:k])
    return segs


def _folder(label, segs):
    path = label.split("?")[0]
    if not path.startswith("/"):
        return "/"
    k = path.find("/", 1)
    seg = path[1:k] if k > 1 else path[1:]
    return f"/{seg}/" if seg in segs else "/"


def _group(ctx, data, pages):
    rules = []
    for g in ContentGroup.objects.filter(site=ctx.site):
        if validate_rules(g.rules):
            continue
        _, pp = compile_rules(g.rules)
        if pp is not None:
            rules.append((g, pp))
    out, rest = {}, []
    for p in pages:
        home = None
        for g, pp in list(rules):
            try:
                hit = pp(p["key"])
            except SlowRegex:
                rules.remove((g, pp))
                data.warn(f"Section {g.name} was skipped: its regex is too slow.")
                continue
            if hit:
                home = g
                break
        if home is None:
            rest.append(p)
            continue
        out.setdefault(home.id, {"name": home.name, "id": home.id, "auto": False, "priority": home.priority,
                                 "pages": []})["pages"].append(p)
    order = {g.id: n for n, (g, _) in enumerate(rules)}
    named = sorted(out.values(), key=lambda g: order.get(g["id"], len(order)))
    # ungrouped pages by first folder
    segs, folders = _folders(rest), {}
    for p in rest:
        name = _folder(p["label"], segs)
        folders.setdefault(name, {"name": name, "id": None, "auto": True, "priority": False, "pages": []})
        folders[name]["pages"].append(p)
    return named + sorted(folders.values(), key=lambda g: (-len(g["pages"]), g["name"]))


def _low_groups(ctx, data, max_clicks, months):
    C.web_only(ctx)
    if not GscPageDay.objects.filter(site=ctx.site).exists():
        raise C.Unavailable("not_synced")
    start, end = _window(ctx, months)
    C.stored(data, "page_day", start, end)
    if ctx.filters.levels - {"page"}:
        data.warn("Only page filters change the low-value pages.")
    acted = set(OppAction.objects.filter(site=ctx.site, kind="lowvalue").values_list("key_hash", flat=True))
    qs = (GscPageDay.objects.filter(site=ctx.site, date__gte=start, date__lte=end).order_by().values_list("page")
          .annotate(c=Sum("clicks"), i=Sum("impressions"),
                    pw=Sum(F("position") * F("impressions"), output_field=FloatField())).filter(i__gt=0))
    if not data.moves:
        qs = qs.filter(c__lte=max_clicks)
    pred = ctx.filters.page
    pages = []
    rows = (r for r in qs.iterator(chunk_size=20000) if pred is None or pred(r[0]))
    for url, c, i, pw in data.fold(rows, 0, 1):
        if c > max_clicks or OppAction.hash_key(url) in acted:
            continue
        pages.append({"key": url, "label": url_path(url), "url": url, "filter": f"page:equals:{url}",
                      "clicks": c, "impressions": i, "position": round((pw or 0) / i, 1),
                      "suggest": "remove", "target": None})
    pages.sort(key=lambda p: (-p["impressions"], p["clicks"], p["key"]))
    partial = False
    if ctx.site.platform:
        # posts cannot be redirected
        pages = [{**p, "suggest": "improve"} for p in pages[:(len(pages) + 1) // 2]]
    elif pages:
        try:
            weaker = _weaker(ctx)
        except C.Unavailable as u:
            weaker = {}
            partial = u.code == "live_error"
            data.warn(f"Redirect suggestions are missing: {u.message or MESSAGES.get(u.code, u.code)}")
        cut = pages[(len(pages) - 1) // 2]["impressions"]
        for p in pages:
            target = weaker.get(p["key"])
            if target:
                p["suggest"], p["target"] = "redirect", _page(target)
            elif p["impressions"] >= cut:
                p["suggest"] = "improve"
    return (start, end), _group(ctx, data, pages), partial


def low_value(ctx, max_clicks=LOW_CLICKS, months=LOW_MONTHS, page=1, per=100):
    def fn(data):
        (start, end), groups, partial = _low_groups(ctx, data, max_clicks, months)
        flat = [(n, p) for n, g in enumerate(groups) for p in g["pages"]]
        part, pg = C.paginate(flat, page, per)
        out = []
        for n, p in part:
            if not out or out[-1][0] != n:
                g = groups[n]
                out.append((n, {**{k: v for k, v in g.items() if k != "pages"}, "count": len(g["pages"]),
                                "pages": []}))
            out[-1][1]["pages"].append(p)
        return "page_day", {"params": {"max_clicks": max_clicks, "months": months},
                            "window": {"start": start.isoformat(), "end": end.isoformat()},
                            "total": len(flat), "pagination": pg, "groups": [g for _, g in out],
                            "partial": partial}

    return C.run(ctx, "action", fn)


def export_rows(ctx, part="plan", tab="todo", kind="all"):
    data = C.Data(ctx)
    if part == "lowvalue":
        try:
            _, groups, _ = _low_groups(ctx, data, LOW_CLICKS, LOW_MONTHS)
        except C.Unavailable:
            return LOW_HEADER, []
        return LOW_HEADER, [
            [g["name"], p["key"], p["clicks"], p["impressions"], p["position"], SUGGEST[p["suggest"]],
             p["target"]["key"] if p["target"] else None]
            for g in groups for p in g["pages"]]
    try:
        items = full_plan(ctx, data.warn).items
    except C.Unavailable:
        return PLAN_HEADER, []
    return PLAN_HEADER, [
        [STATUS_LABELS[i["status"]], LABELS.get(i["kind"], i["kind"]), i["title"], i["query"],
         i["page"]["key"] if i["page"] else None, i["impact"], EFFORT_LABELS.get(i["effort"]),
         None if i["confidence"] is None else f"{i['confidence']:.2f}", i["score"], i["priority"], i["why"],
         " ".join(f"{s['title']}: {s['text']}" for s in i["steps"]), "; ".join(q["query"] for q in i["queries"])]
        for i in _listed(items, tab, kind)]


def clean_note(note):
    if note is None:
        return None
    if not isinstance(note, str):
        raise ValueError("Note must be text.")
    if len(note) > MAX_NOTE:
        raise ValueError(f"Keep the note under {MAX_NOTE} characters.")
    return note.strip()


def clean_done_on(value):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("Pick a finish date like 2026-11-23.")
    if day > timezone.localdate():
        raise ValueError("The finish date cannot be in the future.")
    return max(day, FIRST_DAY)


def clean_status(status):
    if status not in STATUSES:
        raise ValueError("Status must be done or dismissed.")
    return status


def own_page(site, url):
    return profiles.owns(site, url)


def set_status(site, user, kind, key, status, note="", done_on=None):
    if kind not in C.ACTION_KINDS:
        raise ValueError("Unknown kind.")
    clean_status(status)
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Key is missing.")
    if len(key) > MAX_KEY:
        raise ValueError("Key is too long.")
    if plan.on_page(kind, key) and not own_page(site, plan.page_key(key)):
        raise ValueError(f"This is not a page of {site.label}.")
    defaults = {"key": key, "status": status, "user": user if getattr(user, "is_authenticated", False) else None}
    note = clean_note(note)
    if note is not None:
        defaults["note"] = note
    if done_on is not None and status == "done":
        defaults["done_on"] = clean_done_on(done_on)
    row, _ = OppAction.objects.update_or_create(site=site, kind=kind, key_hash=OppAction.hash_key(key),
                                                defaults=defaults)
    return row
