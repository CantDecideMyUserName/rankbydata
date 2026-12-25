from django.core.management.base import BaseCommand

from prepared.build import prepare_site
from prepared.models import Report
from tracker.models import Site


class Command(BaseCommand):
    help = "Work out the slow reports now, so pages open at once. Every sync does this too."

    def add_arguments(self, parser):
        parser.add_argument("--site", action="append", help="Domain, repeatable. Default: all active sites.")
        parser.add_argument("--clear", action="store_true", help="Forget the stored reports first.")

    def handle(self, *args, **opts):
        sites = Site.objects.filter(active=True).order_by("domain")
        if opts["site"]:
            sites = sites.filter(domain__in=opts["site"])
        for site in sites:
            if opts["clear"]:
                Report.objects.filter(site=site).delete()
            prepare_site(site, log_line=self.stdout.write)
