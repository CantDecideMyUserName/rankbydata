from django.core.management.base import BaseCommand

from accounts import exports, removal
from competitors import jobs
from tracker.connections import service
from tracker.mcp import grants
from tracker.models import Site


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
