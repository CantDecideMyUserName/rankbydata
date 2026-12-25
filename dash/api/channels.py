from datetime import timedelta

from django.http import JsonResponse
from django.urls import path
from django.utils import timezone

from accounts.ratelimit import too_many
from hooks import addresses, messages, outbox, sender, telegram
from hooks.models import Channel, Delivery
from tracker import crypto
from tracker.access import can_edit, sites_for
from tracker.api.common import BadInput, api, body
from tracker.models import AlertSetting, IndexSetting
from tracker.notify.models import PageAlertSetting
from uptime.models import Watch

MOST = 30
LAST = 30
TESTS = 20
LOOKS = 60
ALERTS = [a for a, _ in Channel.ALERTS]


def item_json(c, mine):
    return {"id": c.pk, "kind": c.kind, "name": c.name, "hint": c.hint, "alerts": [a for a in ALERTS if a in c.alerts],
            "limited": c.limited, "sites": sorted(s.domain for s in c.sites.all() if s.pk in mine),
            "paused": c.paused, "off": c.off_at, "off_note": c.off_note, "last_ok": c.last_ok, "created": c.created}


def delivery_json(d):
    return {"id": d.uid, "channel": d.channel_id, "alert": d.alert, "title": d.title, "state": d.state, "says": d.get_state_display(),
            "why": d.note, "status": d.status, "tries": d.tries, "created": d.created, "done": d.done_at,
            "next": d.next_try if d.state == Delivery.WAITING and d.tries else None}


def _get(user, pk):
    channel = Channel.objects.filter(user=user, pk=pk).select_related("user").first()
    if channel is None:
        raise BadInput("Not found.", code="not_found", status=404)
    return channel


def _name(data):
    name = data.get("name")
    name = " ".join(name.split()) if isinstance(name, str) else ""
    if not name or len(name) > 80 or not name.isprintable():
        raise BadInput("Give it a name of up to 80 characters.", extra={"field": "name"})
    return name


def _alerts(data):
    picked = data.get("alerts")
    if not isinstance(picked, list) or not picked or any(a not in ALERTS for a in picked):
        raise BadInput("Pick at least one kind of alert.", extra={"field": "alerts"})
    return [a for a in ALERTS if a in picked]


def _sites(user, data):
    # empty means all of theirs
    names = data.get("sites", [])
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise BadInput("sites must be a list of domains.")
    names = {n.strip().lower() for n in names}
    found = list(sites_for(user).filter(domain__in=names))
    if len(found) != len(names):
        raise BadInput("Site not found.", code="not_found", status=404)
    if not all(can_edit(user, s) for s in found):
        raise BadInput("You can only read that site.", code="read_only", status=403)
    return found


def _slow_down(user):
    if too_many("channel-bot", user.pk, LOOKS, 3600):
        raise BadInput("Too many tries. Wait an hour.", code="rate_limited", status=429)


def _new_address(user):
    if too_many("channel-new", user.pk, 60, 3600):
        raise BadInput("Too many tries. Wait an hour.", code="rate_limited", status=429)


# new token, or saved one
def _token(data, channel=None):
    if data.get("token") or channel is None:
        return telegram.clean(data.get("token"))
    try:
        return telegram.split(crypto.decrypt(channel.secret))[0]
    except crypto.CryptoError:
        raise BadInput("The saved token cannot be read. Paste it again.", extra={"field": "token"}) from None


def _address(user, kind, data, channel=None):
    if kind == Channel.TELEGRAM:
        token = _token(data, channel)
        _slow_down(user)
        url, hint = telegram.place(token, data.get("chat"))
    else:
        url = addresses.clean(kind, data.get("address"))
        hint = addresses.hint(kind, url)
    if there := addresses.taken(user, url, channel and channel.pk):
        what = "chat" if kind == Channel.TELEGRAM else "address"
        raise BadInput(f"{there.name} already uses this {what}.", extra={"field": what})
    return {"secret": crypto.encrypt(url), "hint": hint}


def _flag(data, key):
    if not isinstance(data[key], bool):
        raise BadInput(f"{key} must be true or false.")
    return data[key]


def _stats(user):
    since = timezone.now() - timedelta(days=30)
    rows = Delivery.objects.filter(channel__user=user, created__gte=since).exclude(alert="")
    return {"sent": rows.filter(state=Delivery.SENT).count(),
            "failed": rows.filter(state__in=(Delivery.FAILED, Delivery.UNSURE)).count(),
            "waiting": rows.filter(state=Delivery.WAITING).count()}


def _watched(user, sites):
    ids = [s.pk for s in sites]
    pages = PageAlertSetting.objects.filter(user=user, site__in=ids, enabled=True)
    return {"drops": AlertSetting.objects.filter(user=user, site__in=ids, enabled=True).count(),
            "pages": pages.count(), "competitors": pages.filter(competitors=True).count(),
            "indexing": IndexSetting.objects.filter(site__in=ids, enabled=True).count(),
            "uptime": Watch.objects.filter(site__in=ids, on=True).count()}


@api(("GET", "POST"))
def channels(request):
    user = request.user
    if request.method == "GET":
        sites = outbox.sites_of(user)
        mine = {s.pk for s in sites}
        return JsonResponse({
            "ok": True, "items": [item_json(c, mine) for c in user.alert_channels.prefetch_related("sites")],
            "sites": [{"domain": s.domain, "name": s.name} for s in sites], "watched": _watched(user, sites),
            "stats": _stats(user)})
    data = body(request)
    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in dict(Channel.KINDS):
        raise BadInput("Pick Slack, Teams, Discord, Telegram or a webhook.")
    name, alerts, sites = _name(data), _alerts(data), _sites(user, data)
    if user.alert_channels.count() >= MOST:
        raise BadInput(f"You have {MOST} already. Remove one first.", code="limit")
    _new_address(user)
    signing = addresses.new_signing() if kind == Channel.WEBHOOK else ""
    channel = Channel.objects.create(
        user=user, kind=kind, name=name, alerts=alerts, limited=bool(sites), **_address(user, kind, data),
        signing=crypto.encrypt(signing) if signing else "")
    channel.sites.set(sites)
    out = {"ok": True, "item": item_json(channel, {s.pk for s in sites})}
    # shown once
    return JsonResponse({**out, "signing": signing} if signing else out, status=201)


@api(("PATCH", "DELETE"))
def channel(request, pk):
    c = _get(request.user, pk)
    if request.method == "DELETE":
        c.delete()
        return JsonResponse({"ok": True})
    data = body(request)
    change = {}
    if "name" in data:
        change["name"] = _name(data)
    if "alerts" in data:
        change["alerts"] = _alerts(data)
    moved = "address" in data or "chat" in data
    if moved:
        _new_address(request.user)
        change.update(_address(request.user, c.kind, data, c))
    if "paused" in data:
        change["paused"] = _flag(data, "paused")
    sites = _sites(request.user, data) if "sites" in data else None
    if sites is not None:
        change["limited"] = bool(sites)
    if not change:
        raise BadInput("Nothing to change.")
    fresh = moved or change.get("paused") is False
    if fresh:
        # what fired meanwhile is old
        change.update(off_at=None, off_note="", fails=0, fail_since=None)
        if not c.on:
            change["since"] = timezone.now()
    for k, v in change.items():
        setattr(c, k, v)
    c.save(update_fields=list(change))
    if sites is not None:
        c.sites.set(sites)
    if c.paused:
        c.deliveries.filter(state=Delivery.WAITING, claimed_at=None).update(
            state=Delivery.SKIPPED, note="Paused before it was sent", done_at=timezone.now())
    return JsonResponse({"ok": True, "item": item_json(c, {s.pk for s in outbox.sites_of(request.user)})})


@api(("POST",))
def chats(request):
    data, saved = body(request), None
    if data.get("channel") is not None:
        pk = data["channel"]
        saved = _get(request.user, pk if isinstance(pk, int) and abs(pk) < 2**63 else 0)
        if saved.kind != Channel.TELEGRAM:
            raise BadInput("Only Telegram has chats to pick from.")
    token = _token(data, saved)
    _slow_down(request.user)
    bot, found = telegram.chats(token)
    return JsonResponse({"ok": True, "bot": bot, "chats": found})


@api(("POST",))
def signing(request, pk):
    c = _get(request.user, pk)
    if c.kind != Channel.WEBHOOK:
        raise BadInput("Only webhooks have a signing secret.")
    secret = addresses.new_signing()
    c.signing = crypto.encrypt(secret)
    c.save(update_fields=["signing"])
    return JsonResponse({"ok": True, "signing": secret})


@api(("POST",))
def test(request, pk):
    c = _get(request.user, pk)
    if too_many("channel-test", request.user.pk, TESTS, 3600):
        raise BadInput(f"You sent {TESTS} tests in the last hour. Try again later.", code="rate_limited", status=429)
    mine = outbox.sites_of(request.user)
    named = [s.domain for s in mine if not c.limited or c.sites.filter(pk=s.pk).exists()]
    message = messages.test(c, named[0] if named else "")
    # claimed, the background run leaves it
    row = Delivery.objects.create(channel=c, title=message["title"], message=message, claimed_at=timezone.now(),
                                  tries=1)
    sender.send(row, retry=False)
    row.refresh_from_db()
    return JsonResponse({"ok": True, "delivery": delivery_json(row)})


@api(("GET",))
def deliveries(request):
    rows, one = Delivery.objects.filter(channel__user=request.user), request.GET.get("channel", "")
    if one:
        rows = rows.filter(channel=_get(request.user, int(one) if one.isdecimal() and len(one) < 19 else 0))
    return JsonResponse({"ok": True, "items": [delivery_json(d) for d in rows[:LAST]]})


urlpatterns = [
    path("channels/", channels), path("channels/deliveries/", deliveries), path("channels/telegram/", chats),
    path("channels/<int:pk>/", channel),
    path("channels/<int:pk>/test/", test), path("channels/<int:pk>/signing/", signing),
]
