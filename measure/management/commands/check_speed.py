from django.core.management.base import BaseCommand, CommandError

from competitors.models import normalize_domain
from measure import crux, speed
from tracker.models import Site


class Command(BaseCommand):
    help = "Reads how fast pages are for real Chrome visitors, for sites where somebody asked for it."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="only this domain, now")

    def handle(self, *args, **opts):
        if not crux.ready():
            self.stdout.write("CRUX_API_KEY is empty, nothing to do.")
            return
        if opts["site"]:
            site = Site.websites.filter(domain=normalize_domain(opts["site"])).first()
            if site is None:
                raise CommandError("There is no such site.")
            try:
                self.stdout.write(f"{site.domain}: {speed.check(site)} pages")
            except crux.CruxError as e:
                raise CommandError(str(e)) from None
            return
        done = speed.run(self.stdout.write)
        self.stdout.write("Another run is busy." if done is None else f"{done} sites")
