from django.http import JsonResponse
from django.urls import path
from django.utils import timezone

from accounts.ratelimit import too_many
from competitors.models import Competitor
from indexnow import engine
from indexnow.models import IndexNowPage as Page
from tracker import access
from tracker.api.common import BadInput, api, body, get_site
from tracker.models import IndexSetting

PER = 10
BY_HAND = 2000
CHECKS = 30
SENDS = 30


def _iso(value):
    return timezone.localtime(value).isoformat() if value else None


def _row(p):
    return {"url": p.url, "why": p.get_why_display(), "state": p.state, "code": p.code,
            "answer": p.note or (engine.answer(p.code) if p.state != Page.WAITING else ""),
            "found": _iso(p.found_at), "sent": _iso(p.sent_at)}


def _log(request, site):
    rows = Page.objects.filter(site=site).order_by("-found_at", "-id")
    if request.GET.get("state") in dict(Page.STATES):
        rows = rows.filter(state=request.GET["state"])
    total = rows.count()
    try:
        page = max(1, int(request.GET.get("p") or 1))
    except ValueError:
        page = 1
    pages = max(1, -(-total // PER))
    page = min(page, pages)
    return {"rows": [_row(p) for p in rows[(page - 1) * PER:page * PER]], "total": total, "page": page, "pages": pages}


def _json(request, site, **more):
    row, can = engine.setting(site), access.can_edit(request.user, site)
    pages = Page.objects.filter(site=site)
    return JsonResponse({
        "ok": True, "on": row.on, "can_edit": can, "engines": engine.ENGINES, "problem": row.problem,
        # only the owner needs the key
        "file": {"name": f"{row.key}.txt", "url": engine.file_url(row), "text": row.key} if can else None,
        "checked": _iso(row.checked_at), "since": _iso(row.since), "sending": bool(engine.endpoint()),
        "waiting": pages.filter(state=Page.WAITING).count(),
        "sent": pages.filter(state=Page.SENT, code__in=(200, 202)).count(),
        "next": _iso(row.next_at) if row.next_at and row.next_at > timezone.now() else None,
        "watching": Competitor.objects.filter(site=site, is_own_site=True, active=True).exists(),
        "sitemaps": IndexSetting.objects.filter(site=site, enabled=True).exists(),
        "log": _log(request, site), **more})


def _editable(request, domain):
    site = get_site(request.user, domain)
    if not access.can_edit(request.user, site):
        raise BadInput("You can look at this site, but not change it.", code="read_only", status=403)
    return site


@api(("GET", "PUT"))
def indexnow(request, domain):
    if request.method == "GET":
        return _json(request, get_site(request.user, domain))
    site = _editable(request, domain)
    on = body(request).get("on")
    if not isinstance(on, bool):
        raise BadInput("on must be true or false.")
    if on and too_many("indexnow-check", request.user.pk, CHECKS, 3600):
        raise BadInput("That is a lot of checks. Try again in an hour.", code="rate_limited", status=429)
    row = engine.switch(engine.setting(site, save=True), on)
    if on and row.problem:
        raise BadInput(row.problem, code="no_file", status=409)
    if on and Page.objects.filter(site=site, state=Page.WAITING).exists():
        engine.start(site)
    return _json(request, site)


@api(("POST",))
def send(request, domain):
    site = _editable(request, domain)
    text = body(request).get("urls")
    if not isinstance(text, str) or not text.split():
        raise BadInput("Add at least one address.")
    if len(text.split()) > BY_HAND:
        raise BadInput(f"Send up to {BY_HAND:,} addresses at a time.")
    row = engine.setting(site)
    if not row.on:
        raise BadInput("Turn it on first.", code="off", status=409)
    if too_many("indexnow-send", request.user.pk, SENDS, 3600):
        raise BadInput("You have sent many lists. Try again in an hour.", code="rate_limited", status=429)
    if Page.objects.filter(site=site, state=Page.WAITING).count() + len(text.split()) > engine.MOST:
        raise BadInput(f"Up to {engine.MOST:,} addresses can wait at a time. Send these when the others are gone.", code="full", status=409)
    result = engine.add(row, text)
    if result["added"]:
        engine.start(site)
    return _json(request, site, result=result)


urlpatterns = [
    path("s/<str:domain>/indexnow/", indexnow, name="indexnow"),
    path("s/<str:domain>/indexnow/send/", send, name="indexnow_send"),
]
