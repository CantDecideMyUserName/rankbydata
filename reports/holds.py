from datetime import UTC, datetime, time, timedelta

from django.urls import reverse
from django.utils import timezone

from tracker import setup_status
from tracker.notify import mail, render

from . import words as W
from .models import ReportHold

# days to answer, then never sent
DAYS_OPEN, REMIND, TRIES = 5, timedelta(days=2), 8
WAITING, SEND, SKIP = ReportHold.WAITING, ReportHold.SEND, ReportHold.SKIP


def _day(at):
    return at.astimezone(UTC).date()


def last_day(hold):
    return _day(hold.created) + timedelta(days=DAYS_OPEN)


def waiting(schedule, now=None):
    # newest still open for an answer
    first = datetime.combine(_day(now or timezone.now()) - timedelta(days=DAYS_OPEN), time.min, UTC)
    return schedule.holds.filter(state=WAITING, created__gte=first).order_by("-period").first()


def dates_of(hold):
    return hold.start, hold.end, hold.before, hold.before_end


def _message(hold, reminder):
    schedule, site = hold.schedule, hold.schedule.site
    base = setup_status.base_url()
    emails = list(schedule.readers.filter(stopped_at=None).order_by("email").values_list("email", flat=True))
    dates = W.span({"start": hold.start.isoformat(), "end": hold.end.isoformat()}, True)
    subject = f"{'Still waiting for your OK' if reminder else 'Ready for your OK'}: {site.name}, {dates}"
    page = base + reverse("dash:settings_sharing", args=[site.domain]) + f"?tab=emails&r={schedule.pk}"
    return {"subject": subject, **render.render("report_ready", {
        "subject": subject, "reminder": reminder, "name": site.name, "dates": dates, "first": emails[:1],
        "more": len(emails) - 1, "until": W.day(last_day(hold)), "page": page})}


def tell(hold, now, connection=None):
    # the email, later one reminder
    step = "asked_at" if hold.asked_at is None else "reminded_at"
    if step == "reminded_at" and (hold.reminded_at or now - hold.asked_at < REMIND):
        return ""
    if hold.tries >= TRIES or hold.tried_at and now - hold.tried_at < timedelta(minutes=55) * min(hold.tries, 6):
        return ""
    row = ReportHold.objects.filter(pk=hold.pk)
    # one process wins
    if connection is None and not row.filter(state=WAITING, **{step: None}).update(**{step: now}):
        return ""
    said = _message(hold, step == "reminded_at")
    to = [hold.schedule.created_by.email]
    sent = mail.send(to, said["subject"], said["text"], said["html"], connection=connection)
    if connection is None:
        row.update(**({"tries": 0, "tried_at": None} if sent["sent"] else
                      {step: None, "tries": hold.tries + 1, "tried_at": now}))
    if not sent["sent"]:
        return "waits for an OK, email not sent"
    done = "sent" if connection is None else "shown"
    return f"waits for an OK, {'reminder' if step == 'reminded_at' else 'email'} {done}"


def closed(schedule, now=None):
    # the newest that never went out
    hold = schedule.holds.order_by("-period").first()
    if hold is None or hold.state == SEND:
        return None
    if hold.state == WAITING and last_day(hold) >= _day(now or timezone.now()):
        return None
    return hold
