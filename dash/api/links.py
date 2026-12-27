from collections import Counter, defaultdict

from django.db.models import Count, F, Max, Q, Sum
from django.http import JsonResponse
from django.urls import path
from django.utils import timezone

from competitors import actions, conf, feed, fetch, jobs, links
from competitors.fetch import strip_controls
from competitors.models import Change, Competitor, LinkTarget, PageLink
from tracker.api.common import BadInput, api, body, get_site

PER = 50
PAGES = 200
# rows in one part of the file
EXPORT = 5000
BROKEN, REDIRECT, UNSURE = LinkTarget.BROKEN, LinkTarget.REDIRECT, LinkTarget.UNSURE
SHOWN = (BROKEN, REDIRECT, UNSURE)
LISTS = (*SHOWN, "ignored", "lonely")
SORT = {REDIRECT: ("-internal", "-hops", "-pages", "url")}
STATUS = {404: "Not found (404)", 410: "Gone (410)", 401: "Needs a login (401)", 402: "Payment asked (402)",
          403: "Access refused (403)", 429: "Too many requests (429)"}
REASON = {fetch.TIMEOUT: "Timed out", fetch.CONNECTION: "Connection error", fetch.ROBOTS: "Blocked by robots.txt",
          fetch.REDIRECT_LOOP: "Redirects in a circle", fetch.UNSAFE: "Not a public address",
          links.NO_HOST: "No such website", links.NO_DNS: "The name server gave no answer",
          links.PORT: "Unusual port, not checked", links.BAD_REDIRECT: "Redirects to an address that is not valid"}


def _iso(value):
    return timezone.localtime(value).isoformat() if value else None


def _own(site):
    return Competitor.objects.filter(site=site, is_own_site=True).first()


def _need(site):
    own = _own(site)
    if own is None:
        raise BadInput("Watch your site first.", code="off", status=409)
    return own


def _why(t):
    if t.reason == links.NO_HOST and t.state == UNSURE:
        return "No such website, looked up again tomorrow"
    if t.reason == links.TOO_MANY:
        return f"More than {conf.get('MAX_REDIRECTS')} redirects"
    if t.state == REDIRECT:
        return "Redirects"
    if t.reason:
        return REASON.get(t.reason, t.reason)
    if t.status in STATUS:
        return STATUS[t.status]
    return ("Server error (%s)" if (t.status or 0) >= 500 else "Answered %s") % t.status if t.status else ""


def _what(change):
    if change.kind != Change.STATUS_CHANGE:
        return {Change.REMOVED: "removed", Change.UPDATED: "edited", Change.NEW_PAGE: "new"}.get(change.kind, "edited")
    detail = change.detail or {}
    if (detail.get("redirect_to") or ["", ""])[1]:
        return "moved"
    return "error" if ((detail.get("status") or [0, 0])[1] or 0) >= 500 else "status"


def _by(change):
    return change and {"id": change.pk, "what": _what(change), "url": change.page.url, "at": _iso(change.detected_at)}


def _targets(own):
    return LinkTarget.objects.filter(competitor=own, state__in=SHOWN, pages__gt=0)


# update and date per link
def _cause(link, t):
    by = links.blame(link.added_by_id, link.first_seen, t.broken_by_id, t.state_since)
    if t.state == UNSURE or by is None:
        return {"by": None, "since": _iso(t.state_since)}
    added = by == link.added_by_id
    return {"by": _by(link.added_by if added else t.broken_by), "since": _iso(link.first_seen if added else t.state_since)}


# one update, or mixed
def _shared(own, targets):
    alone = [t.pk for t in targets if t.broken_by_id is None and t.state != UNSURE]
    rows = (links.live_links(own).filter(target__in=alone, added_by__isnull=False,
                                         first_seen__gte=F("target__state_since"))
            .order_by().values("target").annotate(
                n=Count("pk"), one=Max("added_by"), changes=Count("added_by", distinct=True),
                runs=Count("added_by__check_run", distinct=True), groups=Count("added_by__sitewide_group", distinct=True),
                single=Count("pk", filter=Q(added_by__sitewide_group__isnull=True))))
    pages, by, mixed = {t.pk: t.pages for t in targets}, {}, set()
    for x in rows:
        same = x["changes"] == 1 or x["groups"] == x["runs"] == 1 and not x["single"]
        if same and x["n"] >= pages[x["target"]]:
            by[x["target"]] = x["one"]
        else:
            mixed.add(x["target"])
    found = Change.objects.select_related("page").in_bulk(by.values())
    return {pk: found[change] for pk, change in by.items() if change in found}, mixed


def _rows(own, targets, change=None, blamed=None):
    shared, mixed = ({}, ()) if change else _shared(own, targets)
    return [{"id": t.pk, "url": t.url, "internal": t.internal, "state": t.state, "why": _why(t), "status": t.status,
             "to": t.redirect_to, "hops": t.hops, "pages": t.pages, "checked": _iso(t.checked_at), "ignored": t.ignored,
             "since": _iso(blamed[t.pk][1] if change else t.state_since),
             "by": _by(change or t.broken_by or shared.get(t.pk)), "mixed": t.pk in mixed} for t in targets]


def _change(site, own, value):
    if not value:
        return None
    change = actions.find_change(site, value)
    if own is None or change.competitor_id != own.pk:
        raise actions.not_found("Change")
    return change


def _same_edit(change):
    if not change.sitewide_group:
        return {change.pk}
    return set(Change.objects.filter(check_run_id=change.check_run_id, sitewide_group=change.sitewide_group)
               .values_list("pk", flat=True))


# pages and date per address
def _blamed(own, ids):
    rows = (links.live_links(own).filter(Q(added_by__in=ids) | Q(target__in=LinkTarget.objects.filter(broken_by__in=ids)),
                                         target__state__in=(BROKEN, REDIRECT), target__ignored=False)
            .values_list("page_id", "target_id", "added_by", "first_seen", "target__broken_by", "target__state_since"))
    out = defaultdict(lambda: [[], None])
    for page, target, added, seen, broke, since in rows:
        by = links.blame(added, seen, broke, since)
        if by in ids:
            at, found = seen if by == added else since, out[target]
            found[0].append(page)
            found[1] = min(at, found[1] or at)
    return dict(out)


def _params(request):
    name, where = request.GET.get("list") or BROKEN, request.GET.get("where") or ""
    if name not in LISTS or where not in ("", "in", "out"):
        raise BadInput("Unknown list.")
    return name, where, " ".join(strip_controls(request.GET.get("q")).split())[:200]


def _filtered(own, name, where, q, blamed=None):
    rows = _targets(own).filter(ignored=True) if name == "ignored" else _targets(own).filter(ignored=False, state=name)
    if where:
        rows = rows.filter(internal=where == "in")
    if q:
        rows = rows.filter(Q(url__icontains=q) | Q(redirect_to__icontains=q))
    if blamed is not None:
        rows = rows.filter(pk__in=list(blamed))
    return rows.order_by(*SORT.get(name, ("-pages", "-internal", "url"))).select_related("broken_by__page")


def _paged(request, total):
    pages = max(1, -(-total // PER))
    try:
        page = min(max(1, int(request.GET.get("p") or 1)), pages)
    except ValueError:
        page = 1
    return page, pages, slice((page - 1) * PER, page * PER)


def _progress(site, own):
    run = feed.running_runs(competitor=own).first()
    reading = {"checked": run.pages_checked, "found": run.pages_found} if run else None
    if reading is None and jobs.is_pending(site):
        reading = {"checked": 0, "found": 0}
    checking = links.progress(own)
    return {"running": bool(reading or checking), "reading": reading, "checking": checking}


@api(("GET",))
def summary(request, domain):
    site = get_site(request.user, domain)
    own = _own(site)
    change = _change(site, own, request.GET.get("change"))
    if own is None:
        return JsonResponse({"ok": True, "state": "off", "running": False})
    run = own.runs.filter(finished__isnull=False, pages_checked__gt=0).order_by("-started").first()
    read, total = links.pages_read(own)
    ready = PageLink.objects.filter(page__competitor=own).exists()
    out = {"ok": True, "state": "ready" if ready else "empty" if read else "waiting", "active": own.active,
           "own": own.pk, "pages_read": _iso(run and run.finished), "pages": {"read": read, "total": total},
           "offline": links.offline(own), **_progress(site, own)}
    if not ready:
        return JsonResponse(out)
    counts, inside, last = Counter(), Counter(), None
    for x in (LinkTarget.objects.filter(competitor=own, pages__gt=0).order_by().values("state", "internal", "ignored")
              .annotate(n=Count("pk"), last=Max("checked_at"))):
        name = "ignored" if x["ignored"] and x["state"] in SHOWN else x["state"]
        counts[name] += x["n"]
        inside[name] += x["n"] if x["internal"] else 0
        last = max(filter(None, (last, x["last"])), default=None)
    out.update(
        links_checked=_iso(last), addresses=counts.total(), waiting=counts[LinkTarget.UNCHECKED], late=links.late(own),
        counts={k: counts[k] for k in (*SHOWN, "ignored")}, inside={k: inside[k] for k in SHOWN},
        lonely=len(links.lonely(own)) if read == total else None,
        sections=own.scope == Competitor.SCOPE_PREFIXES)
    if change:
        ids = _same_edit(change)
        blamed = _blamed(own, ids)
        states = dict(LinkTarget.objects.filter(pk__in=list(blamed)).values_list("pk", "state"))
        found = {s: [on for pk, (on, _) in blamed.items() if states[pk] == s] for s in (BROKEN, REDIRECT)}
        out["change"] = {**_by(change), "summary": change.triage_summary, "group": Change.objects.filter(pk__in=ids).aggregate(n=Sum("pages"))["n"],
                         "links": {s: sum(map(len, v)) for s, v in found.items()},
                         "pages": {s: len(set().union(*v)) for s, v in found.items()},
                         "addresses": {s: len(v) for s, v in found.items()}}
    return JsonResponse(out)


def _asked(request, site, own):
    name, where, q = _params(request)
    change = _change(site, own, request.GET.get("change"))
    ids = _same_edit(change) if change else set()
    blamed = _blamed(own, ids) if change else None
    return change, ids, blamed, name, _filtered(own, name, where, q, blamed) if name != "lonely" else None


def _lonely(request, own):
    q = _params(request)[2].lower()
    return [p for p in links.lonely(own) if q in p.url.lower()]


@api(("GET",))
def rows(request, domain):
    site = get_site(request.user, domain)
    own = _need(site)
    change, _, blamed, name, qs = _asked(request, site, own)
    if name == "lonely":
        found = _lonely(request, own)
        page, pages, cut = _paged(request, len(found))
        return JsonResponse({"ok": True, "total": len(found), "page": page, "pages": pages, "rows": [
            {"url": p.url, "since": _iso(p.first_seen), "title": title, "listed": p.in_sitemap}
            for p, title in _titled(found[cut])]})
    total = qs.count()
    page, pages, cut = _paged(request, total)
    return JsonResponse({"ok": True, "total": total, "page": page, "pages": pages,
                         "rows": _rows(own, list(qs[cut]), change, blamed)})


def _titled(pages):
    for page in pages:
        snap = page.latest_snapshot()
        yield page, snap.title if snap else ""


# whole addresses, about EXPORT rows
def _part(qs, start):
    picked, size = [], 0
    for pk, pages in qs.values_list("pk", "pages")[start:start + EXPORT]:
        if picked and size + pages > EXPORT:
            break
        picked.append(pk)
        size += pages
    return picked, start + len(picked) if qs.count() > start + len(picked) else None


# one row per link
@api(("GET",))
def export(request, domain):
    site = get_site(request.user, domain)
    own = _need(site)
    _, ids, blamed, name, qs = _asked(request, site, own)
    if name == "lonely":
        return JsonResponse({"ok": True, "next": None, "rows": [
            {"url": p.url, "since": _iso(p.first_seen), "listed": p.in_sitemap} for p in _lonely(request, own)]})
    start = request.GET.get("start") or "0"
    if not start.isdecimal() or len(start) > 9:
        raise BadInput("start must be a number.")
    picked, after = _part(qs, int(start))
    found = LinkTarget.objects.select_related("broken_by__page").in_bulk(picked)
    on = defaultdict(list)
    for x in (links.live_links(own).filter(target__in=picked).select_related("page", "added_by__page")
              .defer("added_by__diff", "added_by__field_stats").order_by("place", "page__url")):
        cause = _cause(x, found[x.target_id])
        if blamed is None or cause["by"] and cause["by"]["id"] in ids:
            on[x.target_id].append({**cause, "page": x.page.url, "text": x.anchor, "place": x.place})
    return JsonResponse({"ok": True, "next": after, "rows": [
        {"url": t.url, "internal": t.internal, "state": t.state, "why": _why(t), "to": t.redirect_to, "hops": t.hops, **x}
        for t in map(found.get, picked) for x in on[t.pk]]})


@api(("GET", "PATCH"))
def target(request, domain, pk):
    own = _need(get_site(request.user, domain))
    t = _targets(own).filter(pk=pk).select_related("broken_by__page").first()
    if t is None:
        raise actions.not_found("Link")
    if request.method == "PATCH":
        ignored = body(request).get("ignored")
        if not isinstance(ignored, bool):
            raise BadInput("ignored must be true or false.")
        LinkTarget.objects.filter(pk=t.pk).update(ignored=ignored)
        links.recount(own)
        return JsonResponse({"ok": True, "ignored": ignored})
    on = (links.live_links(own).filter(target=t).select_related("page", "added_by__page")
          .defer("added_by__diff", "added_by__field_stats").order_by("place", "page__url"))
    places = dict(on.order_by().values_list("place").annotate(n=Count("pk")))
    return JsonResponse({"ok": True, **_rows(own, [t])[0], "menu": places.get(PageLink.NAV, 0), "on": [
        {"url": x.page.url, "texts": x.anchor.split(links.SEP) if x.anchor else [], "place": x.place, **_cause(x, t)}
        for x in on[:PAGES]]})


@api(("GET", "POST"))
def check(request, domain):
    site = get_site(request.user, domain)
    own = _need(site)
    if request.method == "POST":
        if _progress(site, own)["running"]:
            raise BadInput("A check is already running.", code="not_started", status=409)
        if not own.pages.filter(links_read=True).exists():
            # links come with the pages
            started, message = actions.start_check(site, own)
        else:
            started, message = links.start(own), "A check is already running."
        if not started:
            raise BadInput(message, code="not_started", status=409)
    return JsonResponse({"ok": True, **_progress(site, own)})


S = "s/<str:domain>/links/"
urlpatterns = [
    path(S, summary, name="links"),
    path(f"{S}rows/", rows, name="links_rows"),
    path(f"{S}export/", export, name="links_export"),
    path(f"{S}check/", check, name="links_check"),
    path(f"{S}<int:pk>/", target, name="link"),
]
