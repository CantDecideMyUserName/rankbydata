from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from tracker import sync, sync_ga4
from tracker.access import MEMBER, RANK, can_edit, is_admin, roles_on, sites_for
from tracker.analytics.bing.context import data_bounds as bing_bounds
from tracker.analytics.dates import google_days
from tracker.connections import oauth, service
from tracker.models import BingConnection, GoogleConnection, Site, SyncRun
from tracker.sources import creds

from .ratelimit import too_many

RECENT = timedelta(hours=24)
POLL = 5
SOURCES = (("gsc", "Google", ("", *sync.DATASETS)), ("ga4", "Analytics", ("", *sync_ga4.DATASETS)),
           ("bing", "Bing", ("", "pages", "query_pages")))
WAITING, RUNNING, DONE, PROBLEM = "waiting", "running", "done", "problem"
STOPPED = "The import stopped. It starts again soon."


def _connected(site, source):
    return bool({"gsc": site.gsc_property, "ga4": site.ga4_property, "bing": site.bing_site_url}[source])


def _source(source, label, parts, runs, ended):
    mine = [runs[(source, p)] for p in parts if (source, p) in runs]
    # a retry forgets old failures
    over = [r for r in mine if r.finished and (r.ok or ended)]
    bad = next((r for r in over if not r.ok), None)
    if bad:
        state = PROBLEM
    elif len(over) == len(parts):
        state = DONE
    else:
        state = RUNNING if mine and not ended else WAITING
    return {"source": source, "label": label, "state": state, "rows": sum(r.rows for r in over),
            "text": creds.public_error(bad.error) if bad else "", "over": len(over), "of": len(parts)}


def _state(site, rows, running):
    if not site.backfill_pending:
        return DONE, ""
    conn = site.google_conn
    if conn is not None and site.gsc_property and not conn.live:
        return PROBLEM, creds.RECONNECT
    if running:
        return (RUNNING if any(r["over"] or r["state"] == RUNNING for r in rows) else WAITING), ""
    bad = next((r["text"] for r in rows if r["text"]), "")
    return PROBLEM, bad or STOPPED


def site_json(site, runs, through, bing_ran=True, may_start=False):
    running = site.backfill_pending and service.first_running(site)
    rows = [_source(s, label, parts, runs, not running) for s, label, parts in SOURCES if _connected(site, s)]
    state, text = _state(site, rows, running)
    if text == STOPPED and may_start and restart(site):
        state, text = WAITING, ""
    over, of = sum(r.pop("over") for r in rows), sum(r.pop("of") for r in rows)
    if state == DONE:
        rows = [{**r, "state": DONE if r["source"] != "bing" or bing_ran else WAITING, "text": ""} for r in rows]
    return {"domain": site.domain, "name": site.name, "state": state, "text": text, "sources": rows,
            "pct": 100 if state == DONE else 0 if state == PROBLEM else min(99, round(100 * over / of)) if of else 0,
            # enough to open the site
            "ready": state == DONE or through is not None, "through": through,
            "url": reverse("rt:board", args=[site.domain])}


def restart(site, limit=3):
    return not too_many("first-sync", site.pk, limit, 3600) and bool(service.start_backfill([site.domain]))


def progress(user, sites):
    roles = roles_on(user, sites)
    ids = [s.pk for s in sites]
    runs = {}
    recent = SyncRun.objects.filter(site__in=[s.pk for s in sites if s.backfill_pending],
                                    started__gte=timezone.now() - RECENT)
    for r in recent.order_by("started", "id"):
        runs.setdefault(r.site_id, {})[(r.source, r.dataset)] = r
    # last full day, as on other pages
    through = {pk: last for pk, (_, last, _) in google_days(ids).items()}
    for s in sites:
        if s.bing_site_url and not s.gsc_property:
            first, last = bing_bounds(s)
            if first:
                through[s.pk] = last
    ran = set(SyncRun.objects.filter(site__in=[s.pk for s in sites if s.bing_site_url], source="bing",
                                     finished__isnull=False).values_list("site", flat=True))
    return [site_json(s, runs.get(s.pk, {}), through.get(s.pk), s.pk in ran,
                      RANK.get(roles.get(s.pk), 0) >= RANK[MEMBER]) for s in sites]


def _step(key, title, state, text="", label="", url="", method="GET"):
    action = {"label": label, "url": url, "method": method} if url else None
    return {"key": key, "title": title, "state": state, "text": text, "action": action}


def _connect_step(request, google, bing, sites):
    title, url = "Connect Google", reverse("rt:google_connect")
    if any(c.live for c in google) or (bing and bing.live) or (sites and not google and not bing):
        return _step("connect", title, "done")
    if google:
        return _step("connect", title, "problem", creds.RECONNECT, "Connect again", f"{url}?account={google[0].pk}")
    if bing:
        return _step("connect", "Connect Bing", "problem", creds.BING_RECONNECT, "Connect again", reverse("rt:bing_connect"))
    if not oauth.available(request) and is_admin(request.user):
        return _step("connect", "Add your Google bot", "now",
                     "Upload the key file of a Google bot that can see your sites in Search Console.", "Upload the key",
                     reverse("dash:account_connections"))
    if not oauth.available(request):
        return _step("connect", title, "problem", "Connecting Google is not set up on this server.")
    return _step("connect", title, "now", "Use the Google account that can see your sites in Search Console.", title, url)


def _sites_step(google, sites):
    title = "Choose your sites"
    if sites:
        return _step("sites", title, "done")
    # sign-ins before key files
    live = sorted((c for c in google if c.live), key=lambda c: c.kind != GoogleConnection.OAUTH)
    conn = live[0] if live else None
    url = reverse("dash:account_connections") + (f"?choose={conn.pk}" if conn else "")
    return _step("sites", title, "now", "Tick the sites you want to see here.", title, url)


def _sync_step(rows):
    title = "Get your data"
    states = {r["state"] for r in rows}
    if rows and states == {DONE}:
        return _step("sync", title, "done")
    if states & {WAITING, RUNNING} or not rows:
        return _step("sync", title, "now", "Up to 16 months of data is on its way. You can close this page.")
    text = next(r["text"] for r in rows if r["state"] == PROBLEM)
    if text == creds.RECONNECT:
        return _step("sync", title, "problem", text, "Connect again", reverse("rt:google_connect"))
    if text == creds.BING_RECONNECT:
        return _step("sync", title, "problem", text, "Connect again", reverse("rt:bing_connect"))
    return _step("sync", title, "problem", text, "Try again", reverse("accounts:setup_retry"), "POST")


def status(request):
    user = request.user
    google = list(GoogleConnection.objects.filter(owner=user).order_by("-updated"))
    bing = BingConnection.objects.filter(owner=user).exclude(secret="").first()
    sites = list(sites_for(user).filter(active=True).select_related("google_conn", "bing_conn").order_by("domain"))
    rows = progress(user, sites)
    steps = [_connect_step(request, google, bing, sites), _sites_step(google, sites), _sync_step(rows)]
    first = next((i for i, s in enumerate(steps) if s["state"] != "done"), None)
    for s in steps[(first or 0) + 1:] if first is not None else ():
        if s["state"] != "done":
            s.update(state="later", text="", action=None)
    step = "done" if first is None else steps[first]["key"]
    busy = any(r["state"] in (WAITING, RUNNING) for r in rows)
    return {"done": step == "done", "step": step, "steps": steps, "sites": rows,
            "pct": round(sum(r["pct"] for r in rows) / len(rows)) if rows else 0,
            "poll": POLL if busy else None, "is_admin": is_admin(user)}


def retry(user):
    waiting = Site.objects.filter(pk__in=sites_for(user).values("pk"), backfill_pending=True, active=True)
    waiting = waiting.select_related("google_conn", "bing_conn")
    return service.start_backfill([s.domain for s in waiting if can_edit(user, s)])
