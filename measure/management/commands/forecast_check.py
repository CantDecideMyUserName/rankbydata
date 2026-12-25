from django.core.management.base import BaseCommand

from measure import forecast as F
from measure import outlook as O
from tracker.analytics.dates import data_bounds
from tracker.models import Site

NAMES = (("ours", "Ours"), ("repeat", "Last 28 days again"), ("last_year", "Same days last year"))


class Command(BaseCommand):
    help = "Hides the last days of every site with enough history, forecasts them and prints how far off each way was."

    def add_arguments(self, parser):
        parser.add_argument("--hide", type=int, default=90)
        parser.add_argument("--also", type=int, nargs="*", default=[], help="Move the end back by these days too")

    def handle(self, *args, **opts):
        self.stdout.write("| Site | Counted | Days known | Real | " + " | ".join(n for _, n in NAMES) + " | In range |")
        self.stdout.write("|---|---|---|---|" + "---|" * (len(NAMES) + 1))
        off = {k: [] for k, _ in NAMES}
        for site in Site.objects.order_by("pk"):
            first, through = data_bounds(site)
            if first is None:
                continue
            values = O.series(site, {"kind": "site"}, None, first, through)
            for metric in O.METRICS:
                for back in [0, *opts["also"]]:
                    line = values[metric][:len(values[metric]) - back]
                    self.row(site, metric, F.check(first, line, opts["hide"], True), off)
        for key, name in NAMES:
            if off[key]:
                total, weekly = (sum(x[n] for x in off[key]) / len(off[key]) for n in (0, 1))
                self.stdout.write(f"{name}: {total:.0%} off on the total, {weekly:.0%} by week, {len(off[key])} tests")

    def row(self, site, metric, found, off):
        if not found or not found["truth"]:
            return
        cells = []
        for key, _ in NAMES:
            g = found["guesses"].get(key)
            cells.append(f"{g['total']:,.0f}, {g['off']:.0%} off, {g['weekly']:.0%} by week" if g else "no data")
            if g:
                off[key].append((g["off"], g["weekly"]))
        self.stdout.write(f"| {site.domain} | {metric} | {found['days']} | {found['truth']:,} | {' | '.join(cells)} | "
                          f"{'yes' if found['inside'] else 'no'} |")
