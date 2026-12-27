from django.core.management.base import BaseCommand

from indexnow import engine
from tracker.models import Site


class Command(BaseCommand):
    help = "Tell search engines about new, changed and removed pages."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="only this domain")

    def handle(self, *args, **opts):
        sites = Site.websites.filter(indexnow__on=True, active=True).select_related("google_conn__owner", "bing_conn__owner")
        if opts["site"]:
            sites = sites.filter(domain=opts["site"])
        for site in sites:
            try:
                n = engine.run(site)
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(f"{site.domain}: failed: {type(exc).__name__}")
                continue
            self.stdout.write(f"{site.domain}: {'already running' if n is None else f'{n} sent'}")
