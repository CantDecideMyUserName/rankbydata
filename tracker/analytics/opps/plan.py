import math
import re
from collections import defaultdict
from dataclasses import replace
from datetime import timedelta
from difflib import get_close_matches
from operator import add

from django.db.models import Sum
from django.utils import timezone

from tracker.analytics.data import add_into
from tracker.analytics.filters import url_path
from tracker.models import GscSiteDay

from . import benchmark as B
from . import common as C
from . import decay
from . import rules as R
from . import words as W
from .striking import pair_source

LAST_POSITION = 20.4
SEEN = 10
# weight of the site's own rate
PRIOR = 5
SITE_PRIOR, SITE_RATE = 20, 0.6
RATE_LIMITS = (0.1, 1.5)
LOW_RATE = 0.5
MIN_EXPECTED = 4
# lower down a title hardly shows
TITLE_POSITION = 6.4
RIVAL_SHARE = 0.2
GAP_COVER, GAP_TARGET, GAP_SEEN = 0.5, 6, 100
TYPO = 20
DONE_REST = 56
PAGE_KINDS = ("decay", "lowvalue")
ROUND = re.compile(r"#\d+$")
STEP_SHARE = 0.15
EFFORT = {"ctr": "low", "striking": "medium", "cannibal": "medium", "decay": "medium", "new": "high"}
TRUST = {"ctr": 0.7, "striking": 0.8, "cannibal": 0.6, "decay": 0.7, "new": 0.5}


def least_gain(clicks28):
    return min(25, max(1, round(clicks28 / 1500)))


def next_position(position):
    n = B.whole_position(position)
    return max(1 if n <= 2 else 2, (n + 1) // 2)


def site_rate(queries):
    got = usual = 0
    for c, i, pos in queries:
        if pos <= 10.5 and i >= SEEN:
            got, usual = got + c, usual + i * B.expected_ctr(pos)
    return min(1.5, max(0.2, (got + SITE_PRIOR * SITE_RATE) / (usual + SITE_PRIOR)))


# not every change works
def half(likely, impressions, clicks):
    return max(0, likely * impressions - clicks) / 2


# how one query could earn more
def chance(clicks, impressions, position, rate):
    ctr, bench = clicks / impressions, B.expected_ctr(position)
    usual, out = bench * rate, None
    if position <= TITLE_POSITION and ctr < LOW_RATE * usual and impressions * usual >= MIN_EXPECTED:
        out = {"kind": "ctr", "target": None, "likely": usual, "usual": usual, "gain": half(usual, impressions, clicks)}
    if position > 3:
        own = (clicks + PRIOR * rate) / (bench * impressions + PRIOR)
        own = min(RATE_LIMITS[1], max(RATE_LIMITS[0], own))
        target = next_position(position)
        likely = B.expected_ctr(target) * own
        gain = half(likely, impressions, clicks)
        if gain > 0 and (out is None or gain > out["gain"]):
            out = {"kind": "striking", "target": target, "likely": likely, "usual": usual, "gain": gain}
    return out


class Pages:
    def __init__(self, rules, urls, ranking):
        self.rules, self.words = rules, {}
        for p in urls:
            self.words[p] = {W.stem(w) for w in W.path_words(p) if w not in W.STOP}
        self.path = {p: frozenset(ws) for p, ws in self.words.items()}
        for q, p in ranking:
            self.words[p] |= W.topic(q)
        self.on, self.near, self.typo, self.have = defaultdict(set), defaultdict(list), {}, {}
        for p, ws in self.words.items():
            for w in ws:
                self.on[w].add(p)
        for w in self.on:
            self.near[w[:4]].append(w)

    def having(self, word):
        if len(word) < 4:
            return self.on.get(word, ())
        if word not in self.have:
            self.have[word] = {p for w in self.near.get(word[:4], ()) if W.alike(w, word) for p in self.on[w]}
        return self.have[word]

    # its rarest word is nowhere, misspelled neither
    def missing(self, q):
        ws = W.topic(q)
        if not ws:
            return False
        rare = max(ws, key=lambda w: (self.rules.weight(w), w))
        return not self.having(rare) and not get_close_matches(rare, self.on, 1, 0.8)

    # "tral pass" beside many "trail pass"
    def misspelt(self, q):
        for w in W.topic(q):
            if w not in self.typo:
                seen = self.rules.seen
                self.typo[w] = any(v != w and seen.get(v, 0) > TYPO * seen.get(w, 1)
                                   for v in get_close_matches(w, self.on, 3, 0.8))
            if self.typo[w]:
                return True
        return False

    # every word is in the address
    def names(self, page, q):
        host = W.squash(page.split("//")[-1].strip("/")) if not self.path[page] else ""
        if host:
            return all(w in host for w in W.topic(q))
        return all(any(W.alike(w, v) for v in self.path[page]) for w in W.topic(q))

    # 1 means every word is covered
    def closest(self, q):
        ws, score = W.topic(q), defaultdict(float)
        if not ws:
            return 1.0, None
        weights = [self.rules.weight(w) for w in ws]
        for w, weight in zip(ws, weights):
            for p in self.having(w):
                score[p] += weight
        if not score:
            return 0.0, None
        best = max(score.values())
        page = min((p for p, v in score.items() if v == best), key=lambda p: (len(self.words[p]), p))
        return best / sum(weights), page


def page_pairs(raw):
    urls, pairs = {p: W.page_url(p) for _, p in raw}, defaultdict(dict)
    for (q, p), a in raw.items():
        pages, url = pairs[q], urls[p]
        pages[url] = tuple(map(add, pages[url], a)) if url in pages else a
    return pairs


def _tables(ctx, data):
    source = C.need(ctx, "query", data)
    queries, _ = data.keyed(source, ("query",))
    raw, _ = data.keyed(pair_source(ctx, data), ("query", "page"))
    return queries, page_pairs(raw)


# spellings of one query share a page
def _main_pages(queries, pairs):
    groups = {}
    for q in queries:
        if q not in pairs:
            continue
        k = W.same(q)
        if k not in groups:
            groups[k] = pairs[q]
            continue
        merged = {p: list(a) for p, a in groups[k].items()}
        for p, a in pairs[q].items():
            add_into(merged, p, *a)
        groups[k] = merged
    return {k: min(pages, key=lambda p: (-pages[p][0], -pages[p][1], p)) for k, pages in groups.items()}


def _sharing(pages, main):
    total = sum(a[1] for a in pages.values())
    out = [{"page": p, "share": round(a[1] / total, 3), "position": round(a[2] / a[3], 1), "clicks": a[0],
            "impressions": a[1]} for p, a in pages.items()
           if a[3] and a[1] >= RIVAL_SHARE * total and a[2] <= LAST_POSITION * a[3]]
    out.sort(key=lambda x: (x["page"] != main, -x["impressions"], x["page"]))
    return out if len(out) > 1 and out[0]["page"] == main else []


# two pages, one winner everywhere
def _agree(found):
    wins = defaultdict(float)
    for r in found:
        for x in r["rivals"][1:]:
            wins[(r["page"], x["page"])] += r["gain"]
    for r in found:
        better = [x for x in r["rivals"][1:] if wins[(x["page"], r["page"])] > wins[(r["page"], x["page"])]]
        if better:
            r["page"] = max(better, key=lambda x: wins[(x["page"], r["page"])])["page"]
            r["rivals"].sort(key=lambda x: (x["page"] != r["page"], -x["impressions"], x["page"]))


# searches about the same thing
def alike_groups(rules, wide):
    groups = []
    for r in sorted(wide, key=lambda r: (-r["impressions"], r["query"])):
        ws = {w for w in W.topic(r["query"]) if rules.weight(w) > 2.3} or W.topic(r["query"])
        for g in groups:
            shared = sum(any(W.alike(w, v) for v in g["words"]) for w in ws)
            size = sorted((len(ws), len(g["words"])))
            if shared >= 0.6 * size[0] and (shared > 1 or size == [1, 1] or size == [1, 2]):
                g["rows"].append(r)
                break
        else:
            groups.append({"words": ws, "rows": [r]})
    return [g["rows"] for g in groups]


def _new_pages(rules, wide, rate, scale):
    out = []
    for rows in alike_groups(rules, wide):
        size = sum(r["impressions"] for r in rows)
        if size * scale < GAP_SEEN:
            continue
        likely = B.expected_ctr(GAP_TARGET) * rate
        for r in rows:
            r.update(kind="new", target=GAP_TARGET, likely=round(likely, 4), usual=None,
                     gain=half(likely, r["impressions"], r["clicks"]) * scale)
        out.append(rows)
    return out


# no page answers it
def no_page(pages, q, pos):
    if pos <= 10.5:
        return False, None
    cover, near = pages.closest(q)
    return cover < GAP_COVER and pages.missing(q), near


# searches worth a look, and the rest
def split(rules, queries, mains, scale):
    known, left = [], []
    for q, (c, i, pw, pi) in queries.items():
        if not pi or i * scale < SEEN:
            continue
        pos = pw / pi
        page = mains.get(W.same(q))
        why = rules.reason(q, pos, [page] if page else ())
        if not why:
            known.append((q, c, i, pos, page))
        elif pos <= LAST_POSITION:
            left.append((q, c, i, round(pos, 1), why, page))
    return known, left


def site_pages(rules, pairs, known, scale):
    return Pages(rules, {p for ps in pairs.values() for p in ps},
                 [(q, p) for q, _, i, pos, p in known if p and pos <= 10.5 and i * scale >= R.MIN_IMPRESSIONS])


# heavy part, same for everyone
def find(ctx):
    ctx = replace(ctx, compare=None)
    data = C.Data(ctx)
    queries, pairs = _tables(ctx, data)
    scale = 28 / ctx.range.days
    rules, mains = R.rules(ctx), _main_pages(queries, pairs)
    known, left = split(rules, queries, mains, scale)
    rate = site_rate([(c, i, pos) for _, c, i, pos, _ in known])
    pages = site_pages(rules, pairs, known, scale)
    found, wide = [], []
    for q, c, i, pos, page in known:
        row = {"query": q, "clicks": c, "impressions": i, "position": round(pos, 1), "page": page}
        alone, near = no_page(pages, q, pos)
        if alone:
            wide.append({**row, "closest": near or page})
            continue
        if pos > LAST_POSITION or not page:
            continue
        got = chance(c, i, pos, rate)
        bench = B.expected_ctr(pos)
        if pos < 3.5 and i * bench >= MIN_EXPECTED and c / i < 0.1 * bench:
            left.append((q, c, i, round(pos, 1), "top", page))
            continue
        if got is None or got["gain"] * scale < 0.5 or i * scale < R.MIN_IMPRESSIONS:
            if got is not None:
                left.append((q, c, i, round(pos, 1), "small", page))
            continue
        rivals = _sharing(pairs[q], page) if pos > 2.5 else []
        if rivals and got["kind"] == "striking":
            got["kind"] = "cannibal"
        found.append({**row, **got, "likely": round(got["likely"], 4), "usual": round(got["usual"], 4),
                      "gain": got["gain"] * scale, "rivals": rivals,
                      "named": pages.names(page, q)})
    _agree(found)
    gaps = _new_pages(rules, wide, rate, scale)
    clicks = GscSiteDay.objects.filter(site=ctx.site, date__gte=ctx.range.start, date__lte=ctx.range.end).aggregate(
        c=Sum("clicks"))["c"] or 0
    return {"rate": round(rate, 2), "least": least_gain(clicks * scale), "found": found, "gaps": gaps, "left": left}


# pages losing more than demand
def losing(ctx):
    held = {}

    def fn(data):
        src, wins, _, rows = decay._rows(ctx, data, 10)
        held["rows"], held["days"] = rows, wins[0].days
        return src, {}

    gone = decay._run(ctx, fn).get("unavailable")
    if gone:
        raise C.Unavailable(gone["code"], gone["message"])
    keep = ("clicks", "before", "lost", "d2", "yoy", "impressions", "before_impressions", "position", "searches",
            "recoverable")
    return [{**{k: r[k] for k in keep}, "page": W.page_url(r["key"]), "top": r["top_queries"],
             "gain": r["recoverable"] / 2 * 28 / held["days"], "days": held["days"]}
            for r in held["rows"] if not (r["yoy"] is not None and r["yoy"] >= 0)]


def _n(n, word, many=None):
    return f"{n:,} {word if n == 1 else many or word + 's'}"


def _pct(x):
    x *= 100
    return f"{x:.1f}%" if x < 10 else f"{x:.0f}%"


# different searches, not spellings
ODD = re.compile(r"[^\w\s£$€%&'/-]")


def _names(rows, n=3):
    out, seen = [], []
    # short clean queries make headings
    for r in sorted(rows, key=lambda r: len(r["query"].split()) > 8 or bool(ODD.search(r["query"]))):
        ws = W.topic(r["query"])
        if any(len(ws & v) >= 0.7 * max(len(ws | v), 1) for v in seen):
            continue
        seen.append(ws)
        out.append(f'"{r["query"]}"')
        if len(out) == n:
            break
    return out[0] if len(out) == 1 else ", ".join(out[:-1]) + " and " + out[-1]


def _place(rows):
    at = [r["position"] for r in rows]
    return f"position {at[0]}" if len(at) == 1 else f"positions {min(at)} to {max(at)}"


def _label(page):
    label = url_path(page)
    return "your homepage" if label == "/" else label


POST_FRESH = "Post a new version of it, or bring its title and text up to date."


# posts have titles and text only
def _post_text(kind, rows, label, lost, others=()):
    if kind == "new":
        return f"Make one post about {_names(rows)}."
    if kind == "striking":
        return f"Use the words {_names(rows)} in the title and the text of the post."
    if kind == "cannibal":
        return (f"Use these words in the title and the text of {label}, and other words on "
                f"{' and '.join(_label(p) for p in others)}.")
    if not lost["impressions"]:
        return "Look if the post is still public."
    return POST_FRESH + (f" Start with {_names(lost['top'])}." if lost["top"] else "")


# title, what to do, why
def _step(kind, rows, label, lost, social=False):
    many, size = len(rows) > 1, sum(r["impressions"] for r in rows)
    if kind == "ctr":
        now, usual = sum(r["clicks"] for r in rows) / size, sum(r["usual"] * r["impressions"] for r in rows) / size
        return ("Rewrite the title and description", f"Use the words of {_names(rows)}, and say what the page gives.",
                f"{_n(len(rows), 'query', 'queries')} {'get' if many else 'gets'} a {_pct(now)} CTR. Your pages "
                f"usually get {_pct(usual)} at the same positions.")
    if kind == "striking":
        text, rest = [], [r for r in rows if not r["named"]]
        on = [r for r in rows if r["named"]]
        if rest:
            text.append(f"Add a heading and a direct answer for {_names(rest)}.")
        if on:
            text.append(f"Link to it from your related pages with the words {_names(on, 2)}.")
        return ("Rank higher" if on and not rest else "Answer more queries on the page",
                _post_text(kind, rows, label, lost) if social else " ".join(text),
                f"{_n(len(rows), 'query', 'queries')} at {_place(rows)}, with {size:,} impressions and "
                f"{_n(sum(r['clicks'] for r in rows), 'click')}.")
    if kind == "cannibal":
        others = defaultdict(int)
        for r in rows:
            for x in r["rivals"][1:]:
                others[x["page"]] += x["impressions"]
        top = sorted(others, key=lambda p: (-others[p], p))
        links = " and ".join(_label(p) for p in top[:2])
        return ("Make this the one page for the query",
                _post_text(kind, rows, label, lost, top[:2]) if social else
                f"Link {links} to {label} with these words, and take them out of the title and headings there.",
                f"{_n(len(top) + 1, 'page')} of yours show for {_names(rows, 2)}. "
                f"{_label(top[0])} takes {_pct(others[top[0]] / size)} of the impressions.")
    if not lost["impressions"]:
        return ("Check that the page still opens",
                _post_text(kind, rows, label, lost) if social else "Look for a redirect, a noindex tag or an error.",
                f"It had {lost['before_impressions']:,} impressions in the 2 months before and none since.")
    why = f"Clicks dropped from {lost['before']:,} to {lost['clicks']:,} in 2 months"
    if lost["searches"] is not None and lost["searches"] <= -15:
        why += f". Searches dropped {abs(round(lost['searches']))}%, which explains only part of it"
    elif lost["searches"] is not None:
        why += ", while people search as much as before"
    text = "Check the facts and dates, and add what newer pages cover."
    if lost["top"]:
        text += f" Start with {_names(lost['top'])}."
    return "Update the page", _post_text(kind, rows, label, lost) if social else text, why + "."


def _title(kind, rows, label, lost):
    if kind == "ctr":
        return f"Rewrite the title of {label}"
    if kind == "decay":
        if not lost["impressions"]:
            return f"Check {label}, it no longer shows on Google"
        return f"Update {label}, clicks down {abs(round(lost['d2']))}%"
    best = f'"{rows[0]["query"]}"'
    if kind == "cannibal":
        return f"Make {label} the one page for {best}"
    more = f" and {len(rows) - 1} more" if len(rows) > 1 else ""
    return f"Improve {label} for {best}{more}"


def _totals(rows):
    i = sum(r["impressions"] for r in rows)
    return {"clicks": sum(r["clicks"] for r in rows), "impressions": i,
            "position": round(sum(r["position"] * r["impressions"] for r in rows) / i, 1) if i else None}


def _shown(rows):
    keep = ("query", "clicks", "impressions", "position", "kind", "target", "usual", "likely")
    return [{**{k: r.get(k) for k in keep},
             "ctr": round(r["clicks"] / r["impressions"], 4), "gain": round(r["gain"], 1),
             "rivals": [{**x, "label": url_path(x["page"])} for x in r.get("rivals") or []]} for r in rows]


def _task(kind, key, rows, impact, seen, **more):
    trust = TRUST["new" if more.get("new_page") else kind]
    more.setdefault("query", rows[0]["query"] if rows else None)
    return {"kind": kind, "key": key, "impact": round(impact),
            "confidence": round(trust * min(1.0, math.log10(1 + seen) / 3), 2), "queries": _shown(rows),
            "query_count": len(rows), **more}


def _page_task(page, rows, lost, social=False):
    label = _label(page)
    rows = sorted(rows, key=lambda r: (-r["gain"], -r["impressions"], r["query"]))
    by = defaultdict(list)
    for r in rows:
        by[r["kind"]].append(r)
    gains = {k: sum(r["gain"] for r in v) for k, v in by.items()}
    total = sum(gains.values())
    if lost:
        gains["decay"] = lost["gain"]
    order = sorted(gains, key=lambda k: (-gains[k], k))
    kind, impact = order[0], max(total, lost["gain"] if lost else 0)
    steps, page_size = [], {k: lost[k] for k in ("clicks", "impressions", "position")} if lost else None
    for k in order:
        if k != kind and gains[k] < STEP_SHARE * impact:
            continue
        what, text, why = _step(k, by[k], label, lost, social)
        steps.append({"kind": k, "title": what, "text": text, "why": why, "gain": round(gains[k]),
                      "queries": len(by[k]), **(_totals(by[k]) if by[k] else page_size)})
    size = _totals(rows) if rows else page_size
    more = {"title": _title(kind, by[kind] or rows, label, lost), "page": page, **size,
            "effort": EFFORT[kind], "why": steps[0]["why"], "steps": steps, "filter": f"page:equals:{page}",
            "new_page": False, "closest": None,
            "lost": {**{k: lost[k] for k in ("before", "clicks", "searches", "recoverable", "days")},
                     "queries": lost["top"]} if lost else None}
    if not rows and lost["top"]:
        more["query"] = lost["top"][0]["query"]
    return _task(kind, page, rows, impact, size["impressions"] or (lost or {}).get("before_impressions") or 0, **more)


def _new_task(rows, social=False):
    rows = sorted(rows, key=lambda r: (-r["impressions"], r["query"]))
    size, top, near = _totals(rows), rows[0], rows[0]["closest"]
    best = min(r["position"] for r in rows)
    why = (f"{_n(len(rows), 'query', 'queries')} with {size['impressions']:,} impressions, best position {best}. No "
           "page is about them.")
    text = f"Cover {_names(rows)} on one page, and link to it from "
    text += f"{_label(near)}, the closest page you have." if near else "your related pages."
    if social:
        text = _post_text("new", rows, "", None)
    steps = [{"kind": "new", "title": "Write one page for these queries", "text": text, "why": why,
              "gain": round(sum(r["gain"] for r in rows)), "queries": len(rows), **size}]
    return _task("striking", top["query"], rows, steps[0]["gain"], size["impressions"], new_page=True,
                 title=f'Write a page about "{top["query"]}"', page=None, **size, effort=EFFORT["new"], why=why,
                 steps=steps, filter=f"query:equals:{top['query']}", lost=None,
                 closest={"key": near, "label": url_path(near)} if near else None)


def on_page(kind, key):
    return kind in PAGE_KINDS or key.startswith(("http://", "https://"))


# later rounds end in #2, #3
def page_key(key):
    return ROUND.sub("", key)


class Acted:
    # counted in days with data
    def __init__(self, rows, through):
        since = through - timedelta(days=DONE_REST)
        self.keys = {(r.kind, r.key) for r in rows}
        self.pages, self.queries, self.old, self.ever = set(), set(), set(), set()
        for r in rows:
            skipped = r.status == "dismissed"
            fresh = not skipped and (r.done_on or timezone.localdate(r.updated)) > since
            if on_page(r.kind, r.key):
                page = W.page_url(r.key)
                if fresh or (skipped and r.kind not in PAGE_KINDS):
                    self.pages.add(page)
                elif skipped and r.kind == "decay":
                    self.old.add(page)
                continue
            self.ever.add(W.same(r.key))
            if fresh or skipped:
                self.queries.add(W.same(r.key))

    # a second round keeps the first
    def key(self, kind, key):
        n, out = 1, key
        while (kind, out) in self.keys:
            n += 1
            out = f"{key}#{n}"
        return out


# light part, after done and skipped
def tasks(got, lost, rows, through, social=False):
    acted, by_page, out, left = Acted(rows, through), defaultdict(list), [], list(got["left"])
    drop = lambda r, why: left.append((r["query"], r["clicks"], r["impressions"], r["position"], why, r["page"]))
    for r in got["found"]:
        if r["page"] in acted.pages or W.same(r["query"]) in acted.queries:
            drop(r, "acted")
        else:
            by_page[r["page"]].append(r)
    losses = {}
    for x in lost:
        if x["gain"] >= got["least"] and x["page"] not in acted.pages | acted.old:
            losses[x["page"]] = x
    for page in sorted(set(by_page) | set(losses)):
        t = _page_task(page, by_page.get(page, []), losses.get(page), social)
        if t["impact"] < got["least"]:
            for r in by_page[page]:
                drop(r, "small")
            continue
        t["key"] = acted.key(t["kind"], page)
        out.append(t)
    for g in got["gaps"]:
        t = _new_task(g, social)
        if any(W.same(r["query"]) in acted.ever for r in g):
            continue
        if t["impact"] >= got["least"]:
            out.append(t)
    left.sort(key=lambda x: (-x[2], x[0]))
    return out, left
