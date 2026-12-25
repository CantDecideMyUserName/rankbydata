import logging
from datetime import UTC, date, timedelta

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import QueryDict
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accounts.ratelimit import too_many, used
from tracker import setup_status
from tracker.access import owner_of, sites_for
from tracker.analytics.dates import add_months, last_full_day, month_end
from tracker.models import ShareLink
from tracker.connections import service
from tracker.notify import mail
from tracker.share import links, options

from . import content, holds, letters
from .common import LINKS
from .models import ReportDelivery, ReportHold, ReportReader, ReportSchedule

log = logging.getLogger(__name__)
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
RANGES = (("7d", "Last 7 days"), ("lw", "Last week, Monday to Sunday"), ("28d", "Last 28 days"), ("lm", "Last month"),
          ("3m", "Last 3 months"), ("lq", "Last quarter"), ("12m", "Last 12 months"))
COMPARES = (("prev", "The period before"), ("yoy", "The same days a year before"), ("off", "Nothing"))
WHOLE = ("lw", "lm", "lq")
READERS_MOST, SCHEDULES_MOST, MESSAGE_MOST, SUBJECT_MOST = 20, 20, 600, 120
# late Google numbers, then give up
WAIT = timedelta(days=5)
STALE = timedelta(days=7)
TRIES = 8
LINK_DAYS = 100
KEEP = timedelta(days=400)
SALT = "reports.mail"
FAILED = "failed"
# mails for one site owner
A_DAY, DAY, FULL = 60, 86400, "daily limit"


def today(now=None):
    # the same day on every server
    return (now or timezone.now()).astimezone(UTC).date()


def _in_month(first, day):
    # the 31st is the last day
    return first.replace(day=min(day, month_end(first).day))


def due(every, day, on):
    # last chosen day, today counts
    if every == ReportSchedule.WEEKLY:
        return on - timedelta(days=(on.weekday() - day) % 7)
    this = on.replace(day=1)
    found = _in_month(this, day)
    return found if found <= on else _in_month(add_months(this, -1), day)


def period_of(every, day):
    return day - timedelta(days=day.weekday()) if every == ReportSchedule.WEEKLY else day.replace(day=1)


def next_day(schedule, on=None):
    on = on or today()
    first = max(on, schedule.since.astimezone(UTC).date())
    used = {p for rows in (schedule.deliveries, schedule.holds)
            for p in rows.filter(period__gte=first - timedelta(days=40)).values_list("period", flat=True)}
    for n in range(75):
        day = first + timedelta(days=n)
        if due(schedule.every, schedule.day, day) == day and period_of(schedule.every, day) not in used:
            return day
    return None


def wanted_end(range_id, day):
    # last day a finished period needs
    return {
        "lw": day - timedelta(days=day.weekday() + 1), "lm": day.replace(day=1) - timedelta(days=1),
        "lq": date(day.year, 3 * ((day.month - 1) // 3) + 1, 1) - timedelta(days=1)}[range_id]


def allowed(schedule):
    user = schedule.created_by
    return bool(user.is_active and sites_for(user).filter(pk=schedule.site_id, active=True).exists())


def link_of(schedule, dates=None):
    params = schedule.params
    if dates:
        q = QueryDict(params, mutable=True)
        for key in ("range", "start", "end", "cmp", "cstart", "cend"):
            q.pop(key, None)
        start, end, before, before_end = dates
        q.update({"range": "custom", "start": start.isoformat(), "end": end.isoformat()})
        q.update({"cmp": "custom", "cstart": before.isoformat(), "cend": before_end.isoformat()} if before
                 else {"cmp": "off"})
        params = q.urlencode()
    return ShareLink(site=schedule.site, params=params, created_by=schedule.created_by, prefix="mail")


def _sign(delivery):
    return salted_hmac(SALT, f"{delivery.pk}:{delivery.schedule.secret}", algorithm="sha256").hexdigest()[:32]


def token_of(delivery):
    return f"mail-{delivery.pk}-{_sign(delivery)}"


def dates_of(row):
    return row.start, row.end, row.before, row.before_end


def _limits(site):
    owner = owner_of(site)
    return (("report-mails", owner.pk if owner else "server", A_DAY),
            ("report-mails-all", "all", settings.REPORT_MAILS_A_DAY))


def full(site):
    return any(used(scope, who, DAY) >= most for scope, who, most in _limits(site))


def count(site):
    for scope, who, most in _limits(site):
        too_many(scope, who, most, DAY)


def test_token(user, site, params):
    return "test-" + signing.dumps({"u": user.pk, "s": site.pk, "p": params}, salt=SALT, compress=True)


def _test_link(token):
    from django.contrib.auth import get_user_model

    try:
        data = signing.loads(token, salt=SALT, max_age=timedelta(days=7))
    except signing.BadSignature:
        return None
    user = get_user_model().objects.filter(pk=data["u"], is_active=True).first()
    site = sites_for(user).filter(pk=data["s"], active=True).first() if user else None
    return ShareLink(site=site, params=data["p"], created_by=user, prefix="test") if site else None


def _reads(row):
    # still gets this report
    return (row.schedule.on and not row.reader.stopped_at
            and row.schedule.readers.filter(pk=row.reader_id).exists())


def find(token):
    # the link inside an email
    kind, _, rest = (token or "").partition("-")
    if kind == "test":
        return _test_link(rest)
    pk, _, sign = rest.partition("-")
    if kind != "mail" or not (pk.isdecimal() and len(pk) < 19):
        return None
    row = (ReportDelivery.objects.filter(pk=pk, created__gte=timezone.now() - timedelta(days=LINK_DAYS))
           .select_related("schedule__site", "schedule__created_by", "reader").first())
    if row is None or not constant_time_compare(sign, _sign(row)) or not (_reads(row) and allowed(row.schedule)):
        return None
    return link_of(row.schedule, dates_of(row))


def clean_emails(raw):
    if not isinstance(raw, list) or not all(isinstance(e, str) for e in raw):
        raise ValueError("emails must be a list.")
    out = []
    for email in (e.strip().lower() for e in raw):
        if not email:
            continue
        try:
            validate_email(email)
        except ValidationError:
            raise ValueError(f"{email[:80]} is not an email address.") from None
        if email not in out:
            out.append(email)
    if len(out) > READERS_MOST:
        raise ValueError(f"Up to {READERS_MOST} people for each report.")
    return out


def _text(data, key, most, label, lines=False):
    value = data.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    value = "\n".join(" ".join(p.split()) for p in value.strip().splitlines()) if lines else " ".join(value.split())
    if len(value) > most:
        raise ValueError(f"{label} can be up to {most} letters.")
    return value


def clean(data):
    # every field, from the form
    every, day = data.get("every", "weekly"), data.get("day", 0)
    if every not in (ReportSchedule.WEEKLY, ReportSchedule.MONTHLY):
        raise ValueError("Pick weekly or monthly.")
    first, last = (0, 6) if every == ReportSchedule.WEEKLY else (1, 31)
    if type(day) is not int or not first <= day <= last:
        raise ValueError("Pick a day.")
    rng, cmp = data.get("range", "28d"), data.get("cmp", "prev")
    if rng not in dict(RANGES):
        raise ValueError("Pick the dates of the report.")
    if cmp not in dict(COMPARES):
        raise ValueError("Pick what to compare with.")
    for key in ("attach", "on", "ask"):
        if not isinstance(data.get(key, True), bool):
            raise ValueError(f"{key} must be true or false.")
    subject = _text(data, "subject", SUBJECT_MOST, "The subject")
    if LINKS.search(subject):
        raise ValueError("Use a subject without a web address or email in it.")
    params = options.join(f"range={rng}&cmp={cmp}", options.clean(data.get("options", {})))
    return {"every": every, "day": day, "params": params, "attach": data.get("attach", True), "on": data.get("on", True),
            "ask": data.get("ask", False), "subject": subject,
            "message": _text(data, "message", MESSAGE_MOST, "Your message", lines=True)}


def clean_note(data):
    return _text(data, "note", MESSAGE_MOST, "Your note", lines=True)


def _tidy(site):
    # nobody's address without a report
    ReportReader.objects.filter(site=site, schedules=None, stopped_at=None).delete()


def save(schedule, values, emails):
    fresh = schedule.pk is None or any(getattr(schedule, k) != values[k] for k in ("every", "day"))
    if fresh or values["on"] and not schedule.on:
        # no report for days gone by
        schedule.since = timezone.now()
        schedule.waiting = ""
    for key, value in values.items():
        setattr(schedule, key, value)
    with transaction.atomic():
        schedule.save()
        readers = [ReportReader.objects.get_or_create(site=schedule.site, email=e)[0] for e in emails]
        schedule.readers.set(readers)
        _tidy(schedule.site)
    return schedule


def drop(schedule):
    site = schedule.site
    with transaction.atomic():
        schedule.delete()
        _tidy(site)


def take_off(emails, sites):
    # off every report there
    rows = ReportReader.objects.filter(site__in=sites, email__in=emails)
    ReportSchedule.readers.through.objects.filter(reportreader__in=rows).delete()
    # an unsubscribe is kept
    rows.filter(stopped_at=None).delete()


def state_of(row):
    if row.sent_at:
        return "sent"
    if row.claimed_at:
        return "unsure" if timezone.now() - row.claimed_at > timedelta(minutes=10) else "sending"
    if row.reader.stopped_at:
        return "stopped"
    if row.note == FULL:
        return "skipped" if _over(row) else "full"
    return "failed" if _over(row) else "retry" if row.tries else "waiting"


def _over(row, now=None):
    return row.tries >= TRIES or (now or timezone.now()) - row.created > WAIT


def _held(schedule, hold, edit):
    out = {"period": hold.period.isoformat(), "start": hold.start.isoformat(), "end": hold.end.isoformat(),
           "until": holds.last_day(hold).isoformat(), "people": schedule.readers.filter(stopped_at=None).count()}
    if edit:
        params = link_of(schedule, holds.dates_of(hold)).params
        out["open"] = links.url_for(test_token(schedule.created_by, schedule.site, params), "")
    return out


def as_json(schedule, edit):
    view, chosen = options.split(schedule.params)
    readers = list(schedule.readers.order_by("email"))
    rows = list(schedule.deliveries.select_related("reader").order_by("-period", "reader__email")[:60])
    last = [r for r in rows if r.period == rows[0].period] if rows else []
    when = next_day(schedule) if schedule.on else None
    held, closed = holds.waiting(schedule), holds.closed(schedule)
    if closed and rows and closed.period <= rows[0].period:
        closed = None
    return {"id": schedule.pk, "every": schedule.every, "day": schedule.day, "range": view.get("range", "28d"),
            "cmp": view.get("cmp", "prev"), "options": options.options_json(chosen), "subject": schedule.subject,
            "message": schedule.message, "attach": schedule.attach, "on": schedule.on, "ask": schedule.ask,
            "edit": edit, "held": _held(schedule, held, edit) if held else None,
            "closed": {"start": closed.start.isoformat(), "end": closed.end.isoformat(),
                       "state": "skipped" if closed.state == holds.SKIP else "no_answer"} if closed else None,
            "people": len(readers), "emails": [r.email for r in readers] if edit else [],
            "stopped": [r.email for r in readers if r.stopped_at] if edit else [],
            "next": when.isoformat() if when else None, "waiting": schedule.waiting,
            "last": {"start": last[0].start.isoformat(), "end": last[0].end.isoformat(), "rows": [
                {"email": r.reader.email if edit else "", "state": state_of(r),
                 "at": r.sent_at.isoformat() if r.sent_at else None} for r in last]} if last else None}


def _ready(schedule, day):
    # (report, "") or why it waits
    range_id = options.split(schedule.params)[0].get("range", "28d")
    through = last_full_day(schedule.site)
    if through is None:
        return None, "no_data"
    if through < (wanted_end(range_id, day) if range_id in WHOLE else day - STALE):
        return None, "late"
    report = content.build(link_of(schedule))
    return (report, "") if report.has_data else (None, "no_data")


def _dates(report):
    c = report.compare if report.had else None
    return {"start": report.range["start"], "end": report.range["end"], "before": c and c["start"],
            "before_end": c and c["end"]}


def _plan(schedule, period, dates):
    # who gets this one, decided once
    readers = list(schedule.readers.filter(stopped_at=None))
    with transaction.atomic():
        ReportSchedule.objects.select_for_update().get(pk=schedule.pk)
        if not schedule.deliveries.filter(period=period).exists():
            ReportDelivery.objects.bulk_create([ReportDelivery(
                schedule=schedule, reader=r, period=period, **dates) for r in readers], ignore_conflicts=True)


def _open(schedule, now):
    rows = schedule.deliveries.filter(
        sent_at=None, claimed_at=None, reader__stopped_at=None, reader__schedules=schedule, tries__lt=TRIES,
        created__gte=now - WAIT).select_related("reader").order_by("period", "pk")
    return [r for r in rows if not _over(r, now) and (
        not r.tried_at or now - r.tried_at >= timedelta(minutes=55) * min(r.tries, 6))]


def _claim(row):
    # one process wins
    return ReportDelivery.objects.filter(pk=row.pk, sent_at=None, claimed_at=None).update(claimed_at=timezone.now())


def _deliver(schedule, rows, connection=None):
    hold = schedule.holds.filter(period=rows[0].period).first()
    letter = letters.Letter.of(schedule, link_of(schedule, dates_of(rows[0])), hold.note if hold else "")
    sent = failed = late = 0
    for row in rows:
        row.schedule = schedule
        if connection is None and full(schedule.site):
            # stays open for tomorrow
            late += ReportDelivery.objects.filter(pk=row.pk, sent_at=None, claimed_at=None).update(note=FULL)
            continue
        if connection is None and not _claim(row):
            continue
        try:
            answer = letter.send(row.reader.email, token_of(row), row.reader.secret, connection=connection)
        except Exception as e:
            log.exception("report email %s could not be written", row.pk)
            answer = {"sent": False, "note": f"{FAILED}: {type(e).__name__}"}
        sent, failed = sent + bool(answer["sent"]), failed + (not answer["sent"])
        if connection is not None:
            continue
        if answer["sent"]:
            count(schedule.site)
        values = ({"sent_at": timezone.now(), "note": ""} if answer["sent"] else
                  {"claimed_at": None, "note": answer["note"][:200]})
        ReportDelivery.objects.filter(pk=row.pk).update(tries=row.tries + 1, tried_at=timezone.now(), **values)
    return sent, failed, late


def _begin(schedule, now):
    # makes this period's report, once
    day = due(schedule.every, schedule.day, today(now))
    period = period_of(schedule.every, day)
    if day < schedule.since.astimezone(UTC).date() or today(now) - day > WAIT:
        return None
    if schedule.deliveries.filter(period=period).exists() or schedule.holds.filter(period=period).exists():
        return None
    if not schedule.readers.filter(stopped_at=None).exists():
        return "nobody to send to"
    report, why = _ready(schedule, day)
    if schedule.waiting != why:
        ReportSchedule.objects.filter(pk=schedule.pk).update(waiting=why)
    if why:
        return {"late": "waiting for numbers from Google", "no_data": "no data yet"}[why]
    if schedule.ask:
        ReportHold.objects.get_or_create(schedule=schedule, period=period, defaults=_dates(report))
    else:
        _plan(schedule, period, _dates(report))
    return None


def _one(schedule, now, connection):
    said = [_begin(schedule, now)]
    hold = holds.waiting(schedule, now)
    if hold:
        hold.schedule = schedule
        said.append(holds.tell(hold, now, connection))
    rows = _open(schedule, now)
    for period in sorted({r.period for r in rows}):
        sent, failed, late = _deliver(schedule, [r for r in rows if r.period == period], connection)
        said.append(f"{sent} {'sent' if connection is None else 'shown'}" + (f", {failed} not sent" if failed else "")
                    + (f", {late} over the daily limit" if late else ""))
    return "; ".join(s for s in said if s)


def answer(hold, send, note=""):
    # the first answer counts
    with transaction.atomic():
        won = ReportHold.objects.filter(pk=hold.pk, state=holds.WAITING).update(
            state=holds.SEND if send else holds.SKIP, note=note, answered_at=timezone.now())
        if won and send:
            _plan(hold.schedule, hold.period, dict(zip(("start", "end", "before", "before_end"), holds.dates_of(hold))))
    if won and send:
        try:
            service.spawn(["send_reports", "--site", hold.schedule.site.domain])
        except OSError:
            # the hourly run sends it
            log.exception("could not start send_reports")
    return bool(won)


def run(site=None, now=None, connection=None):
    now, lines = now or timezone.now(), []
    if connection is None and not mail.configured():
        return [mail.NOT_CONFIGURED]
    if connection is None and not setup_status.base_url():
        return ["SITE_URL is not set, so links would not open. Nothing sent."]
    found = ReportSchedule.objects.filter(on=True, site__active=True).select_related(
        "site__google_conn__owner", "site__bing_conn__owner", "created_by").order_by("site__domain", "pk")
    if site is not None:
        found = found.filter(site=site)
    for schedule in found:
        if not allowed(schedule):
            continue
        try:
            said = _one(schedule, now, connection)
        except Exception as e:
            log.exception("report %s failed", schedule.pk)
            said = f"failed, {type(e).__name__}"
        if said:
            lines.append(f"{schedule.site.domain}, report {schedule.pk}: {said}")
    if connection is None:
        for old in (ReportDelivery, ReportHold):
            old.objects.filter(created__lt=now - KEEP).delete()
    return lines or ["No report is due."]


def of_site(site):
    return ReportSchedule.objects.filter(site=site).select_related("site", "created_by").order_by("pk")


def reader_of(secret):
    if not 20 <= len(secret or "") <= 40:
        return None
    return ReportReader.objects.filter(secret=secret, site__active=True).select_related("site").first()
