import math
import re
from collections import Counter
from datetime import timedelta
from functools import lru_cache

from django.db.models import F, FloatField, Q, Sum
from django.utils import timezone

from moved.join import moves_of
from tracker.models import GscQueryDay, GscQueryPageDay

from .dates import DAY, data_bounds
from .opps import words as W

DAYS = 28
LIMIT = 20
# fewer impressions move by chance
FIRM = 20
# days Google runs behind
BEHIND = (2, 7)
MESSAGES = {
    "no_data": "There is no Google data from before this change",
    "no_match": "No search of ours is close to this page",
    "waiting": "There are no days after this change yet",
}

SAME = {"1st": "first", "2nd": "second", "3rd": "third", "ltd": "limited"}
# "group ride australia" stays different
PLACES = frozenset("first new old big usa us australia australian america american british india million thousand"
                   .split())
FILLER = (W.GENERIC - PLACES) | frozenset(
    "know known everything anything something nothing everyone understand find tell think happen happens happened "
    "happening see here there more most really actually ok okay hi hello please thanks".split())
FILLER_STEMS = frozenset(W.stem(w) for w in FILLER)
EMPTY = frozenset({"hom", "homepag", "welcom"})
PART = re.compile(r"\s*[|»·•\u2013\u2014:]\s*|\s+-\s+|\?\s+|(?<=[a-z]{3})\.\s+")

COMMON = 0.2
COMMON_WEIGHT = 0.02
TOP_WEIGHT = 0.6
UNKNOWN_WEIGHT = 0.3
LATER_PART = 0.7
OTHER_NAME = 0.15
MAIN = 0.45
COVERED = 0.5
OFF_TOPIC = 0.7
LONE_WORD = 0.75
CLOSEST = 1.4
NEAR_BEST = 0.7
STILL_NEAR = 0.2
ENOUGH = 0.45
SEEN = 3
APART = 0.06


def _words(text):
    return [SAME.get(w, w) for w in W.words(W.YEAR.sub(" ", W.SPAN.sub(" ", text)))]


def _stems(ws):
    return {W.stem(w) for w in ws if w not in W.STOP}


def _names(*names):
    out = set()
    for name in names:
        name = name.lower().removeprefix("www.")
        out |= {W.squash(name), W.squash(name.split(".")[0])}
    return out - {""}


def _spans(ws, names):
    return {(a, b) for a in range(len(ws)) for b in range(a + 1, len(ws) + 1) if "".join(ws[a:b]) in names}


# its words, telling ones as stems
@lru_cache(maxsize=32768)
def _asked(query):
    ws = tuple(_words(query))
    return ws, frozenset(W.stem(w) for w in ws if w not in W.STOP and w not in FILLER)


# "lake transaction fee ltf" explains ltf
def _short_forms(ws):
    first = "".join(w[0] for w in ws)
    for n, w in enumerate(ws):
        if not 3 <= len(w) <= 5 or not w.isalpha() or w in W.STOP:
            continue
        at = first.find(w)
        while at >= 0:
            span = ws[at:at + len(w)]
            if not at <= n < at + len(w) and all(len(x) > 1 or x == "a" for x in span):
                yield W.stem(w), frozenset(W.stem(x) for x in span if x not in W.STOP and x not in FILLER)
            at = first.find(w, at + 1)


class Page:
    def __init__(self, url, title="", h1="", names=frozenset()):
        folders = [_words(p) for p in re.sub(r"^https?://[^/]+", "", url).split("?")[0].split("#")[0].split("/")]
        folders = [[w for w in ws if w not in ("html", "htm", "php", "index")] for ws in folders if ws]
        path = [w for ws in folders for w in ws]
        # name can be the topic
        names = names - {"".join(path[a:b]) for a, b in _spans(path, names)}

        def clean(ws):
            cut = {n for a, b in _spans(ws, names) for n in range(a, b)}
            return [w for n, w in enumerate(ws) if n not in cut]

        slug = clean(folders[-1]) if folders else []
        if not any(c.isalpha() for w in slug for c in w):
            slug = []
        parts = [ws for ws in (clean(_words(p)) for p in PART.split(title)) if ws]
        h1_words = clean(_words(h1))
        main = _stems(slug) | _stems(parts[0] if parts else [])
        found = {}

        def add(ws, trust):
            for s in _stems(ws):
                found.setdefault(s, []).append(trust)

        add(slug, 1)
        for n, ws in enumerate(parts):
            brand = 0 < n == len(parts) - 1 and len(ws) <= 5 and not _stems(ws) & main
            add(ws, 1 if not n else OTHER_NAME if brand else LATER_PART)
        add(h1_words, 1 if not main else LATER_PART if _stems(h1_words) & main else OTHER_NAME)
        # said twice, trusted more
        self.trust = {s: min(2, max(t) + 0.25 * (len(t) - 1)) for s, t in found.items()}
        self.folders = {s for ws in folders[:-1] for s in _stems(clean(ws))} - set(self.trust)
        said = [k for k in (_stems(slug), _stems(w for ws in parts for w in ws), _stems(h1_words)) if k]
        self.agreed = {s for s in found if sum(s in k for k in said) >= min(2, len(said))}
        self.years = frozenset(W.years(f"{title} {h1}") or W.years(url.rstrip("/").rsplit("/", 1)[-1]))


def _alike(a, b):
    return a == b or (min(len(a), len(b)) >= 6 and (a.startswith(b) or b.startswith(a)))


class Matcher:
    def __init__(self, page, data, years, ours=frozenset()):
        self.page, self.data, self.ours = page, data, ours
        self.years = page.years or years
        self.asked = {q: _asked(q) for q in data}
        self.uses = Counter(s for _, ws in self.asked.values() for s in ws)
        n = len(self.asked) + 1
        # words used everywhere tell nothing
        self.weight = {s: COMMON_WEIGHT if c >= COMMON * n else min(TOP_WEIGHT, math.log(n / (c + 1)) / math.log(n))
                       for s, c in self.uses.items()}
        self.trust = dict(page.trust)
        self.short = self._learn()
        self.score = {s: self.weight.get(s, UNKNOWN_WEIGHT) * t for s, t in self.trust.items() if s not in FILLER_STEMS}
        self._near, self._with, self._pairs = {}, {}, {}
        known = [v for s, v in self.score.items() if s in self.weight]
        self.main = MAIN * max(known) if known else None
        sure = [v for s, v in self.score.items() if s in page.agreed and self.weight.get(s, 1) > COMMON_WEIGHT]
        self.whole = sum(sorted(sure or self.score.values(), reverse=True)[:2])
        self.telling = {s for s in page.agreed if s in self.score and self.weight.get(s, 0) > COMMON_WEIGHT}

    def _learn(self):
        short = {}
        for ws, _ in self.asked.values():
            for w, long in _short_forms(ws):
                if len(long) > 1 and self.weight.get(w, 0) > COMMON_WEIGHT:
                    short.setdefault(w, set()).add(long)
        for w, longs in short.items():
            for long in longs:
                if w in self.trust:
                    for s in long:
                        self.trust.setdefault(s, self.trust[w])
                elif long <= set(self.trust):
                    self.trust[w] = min(self.trust[s] for s in long)
        return [(w, long) for w, longs in short.items() for long in longs if w in self.trust]

    def near(self, s):
        if s not in self._near:
            self._near[s] = s if s in self.trust else next((p for p in self.trust if _alike(s, p)), None)
        return self._near[s]

    def on_page(self, s):
        return self.near(s) is not None or s in self.page.folders

    # "trail pass" for tpdt
    def _half(self, ws, long):
        part = ws & long
        return len(part) * 2 >= len(long) and all(self.weight[s] <= COMMON_WEIGHT for s in part)

    # how close, every word covered
    def _close(self, ws):
        got = missed = close = 0
        hits, led, other = set(), False, False
        for s in ws:
            w, p = self.weight[s], self.near(s)
            if not self.on_page(s):
                missed += w
                other |= w <= COMMON_WEIGHT
                continue
            got += w
            if p is not None and p not in hits:
                hits.add(p)
                value = self.score.get(p, 0)
                close += value
                led |= value >= self.main
        for w, long in self.short:
            value = self.score.get(w, 0)
            if w not in hits and value >= self.main and not long <= hits and self._half(ws, long):
                close, led, other = close + value * len(ws & long) / len(long), True, False
                break
        if not led or (other and close < OFF_TOPIC * self.whole) or got <= COVERED * (got + missed):
            return None
        return min(CLOSEST, close / self.whole * got / (got + missed)), not missed

    def _holding(self, s):
        if s not in self._with:
            self._with[s] = {q for q, (_, ws) in self.asked.items() if s in ws}
        return self._with[s]

    def _apart(self, a, b):
        if (a, b) not in self._pairs:
            x, y = self._holding(a), self._holding(b)
            few = min(len(x), len(y))
            self._pairs[a, b] = few >= SEEN and len(x & y) <= APART * few
        return self._pairs[a, b]

    # nsw for a qld page
    def _sibling(self, ws):
        lacking = [p for p in (*self.trust, *self.page.folders) if p in self.weight and p not in ws]
        return any((ws - {s}) | {p} in self._sets and self._apart(s, p)
                   for s in ws if not self.on_page(s) for p in lacking)

    def _says_it_all(self, ws):
        return all(any(self.near(s) == t for s in ws) or any(w == t and self._half(ws, long) for w, long in self.short)
                   for t in self.telling)

    def matches(self):
        if not self.whole or self.main is None or set(self.score) <= EMPTY:
            return []
        self._sets = {ws for _, ws in self.asked.values()}
        single = sum(self.weight.get(s, 1) > COMMON_WEIGHT for s in self.score) < 2
        found = {}
        for q, (raw, ws) in self.asked.items():
            r = self._close(ws) if ws and self.data[q] else None
            if r is None or (len(ws) < 2 and not single and r[0] < LONE_WORD):
                continue
            years = frozenset(W.years(q))
            if years and self.years and not (years <= self.years or self.years <= years):
                continue
            if _spans(raw, self.ours) or (not r[1] and self._sibling(ws)):
                continue
            found[q] = r
        found = {q: r for q, r in found.items() if self.data[q] >= SEEN} or found
        if not found:
            return []
        size = {q: math.log10(1 + self.data[q]) for q in found}
        close = {q: r[0] * (1 + 0.15 * size[q]) for q, r in found.items()}
        best = sorted(close.values(), reverse=True)[:10][-1]
        rank = {q: r[0] * (1 + 0.4 * size[q]) for q, r in found.items()}
        kept = [q for q in found if rank[q] >= ENOUGH and (close[q] >= NEAR_BEST * best or (
            found[q][1] and close[q] >= STILL_NEAR * best and self._says_it_all(self.asked[q][1])))]
        return sorted(kept, key=lambda q: (-rank[q], q))


def _numbers(clicks, impressions, weighted):
    if not impressions:
        return {"clicks": clicks or 0, "impressions": 0, "position": None}
    return {"clicks": clicks, "impressions": impressions, "position": round(weighted / impressions, 1)}


def _span(start, end):
    return {"start": start.isoformat(), "end": end.isoformat()}


def _pages(site, queries, *spans):
    out, name = {}, moves_of(site).name
    for start, end in spans:
        left = [q for q in queries if q not in out]
        if not left:
            break
        seen = {}
        rows = (GscQueryPageDay.objects.filter(site=site, date__gte=start, date__lte=end, query__in=left).order_by()
                .values_list("query", "page").annotate(i=Sum("impressions"), c=Sum("clicks")))
        for q, page, i, c in rows:
            sums = seen.setdefault(q, {}).setdefault(name(W.page_url(name(page))), [0, 0])
            sums[0] += i
            sums[1] += c
        out.update({q: max(ps, key=lambda p: (ps[p], p)) for q, ps in seen.items()})
    return out


def _snapshot(change):
    return change.after or change.before or change.page.latest_snapshot()


def _ready(day, through):
    today = timezone.localdate()
    behind = min(max((today - through).days, BEHIND[0]), BEHIND[1])
    return max(day + timedelta(days=DAYS + behind), today + DAY)


def searches(site, change):
    day = timezone.localdate(change.detected_at)
    earliest, through = data_bounds(site)
    out = {"state": "ready", "message": "", "change": change.pk, "date": day.isoformat(), "days": 0, "full_days": DAYS,
           "ready_on": None, "before": None, "after": None, "matched": 0, "rows": [], "total": None}

    def stop(state):
        return {**out, "state": state, "message": MESSAGES[state]}

    old = min(DAYS, (day - earliest).days) if earliest else 0
    if old < 1:
        return stop("no_data")
    new = max(0, min(DAYS, (through - day).days))
    # equal days each side
    n = min(old, new) if new else old
    before, after = (day - timedelta(days=n), day - DAY), (day + DAY, day + timedelta(days=n))
    out.update(days=n if new else 0, before=_span(*before), after=_span(*after) if new else None)
    if new < DAYS and old == DAYS:
        out["ready_on"] = _ready(day, through).isoformat()
    if change.page.is_file:
        return stop("no_match")
    first, last = Q(date__gte=before[0], date__lte=before[1]), Q(date__gte=after[0])
    pw = F("position") * F("impressions")
    # word weights need all days
    rows = (GscQueryDay.objects.filter(site=site, date__gte=day - timedelta(days=DAYS),
                                       date__lte=after[1] if new else before[1])
            .exclude(date=day).order_by().values_list("query")
            .annotate(bc=Sum("clicks", filter=first), bi=Sum("impressions", filter=first),
                      bp=Sum(pw, filter=first, output_field=FloatField()), ac=Sum("clicks", filter=last),
                      ai=Sum("impressions", filter=last), ap=Sum(pw, filter=last, output_field=FloatField())))
    data = {r[0]: [v or 0 for v in r[1:]] for r in rows}
    snap = _snapshot(change)
    h1 = next((text for tag, text in (snap.headings if snap else []) if tag == "h1"), "")
    ours, c = _names(site.name, site.domain, *site.brand_terms()), change.competitor
    page = Page(change.page.url, snap.title if snap else "", h1, ours | _names(c.name, c.domain))
    found = Matcher(page, {q: v[1] + v[4] for q, v in data.items()},
                    frozenset({before[0].year, day.year, day.year + 1}), ours).matches()
    if not found:
        return stop("no_match")
    shown = found[:LIMIT]
    pages = _pages(site, shown, *([after, before] if new else [before]))
    sums = [sum(data[q][k] for q in found) for k in range(6)]

    def line(v):
        return {"before": _numbers(*v[:3]), "after": _numbers(*v[3:]) if new else None}

    out.update(matched=len(found), total=line(sums),
               rows=[{"query": q, "page": pages.get(q), "firm": bool(new) and min(data[q][1], data[q][4]) >= FIRM,
                      **line(data[q])} for q in shown])
    return out if new else {**out, "state": "waiting", "message": MESSAGES["waiting"]}
