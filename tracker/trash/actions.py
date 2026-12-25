from django.utils import timezone

from tracker.access import is_admin
from tracker.api.common import BadInput
from tracker.mcp import jobs
from tracker.models import Site

NOT_FOUND = "Site not found."


def _owner_only(user):
    if not (user and user.is_authenticated and user.is_superuser):
        raise BadInput(NOT_FOUND, code="not_found", status=404)


def trash(user, site):
    if not is_admin(user):
        raise BadInput(NOT_FOUND, code="not_found", status=404)
    site.trashed_at, site.trashed_by, site.active = timezone.now(), user, False
    site.save(update_fields=["trashed_at", "trashed_by", "active"])
    return f"Moved {site.domain} to Trash."


def trashed(user):
    _owner_only(user)
    # sites users removed delete themselves
    gone = Site.all_objects.filter(trashed_at__isnull=False).exclude(domain__contains="#")
    return gone.select_related("trashed_by").order_by("-trashed_at")


def _get(user, pk):
    site = trashed(user).filter(pk=pk).first()
    if site is None:
        raise BadInput(NOT_FOUND, code="not_found", status=404)
    return site


def restore(user, pk):
    site = _get(user, pk)
    site.trashed_at, site.trashed_by, site.active = None, None, True
    site.save(update_fields=["trashed_at", "trashed_by", "active"])
    return f"Restored {site.domain}. It syncs again from the next run."


def purge(user, pk):
    site = _get(user, pk)
    if jobs.busy([site], jobs.SOURCES):
        raise BadInput(f"{site.domain} is still syncing. Try again when it finishes.")
    if not jobs.start_delete(site):
        raise BadInput(f"{site.domain} is already being deleted.")
    return f"Deleting {site.domain} and all its data for good. It leaves this list when done."
