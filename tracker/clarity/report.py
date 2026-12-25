from datetime import date, timedelta
from urllib.parse import urlsplit

from django.db.models import Max, Min

from ..analytics.dates import PRESETS, DateRange, preset_range
from ..api.common import BadInput
from ..models import ClarityDay
from ..sources.clarity import FRICTION
from ..sync_clarity import snapshot_day

METRICS = tuple(FRICTION.values())
RANGES = tuple(p["id"] for p in PRESETS if p["id"] != "custom")
TOP = 50
# Clarity opened in 2020
FIRST_DAY = date(2020, 1, 1)


def _blank():
    return {"sessions": 0, "bots": 0, "users": 0, "views": 0.0, "scroll": 0.0, "scrolled": 0, "active": 0,
            "total": 0, "friction": {m: [0.0, 0, 0] for m in METRICS}}


def _add(acc, row):
    acc["sessions"] += row.sessions
    acc["bots"] += row.bots
    acc["users"] += row.users
    acc["views"] += row.pages_per_session * row.sessions
    acc["active"] += row.active_time
    acc["total"] += row.total_time
    if row.scroll is not None:
        acc["scroll"] += row.scroll * row.sessions
        acc["scrolled"] += row.sessions
    for name, (percent, count, sessions) in row.friction.items():
        f = acc["friction"].get(name)
        if f is not None:
            f[0] += percent * sessions / 100
            f[1] += count
            f[2] += sessions


def _ratio(a, b, digits=1):
    return round(a / b, digits) if b else None


def _out(acc):
    out = {"sessions": acc["sessions"], "bots": acc["bots"], "users": acc["users"],
           "pages_per_session": _ratio(acc["views"], acc["sessions"], 2),
           "scroll_depth": _ratio(acc["scroll"], acc["scrolled"]),
           "active_seconds": _ratio(acc["active"], acc["sessions"]),
           "total_seconds": _ratio(acc["total"], acc["sessions"])}
    for name, (hit, count, sessions) in acc["friction"].items():
        out[name] = {"percent": _ratio(100 * hit, sessions, 2), "count": count}
    return out


def _fold(rows, key):
    groups = {}
    for row in rows:
        _add(groups.setdefault(key(row), _blank()), row)
    return groups


def page_key(row):
    # tracking parameters split one page
    parts = urlsplit(row.key) if "://" in row.key else None
    return f"{parts.scheme}://{parts.netloc}{parts.path}" if parts else row.key.split("?")[0].split("#")[0]


def _range(params, through):
    start, end = params.get("start"), params.get("end")
    if start and end:
        a, b = sorted((start, end))
        b = max(min(b, through), FIRST_DAY)
        return DateRange(min(max(a, FIRST_DAY), b), b)
    name = params.get("range") or "28d"
    if name not in RANGES:
        raise BadInput(f"range must be one of {', '.join(RANGES)}.")
    return preset_range(name, through)


def project_for(site):
    conn = getattr(site, "clarity", None)
    if conn is not None:
        return conn.project_id
    last = ClarityDay.objects.filter(site=site).order_by("-date", "-id").first()
    return last.project_id if last else ""


def build(site, params):
    base = ClarityDay.objects.filter(site=site, project_id=project_for(site))
    span = base.filter(dim="site").aggregate(a=Min("date"), b=Max("date"))
    rng = _range(params, span["b"] or snapshot_day())
    before = DateRange(rng.start - timedelta(days=rng.days), rng.start - timedelta(days=1))

    def rows(dim, r):
        return base.filter(dim=dim, date__gte=r.start, date__lte=r.end)

    days = _fold(rows("site", rng), lambda r: r.date)
    total, old, old_days = _blank(), _blank(), 0
    for row in rows("site", rng):
        _add(total, row)
    for row in rows("site", before):
        _add(old, row)
        old_days += 1

    def table(dim, key=lambda r: r.key):
        groups = _fold(rows(dim, rng), key)
        top = sorted(groups.items(), key=lambda g: (-g[1]["sessions"], g[0]))[:TOP]
        return {"count": len(groups), "rows": [{"label": k, **_out(v)} for k, v in top]}

    return {
        "has_data": span["b"] is not None, "first_date": span["a"], "through": span["b"],
        "range": {"start": rng.start, "end": rng.end, "days": rng.days, "stored_days": len(days)},
        "totals": _out(total) if days else None,
        "compare": {"start": before.start, "end": before.end, "stored_days": old_days},
        # only like for like
        "previous": _out(old) if days and old_days == len(days) else None,
        "days": [{"date": d, **_out(days[d])} for d in sorted(days)],
        "pages": table("url", page_key), "devices": table("device"), "countries": table("country"),
        "sources": table("source"),
    }
