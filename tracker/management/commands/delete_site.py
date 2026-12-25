from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from tracker.models import Site


class Command(BaseCommand):
    help = "Delete one site and everything stored for it."

    def add_arguments(self, parser):
        parser.add_argument("--site", required=True, help="Domain")

    def handle(self, *args, **opts):
        site = Site.all_objects.filter(domain=opts["site"]).first()
        if site is None:
            raise CommandError(f"No site {opts['site']}.")
        with transaction.atomic():
            site.delete()
        self.stdout.write(f"Deleted {opts['site']}.")
