import math
from datetime import timedelta

WEEK, MONTH, YEAR = 7, 28, 364
MIN_DAYS = 56
# clicks or impressions in 28 days
MIN_SEEN = 28
RECENT_WEEKS = 12
# damping, level and trend weights
SITE = (0.8, 0.4, 0.2)
PART = (0.8, 0.3, 0.1)
# last year must look alike
ALIKE = 4
SPREAD = (0.9, 0.35)
LEAST_WIDTH = 0.12
MOST_WIDTH = 1.6


def _weeks(values):
    n = len(values)
    return [sum(values[n - WEEK * k:n - WEEK * (k - 1)]) for k in range(n // WEEK, 0, -1)]


def weekday_shares(start, values, weeks=RECENT_WEEKS):
    n, totals, seen = len(values), [0.0] * WEEK, 0.0
    for w in range(min(weeks, n // WEEK)):
        first = n - WEEK * (w + 1)
        for j, v in enumerate(values[first:first + WEEK]):
            totals[(start + timedelta(days=first + j)).weekday()] += v
            seen += v
    return [WEEK * t / seen for t in totals] if seen else [1.0] * WEEK


def _trend(values, tune):
    damp, a, b = tune
    logs = [math.log1p(w) for w in _weeks(values)]
    level, slope, misses = logs[0], 0.0, []
    for x in logs[1:]:
        said = level + damp * slope
        misses.append(x - said)
        level = said + a * (x - said)
        slope = damp * slope + a * b * (x - said)
    return level, slope, misses


def _by_day(start, values, days, tune):
    damp = tune[0]
    level, slope, misses = _trend(values, tune)
    shares, n, out, add = weekday_shares(start, values), len(values), [], 0.0
    for i in range(days):
        if i % WEEK == 0:
            add += slope * damp ** (i // WEEK + 1)
        out.append(max(0.0, math.expm1(level + add)) / WEEK * shares[(start + timedelta(days=n + i)).weekday()])
    return out, misses


def repeat(values, days):
    last = values[-MONTH:]
    return [last[i % MONTH] for i in range(days)]


def last_year(values, days):
    if len(values) < YEAR:
        return None
    year = values[-YEAR:]
    return [year[i % YEAR] for i in range(days)]


def _yearly(start, values, days):
    n = len(values)
    if n < YEAR + MONTH:
        return None
    now, then = sum(values[-MONTH:]), sum(values[n - YEAR - MONTH:n - YEAR])
    if not then or not 1 / ALIKE <= now / then <= ALIKE:
        return None
    shares, grown = weekday_shares(start, values), now / then
    flat = [now / MONTH * shares[(start + timedelta(days=n + i)).weekday()] for i in range(days)]
    # half last year, half now
    return [math.sqrt(max(0.0, grown * v) * f) for v, f in zip(last_year(values, days), flat)]


def _width(misses, days):
    use = misses[-26:]
    miss = math.sqrt(sum(m * m for m in use) / len(use)) if use else 0
    base, grow = SPREAD
    return [min(MOST_WIDTH, max(LEAST_WIDTH, 1.28 * base * miss) * math.sqrt(1 + grow * (i // WEEK)))
            for i in range(days)]


def trimmed(start, values):
    first = next((i for i, v in enumerate(values) if v), len(values))
    return start + timedelta(days=first), values[first:]


# why there is no line, or None
def refuse(values, days):
    if len(values) < MIN_DAYS:
        return "short"
    if len(values) < days:
        return "horizon"
    if sum(values[-MONTH:]) < MIN_SEEN:
        return "quiet"
    return None


def forecast(start, values, days, whole=False):
    line, misses = _by_day(start, values, days, SITE if whole else PART)
    yearly = _yearly(start, values, days)
    line = yearly or line
    width = _width(misses, days)
    return {"line": line, "low": [v / math.exp(w) for v, w in zip(line, width)],
            "high": [v * math.exp(w) for v, w in zip(line, width)], "yearly": bool(yearly)}


# hide the end, then guess it
def check(start, values, hide=90, whole=False):
    known, truth = values[:-hide], values[-hide:]
    began, known = trimmed(start, known)
    if refuse(known, hide):
        return None
    made = forecast(began, known, hide, whole)
    guesses = {"ours": made["line"], "repeat": repeat(known, hide), "last_year": last_year(known, hide)}
    total = sum(truth)
    return {"days": len(known), "truth": total, "yearly": made["yearly"],
            "inside": sum(made["low"]) <= total <= sum(made["high"]),
            "guesses": {k: {"total": sum(g), "off": abs(sum(g) - total) / total if total else None,
                            "weekly": _weekly(g, truth)} for k, g in guesses.items() if g is not None}}


def _weekly(guess, truth):
    a, b = _weeks(guess), _weeks(truth)
    return sum(abs(x - y) for x, y in zip(a, b)) / sum(b) if sum(b) else None
