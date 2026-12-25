import math
import random
from bisect import bisect_left, bisect_right
from datetime import timedelta
from operator import sub
from statistics import median

from .dates import DAY, DateRange

# cuts on the share
LEVELS = ((0.005, "high"), (0.012, "medium"), (0.045, "low"))
SURE = 0.05
# unchanged pages rarely lose 70%
RARE = -math.log(.3)
MIN_COUNT = 30
MIN_BEFORE = 15
MIN_START = 5
MIN_SHOWN = 100
MIN_POOL = 3
MIN_PEERS = 20
SHIFTS = tuple(range(0, 113, 14))
# clicks this long before a change
OLD = 56
# earlier days a comparison reads
REACH = SHIFTS[-1] + 2 * OLD
# most similar moves counted
LIKE = 120
# how far starts may differ
ALIKE = 2
# the usual moves weigh this many
PRIOR = 30
TRUST = 60
DRAWS = 200
NEAR = 20
# sections move together
LOOSE = 1.5
MAX_SET = 40
# earlier spans, weight, spread
MIN_SPANS = 6
OWN = 20
OWN_WIDE = 0.04
STEADY, MOVING, SMALL = 0, 1, 2
RATES = {"ctr": (0, 1), "eng_rate": (1, 0)}
COUNTS = {"clicks": 0, "impressions": 1, "sessions": 0, "engaged": 1, "key_events": 2}
# spread of 28 day moves
USUAL = {"clicks": .08, "impressions": .30, "ctr": .05, "position": .05, "sessions": .08, "engaged": .06,
         "eng_rate": .01, "key_events": .15, "revenue": .30}
# the same for the share
PAGE = {**USUAL, "clicks": .17, "sessions": .17}
WIDER = {STEADY: 0, MOVING: .3, SMALL: .5}
# times the part kept
LOSES = .15
LEAST = .05
# every click lost
GONE = -99.0


def parts(metric, b, a, db, da, swing=1.0):
    # log move, variance from counts, enough
    f = db / da
    if metric in COUNTS:
        k = COUNTS[metric]
        x, y = b[k], a[k] * f
        return math.log((y + .5) / (x + .5)), _noise(x, y, f) * swing, x >= MIN_BEFORE or x + y >= MIN_COUNT
    if metric in RATES:
        top, base = RATES[metric]
        x, y = b[top], a[top]
        move = math.log(((y + .5) / (a[base] + 1)) / ((x + .5) / (b[base] + 1)))
        return move, _noise(x, y * f, f), x + y * f >= MIN_COUNT
    if metric == "revenue":
        x, y = b[2], a[2] * f
        return math.log((a[3] * f + 1) / (b[3] + 1)), _noise(x, y, f), x + y >= MIN_COUNT
    # position, up is good
    if not b[3] or not a[3]:
        return 0.0, 1.0, False
    return (math.log((b[2] / b[3]) / (a[2] / a[3])), 1 / b[3] + 1 / a[3], b[3] >= MIN_SHOWN and a[3] * f >= MIN_SHOWN)


def _noise(x, y, f):
    return (1 + f) / ((x + y) / 2 + .5)


def is_small(metric, b):
    if metric == "position":
        return False
    return b[COUNTS[metric] if metric in COUNTS else RATES[metric][0] if metric in RATES else 2] < MIN_BEFORE


def spread(days):
    # day to day swings against pure chance
    if len(days) < 7:
        return 1.0
    m = sum(days) / len(days)
    return max(1.0, sum((d - m) ** 2 for d in days) / (len(days) - 1) / m) if m > 0 else 1.0


def usual_drift(days):
    # one page
    return 0.5 * (days / 28) ** 0.63


def normal_p(z):
    return math.erfc(abs(z) / math.sqrt(2))


def tail(z):
    # one side of Student's t, 5 degrees
    a = math.atan(abs(z) / math.sqrt(5))
    s, c = math.sin(a), math.cos(a)
    return .5 - (a + s * c * (1 + 2 / 3 * c * c)) / math.pi


def by_chance(d, noise):
    # big losses are common
    p = tail(d / math.sqrt(noise))
    return max(p, LOSES * max(LEAST, math.exp(d))) if d < 0 else p


def level(share):
    return next((name for cut, name in LEVELS if share is not None and share <= cut), None)


def steady_growth(counts, days):
    # newest first, log growth per 28 days
    moves = [math.log((x + .5) / (y + .5)) for x, y in zip(counts, counts[1:])][:4]
    for n in range(len(moves), 2, -1):
        part = moves[:n]
        mean = sum(part) / n
        if abs(mean) * 28 / days >= .1 and all(m * mean > 0 and abs(m) >= .4 * abs(mean) for m in part):
            return max(-1.0, min(1.0, mean * 28 / days))
    return None


def grown(rate, months):
    # that growth going on, each month half as strong
    return math.log(sum(math.exp(rate * 2 * (1 - .5 ** (n + 1))) for n in range(months)) / months)


def _state(clicks, long, prior):
    # young or just grown pages swing more
    return MOVING if long == 0 or (prior is not None and clicks > 2 * max(prior, 5)) else STEADY


class Moves:
    # how far unchanged pages move by themselves

    def __init__(self, rows, lo, hi, changed=None, start=None):
        self.lo, self.hi, self.start = lo, hi, start or lo
        days, index, width = {}, {}, 1
        for page, d, vec in rows:
            width = len(vec)
            days.setdefault((d - lo).days, []).append((index.setdefault(page, len(index)), vec))
        self.names = list(index)
        self.cum = [[[0] * len(index)] for _ in range(width)]
        for n in range((hi - lo).days + 1):
            for k, sums in enumerate(self.cum):
                now = sums[-1]
                if n in days:
                    now = now[:]
                    for i, vec in days[n]:
                        now[i] += vec[k]
                sums.append(now)
        self.changed = {i: (changed or {}).get(p) for p, i in index.items() if (changed or {}).get(p)}
        self._memo = {}

    def _sums(self, k, rng):
        i, j = max(0, (rng.start - self.lo).days), (rng.end - self.lo).days + 1
        return list(map(sub, self.cum[k][j], self.cum[k][i]))

    def _vecs(self, rng):
        return list(zip(*(self._sums(k, rng) for k in range(len(self.cum)))))

    def _busy(self, start, end):
        # edited in these weeks
        return {i for i, days in self.changed.items() if bisect_left(days, start) < bisect_right(days, end)}

    def past(self, before):
        # weeks that show what kind a page is
        old = before.end + DAY - timedelta(days=OLD)
        if (old - self.lo).days >= 7:
            long = DateRange(max(self.lo, old - timedelta(days=OLD)), old - DAY)
        else:
            long = DateRange(self.start, self.start + 6 * DAY) if self.lo <= self.start else None
        prior = before.start - timedelta(days=28)
        return long, DateRange(prior, before.start - DAY) if prior >= self.lo else None

    def pool(self, metric, before, after, shift=0):
        key = (metric, before, after, shift)
        if key not in self._memo:
            by = timedelta(days=shift)
            self._memo[key] = self._pool(metric, DateRange(before.start - by, before.end - by),
                                         DateRange(after.start - by, after.end - by))
        return self._memo[key]

    def _pool(self, metric, before, after):
        if before.start < self.lo or after.end > self.hi:
            return None
        db, da, f = before.days, after.days, before.days / after.days
        n = len(self.names)
        long, prior = ([None] * n if r is None else self._sums(0, r) for r in self.past(before))
        busy = self._busy(before.start, after.end)
        found, small, log = [], {}, math.log
        if metric in COUNTS:
            k = COUNTS[metric]
            was, now = self._sums(k, before), self._sums(k, after)
            main = was if k == 0 else self._sums(0, before)
            for i, x in enumerate(was):
                y = now[i] * f
                if i in busy:
                    continue
                if x >= MIN_BEFORE:
                    found.append((_state(main[i], long[i], prior[i]), log((y + .5) / (x + .5)), x, i, not y))
                elif x:
                    # most stay small
                    small.setdefault(x, []).append(i)
                    if y >= MIN_BEFORE / 2:
                        found.append((SMALL, log((y + .5) / (x + .5)), x, i, False))
        else:
            for i, (b, a) in enumerate(zip(self._vecs(before), self._vecs(after))):
                x, _, ok = parts(metric, b, a, db, da)
                if ok and i not in busy:
                    kind = SMALL if is_small(metric, b) else _state(b[0], long[i], prior[i])
                    found.append((kind, x, b[0], i, False))
        calm = [r[1:4] for r in found if r[0] == STEADY]
        if not calm:
            return None
        mid = median(r[0] for r in calm)
        out = {"mid": mid, "calm": calm, "small": small, STEADY: [], MOVING: [], SMALL: []}
        for kind, x, size, i, gone in found:
            out[kind].append((size, GONE if gone else x - mid, i))
        return out

    def peers(self, metric, before, after, kind, shifts):
        key = ("peers", metric, before, after, kind, shifts)
        if key not in self._memo:
            rows, every = {}, {}
            for p in filter(None, (self.pool(metric, before, after, s) for s in shifts)):
                for size, d, i in p[kind]:
                    rows.setdefault(size, []).append((d, i))
                for size, pages in p["small"].items() if kind == SMALL else ():
                    every.setdefault(size, []).extend(pages)
            every = every or {size: [i for _, i in r] for size, r in rows.items()}
            self._memo[key] = sorted(every), rows, every
        return self._memo[key]

    def alike(self, metric, x, before, after, kind, shifts, skip):
        # nearest in size, either way
        sizes, rows, every = self.peers(metric, before, after, kind, shifts)
        j = bisect_left(sizes, x)
        i, near, pages = j - 1, [], []
        while len(pages) < LIKE and (i >= 0 or j < len(sizes)):
            up = j < len(sizes) and (i < 0 or _ratio(sizes[j], x) <= _ratio(x, sizes[i]))
            size = sizes[j] if up else sizes[i]
            if kind == SMALL and max(_ratio(size, x), _ratio(x, size)) > ALIKE:
                break
            i, j = (i, j + 1) if up else (i - 1, j)
            near += [d for d, k in rows.get(size, ()) if k not in skip]
            pages += [k for k in every[size] if k not in skip]
        return near, pages

    def one(self, metric, b, a, before, after, long=None, prior=None, swing=1.0, skip=frozenset(), shifts=SHIFTS):
        now = self.pool(metric, before, after)
        skip = {i for i, p in enumerate(self.names) if p in skip}
        calm = [x for x, _, i in now["calm"] if i not in skip] if now else ()
        if len(calm) < MIN_POOL:
            return None
        x, noise, ok = parts(metric, b, a, before.days, after.days, swing)
        kind, usual = SMALL if is_small(metric, b) else _state(b[0], long, prior), median(calm)
        near, pages = self.alike(metric, b[COUNTS.get(metric, 0)], before, after, kind, shifts, skip)
        wide, own = _wide(metric, after.days, kind), _wide(metric, after.days, kind, PAGE)
        gone = metric in COUNTS and not a[COUNTS[metric]] and x - usual

        def ask(d, more=0.0):
            # a stop equals only stops
            mark = GONE if gone and d <= gone else d
            far = sum(m >= d - 1e-9 for m in near) if d > 0 else sum(m <= mark + 1e-9 for m in near)
            p, share = ((far + n * q) / (len(pages) + n) for n, q in (
                (PRIOR, tail(d / math.sqrt(noise + more + wide))),
                (TRUST, by_chance(d, noise + more + own))))
            # a small page can only rise
            p = p if kind == SMALL else 2 * p
            return {"p": min(1.0, p) if ok else 1.0, "s": share if ok else 1.0, "far": far, "of": len(pages)}

        return {"move": x, "usual": usual, "pages": len(calm), "kind": kind, "ask": ask, "peers": len(set(pages))}

    def crowd(self, before, after, shift):
        # every quiet page with traffic, by size
        key = ("crowd", before, after, shift)
        if key not in self._memo:
            by = timedelta(days=shift)
            was, now = DateRange(before.start - by, before.end - by), DateRange(after.start - by, after.end - by)
            rows = []
            if was.start >= self.lo and now.end <= self.hi:
                busy = self._busy(was.start, now.end)
                for i, (b, a) in enumerate(zip(self._vecs(was), self._vecs(now))):
                    if (b[0] or a[0]) and i not in busy:
                        rows.append((b[0], i, b, a))
                rows.sort(key=lambda r: (r[0], self.names[r[1]]))
            self._memo[key] = rows
        return self._memo[key]

    def many(self, metric, pages, b, a, before, after, skip=frozenset(), shifts=SHIFTS):
        x, _, _ = parts(metric, b, a, before.days, after.days)
        want = sorted((w for w in pages if w[0] or w[1]), key=lambda w: -w[0])[:MAX_SET]
        skip = {i for i, p in enumerate(self.names) if p in skip}
        crowds = [[r for r in self.crowd(before, after, s) if r[1] not in skip] for s in shifts]
        if not want or len(crowds[0]) < 2 * NEAR:
            return None
        rnd = random.Random(f"{before.start}{len(want)}")
        moves, usual = [], None
        crowds = [c for c in crowds if len(c) >= 2 * NEAR]
        width = range(len(self.cum))
        for rows in crowds:
            sizes = [r[0] for r in rows]
            near = []
            for w in want:
                i, j = bisect_left(sizes, w[0]), bisect_right(sizes, w[0])
                if j - i < NEAR:
                    i = max(0, min((i + j) // 2 - NEAR // 2, len(rows) - NEAR))
                    j = i + NEAR
                near.append((i, j - i))
            drawn = []
            for _ in range(-(-DRAWS // len(crowds))):
                pick = [rows[i + int(rnd.random() * n)] for i, n in near]
                drawn.append(parts(metric, [sum(r[2][k] for r in pick) for k in width],
                                    [sum(r[3][k] for r in pick) for k in width], before.days, after.days)[0])
            mid = median(drawn)
            usual = mid if usual is None else usual
            moves += [d - mid for d in drawn]

        def ask(d, more=0.0):
            mine = abs(d) / LOOSE
            far = sum((m if d > 0 else -m) >= mine - 1e-9 for m in moves)
            return {"p": (1 + sum(abs(m) >= mine - 1e-9 for m in moves)) / (1 + len(moves)), "far": far,
                    "of": len(moves), "s": (1 + far) / (1 + len(moves))}

        return {"move": x, "usual": usual, "pages": len(crowds[0]), "kind": STEADY, "ask": ask, "peers": 0}


def _ratio(a, b):
    return (a + 1) / (b + 1)


def _wide(metric, days, kind=STEADY, usual=USUAL):
    return (usual[metric] + WIDER[kind]) * (days / 28) ** .4


def alone(metric, b, a, before, after, drift=None, swing=1.0):
    # nothing to compare with
    x, v, ok = parts(metric, b, a, before.days, after.days, swing)
    small = is_small(metric, b)
    wide, own = (_wide(metric, after.days, usual=u) + (1 if small else 0) for u in (USUAL, PAGE))

    def ask(d, more=0.0):
        if drift is None:
            p, share = 2 * tail(d / math.sqrt(v + more + wide)), by_chance(d, v + more + own)
        else:
            p = normal_p(d / math.sqrt(v + more + drift ** 2))
            share = p / 2
        return {"p": min(1.0, p) if ok else 1.0, "s": share if ok else 1.0, "far": 0, "of": 0}

    return {"move": x, "usual": None, "pages": 0, "kind": SMALL if small else STEADY, "ask": ask, "peers": 0}


def judged(got):
    return {**got, **got["ask"](got["move"] - (got["usual"] or 0))}


def by_itself(metric, b, a, before, after, earlier, swing=1.0):
    # against its own earlier moves
    x, v, ok = parts(metric, b, a, before.days, after.days, swing)
    moves = [m for m, _, enough in (parts(metric, *row) for row in earlier) if enough]
    if len(moves) < MIN_SPANS:
        return None
    wide = OWN_WIDE * USUAL[metric] / USUAL["clicks"] * (after.days / 28) ** .4

    def ask(d, more=0.0):
        same = [m for m in moves if m * d > 0]
        far = sum(abs(m) >= abs(d) - 1e-9 for m in same)
        usual = sum(m * m for m in same) / len(moves)
        p = 2 * (far + OWN * tail(d / math.sqrt(v + more + usual + wide))) / (len(moves) + OWN)
        return {"p": min(1.0, p) if ok else 1.0, "s": max(p / 2, far / len(moves)) if ok else 1.0, "far": far,
                "of": len(moves)}

    return {"move": x, "usual": None, "pages": 0, "kind": STEADY, "ask": ask, "peers": 0}
