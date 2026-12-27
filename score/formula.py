import math
from dataclasses import dataclass, field
from statistics import StatisticsError, correlation, fmean, median

# raise when results change
VERSION = 1
YEAR, WEEK = 364, 7
# 16 months
LOOK_BACK = YEAR + 118
WEIGHTS = {"year": .3, "quarter": .3, "month": .25, "week": .15}
LENGTHS = {"year": YEAR, "quarter": 91, "month": 28, "week": WEEK}
NEEDS = {"year": 455, "quarter": 119, "month": 56, "week": 56}
MIN_DAYS = 56
MIN_CLICKS = 50
# a tenth scores 0
FLOOR = .1
# a tenth is higher
HELD = .9
# times the usual jumps
SURE = {"week": 3, "month": 2, "slow": 3}
# smallest change, as a logarithm
SMALLEST = {"week": .4, "month": .15, "slow": .15}


@dataclass
class Result:
    score: int | None = None
    trend: str = ""
    reason: str = ""
    lengths: dict = field(default_factory=dict)
    seasonal: bool = False
    evened: int = 0


def rolling(xs, n):
    total, out = sum(xs[:n]), []
    for i in range(n, len(xs) + 1):
        out.append(total / n)
        if i < len(xs):
            total += xs[i] - xs[i - n]
    return out


def level(xs, share):
    xs = sorted(xs)
    at = share * (len(xs) - 1)
    lo = int(at)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (at - lo)


# each weekday against its week
def weekdays(xs, first):
    seen = [[] for _ in range(7)]
    for i in range(max(3, len(xs) - 182), len(xs) - 3):
        mean = sum(xs[i - 3:i + 4]) / 7
        if mean > 0:
            seen[(first + i) % 7].append((xs[i] / mean, mean))
    if any(len(v) < 4 for v in seen):
        return [1.0] * 7
    out = []
    for v in seen:
        clicks = sum(m for _, m in v)
        # few clicks say little
        out.append(1 + (median(r for r, _ in v) - 1) * clicks / (clicks + 30))
    mean = sum(out) / 7
    return [max(.05, v / mean) for v in out]


# single odd days become normal ones
def even_out(xs, missing, first):
    shape = weekdays(xs, first)
    usual = [shape[(first + i) % 7] for i in range(len(xs))]
    flat = [x / u for x, u in zip(xs, usual)]
    odd, normal = [], []
    for i, x in enumerate(xs):
        near = flat[max(0, i - 7):i] + flat[i + 1:i + 8]
        mid = median(near)
        want = mid * usual[i]
        wide = max(1.4826 * median(abs(v - mid) for v in near) * usual[i], math.sqrt(max(want, 1)), .08 * want)
        high = x - want > max(5 * wide, want)
        low = want >= 8 and x < want / 4 and want - x > 2.4 * wide
        odd.append(1 if high else -1 if low else 0)
        normal.append(want)
    out, i, n = list(xs), 0, 0
    while i < len(xs):
        j = i + 1
        if odd[i]:
            while j < len(xs) and odd[j] == odd[i]:
                j += 1
            # Google can skip a week
            if j - i <= (7 if j < len(xs) and all(missing[i:j]) else 2):
                out[i:j] = normal[i:j]
                n += j - i
        i = j
    return out, n


# last year has the same shape
def has_season(ys):
    # 3 months must exist last year
    if len(ys) < NEEDS["year"]:
        return False
    months = rolling(ys, 28)
    weeks = range((len(ys) - YEAR - 28) // 7 + 1)
    now, then = [months[-1 - 7 * k] for k in weeks], [months[-1 - YEAR - 7 * k] for k in weeks]
    if min(then) < 1 or min(now) < .5:
        return False
    a, b = [math.log(v) for v in now], [math.log(v) for v in then]
    if max(b) - min(b) <= max(.2, 4 / math.sqrt(28 * fmean(then))):
        return False
    try:
        return correlation(a, b) > .7
    except StatisticsError:
        return False


def against_best(ys, days, seasonal):
    means = rolling(ys, days)
    now, best = means[-1], level(means, HELD)
    if seasonal and days < YEAR:
        last_year = means[-1 - YEAR]
        fair = [last_year]
        for k in range(7, len(means) - YEAR, 7):
            then = means[-1 - k - YEAR]
            if then > 0:
                fair.append(means[-1 - k] * min(last_year / then, 4))
        best = min(best, max(fair))
    return now, best


# middle of all slopes, per week
def slope(zs):
    return median((zs[a] - zs[b]) / (b - a) for a in range(len(zs)) for b in range(a + 1, len(zs)))


def moves(zs):
    slow = 0
    if len(zs) >= 12:
        half, quarter = slope(zs), slope(zs[:13])
        slow = half * (len(zs) - 1) if half * quarter > 0 and abs(quarter) > abs(half) / 3 else quarter * 12
    return {"week": zs[0] - median(zs[1:5]), "month": median(zs[:4]) - median(zs[4:8]), "slow": slow}


def direction(ys, seasonal):
    n = min(26, (len(ys) - YEAR if seasonal else len(ys)) // 7)

    def weeks(back):
        end = len(ys) - back
        return [sum(ys[end - 7 * (k + 1):end - 7 * k]) for k in range(n)]

    now = weeks(0)
    plain = [math.log(v + 1) for v in now]
    zs = [a - math.log(b + 1) for a, b in zip(plain, weeks(YEAR))] if seasonal else plain
    steps = [a - b for a, b in zip(zs[:13], zs[1:14])]
    mid = median(steps)
    few = (2 if seasonal else 1) / (fmean(now[:13]) + 1)
    usual = max(1.4826 * median(abs(s - mid) for s in steps) / math.sqrt(2), math.sqrt(few), .03)
    mine, seen = moves(zs), moves(plain)
    newest = zs[0] - median(zs[4:8])
    for name, slack in (("week", 0), ("month", usual), ("slow", usual)):
        move = mine[name]
        if abs(move) < max(SMALLEST[name], SURE[name] * usual):
            continue
        way = 1 if move > 0 else -1
        # a season alone is no trend
        if seasonal and seen[name] * way < 0:
            continue
        # the newest week must agree
        if newest * way < -slack:
            continue
        # and the newest month
        if name == "slow" and mine["month"] * way < -usual:
            continue
        return "growing" if way > 0 else "falling"
    return "steady"


# the quiet days before it started
def start_of(xs):
    if len(xs) <= NEEDS["quarter"]:
        return 0
    months = rolling(xs, 28)
    least = max(months) / 20
    at = next((i for i, m in enumerate(months) if m >= least and m > 0), 0)
    return min(at, len(xs) - NEEDS["quarter"])


def plural(n, one):
    return f"{n} {one}{'' if n == 1 else 's'}"


# clicks per day, oldest first
def judge(xs, missing=None, first=0):
    missing = missing or [False] * len(xs)
    if len(xs) > LOOK_BACK:
        cut = len(xs) - LOOK_BACK
        xs, missing, first = xs[cut:], missing[cut:], first + cut
    if len(xs) < MIN_DAYS:
        return Result(reason=f"Needs {MIN_DAYS // 7} weeks of Google data, has {plural(len(xs) // 7, 'week')}.")
    if max(rolling(xs, 28)) * 28 < MIN_CLICKS:
        return Result(reason=f"Too few clicks. Needs {MIN_CLICKS} in 28 days.")
    cut = start_of(xs)
    ys, evened = even_out(xs[cut:], missing[cut:], (first + cut) % 7)
    seasonal = has_season(ys)
    lengths = {}
    for name, days in LENGTHS.items():
        if len(ys) >= NEEDS[name]:
            now, best = against_best(ys, days, seasonal)
            lengths[name] = {"share": min(1, now / best) if best > 0 else 0,
                             "clicks": round(now * days), "best": round(max(now, best) * days)}
    whole = sum(WEIGHTS[k] for k in lengths)
    mean = math.exp(sum(WEIGHTS[k] / whole * math.log(max(v["share"], FLOOR)) for k, v in lengths.items()))
    return Result(score=max(0, round(100 * (mean - FLOOR) / (1 - FLOOR))), trend=direction(ys, seasonal),
                  lengths=lengths, seasonal=seasonal, evened=evened)
