from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Sum

from score import store
from tracker.models import GscSiteDay, Site

DAY = timedelta(days=1)


def clicks(site, end, days=28):
    rows = GscSiteDay.objects.filter(site=site, date__gt=end - DAY * days, date__lte=end)
    return rows.aggregate(n=Sum("clicks"))["n"] or 0


class Command(BaseCommand):
    help = "Count the score and trend of each site from its stored Google clicks. A sync does this by itself."

    def add_arguments(self, parser):
        parser.add_argument("--site", action="append", help="Domain, repeatable. Default: all active sites.")

    def handle(self, *args, **opts):
        sites = Site.objects.filter(active=True).order_by("domain")
        if opts["site"]:
            sites = sites.filter(domain__in=opts["site"])
            if not sites:
                raise CommandError("No active site with this domain.")
        rows, none, failed = [], 0, 0
        for site in sites:
            has_data = site.gsc_property and store.own_days(site)[0]
            if not has_data:
                none += 1
                continue
            row = store.count_safely(site, self.stdout.write)
            if row is None:
                failed += 1
                continue
            rows.append((row, site))
        rows.sort(key=lambda r: (r[0].now is None, r[0].now or 0, r[1].domain))
        if rows:
            self.stdout.write(f"{'site':<34}{'score':>6} {'trend':<8}{'starred':>8}{'28 days':>9}{'before':>9}"
                              f"{'last year':>10}  12m 3m 28d 7d, % of best")
        for row, site in rows:
            first, end = store.own_days(site)[0], row.day
            year = end - DAY * 364
            parts = " ".join("-" if x["percent"] is None else str(x["percent"]) for x in store.lengths(row))
            self.stdout.write(
                f"{site.domain[:33]:<34}{'-' if row.now is None else row.now:>6} {row.trend or '-':<8}"
                f"{'-' if row.starred is None else row.starred:>8}{clicks(site, end):>9}{clicks(site, end - DAY * 28):>9}"
                f"{clicks(site, year) if first <= year - DAY * 27 else '-':>10}  {row.reason or parts}")
        self.stdout.write(f"{len(rows)} counted, {none} without Google data, {failed} failed")
        if failed:
            raise SystemExit(1)
