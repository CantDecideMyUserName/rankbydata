from time import sleep

from django.core.management.base import BaseCommand

from tracker.models import Site
from uptime import engine

# another run may be busy
TRIES, PAUSE = 20, 5


class Command(BaseCommand):
    help = "Open the home page of watched sites, and look up when their domain and certificate run out."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="only this domain, without the second look")

    def handle(self, *args, **opts):
        sites = Site.websites.filter(watch__on=True, active=True).select_related("google_conn__owner", "bing_conn__owner")
        if opts["site"]:
            sites = sites.filter(domain=opts["site"])
        else:
            engine.tidy()
        sites = list(sites)
        found = self.look(sites, TRIES if opts["site"] else 1)
        # waits here, not the timer
        if found and found["again"] and not opts["site"]:
            sleep(engine.AGAIN.total_seconds())
            self.look(sites, TRIES)

    def look(self, sites, tries):
        found = engine.run(sites)
        while found is None and tries > 1:
            sleep(PAUSE)
            found, tries = engine.run(sites), tries - 1
        if found is None:
            self.stdout.write("already running")
            return None
        for line in found["lines"]:
            self.stdout.write(line)
        self.stdout.write(f"{found['checked']} checked, {found['down']} down")
        return found
