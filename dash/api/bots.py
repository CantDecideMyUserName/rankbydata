from datetime import date

from django.http import JsonResponse
from django.urls import path, reverse
from django.views.decorators.debug import sensitive_variables

from accounts.ratelimit import too_many
from bots import cloudflare, engine, logs, report, signin
from bots.models import BotCloudflare, BotLog
from tracker import access
from tracker.api.common import BadInput, api, body, get_site


def _date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        raise BadInput("Dates look like 2026-01-31.") from None


def _iso(value):
    return value.isoformat() if value else None


def _cloudflare(site):
    row = BotCloudflare.objects.filter(site=site).first()
    if row is None:
        return None
    code = row.last_error
    problem = {"code": code, "text": cloudflare.say(code, site.domain, row.zone_name, saved=True, login=row.login),
               "fix": "token" if code in cloudflare.NEED_TOKEN else "again" if code in cloudflare.PASSES else None} if code else None
    return {"zone": row.zone_name, "plan": row.plan, "login": row.login, "since": _iso(row.created), "read_to": _iso(row.read_to),
            "last_ok": _iso(row.last_ok), "problem": problem, "up_to_date": bool(row.read_to and row.read_to >= engine.today() - engine.DAY)}


def _logs(site):
    return [{"added": _iso(r.added), "first": _iso(r.first_at), "last": _iso(r.last_at), "lines": r.lines, "visits": r.visits,
             "skipped": r.skipped} for r in BotLog.objects.filter(site=site)[:20]]


def _login(request, site):
    return f"{reverse('rt:cloudflare_connect')}?site={site.domain}" if signin.available(request) else None


def _page(request, site, status=200, **more):
    params = {"range": request.GET.get("range"), "source": request.GET.get("source"), "bot": request.GET.get("bot"),
              "start": _date(request.GET.get("start")), "end": _date(request.GET.get("end"))}
    return JsonResponse({"ok": True, "can_edit": access.can_edit(request.user, site), "owner": access.owns_site(request.user, site),
                         "make": cloudflare.MAKE,
                         "login": _login(request, site), "days_back": cloudflare.MOST_DAYS, "keep_pages": engine.KEEP_PAGES,
                         "most_mb": logs.MOST_SENT // 1024 // 1024, "cloudflare": _cloudflare(site), "logs": _logs(site),
                         **report.build(site, params), **more}, status=status)


@api(("GET",))
def bots(request, domain):
    return _page(request, get_site(request.user, domain))


@sensitive_variables()
@api(("POST", "DELETE"))
def connection(request, domain):
    site = get_site(request.user, domain)
    # a key of the owner's account
    if not access.owns_site(request.user, site):
        raise BadInput("Only the owner of this site can change the Cloudflare connection.", code="forbidden", status=403)
    if request.method == "DELETE":
        ended = engine.forget_cloudflare(site)
        return _page(request, site, ended=ended)
    if too_many("bots-token", request.user.pk, 10, 600):
        raise BadInput("You have tried this many times. Wait 10 minutes, then try again.", code="too_many", status=429)
    sent = body(request)
    if sent.get("again"):
        engine.again(site)
        return _page(request, site)
    try:
        engine.connect(site, sent.get("token"))
    except cloudflare.CloudflareError as e:
        raise BadInput(cloudflare.say(e.code, site.domain, e.zone), code="cloudflare") from None
    return _page(request, site, 201)


def _editable(request, domain):
    site = get_site(request.user, domain)
    if not access.can_edit(request.user, site):
        raise BadInput("You can look at this site, but not change it.", code="read_only", status=403)
    return site


@api(("POST", "DELETE"))
def log_file(request, domain):
    site = _editable(request, domain)
    if request.method == "DELETE":
        engine.forget_logs(site)
        return _page(request, site)
    if too_many("bots-log", request.user.pk, 30, 3600):
        raise BadInput("You have sent many files. Wait an hour, then send the next.", code="too_many", status=429)
    size = request.META.get("CONTENT_LENGTH") or ""
    if not size.isdigit() or int(size) > logs.MOST_SENT:
        raise BadInput(f"Send a file of up to {logs.MOST_SENT // 1024 // 1024} MB. A .gz file is much smaller.", code="too_large", status=413)
    if (request.content_type or "").split(";")[0] != "application/octet-stream":
        raise BadInput("Send the file itself.")
    try:
        # never written down
        row = engine.count_log(site, request.read)
    except logs.LogError as e:
        raise BadInput(str(e), code="log") from None
    return _page(request, site, 201, counted={"lines": row.lines, "visits": row.visits, "skipped": row.skipped, "old": row.old, "hidden": row.hidden,
                                              "first": _iso(row.first_at), "last": _iso(row.last_at)})


urlpatterns = [
    path("s/<str:domain>/bots/", bots, name="bots"),
    path("s/<str:domain>/bots/cloudflare/", connection, name="bots_cloudflare"),
    # nginx lets larger files in here
    path("bot-logs/<str:domain>/", log_file, name="bots_log"),
]
