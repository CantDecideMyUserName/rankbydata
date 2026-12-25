import time
from contextlib import suppress

from django.core.management.base import BaseCommand

from accounts import exports, removal
from competitors import jobs
from tracker.connections import service
from tracker.history import store
from tracker.mcp import grants
from tracker.models import Site

DAY = 24 * 3600


def tidy_history():
    # in this order, new sites are safe
    folders = store.site_ids()
    sites = set(Site.all_objects.values_list("pk", flat=True))
    # no sites at all: probably another database
    gone = [pk for pk in folders if pk not in sites] if sites else []
    for pk in gone:
        store.drop_site(pk)
    store.tidy()
    # big queries put parts here
    for tmp in store.root().glob(".tmp/*"):
        with suppress(OSError):
            if tmp.stat().st_mtime < time.time() - DAY:
                tmp.unlink()
    return len(gone)


class Command(BaseCommand):
    help = "Delete removed sites and closed accounts. Hourly mode also drops old downloads and starts first syncs and checks that wait."

    def add_arguments(self, parser):
        parser.add_argument("--hourly", action="store_true")

    def handle(self, *args, **opts):
        done = removal.run()
        if done:
            self.stdout.write(f"deleted {done[0]} sites and {done[1]} accounts")
        if opts["hourly"]:
            exports.prune()
            ended, unused = grants.clean_up()
            self.stdout.write(f"ended {ended} app sign-ins, deleted {unused} unused apps")
            pending = Site.objects.filter(active=True, backfill_pending=True)
            started = service.start_backfill(list(pending.values_list("domain", flat=True)))
            self.stdout.write(f"started {len(started)} first syncs")
            # left over when a check was killed
            self.stdout.write(f"started {jobs.start_waiting()} waiting checks")
            if store.on():
                self.stdout.write(f"removed the files of {tidy_history()} deleted sites")
