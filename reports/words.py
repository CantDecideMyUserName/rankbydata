from datetime import date
from decimal import ROUND_HALF_UP, Decimal

MINUS, UP, DOWN = "\u2212", "\u2191", "\u2193"


def fixed(v, places=0):
    # halves go up, as on the page
    return f"{Decimal(v).quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP):,}"


def num(n):
    return "-" if n is None else fixed(n)


def short(n):
    if n is None:
        return "-"
    if n >= 1e6:
        return f"{fixed(n / 1e6, 1 if n >= 1e7 else 2)}M"
    if n >= 1e5:
        return f"{fixed(n / 1e3)}K"
    return f"{fixed(n / 1e3, 1)}K" if n >= 1e4 else num(n)


def pct(v):
    return "-" if v is None else f"{fixed(100 * v, 2 if 100 * v < 10 else 1)}%"


def value(metric, v):
    if metric == "ctr":
        return pct(v)
    if metric == "position":
        return "-" if v is None else fixed(v, 1)
    return short(v)


def delta(metric, now, was):
    # (text, 1 better, -1 worse, 0 same)
    if now is None and was is None:
        return "", 0
    if was is None:
        return "new", 0
    if now is None:
        return "gone", 0
    if metric in ("clicks", "impressions"):
        if was < 5:
            return (f"was {num(was)}" if was else "new" if now else ""), 0
        v = 100 * (now - was) / was
        size = abs(v)
        if size < .05:
            return "0%", 0
        text = ">999%" if size > 999 else f"{fixed(size, int(size < 10))}%"
        return (text if text[0] == ">" else ("+" if v > 0 else MINUS) + text), 1 if v > 0 else -1
    if metric == "position":
        v = was - now
        return ("0", 0) if abs(v) < .05 else (f"{UP if v > 0 else DOWN} {fixed(abs(v), 1)}", 1 if v > 0 else -1)
    v = 100 * (now - was)
    if abs(v) < .005:
        return "0", 0
    return f"{'+' if v > 0 else MINUS}{fixed(abs(v), 2 if abs(v) < 1 else 1)} pp", 1 if v > 0 else -1


def day(value, year=False):
    if not value:
        return "-"
    d = date.fromisoformat(value) if isinstance(value, str) else value
    return f"{d.day} {d:%b}" + (f" {d.year}" if year else "")


def span(r, year=False):
    two = r["start"][:4] != r["end"][:4]
    return ("" if r["start"] == r["end"] else f"{day(r['start'], two)} to ") + day(r["end"], year or two)
