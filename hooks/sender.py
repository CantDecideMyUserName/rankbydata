import logging
import os
import time
from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from tracker import access, crypto, parallel, setup_status
from tracker.connections import service
from tracker.models import EmailPref
from tracker.notify import mail
from tracker.notify.render import render

from . import formats, messages, reasons, telegram, wire
from .models import Channel, Delivery, Told

log = logging.getLogger(__name__)

WORKERS = 4
RUN_SECONDS = 600
# between messages to one place
PAUSE = 1.1
# groups take 20 a minute
PAUSE_TELEGRAM = 3.1
WAITS = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))
LONGEST = timedelta(hours=6)
OLD = timedelta(days=1)
DIED = timedelta(minutes=5)
OFF_FAILS, OFF_AFTER = 10, timedelta(days=1)
KEEP, REMEMBER = timedelta(days=60), timedelta(days=400)


def _finish(row, state, note="", status=None):
    row.state, row.note, row.status, row.done_at = state, note[:200], status, timezone.now()
    row.claimed_at = None
    row.save(update_fields=["state", "note", "status", "done_at", "claimed_at"])


# one process gets it
def _claim(row):
    now = timezone.now()
    got = Delivery.objects.filter(pk=row.pk, state=Delivery.WAITING, claimed_at=None, next_try__lte=now)
    if not got.update(claimed_at=now, tries=F("tries") + 1):
        return False
    row.refresh_from_db()
    return True


# access may have ended since
def _allowed(row):
    user, named = row.channel.user, list(row.sites.through.objects.filter(delivery=row).values_list("site", flat=True))
    if not user.is_active:
        return False
    if not named:
        return True
    found = [s for s in access.sites_for(user).filter(active=True, pk__in=named) if access.can_edit(user, s)]
    if row.channel.kind == Channel.WEBHOOK:
        return len(found) == len(named)
    domains = {s.domain for s in found}
    row.message["sites"] = [s for s in row.message["sites"] if s["domain"] in domains]
    return bool(row.message["sites"])


def _headers(row, payload):
    if row.channel.kind != Channel.WEBHOOK:
        return {}
    stamp = int(time.time())
    return {"webhook-id": row.uid, "webhook-timestamp": str(stamp),
            "webhook-signature": formats.signature(crypto.decrypt(row.channel.signing), row.uid, stamp, payload)}


def _address(channel):
    url = crypto.decrypt(channel.secret)
    # errors come back only this way
    return f"{url}{'&' if '?' in url else '?'}wait=true" if channel.kind == Channel.DISCORD else url


def _post(row):
    if row.channel.kind == Channel.TELEGRAM:
        return telegram.send(row.channel, formats.chat(row))
    payload = formats.body(row)
    return wire.post(_address(row.channel), payload, _headers(row, payload))


def _worked(channel):
    Channel.objects.filter(pk=channel.pk).update(fails=0, fail_since=None, last_ok=timezone.now())


def _tell(channel):
    pref = EmailPref.objects.filter(user=channel.user).first()
    if pref and pref.mode == "none":
        return
    base = setup_status.base_url()
    subject = f"{channel.name}: alerts to {channel.get_kind_display()} are switched off"
    ctx = {"subject": subject, "name": channel.name, "kind": channel.get_kind_display(), "why": channel.off_note,
           "href": messages.address("account_channels"), "base": base}
    msg = render("channel_off", ctx)
    mail.send([channel.user.email], subject, msg["text"], msg["html"])


def _switch_off(channel, why):
    off = Channel.objects.filter(pk=channel.pk, off_at=None).update(off_at=timezone.now(), off_note=why[:200])
    if not off:
        return
    channel.off_note = why[:200]
    Delivery.objects.filter(channel=channel, state=Delivery.WAITING, claimed_at=None).update(
        state=Delivery.SKIPPED, note="Switched off before it was sent", done_at=timezone.now())
    try:
        _tell(channel)
    except Exception:
        log.exception("could not email about channel %s", channel.pk)


def _failed(channel, why, gone):
    now = timezone.now()
    Channel.objects.filter(pk=channel.pk, fail_since=None).update(fail_since=now)
    Channel.objects.filter(pk=channel.pk).update(fails=F("fails") + 1)
    channel.refresh_from_db(fields=["fails", "fail_since"])
    if gone or (channel.fails >= OFF_FAILS and channel.fail_since and now - channel.fail_since >= OFF_AFTER):
        _switch_off(channel, why)


def _next(row, answer):
    if row.tries > len(WAITS):
        return None
    asked = answer.wait or (telegram.wait(answer) if row.channel.kind == Channel.TELEGRAM else 0)
    wait = max(WAITS[row.tries - 1], timedelta(seconds=min(asked, LONGEST.total_seconds())))
    after = timezone.now() + wait
    return after if after - row.created < OLD else None


def send(row, retry=True):
    channel, test = row.channel, not row.alert
    if not _allowed(row):
        _finish(row, Delivery.SKIPPED, "You can no longer open this site")
        return True
    try:
        answer = _post(row)
    except crypto.CryptoError:
        _finish(row, Delivery.FAILED, "The saved address cannot be read. Paste it again.")
        return False
    if answer.ok:
        _finish(row, Delivery.SENT, status=answer.status)
        _worked(channel)
        return True
    why, gone, again = reasons.read(channel.kind, answer)
    status = answer.status or None
    after = _next(row, answer) if again and retry and not gone else None
    if after:
        Delivery.objects.filter(pk=row.pk).update(claimed_at=None, next_try=after, note=why[:200], status=status)
    else:
        unclear = channel.kind != Channel.WEBHOOK and (answer.unsure or answer.status in reasons.UNCLEAR)
        _finish(row, Delivery.UNSURE if unclear else Delivery.FAILED, why, status)
    if not test:
        _failed(channel, why, gone)
    return False


def _due(channel_id):
    return (Delivery.objects.filter(channel=channel_id, channel__paused=False, channel__off_at=None,
                                    state=Delivery.WAITING, claimed_at=None, next_try__lte=timezone.now())
            .exclude(alert="").select_related("channel__user").order_by("next_try", "pk"))


def _drain(channel_id, until):
    sent = 0
    while time.monotonic() < until and (row := _due(channel_id).first()):
        if not _claim(row):
            continue
        # a broken place waits for the next run
        if not send(row):
            break
        sent += row.state == Delivery.SENT
        if _due(channel_id).exists():
            time.sleep(PAUSE_TELEGRAM if row.channel.kind == Channel.TELEGRAM else PAUSE)
    return sent


# a process died while sending
def _unstick(now):
    stuck = Delivery.objects.filter(state=Delivery.WAITING, claimed_at__lt=now - DIED)
    # receivers can spot a repeat by its id
    stuck.filter(channel__kind=Channel.WEBHOOK).exclude(alert="").update(claimed_at=None)
    stuck.update(state=Delivery.UNSURE, note="Stopped while sending", claimed_at=None, done_at=now)


def tidy(now):
    _unstick(now)
    Delivery.objects.filter(state=Delivery.WAITING, claimed_at=None, created__lt=now - OLD).update(
        state=Delivery.FAILED, done_at=now)
    Delivery.objects.filter(created__lt=now - KEEP).delete()
    Told.objects.filter(created__lt=now - REMEMBER).delete()


def run(seconds=RUN_SECONDS):
    fd = service.lock(f"channels-{service.db_tag()}")
    if fd is None:
        return None
    try:
        tidy(timezone.now())
        until = time.monotonic() + seconds
        due = (Delivery.objects.filter(state=Delivery.WAITING, claimed_at=None, next_try__lte=timezone.now(),
                                       channel__paused=False, channel__off_at=None)
               .exclude(alert="").order_by("channel__user", "channel").values_list("channel__user", "channel").distinct())
        done, _ = parallel.run(due, lambda pair: _drain(pair[1], until), parallel.most_workers(None, WORKERS),
                               group=lambda pair: pair[0], seconds=seconds)
        return sum(n or 0 for _, n, _ in done)
    finally:
        os.close(fd)
