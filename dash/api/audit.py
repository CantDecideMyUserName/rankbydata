from django.http import JsonResponse
from django.urls import path
from django.utils import timezone

from audit import report, run
from audit.catalog import BY_KIND, ORDER
from audit.models import Ignored, Problem
from competitors import actions, feed, jobs, links
from competitors.models import LinkTarget, url_hash
from tracker.access import can_edit
from tracker.api.common import BadInput, api, body, get_site


def _iso(value):
    return timezone.localtime(value).isoformat() if value else None


def _editor(request, domain):
    site = get_site(request.user, domain)
    if not can_edit(request.user, site):
        raise BadInput("You can look at this site, but not change it.", code="read_only", status=403)
    return site


def _progress(site, own):
    reading = feed.running_runs(competitor=own).first()
    if reading:
        return {"step": "reading", "done": reading.pages_checked, "total": reading.pages_found}
    if jobs.is_pending(site):
        return {"step": "reading", "done": 0, "total": 0}
    checking = links.progress(own)
    if checking:
        return {"step": "links", **checking}
    return {"step": "audit", "done": 0, "total": 0} if run.running(site) else None


def _kind(value):
    if not isinstance(value, str) or value not in BY_KIND:
        raise BadInput("Unknown check.")
    return value


def _picked(request, site):
    show, q = request.GET.get("show") or "open", " ".join((request.GET.get("q") or "").split())[:200]
    if show not in report.SHOW:
        raise BadInput("Unknown list.")
    rows = report.problems(site, show, run.last_audit(site))
    if request.GET.get("kind"):
        rows = rows.filter(kind=_kind(request.GET["kind"]))
    if request.GET.get("level"):
        if request.GET["level"] not in ORDER:
            raise BadInput("Unknown level.")
        rows = rows.filter(level=request.GET["level"])
    return report.ordered(rows.filter(url__icontains=q) if q else rows)


@api(("GET",))
def summary(request, domain):
    site = get_site(request.user, domain)
    own = run.own_site(site)
    edit = can_edit(request.user, site)
    if own is None:
        return JsonResponse({"ok": True, "state": "off", "can_edit": edit, "running": None})
    audit, now = run.last_audit(site), _progress(site, own)
    if now is None and run.due(own) and run.start(site):
        now = {"step": "audit", "done": 0, "total": 0}
    last = run.last_run(own)
    out = {"ok": True, "state": "ready" if audit else "waiting", "can_edit": edit, "running": now,
           "pages_read": _iso(last and last.finished)}
    if audit is None:
        return JsonResponse(out)
    broken = links.live_links(own).filter(target__state=LinkTarget.BROKEN, target__ignored=False)
    return JsonResponse({**out, **report.summary(site, audit), "checked": _iso(audit.finished),
                         "notes": audit.notes, "start": audit.start, "end": audit.end,
                         "broken_links": broken.values("target").distinct().count()})


@api(("GET",))
def pages(request, domain):
    site = get_site(request.user, domain)
    rows, newest = _picked(request, site), run.last_audit(site)
    total = rows.count()
    last = max(1, -(-total // report.PER))
    try:
        page = min(max(1, int(request.GET.get("p") or 1)), last)
    except ValueError:
        page = 1
    cut = rows[(page - 1) * report.PER:page * report.PER]
    kind = request.GET.get("kind")
    whole = bool(kind) and Ignored.objects.filter(site=site, kind=kind, url_hash="").exists()
    return JsonResponse({"ok": True, "total": total, "page": page, "pages": last, "whole": whole,
                         "rows": [report.row(p, newest) for p in cut],
                         "task": report.task(kind, pages=total) if kind else None})


@api(("GET",))
def export(request, domain):
    site = get_site(request.user, domain)
    rows, newest = _picked(request, site), run.last_audit(site)
    found = [report.row(p, newest) for p in rows[:report.EXPORT + 1]]
    return JsonResponse({"ok": True, "cut": len(found) > report.EXPORT, "rows": [
        {**r, "title": BY_KIND[r["kind"]].title, "fix": BY_KIND[r["kind"]].fix} for r in found[:report.EXPORT]]})


# one page or all
@api(("POST", "DELETE"))
def ignore(request, domain):
    site = _editor(request, domain)
    data = body(request)
    kind, url = _kind(data.get("kind")), data.get("url") or ""
    if not isinstance(url, str):
        raise BadInput("Send the address of the page.")
    digest = url_hash(url) if url else ""
    if request.method == "DELETE":
        Ignored.objects.filter(site=site, kind=kind, url_hash=digest).delete()
        return JsonResponse({"ok": True, "ignored": False})
    if url and not Problem.objects.filter(site=site, kind=kind, url_hash=digest).exists():
        raise actions.not_found("Page")
    Ignored.objects.get_or_create(site=site, kind=kind, url_hash=digest, defaults={"url": url, "by": request.user})
    return JsonResponse({"ok": True, "ignored": True})


@api(("GET", "POST"))
def check(request, domain):
    if request.method == "POST":
        site = _editor(request, domain)
    else:
        site = get_site(request.user, domain)
    own = run.own_site(site)
    if own is None:
        raise BadInput("Watch your site first.", code="off", status=409)
    if request.method == "POST":
        started, message = actions.start_check(site, own)
        if not started:
            raise BadInput(message, code="not_started", status=409)
    now = _progress(site, own)
    if now is None and run.due(own) and run.start(site):
        now = {"step": "audit", "done": 0, "total": 0}
    last = run.last_audit(site)
    return JsonResponse({"ok": True, "running": now, "checked": _iso(last and last.finished)})


S = "s/<str:domain>/audit/"
urlpatterns = [
    path(S, summary, name="audit"),
    path(f"{S}pages/", pages, name="audit_pages"),
    path(f"{S}export/", export, name="audit_export"),
    path(f"{S}ignore/", ignore, name="audit_ignore"),
    path(f"{S}check/", check, name="audit_check"),
]
