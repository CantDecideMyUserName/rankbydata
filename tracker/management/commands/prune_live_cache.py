from django.core.management.base import BaseCommand

from tracker.sources import live_cache


class Command(BaseCommand):
    help = "Delete saved live answers from Google that are out of date."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, help="Also delete the ones made more than this many days ago.")

    def handle(self, *args, **opts):
        n = live_cache.prune(opts["days"])
        self.stdout.write(f"pruned {n} live cache rows")
