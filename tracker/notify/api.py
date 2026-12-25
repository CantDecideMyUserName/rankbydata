from datetime import timedelta
from math import ceil

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.utils import timezone

from accounts.ratelimit import too_many

from .. import setup_status
from ..api.common import BadInput, api, body, error, get_site
from ..api.views import number
from ..access import is_admin, sites_for
from ..models import AlertEvent, AlertSetting, EmailPref
from teams import address, tasks
from uptime import mails as site_checks

from . import alerts, mail, page_alerts, weekly
from .models import AlertRule, PageAlert, PageAlertSetting
from .render import brand, fmt_day, footer, render

PER = 25
PREVIEW_KINDS = ("weekly_indexing", "drop_alerts", "page_changes", "site_checks", "tasks")
MODES = ("all", "custom", "none")
LIMIT_MESSAGES = {
    "drop_pct": "Pick a drop between 5% and 95%.",
    "min_clicks": "Pick a minimum between 1 and 100,000 clicks.",
    "position_drop": "Pick a position drop between 1 and 50.",
    "min_impressions": "Pick a minimum between 1 and 1,000,000 impressions.",
}
TEST_SUBJECT = "Rank by Data test email"


def clean_setting(data):
    out = {}
    for key in alerts.FLAGS:
        if key in data:
            if not isinstance(data[key], bool):
                raise BadInput(f"{key} must be true or false.", extra={"field": key})
            out[key] = data[key]
    for key, (lo, hi) in alerts.LIMITS.items():
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, str) and value.strip().isdigit():
            value = int(value.strip())
        elif isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise BadInput(LIMIT_MESSAGES[key], extra={"field": key})
        out[key] = value
    return out


def settings_payload(setting, user):
    return {"ok": True, "setting": alerts.setting_json(setting), "email": setup_status.email(user)}


@api(("GET", "PUT"))
def alert_settings(request, domain):
    site = get_site(request.user, domain)
    setting = AlertSetting.objects.filter(user=request.user, site=site).first()
    if request.method == "PUT":
        setting = alerts.save_setting(request.user, site, clean_setting(body(request)))
    return JsonResponse(settings_payload(setting, request.user))


def events_page(user, site, page=1):
    qs = AlertEvent.objects.filter(user=user, site=site).select_related("site").order_by("-window_end", "id")
    total = qs.count()
    pages = max(1, ceil(total / PER))
    page = min(max(1, page), pages)
    items = [alerts.event_json(e) for e in qs[(page - 1) * PER:page * PER]]
    return {"ok": True, "pagination": {"page": page, "per": PER, "pages": pages, "total": total}, "items": items}


@api(("GET",))
def alert_events(request, domain):
    site = get_site(request.user, domain)
    return JsonResponse(events_page(request.user, site, number(request.GET, "page", 1, 1, 10 ** 6)))


@api(("POST",))
def alert_check(request, domain):
    site = get_site(request.user, domain)
    setting = AlertSetting.objects.filter(user=request.user, site=site).select_related("site", "user").first()
    if setting is None or not setting.enabled:
        raise BadInput("Turn alerts on first.")
    through = alerts.latest_date(site)
    fired = alerts.check_site(setting, through) if through else []
    return JsonResponse({"ok": True, "fired": [alerts.event_json(e) for e in fired],
                         "through": through.isoformat() if through else None})


def _user_json(user):
    return {"id": user.pk, "username": user.username, "email": user.email}


def _target(request):
    raw = (request.GET.get("user") or "").strip()
    if not raw or raw == str(request.user.pk):
        return request.user
    if not request.user.is_superuser:
        raise BadInput("Only admins can change another member's emails.", code="forbidden", status=403)
    user = get_user_model().objects.filter(pk=int(raw), is_active=True).first() if raw.isdigit() else None
    if user is None:
        raise BadInput("Member not found.", code="not_found", status=404)
    return user


def prefs_payload(viewer, user):
    pref = EmailPref.objects.filter(user=user).first() or EmailPref(user=user)
    out = {"ok": True, "user": _user_json(user), "mode": pref.mode, "weekly_indexing": pref.weekly_indexing,
           "drop_alerts": pref.drop_alerts, "page_changes": page_alerts.wanted(user),
           "site_checks": site_checks.wanted(user), "tasks": tasks.wanted(user),
           "email_confirmed": not address.waiting(user)}
    if viewer.is_superuser:
        out["users"] = [_user_json(u) for u in get_user_model().objects.filter(is_active=True).order_by("username")]
    return out


def _clean_email(value):
    if not isinstance(value, str):
        raise BadInput("Email must be text.", extra={"field": "email"})
    value = value.strip()
    if value:
        try:
            validate_email(value)
        except ValidationError:
            raise BadInput("That email address does not look right.", extra={"field": "email"}) from None
    if len(value) > 254:
        raise BadInput("That email address is too long.", extra={"field": "email"})
    return value


def save_prefs(request, user, data):
    pref = EmailPref.objects.filter(user=user).first() or EmailPref(user=user)
    if "mode" in data:
        if data["mode"] not in MODES:
            raise BadInput("Pick all, custom or none.", extra={"field": "mode"})
        pref.mode = data["mode"]
    for key in EmailPref.KINDS:
        if key in data:
            if not isinstance(data[key], bool):
                raise BadInput(f"{key} must be true or false.", extra={"field": key})
            setattr(pref, key, data[key])
    for key in ("page_changes", "site_checks", "tasks"):
        if key in data and not isinstance(data[key], bool):
            raise BadInput(f"{key} must be true or false.", extra={"field": key})
    if "email" in data:
        email = _clean_email(data["email"])
        if email != user.email:
            user.email = email
            user.save(update_fields=["email"])
            address.changed(request, user)
    pref.save()
    if "page_changes" in data:
        page_alerts.save_wanted(user, data["page_changes"])
    if "site_checks" in data:
        site_checks.save_wanted(user, data["site_checks"])
    if "tasks" in data:
        tasks.save_wanted(user, data["tasks"])


@api(("GET", "PUT"))
def email_prefs(request):
    user = _target(request)
    if request.method == "PUT":
        save_prefs(request, user, body(request))
    return JsonResponse(prefs_payload(request.user, user))


def _links(request, site=None):
    site = site or sites_for(request.user).filter(active=True).order_by("domain").first()
    return footer(setup_status.base_url(request), site.domain if site else "")


@api(("POST",))
def email_test(request):
    s = setup_status.email(request.user)
    if not s["ready"]:
        return error(503, "not_configured", s["title"], setup=s)
    if not request.user.email:
        return error(400, "no_address", "Add your email address first.")
    if too_many("email-test", request.user.pk, 5, 3600):
        return error(429, "rate_limited", "You sent 5 test emails in the last hour. Try again later.")
    site = sites_for(request.user).filter(domain=request.GET.get("site", ""), active=True).first()
    ctx = {"subject": TEST_SUBJECT, "address": request.user.email, **_links(request, site)}
    msg = render("test", ctx)
    sent = mail.send([request.user.email], TEST_SUBJECT, msg["text"], msg["html"])
    if not sent["sent"]:
        if not is_admin(request.user):
            return error(502, "send_failed", "Could not send. Try again later.")
        return error(502, "send_failed", "Could not send. Check the mail settings on the server.",
                     note=sent["note"])
    return JsonResponse({"ok": True, "sent": True, "to": request.user.email})


def _note(subject, message, links, preview=True):
    ctx = {"subject": subject, "message": message, "preview": preview, **links}
    return render_to_string("rt/email/note.html", {**brand(), **ctx})


def _html(content):
    return HttpResponse(content, content_type="text/html; charset=utf-8")


def _preview_weekly(request, site, base, links):
    monday = weekly.week_of(timezone.localdate())
    ds = weekly.digests(monday, sites=[site] if site else None)
    msg = weekly.build(request.user, monday, base=base, ds=ds, preview=True)
    if msg:
        return msg["html"]
    if site:
        text = (f"Index checks are off for {site.domain}, so it is not in the weekly report. "
                "Turn them on in Audit.")
    else:
        text = "No site has index checks on, so there is no weekly report to send."
    return _note("Weekly indexing report", text, links)


# not saved yet, still on screen
def _choices(request, known):
    flags = {"1": True, "0": False}
    return {k: flags.get(v, v) if isinstance(known[k], bool) else v for k, v in request.GET.items() if k in known}


def _preview_drops(request, site, base, links):
    since = timezone.now() - timedelta(days=alerts.QUIET_DAYS)
    qs = AlertEvent.objects.filter(user=request.user, fired_at__gte=since,
                                   site__in=sites_for(request.user)).select_related("site")
    if site:
        qs = qs.filter(site=site)
    events = list(qs)
    setting = (AlertSetting.objects.filter(user=request.user, site=site).select_related("site", "rule").first()
               or AlertSetting(user=request.user, site=site)) if site else None
    chosen = clean_setting(_choices(request, alerts.setting_json(setting))) if site else {}
    if site and (chosen or not events):
        least = chosen.pop("min_impressions", None)
        for key, value in chosen.items():
            setattr(setting, key, value)
        if least:
            setting.rule = AlertRule(setting=setting, min_impressions=least)
        events = alerts.evaluate(setting)
    msg = alerts.build_digest(request.user, events, base=base, preview=True)
    if msg:
        return msg["html"]
    where = site.domain if site else "your sites"
    through = alerts.latest_date(site) if site else None
    when = f" in the 7 days to {fmt_day(through, year=True)}" if through else ""
    return _note("No drops", f"Nothing dropped on {where}{when}, so no alert email would go out.", links)


def _preview_pages(request, site, base, links):
    past = (request.GET.get("id") or "").strip()
    if past:
        alert = (PageAlert.objects.filter(pk=int(past), user=request.user, site__in=sites_for(request.user))
                 .select_related("site", "run").first() if past.isdigit() else None)
        if alert is None or site and alert.site_id != site.pk:
            raise BadInput("Email not found.", code="not_found", status=404)
        msg = page_alerts.kept(alert, base=base)
        return msg["html"] if msg else _note(alert.title, "This email is no longer kept.", links, preview=False)
    settings = PageAlertSetting.objects.filter(user=request.user).select_related("site")
    if site:
        found = [settings.filter(site=site).first() or PageAlertSetting(user=request.user, site=site)]
        for key, value in page_alerts.clean(_choices(request, page_alerts.setting_json(None))).items():
            setattr(found[0], key, value)
    else:
        found = list(settings.filter(enabled=True, site__active=True, site__in=sites_for(request.user))
                     .order_by("site__domain"))
    for setting in found:
        msg = page_alerts.example(setting, base=base)
        if msg:
            return msg["html"]
    if not found:
        return _note("Page changes", "No site has page change emails on.", links)
    where = site.domain if site else "your sites"
    return _note("Page changes", f"No change on {where} fits what you picked, so there is no email to show yet.", links)


@api(("GET",))
def email_preview(request, kind):
    if kind not in PREVIEW_KINDS:
        return error(404, "not_found", "Unknown email.")
    domain = (request.GET.get("site") or "").strip()
    site = get_site(request.user, domain) if domain else None
    base = setup_status.base_url(request)
    links = _links(request, site)
    if kind == "weekly_indexing":
        return _html(_preview_weekly(request, site, base, links))
    if kind == "site_checks":
        return _html(site_checks.example(base, site)["html"])
    if kind == "tasks":
        return _html(tasks.example(request.user, base, site)["html"])
    if kind == "page_changes":
        return _html(_preview_pages(request, site, base, links))
    return _html(_preview_drops(request, site, base, links))
