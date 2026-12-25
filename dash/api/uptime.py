from django.http import JsonResponse
from django.urls import path
from django.utils import timezone

from accounts.ratelimit import too_many
from tracker import access
from tracker.api.common import BadInput, api, body, get_site
from tracker.models import EmailPref
from tracker.notify import mail
from tracker.notify.api import save_prefs
from uptime import engine, mails
from uptime.models import Watch, WatchEvent, WatchPerson

SHOWN = 10


def _iso(value):
    return value.isoformat() if value else None


def _answer(request, site):
    user, now = request.user, timezone.now()
    w = Watch.objects.filter(site=site).first() or Watch(site=site)
    person = WatchPerson.objects.filter(user=user, site=site).first()
    outages = WatchEvent.objects.filter(site=site, kind=WatchEvent.DOWN)
    return JsonResponse({
        "ok": True, "on": w.on, "can_edit": access.can_edit(user, site), "emails": bool(person and person.emails),
        "email": {"ready": mail.configured(), "address": user.email, "none": not mails.allowed(user)},
        "state": w.state, "since": _iso(w.since), "checked": _iso(w.checked) if w.on else None, "failed": _iso(w.failed), "reason": w.reason,
        "answered": _iso(w.answered) if w.on else None, "pace": engine.pace(w, now),
        "late": bool(w.on and w.checked and now - w.checked > engine.LATE), "tally": engine.tally(site, now) if w.on else None,
        "certificate": {"end": _iso(w.cert_end), "by": w.cert_from, "note": w.cert_note, "checked": _iso(w.cert_checked),
                        "days": engine.cert_days(w.cert_end, now) if w.cert_end else None},
        "domain": {"name": w.domain or site.domain, "end": _iso(w.domain_end), "note": w.domain_note, "checked": _iso(w.domain_checked),
                   "days": (w.domain_end - now.date()).days if w.domain_end else None},
        "outages": {"total": outages.count(), "rows": [
            {"start": _iso(e.start), "end": _iso(e.end), "reason": e.reason, "lasted": mails.lasted(e.start, e.end or now)}
            for e in outages[:SHOWN]]},
    })


def _emails(request, site, on):
    user = request.user
    if on and not mails.allowed(user):
        data = {"site_checks": True}
        if EmailPref.objects.filter(user=user, mode="none").exists():
            # the rest stays off
            data.update(mode="custom", page_changes=False, tasks=False, **dict.fromkeys(EmailPref.KINDS, False))
        save_prefs(request, user, data)
    WatchPerson.objects.update_or_create(user=user, site=site, defaults={"emails": on})


@api(("GET", "PUT"))
def uptime(request, domain):
    site, user = get_site(request.user, domain), request.user
    if request.method == "PUT":
        data = body(request)
        for key in ("on", "emails"):
            if key in data and not isinstance(data[key], bool):
                raise BadInput(f"{key} must be true or false.")
        if "on" in data:
            if not access.can_edit(user, site):
                raise BadInput("You can look at this site, but not change it.", code="read_only", status=403)
            if data["on"] and too_many("uptime-on", user.pk, 30, 3600):
                raise BadInput("You have done this many times. Try again in an hour.", code="too_many", status=429)
            engine.switch(site, data["on"], user)
        if "emails" in data:
            _emails(request, site, data["emails"])
    return _answer(request, site)


urlpatterns = [path("s/<str:domain>/uptime/", uptime, name="uptime")]
