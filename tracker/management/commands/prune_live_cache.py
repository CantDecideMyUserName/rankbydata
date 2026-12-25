from django.core.management.base import BaseCommand

from tracker.sources import gsc_live


class Command(BaseCommand):
    help = f"Delete live GSC cache rows older than {gsc_live.PRUNE_DAYS} days."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=gsc_live.PRUNE_DAYS)

    def handle(self, *args, **opts):
        n = gsc_live.prune(opts["days"])
        self.stdout.write(f"pruned {n} live cache rows")
