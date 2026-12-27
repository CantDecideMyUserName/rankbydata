import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from tracker import access
from tracker.notify.models import PageAlert

from . import messages
from .models import Channel, Delivery, Told

log = logging.getLogger(__name__)
# a failed run gets another chance
PAGE_DAYS = 2


# sites whose alerts this person may send on
def sites_of(user):
    return [s for s in access.sites_for(user).filter(active=True).order_by("domain") if access.can_edit(user, s)]


def _channels(user, alert):
    return [c for c in Channel.objects.filter(user=user, paused=False, off_at=None) if alert in c.alerts]


def _wants(channel, site, picked, allowed):
    if site.pk not in allowed:
        allowed[site.pk] = access.can_access(channel.user, site) and access.can_edit(channel.user, site)
    return allowed[site.pk] and (picked is None or site.pk in picked)


def _picked(channel):
    return set(channel.sites.values_list("pk", flat=True)) if channel.limited else None


# told once, whatever happens later
def _put(channel, alert, refs, sites, write):
    with transaction.atomic():
        # other processes wait here
        Channel.objects.filter(pk=channel.pk).update(kind=F("kind"))
        known = set(Told.objects.filter(channel=channel, ref__in=refs).values_list("ref", flat=True))
        new = {ref: thing for ref, thing in refs.items() if ref not in known}
        message = write(list(new.values())) if new else None
        if message is None:
            return 0
        row = Delivery.objects.create(channel=channel, alert=alert, title=message["title"][:300], message=message)
        row.sites.set({s.pk for s in sites(list(new.values()))})
        Told.objects.bulk_create([Told(channel=channel, ref=ref) for ref in new])
    return 1


# email never waits or fails here
def _quietly(work, preview):
    if preview:
        return 0
    try:
        return work()
    except Exception:
        log.exception("alerts could not be queued for channels")
        return 0


def drops(user, events, preview=False):
    def work():
        made, allowed = 0, {}
        for channel in _channels(user, Channel.DROPS):
            picked = _picked(channel)
            mine = [e for e in events if e.fired_at >= channel.since and _wants(channel, e.site, picked, allowed)]
            groups = [mine]
            if channel.kind == Channel.WEBHOOK:
                by_site = {}
                for e in mine:
                    by_site.setdefault(e.site_id, []).append(e)
                groups = by_site.values()
            for evs in groups:
                write = messages.drops
                if channel.kind == Channel.WEBHOOK:
                    write = lambda found: messages.drops_data(found[0].site, found)  # noqa: E731
                made += _put(channel, Channel.DROPS, {f"drop:{e.pk}": e for e in evs},
                             lambda found: [e.site for e in found], write)
        return made
    return _quietly(work, preview)


# with or without email, told once
def pages(setting, preview=False):
    user = setting.user

    def work():
        made, allowed = 0, {}
        since = timezone.now() - timedelta(days=PAGE_DAYS)
        found = list(PageAlert.objects.filter(user=user, site=setting.site, created__gte=since)
                     .select_related("site", "run").order_by("created", "pk"))
        for alert, own in ((Channel.PAGES, True), (Channel.COMPETITORS, False)):
            mine = [a for a in found if a.own is own and not messages.page_alerts.quiet(a)]
            for channel in _channels(user, alert) if mine else ():
                picked = _picked(channel)
                write = messages.pages_data if channel.kind == Channel.WEBHOOK else messages.pages
                for a in mine:
                    if a.created >= channel.since and _wants(channel, a.site, picked, allowed):
                        made += _put(channel, alert, {f"page:{a.pk}": a}, lambda got: [got[0].site],
                                     lambda got: write(setting, got[0]))
        return made
    return _quietly(work, preview)


def week(monday, user=None, preview=False):
    from tracker.notify import weekly

    def work():
        found = Channel.objects.filter(paused=False, off_at=None, user__is_active=True).select_related("user")
        if user is not None:
            found = found.filter(user=user)
        found = [c for c in found if Channel.INDEXING in c.alerts and timezone.localdate(c.since) <= monday]
        if not found:
            return 0
        sites = {s.domain: s for s in weekly.enabled_sites()}
        made, digests, allowed = 0, {d["domain"]: d for d in weekly.digests(monday)}, {}
        for channel in found:
            picked, mine = _picked(channel), allowed.setdefault(channel.user_id, {})
            refs = {f"week:{monday}:{sites[d].pk}": digest for d, digest in digests.items()
                    if d in sites and _wants(channel, sites[d], picked, mine)}
            where = lambda got: [sites[d["domain"]] for d in got]  # noqa: E731
            if channel.kind == Channel.WEBHOOK:
                for ref, digest in refs.items():
                    made += _put(channel, Channel.INDEXING, {ref: digest}, where,
                                 lambda got: messages.week_data(got[0], *weekly.period(monday)))
            else:
                made += _put(channel, Channel.INDEXING, refs, where, messages.week)
        return made
    return _quietly(work, preview)


# [(event, "start" or "end")], with or without email
def site_checks(events, now):
    def work():
        found = Channel.objects.filter(paused=False, off_at=None, user__is_active=True).select_related("user") if events else ()
        made, allowed = 0, {}
        for channel in found:
            if Channel.UPTIME not in channel.alerts:
                continue
            picked, mine = _picked(channel), allowed.setdefault(channel.user_id, {})
            write = messages.site_check_data if channel.kind == Channel.WEBHOOK else messages.site_check
            for event, part in events:
                # admins pick others' sites by name
                foreign = picked is None and access.is_admin(channel.user) and access.owned_site(event.site)
                if event.start < channel.since or foreign or not _wants(channel, event.site, picked, mine):
                    continue
                ref = f"watch:{event.pk}"
                # no good news alone
                if part == "end" and not channel.told.filter(ref=f"{ref}:start").exists():
                    continue
                made += _put(channel, Channel.UPTIME, {f"{ref}:{part}": event}, lambda got: [got[0].site],
                             lambda got: write(got[0], part, now))
        return made
    return _quietly(work, False)
