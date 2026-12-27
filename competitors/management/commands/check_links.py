from django.core.management.base import BaseCommand, CommandError

from competitors import jobs, links
from competitors.models import Competitor, normalize_domain


class Command(BaseCommand):
    help = "Check the links on the pages of watched sites."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="tracker site domain")
        parser.add_argument("--competitor", type=int, help="competitor id")
        parser.add_argument("--again", action="store_true", help="also broken and unsure links checked today")
        parser.add_argument("--fd", type=int, help="lock held by the starter")

    def handle(self, *args, **opts):
        qs = Competitor.objects.select_related("site").filter(is_own_site=True, site__platform="")
        if opts["competitor"]:
            qs = qs.filter(pk=opts["competitor"])
        elif opts["site"]:
            qs = qs.filter(site__domain=normalize_domain(opts["site"]))
        else:
            qs = qs.filter(active=True, site__active=True)
        sites = list(qs)
        if not sites and (opts["competitor"] or opts["site"]):
            raise CommandError("This site is not watched.")
        # time and memory for each
        jobs.limit_self((links.SECONDS + 300) * max(1, len(sites)))
        for competitor in sites:
            result = links.check(competitor, again=opts["again"], fd=opts["fd"])
            self.stdout.write(
                "%s: %s" % (competitor.domain, "a check is already running" if result is None
                            else "checked %s of %s links" % result))
