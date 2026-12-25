from django.db.models import Count, Exists, OuterRef, Q, Sum

from . import bots
from .catalog import BY_KIND, CHECKS, ORDER, SKIPPED
from .models import CRITICAL, IMPORTANT, MINOR, Ignored, Problem

PER = 50
EXPORT = 10000
SHOW = ("open", "new", "fixed", "ignored")


def problems(site, show="open", audit=None):
    ignored = Ignored.objects.filter(Q(url_hash="") | Q(url_hash=OuterRef("url_hash")), site=site,
                                     kind=OuterRef("kind"))
    rows = Problem.objects.filter(site=site, kind__in=BY_KIND)
    if show == "fixed":
        return rows.filter(fixed_in=audit) if audit else rows.none()
    rows = rows.filter(Exists(ignored), fixed=None) if show == "ignored" else rows.filter(~Exists(ignored), fixed=None)
    if show == "new":
        rows = rows.filter(found_in=audit).exclude(kind__in=audit.first) if audit else rows.none()
    return rows


def _counts(rows):
    return dict(rows.order_by().values_list("kind").annotate(n=Count("pk")))


def summary(site, audit):
    rows = problems(site)
    level = {}
    for kind, lv, n in rows.order_by().values_list("kind", "level").annotate(n=Count("pk")):
        level.setdefault(kind, {})[lv] = n
    sums = {r["kind"]: r for r in rows.order_by().values("kind").annotate(n=Count("pk"), c=Sum("clicks"),
                                                                          i=Sum("impressions"))}
    new, fixed, ignored = (_counts(problems(site, show, audit)) for show in ("new", "fixed", "ignored"))
    whole = set(Ignored.objects.filter(site=site, url_hash="").values_list("kind", flat=True))
    checks = []
    for c in CHECKS:
        found = level.get(c.kind, {})
        state = "ignored" if c.kind in whole else "open" if found else "skipped" if c.kind in audit.skipped else "good"
        worst = min(found, key=ORDER.get) if found else c.level
        total = sums.get(c.kind, {})
        checks.append({
            "kind": c.kind, "title": c.title, "why": c.why, "fix": c.fix, "shows": c.shows, "state": state,
            "level": worst, "levels": found, "pages": total.get("n", 0), "clicks": total.get("c") or 0,
            "impressions": total.get("i") or 0, "new": new.get(c.kind, 0), "fixed": fixed.get(c.kind, 0),
            "ignored": ignored.get(c.kind, 0), "reason": SKIPPED.get(audit.skipped.get(c.kind), "")})
    # worst first, then most seen
    checks.sort(key=lambda c: (c["state"] != "open", ORDER[c["level"]], -c["clicks"], -c["impressions"], -c["pages"]))
    loud = rows.filter(level__in=(CRITICAL, IMPORTANT), live=True).order_by().values("url_hash").distinct().count()
    by_level = {lv: sum(v.get(lv, 0) for v in level.values()) for lv in (CRITICAL, IMPORTANT, MINOR)}
    return {"checks": checks, "levels": by_level, "clean": max(0, audit.pages - loud), "pages": audit.pages,
            "new": sum(new.values()), "fixed": sum(fixed.values()), "ignored": sum(ignored.values()),
            "bots": bots.summary(audit.notes.get("bots", {}))}


# for the task button
def task(kind, url="", pages=0):
    c = BY_KIND[kind]
    return {"title": c.title if not url else f"{c.title}: {url}", "pages": 1 if url else pages, "url": url,
            "why": c.why, "fix": c.fix, "level": c.level, "key": f"audit:{kind}:{url}"}


# the names sort worst first
def ordered(rows):
    return rows.order_by("level", "-clicks", "-impressions", "url")


def row(p, newest=None):
    return {"kind": p.kind, "url": p.url, "level": p.level, "clicks": p.clicks, "impressions": p.impressions,
            "found": p.found, "fixed": p.fixed, "value": p.value,
            "new": newest is not None and p.found_in_id == newest.pk and p.kind not in newest.first}
