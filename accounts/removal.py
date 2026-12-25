import logging
import os
import time
from datetime import timedelta

from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone

from datakeys.models import DataKey
from reports import personal as report_data
from teams import actions as teams
from teams.models import Invite, Member, Task, TaskPref, TeamSite, TypedEmail
from tracker.connections import service
from tracker.models import ApiKey, GoogleConnection, McpCall, ShareLink, Site
from tracker.sources import creds

from . import exports
from .models import Removal

log = logging.getLogger(__name__)

# never a real domain
MARK = "#removed-"
UNSURE = timedelta(minutes=5)
WAIT = 3600


def own_sites(user):
    mine = Site.all_objects.exclude(domain__contains=MARK).select_related("google_conn", "bing_conn")
    mine = mine.filter(google_conn__owner=user) | mine.filter(bing_conn__owner=user)
    return [s for s in mine.distinct() if service.owner_ids(s) == {user.pk}]


# hidden and domain free at once
def take_out(site):
    ShareLink.objects.filter(site=site).delete()
    TeamSite.objects.filter(site=site).delete()
    report_data.forget_site(site)
    Site.all_objects.filter(pk=site.pk).update(
        domain=f"{site.domain[:150]}{MARK}{site.pk}", name="Removed", active=False, backfill_pending=False,
        trashed_at=timezone.now(), google_conn=None, bing_conn=None, gsc_property="", bing_site_url="",
        ga4_property="")


def remove_site(site):
    with transaction.atomic():
        take_out(site)
        transaction.on_commit(start)


def start():
    try:
        service.spawn(["account_cleanup"])
    except OSError:
        # the hourly run picks it up
        log.exception("could not start account_cleanup")


def purge_sites():
    done = 0
    for site in Site.all_objects.filter(domain__contains=MARK):
        try:
            with transaction.atomic():
                site.delete()
            done += 1
        except Exception:  # noqa: BLE001
            log.exception("could not delete site %s", site.pk)
    return done


def close(removal):
    user = removal.user
    with transaction.atomic():
        for site in own_sites(user):
            take_out(site)
        ApiKey.objects.filter(user=user).delete()
        DataKey.objects.filter(user=user).delete()
        ShareLink.objects.filter(created_by=user).delete()
        teams.close_team(user)
        Task.objects.filter(person=user).update(person=None)
        for model, who in ((Member, "user"), (Invite, "invited_by"), (TeamSite, "added_by"),
                           (TaskPref, "user"), (TypedEmail, "user")):
            model.objects.filter(**{who: user}).delete()
        report_data.forget_user(user)
        user.is_active = False
        user.username, user.email = f"deleted-{user.pk}", ""
        user.first_name = user.last_name = ""
        user.set_unusable_password()
        user.save()
        removal.closed = True
        removal.save(update_fields=["closed"])
        transaction.on_commit(start)


def _end_sessions(user):
    for row in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if SessionStore().decode(row.session_data).get("_auth_user_id") == str(user.pk):
            row.delete()


def erase(user):
    exports.delete_file(user)
    _end_sessions(user)
    for pk in GoogleConnection.objects.filter(owner=user).values_list("pk", flat=True):
        creds.forget(pk)
    with transaction.atomic():
        McpCall.objects.filter(user=user).delete()
        # connections go too, Google is told
        user.delete()


def cleanup():
    Removal.objects.filter(closed=False, asked__lt=timezone.now() - UNSURE).delete()
    sites, users = purge_sites(), 0
    for removal in Removal.objects.filter(closed=True).select_related("user"):
        try:
            erase(removal.user)
            users += 1
        except Exception:  # noqa: BLE001
            log.exception("could not delete user %s", removal.user_id)
    return sites, users


def run(wait=WAIT):
    # one at a time
    name = f"account-cleanup-{service.db_tag()}"
    until = time.monotonic() + wait
    while (fd := service.lock(name)) is None:
        if time.monotonic() > until:
            return None
        time.sleep(2)
    try:
        return cleanup()
    finally:
        os.close(fd)
