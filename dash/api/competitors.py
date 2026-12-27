import csv
import re
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import timedelta
from itertools import islice

from django.db.models import Max, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.urls import path
from django.utils import timezone

from competitors import actions, conf, feed, jobs
from competitors.diff import FIELDS
from competitors.models import Change, Competitor, ExclusionRule
from competitors.review import build_fields, link_rows, status_rows
from competitors.running import INTERRUPTED
from tracker.analytics import rivals
from tracker.api.common import BadInput, api, body, get_site

KINDS = [k for k, _ in Change.KIND_CHOICES]
DAYS = 30
WEEKS = 12
SHUT = ("http 401", "http 403", "http 429")
# a spreadsheet would run these
LINK_COLUMNS = ["Links before", "Links after", "Links lost", "Links gained", "Lost on", "Gained on", "Linked pages"]
FORMULA = re.compile(r"\s*[=+\-@\uff1d\uff0b\uff0d\uff20]|[\t\r\n]")


def _iso(value):
    return timezone.localtime(value).isoformat() if value else None


def _competitor(c):
    return {"id": c.pk, "name": c.name, "domain": c.domain, "own": c.is_own_site, "active": c.active,
            "waiting": bool(c.waiting and c.active),
            "sections": list(c.scope_prefixes or []) if c.scope == Competitor.SCOPE_PREFIXES else [],
            "max_pages": c.max_pages}


# why a site could not be read
def _problem(run):
    note = "" if run.note == INTERRUPTED else run.note
    if not run.finished or not note or run.pages_checked and "lost" not in run.discovery:
        return ""
    if note.startswith("Error:"):
        return "The check could not finish"
    if note == "No pages found" and any(f.get("reason") in SHUT for f in run.failures):
        return "This website blocks automatic checks"
    return note


def _run(run):
    if run is None:
        return None
    state = "running" if not run.finished else "first" if run.baseline else "partial" if run.partial else "complete"
    return {"id": run.pk, "started": _iso(run.started), "finished": _iso(run.finished), "state": state,
            "found": run.pages_found, "checked": run.pages_checked, "failed": run.pages_failed,
            "problem": _problem(run)}


def _rule(r):
    return {"id": r.pk, "kind": r.kind, "value": r.value, "competitor": r.competitor_id,
            "applies_to": r.competitor.name if r.competitor_id else ""}


def _rules(qs):
    return [_rule(r) for r in qs.select_related("competitor").order_by("competitor__name", "kind", "value")]


# what changed, without the AI summary
def _what(c):
    if c.kind == Change.UPDATED:
        stats = c.field_stats or {}
        return [{"label": "robots.txt" if c.page.is_file else label, "name": name, "minus": abs(stats[name][0]),
                 "plus": stats[name][1]} for name, label in FIELDS if name in stats]
    return [{"label": "Status", "name": "status", "before": r["before"], "after": r["after"]}
            for r in status_rows(c) if not r.get("url")]


def _change(item):
    c = item.change
    return {"id": c.pk, "competitor": c.competitor_id, "name": c.competitor.name, "own": c.competitor.is_own_site,
            "kind": c.kind, "url": c.page.url, "file": c.page.is_file, "at": _iso(c.detected_at),
            "label": c.triage_label, "severity": item.severity, "broken_links": item.broken,
            "broken_change": item.broken_id,
            "summary": c.triage_summary, "reviewed": _iso(c.reviewed_at), "pages": item.pages,
            "what": _what(c), "links": (c.detail or {}).get("links") if c.kind == Change.LINKS else None}


# one site-wide edit counts once
def _activity(site):
    now = timezone.now()
    since = now - timedelta(weeks=WEEKS)
    # robots.txt is not a page
    qs = (Change.objects.filter(competitor__site=site, detected_at__gte=since, page__is_file=False)
          .exclude(triage_label=Change.AUTOMATED).order_by())
    grouped = Q(sitewide_group__isnull=False) & ~Q(sitewide_group="")
    rows = list(qs.exclude(grouped).values_list("competitor_id", "kind", "detected_at"))
    rows += (qs.filter(grouped).values("competitor_id", "kind", "check_run_id", "sitewide_group")
             .annotate(at=Max("detected_at")).values_list("competitor_id", "kind", "at"))
    month = defaultdict(Counter)
    weeks = defaultdict(lambda: [0] * WEEKS)
    for pk, kind, at in rows:
        weeks[pk][min(WEEKS - 1, max(0, (at - since).days // 7))] += 1
        if at >= now - timedelta(days=DAYS):
            month[pk][kind] += 1
    return month, weeks


def _running(site):
    runs = {r.competitor_id: r for r in feed.running_runs(competitor__site=site)}
    return runs, bool(runs) or jobs.is_pending(site)


def _list(site):
    month, weeks = _activity(site)
    runs, running = _running(site)
    rows = [{**_competitor(c), "pages": c.pages_n, "to_review": c.badge, "running": c.pk in runs,
             "last_check": _run(c.last_run), "month": {k: month[c.pk][k] for k in KINDS}, "weeks": weeks[c.pk]}
            for c in actions.competitor_rows(site)]
    return {"ok": True, "days": DAYS, "running": running, "default_max_pages": conf.get("MAX_PAGES"),
            "competitors": rows, "exclusions": _rules(ExclusionRule.objects.filter(site=site))}


def _form(data, c=None):
    out = {}
    if c is not None:
        out = {"name": c.name, "scope": c.scope, "sections": "\n".join(c.scope_prefixes or []),
               "max_pages": c.max_pages or "", "active": c.active}
    for key in ("domain", "name", "max_pages", "active"):
        if key in data:
            out[key] = "" if data[key] is None else data[key]
    if "sections" in data:
        lines = data["sections"] or []
        lines = lines if isinstance(lines, list) else str(lines).splitlines()
        lines = [str(x).strip() for x in lines if str(x).strip()]
        out["sections"] = "\n".join(lines)
        out["scope"] = Competitor.SCOPE_PREFIXES if lines or data.get("scope") == "prefixes" else Competitor.SCOPE_ALL
    out.setdefault("scope", Competitor.SCOPE_ALL)
    return out


@api(("GET", "POST"))
def competitors(request, domain):
    site = get_site(request.user, domain)
    if request.method == "GET":
        return JsonResponse(_list(site))
    data = body(request)
    c = actions.monitor_own(site) if data.get("own") else actions.add_competitor(site, _form(data))
    asked = data.get("check") is True
    started = asked and (actions.start_check(site, c)[0] or actions.wait_turn(c))
    return JsonResponse({"ok": True, "competitor": _competitor(c), "check_started": started}, status=201)


@api(("GET", "PATCH", "DELETE"))
def competitor(request, domain, pk):
    site = get_site(request.user, domain)
    c = actions.find_competitor(site, pk)
    if request.method == "DELETE":
        actions.delete_competitor(c)
        return JsonResponse({"ok": True})
    if request.method == "PATCH":
        c = actions.update_competitor(c, _form(body(request), c))
        return JsonResponse({"ok": True, "competitor": _competitor(c)})
    now = _running(site)[0].get(c.pk)
    checks = c.runs.order_by("-started").annotate(n=Sum("changes__pages"))[:10]
    month, weeks = _activity(site)
    return JsonResponse({
        "ok": True, "days": DAYS, "default_max_pages": conf.get("MAX_PAGES"),
        "competitor": {**_competitor(c), "home": c.home_url, "to_review": feed.badge_counts(site).get(c.pk, 0),
                       "pages": c.live_pages().count(),
                       "month": {k: month[c.pk][k] for k in KINDS}, "weeks": weeks[c.pk]},
        "running": now is not None or jobs.is_pending(site),
        "progress": {"checked": now.pages_checked, "found": now.pages_found} if now else None,
        "checks": [{**_run(r), "changes": r.n or 0} for r in checks], "exclusions": _rules(c.rules()),
    })


@api(("GET", "POST"))
def check(request, domain):
    site = get_site(request.user, domain)
    if request.method == "POST":
        pk = body(request).get("competitor")
        c = actions.find_competitor(site, pk) if pk else None
        started, message = actions.start_check(site, c)
        if not started:
            raise BadInput(message, code="not_started", status=409)
    runs, running = _running(site)
    return JsonResponse({"ok": True, "running": running, "competitors": [
        {"id": r.competitor_id, "checked": r.pages_checked, "found": r.pages_found} for r in runs.values()]})


@api(("GET",))
def check_detail(request, domain, pk, run):
    site = get_site(request.user, domain)
    c = actions.find_competitor(site, pk)
    row = actions.find_run(c, run)
    d = actions.run_detail(c, row)
    note = [n for n in (row.note, "Stopped at the page limit" if row.capped else "") if n]
    return JsonResponse({
        "ok": True, "check": {**_run(row), "source": row.source, "took": d["took"],
                              "attention": d["state"].get("attention", 0), "notes": note},
        "kinds": dict(zip(KINDS, (n for _, n in d["kinds"]))),
        "reasons": [{"reason": r, "count": n} for r, n in d["reasons"]],
        "failures": [{"url": f.get("url", ""), "reason": f["label"]} for f in d["failures"]],
    })


@api(("GET",))
def changes(request, domain):
    site = get_site(request.user, domain)
    filters = feed.Filters(request.GET)
    try:
        page = int(request.GET.get("p") or 1)
    except ValueError:
        page = 1
    r = feed.paginate(feed.items(site, filters), page)
    scope = Change.objects.filter(competitor__site=site)
    if filters.competitor_id:
        scope = scope.filter(competitor_id=filters.competitor_id)
    return JsonResponse({"ok": True, "total": r["total"], "page": r["page"], "pages": r["pages"],
                         "any": bool(r["total"]) or scope.exists(),
                         "automated": scope.filter(triage_label=Change.AUTOMATED).exists(), "rows": [_change(it) for it in r["items"]]})


# lists of linking pages, some rows at once
def _with_links(rows):
    while some := list(islice(rows, 500)):
        diffs = dict(Change.objects.filter(pk__in=[c.pk for c in some if c.kind == Change.LINKS]).values_list("pk", "diff"))
        for c in some:
            n = (c.detail or {}).get("links") or {}
            c.link_cells = [n.get(k, "") for k in ("before", "after", "lost", "gained")] + [
                "\n".join(urls) for urls in link_rows(diffs.get(c.pk))]
            yield c


def _safe(value):
    text = str(value)
    return f"'{text}" if FORMULA.match(text) else text


@api(("GET",))
def export(request, domain):
    site = get_site(request.user, domain)
    filters = feed.Filters(request.GET)
    rows = (filters.apply(Change.objects.filter(competitor__site=site))
            .select_related("competitor", "page").defer("diff").order_by("-detected_at", "-id"))
    edits = {it.group: f"Edit {it.change_id}, {it.pages} pages" for it in feed.items(site, filters) if it.pages > 1}
    out = HttpResponse(content_type="text/csv; charset=utf-8")
    out["Content-Disposition"] = f'attachment; filename="{site.domain}-changes-{timezone.localdate()}.csv"'
    # Excel needs the UTF-8 mark
    out.write("\ufeff")
    w = csv.writer(out)
    w.writerow(["Date", "Site", "Page", "Change", "Severity", "Summary", "Broken links", "Same edit",
                *LINK_COLUMNS])
    for c in _with_links(rows.iterator(chunk_size=2000)):
        row = [timezone.localdate(c.detected_at).isoformat(), c.competitor.domain, c.page.url, c.get_kind_display(),
               c.get_severity_display(), feed.describe(c.kind, c.triage_summary, c.field_stats, c.detail),
               c.broken_links if c.competitor.is_own_site else "",
               edits.get((c.check_run_id, c.sitewide_group), ""), *c.link_cells]
        w.writerow([_safe(v) for v in row])
    return out


@api(("GET",))
def searches(request, domain, pk):
    site = get_site(request.user, domain)
    ch = actions.find_change(site, pk)
    if ch.competitor.is_own_site:
        raise BadInput("This is a page of your own site.", code="own_site")
    return JsonResponse({"ok": True, **rivals.searches(site, ch)})


def _neighbours(listed, change):
    nav = feed.neighbours(listed, change)
    return {"position": nav["position"], "total": nav["total"], "prev": nav["prev"] and nav["prev"].change_id,
            "next": nav["next"] and nav["next"].change_id}


@api(("GET", "PATCH"))
def change(request, domain, pk):
    site = get_site(request.user, domain)
    ch = actions.find_change(site, pk)
    if request.method == "PATCH":
        data = body(request)
        if not isinstance(data.get("reviewed"), bool):
            raise BadInput("reviewed must be true or false.")
        n = (actions.mark_reviewed if data["reviewed"] else actions.mark_unreviewed)(ch, data.get("scope") or "")
        ch.refresh_from_db()
        return JsonResponse({"ok": True, "updated": n, "reviewed": _iso(ch.reviewed_at),
                             **_neighbours(feed.items(site, feed.Filters(request.GET)), ch)})
    fields = build_fields(ch, expand=request.GET.get("full"))
    group = actions.sitewide_group(ch)
    listed = feed.items(site, feed.Filters(request.GET))
    n, found = feed.locate(listed, ch)
    # as the list shows it
    item = replace(listed[n], change_id=ch.pk) if found else feed.Item(
        (), ch.pk, group["count"] if group else 1, (ch.check_run_id, ch.sitewide_group) if group else None)
    (item,) = feed.load([item])
    return JsonResponse({
        "ok": True, **_change(item),
        "status": status_rows(ch), "group": group, "fields": [
            {"name": f["name"], "label": f["label"], "minus": f["minus"], "plus": f["plus"], "can_full": f["can_full"],
             "full": bool(f["full"]), "cut": (f["full"] or f)["truncated"],
             "rows": [{"t": r["t"], "n": r["n"]} if r["t"] == "skip" else {"t": r["t"], "text": r["text"]}
                      for r in (f["full"]["rows"] if f["full"] else f["rows"])]} for f in fields],
        **_neighbours(listed, ch),
    })


@api(("GET", "POST"))
def exclusions(request, domain):
    site = get_site(request.user, domain)
    if request.method == "POST":
        data = body(request)
        rule = actions.add_exclusion(site, {"kind": data.get("kind"), "value": data.get("value"),
                                            "competitor": data.get("competitor") or ""})
        return JsonResponse({"ok": True, "exclusion": _rule(rule)}, status=201)
    return JsonResponse({"ok": True, "exclusions": _rules(ExclusionRule.objects.filter(site=site))})


@api(("DELETE",))
def exclusion(request, domain, pk):
    actions.delete_exclusion(get_site(request.user, domain), pk)
    return JsonResponse({"ok": True})


S = "s/<str:domain>/competitors/"
urlpatterns = [
    path(S, competitors, name="competitors"),
    path(f"{S}check/", check, name="competitors_check"),
    path(f"{S}changes/", changes, name="competitor_changes"),
    path(f"{S}changes/<int:pk>/", change, name="competitor_change"),
    path(f"{S}changes/<int:pk>/searches/", searches, name="competitor_change_searches"),
    path(f"{S}changes.csv", export, name="competitor_changes_export"),
    path(f"{S}exclusions/", exclusions, name="competitor_exclusions"),
    path(f"{S}exclusions/<int:pk>/", exclusion, name="competitor_exclusion"),
    path(f"{S}<int:pk>/", competitor, name="competitor"),
    path(f"{S}<int:pk>/checks/<int:run>/", check_detail, name="competitor_check"),
]
