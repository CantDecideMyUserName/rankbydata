from datetime import timedelta

from django.http import QueryDict
from django.utils import timezone

from tracker.analytics.context import build_context
from tracker.analytics.data import Data
from tracker.analytics.state import parse_state

from . import keys, providers
from .models import DataJob


# which key answers what on a page
def state(user, site, *names):
    owner, known = keys.holder(user, site), providers.offered()
    able = [cls for cls in known.values() if cls.can(names[0])]
    out = {}
    for job in names:
        key = keys.chosen(owner, job) if owner else None
        cls = known[key.tool] if key else None
        out[job] = {"tool": cls.name, "slug": cls.slug, "engine": cls.engine, "note": cls.notes.get(job, ""),
                    "error": key.last_error,
                    "parts": list(cls.parts) if job == "backlinks" else []} if cls else None
    return {"mine": owner == user, "spend": keys.may_spend(user, site) and site.active, "tools": out,
            "could": sorted({cls.name for cls in able if cls.engine != "Bing"}, key=str.lower),
            "bing": any(cls.engine == "Bing" for cls in able)}


# searches of the last 3 months
def searches(site):
    ctx = build_context(site, parse_state(QueryDict("range=3m&cmp=off")), user=None)
    if not ctx.earliest:
        return {}
    found, _ = Data(ctx).keyed("query_day", ("query",))
    return {q: {"clicks": c, "impressions": i, "position": round(pw / pi, 1) if pi else None}
            for q, (c, i, pw, pi) in found.items() if i}


# running, or failed a moment ago
def shown_jobs(site, *names):
    since = timezone.now() - timedelta(hours=12)
    rows = list(DataJob.objects.filter(site=site, job__in=names, created__gt=since).select_related(None)[:10])
    open_ = [r for r in rows if r.state in DataJob.OPEN]
    last = [] if open_ or not rows or rows[0].state != DataJob.FAILED else rows[:1]
    return open_ + last
