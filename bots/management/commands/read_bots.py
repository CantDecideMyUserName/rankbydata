from django.core.management.base import BaseCommand

from bots import engine, ranges
from bots.models import BotCloudflare
from tracker.models import Site


class Command(BaseCommand):
    help = "Count the visits of AI and search bots, day by day."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="only this domain")

    def handle(self, *args, **opts):
        sites = Site.websites.filter(bot_cloudflare__isnull=False, active=True).select_related("google_conn__owner", "bing_conn__owner")
        if opts["site"]:
            sites = sites.filter(domain=opts["site"])
        else:
            self.stdout.write(f"address lists: {ranges.refresh()} read")
            engine.tidy()
        for site in sites:
            try:
                n = engine.read(BotCloudflare.objects.select_related("site").get(site=site))
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(f"{site.domain}: failed: {type(exc).__name__}")
                continue
            self.stdout.write(f"{site.domain}: {'already running' if n is None else f'{n} days read'}")
