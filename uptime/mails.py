import logging
from datetime import timedelta, timezone as tz

from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from hooks import outbox
from tracker import access, setup_status
from tracker.models import EmailPref, Site
from tracker.notify import mail
from tracker.notify.render import fmt_day, footer, plural, render

from .models import Watch, WatchEvent, WatchMail, WatchPerson, WatchPref

log = logging.getLogger(__name__)
PENDING = timedelta(days=1)
FAILED = "failed"


def wanted(user):
    row = WatchPref.objects.filter(user=user).first()
    return row is None or row.site_checks


def save_wanted(user, value):
    WatchPref.objects.update_or_create(user=user, defaults={"site_checks": value})


def allowed(user):
    pref = EmailPref.objects.filter(user=user).first() or EmailPref(user=user)
    return pref.mode == "all" or pref.mode != "none" and wanted(user)


def lasted(start, end):
    minutes = max(1, round((end - start).total_seconds() / 60))
    hours, rest = divmod(minutes, 60)
    if hours < 2:
        return plural(minutes, "minute")
    if hours < 12 and rest:
        return f"{hours} hours {plural(rest, 'minute')}"
    hours = round(minutes / 60)
    return plural(hours, "hour") if hours < 48 else plural(round(hours / 24), "day")


def clock(at):
    at = at.astimezone(tz.utc)
    return f"{at:%H:%M} UTC on {fmt_day(at)}"


def _when(days):
    return "today" if days < 1 else "tomorrow" if days == 1 else f"in {days} days"


def _went_down(e):
    seen = e.site.watch.answered
    if seen is None:
        return "It has not answered since the check was turned on."
    return f"The last good answer was at {clock(seen)}. The site is opened every 4 hours, so it may have gone down any time after that."


def title(e, part, now):
    if e.kind == WatchEvent.DOWN:
        return f"{e.site.domain} is {'back' if part == WatchMail.END else 'down'}"
    days = (e.expires - now.date()).days
    name = f"The certificate of {e.site.domain}" if e.kind == WatchEvent.CERT else f"The domain {e.site.watch.domain or e.site.domain}"
    return f"{name} has run out" if days < 0 else f"{name} runs out {_when(days)}"


def _lines(e, part, now):
    if e.kind == WatchEvent.DOWN and part == WatchMail.END:
        return [f"It answered again at {clock(e.end)}, {lasted(e.start, e.end)} after the first bad check.",
                f"What was wrong: {e.reason}."]
    if e.kind == WatchEvent.DOWN:
        return [f"{e.reason}.", f"The first bad check was at {clock(e.start)}, and the next one was bad too.", _went_down(e),
                "It is now opened every 15 minutes, after the first day every hour. You get one more email when it answers again."]
    day, over = fmt_day(e.expires, year=True), e.expires < now.date()
    if e.kind == WatchEvent.CERT:
        return [f"The last day is {day}. After that, browsers show a warning instead of the site.",
                "Most hosts renew it by themselves, well before that day. This one is not renewed yet, so ask your host."]
    return [f"The date at the registry {'was' if over else 'is'} {day}. Without a renewal the site and its email stop working, and somebody else can buy the domain.",
            "Renew it where you bought it. If it renews by itself, check that the bank card on that account still works."]


def message(event, part, now, base="", preview=False):
    site, subject = event.site, title(event, part, now)
    ctx = {"subject": subject, "lines": _lines(event, part, now), "domain": site.domain, "preview": preview,
           "href": base + reverse("dash:alerts", args=[site.domain]) if base else "", **footer(base, site.domain)}
    return {"subject": subject, **render("site_watch", ctx)}


def example(base="", site=None):
    now = timezone.now()
    site = Site(domain=site.domain if site else "example.com")
    site.watch = Watch(site=site, answered=now - timedelta(hours=4, minutes=4))
    event = WatchEvent(site=site, kind=WatchEvent.DOWN, start=now - timedelta(minutes=4), reason="Server error 502")
    return message(event, WatchMail.START, now, base, preview=True)


def _part(event):
    return WatchMail.END if event.kind == WatchEvent.DOWN and event.end else WatchMail.START


def _recent(now):
    # nothing older than the switch
    events = (WatchEvent.objects.filter(site__watch__on=True, site__active=True, site__trashed_at=None, start__gte=F("site__watch__since"))
              .select_related("site__watch", "site__google_conn__owner", "site__bing_conn__owner"))
    return list((events.filter(start__gte=now - PENDING) | events.filter(kind=WatchEvent.DOWN, end__gte=now - PENDING)).order_by("start", "id"))


def _due(events):
    for event in events:
        for person in WatchPerson.objects.filter(site=event.site, emails=True, user__is_active=True).select_related("user").order_by("pk"):
            if access.can_access(person.user, event.site):
                yield event, person.user, _part(event)


def deliver(now=None):
    now, lines = now or timezone.now(), []
    configured, base, events = mail.configured(), setup_status.base_url(), _recent(now)
    outbox.site_checks([(e, _part(e)) for e in events], now)
    for event, user, part in _due(events):
        # no good news alone
        if part == WatchMail.END and not WatchMail.objects.filter(event=event, user=user, part=WatchMail.START, sent__isnull=False).exists():
            continue
        row, _ = WatchMail.objects.get_or_create(event=event, user=user, part=part, defaults={"site": event.site})
        if row.sent or row.claimed or row.note and not row.note.startswith(FAILED):
            continue
        note = "not_configured" if not configured else "opted_out" if not allowed(user) else "" if user.email else "no_address"
        if not note:
            note = _send(row, event, user, part, now, base)
            if note is None:
                continue
        WatchMail.objects.filter(pk=row.pk).update(note=note[:200], claimed=None, sent=None if note else timezone.now())
        lines.append(f"{event.site.domain} ({user.username}): {note or 'emailed'}")
    return lines


def _send(row, event, user, part, now, base):
    # two processes, one email
    if not WatchMail.objects.filter(pk=row.pk, claimed=None, sent=None).update(claimed=timezone.now()):
        return None
    try:
        msg = message(event, part, now, base)
        got = mail.send([user.email], msg["subject"], msg["text"], msg["html"])
    except Exception as e:  # noqa: BLE001
        log.exception("watch email %s could not be written", row.pk)
        return f"{FAILED}: {type(e).__name__}"
    return "" if got["sent"] else got["note"] or FAILED
