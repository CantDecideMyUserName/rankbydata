import time
from itertools import batched

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Count, Max, TextField
from django.db.models.functions import Cast

from tracker.history import store
from tracker.models import Site

# held in memory at once
ROWS = 100000


def _db(model):
    return model._base_manager


def _table(model):
    return store.TABLES[model._meta.db_table]


# all but the site, the day first
def _cols(model):
    return store.columns(model._meta.db_table)[1:]


# the day and the keys, they are unique
def _order(model):
    n = len(_table(model).keys) + 1
    return lambda row: row[:n]


def _span(model, site_id, days):
    day = _table(model).day
    return {"site_id": site_id, f"{day}__gte": days[0], f"{day}__lte": days[-1]}


# whole days, never over a file's end
def _parts(rows):
    table, day = rows.model._meta.db_table, _table(rows.model).day
    part, held = [], 0
    for d, n in rows.order_by(day).values_list(day).annotate(n=Count("*")):
        if part and (held + n > ROWS or store.period_of(table, part[0]) != store.period_of(table, d)):
            yield part
            part, held = [], 0
        part.append(d)
        held += n
    if part:
        yield part


# a day the files have already stays
def to_files(model, site_id, days, keep=False):
    table, cols, order, span = model._meta.db_table, _cols(model), _order(model), _span(model, site_id, days)
    with transaction.atomic():
        found = list(_db(model).filter(**span).values_list("id", *cols))
        rows = [r[1:] for r in found]
        before = sorted(model.objects.filter(**span).values_list(*cols), key=order)
        there = {r[0] for r in before}
        new = sorted((r for r in rows if r[0] not in there), key=order)
        if new and not store.add(table, site_id, new):
            raise CommandError(f"{table} site {site_id} {days[0]}: the app changed the files meanwhile, run this again")
        saved = sorted(model.objects.filter(**span).values_list(*cols), key=order)
        if [r for r in saved if r[0] not in there] != new:
            raise CommandError(f"{table} site {site_id} {days[0]}: the files differ, nothing was removed")
        if not keep:
            ids = [r[0] for r in found]
            gone = _db(model).filter(**span, id__gte=min(ids), id__lte=max(ids))._raw_delete(connection.alias)
            if gone != len(ids):
                raise CommandError(f"{table} site {site_id} {days[0]}: the app changed the rows meanwhile, run this again")
        had, mine = {order(r): r for r in before}, {order(r): r for r in rows if r[0] in there}
        return len(rows), len({k[0] for k in {*had, *mine} if had.get(k) != mine.get(k)})


# the files' version of a day counts
def to_database(model, site_id, days):
    cols, order = _cols(model), _order(model)
    with transaction.atomic():
        rows = sorted(model.objects.filter(**_span(model, site_id, days)).values_list(*cols), key=order)
        mine = _db(model).filter(site_id=site_id, **{f"{_table(model).day}__in": days})
        mine._raw_delete(connection.alias)
        for part in batched(rows, 5000):
            _db(model).bulk_create([model(site_id=site_id, **dict(zip(cols, r))) for r in part])
        if sorted(mine.values_list(*cols), key=order) != rows:
            raise CommandError(f"{model._meta.db_table} site {site_id} {days[0]}: the rows differ, the files stay")
        return len(rows)


def shrink():
    with connection.cursor() as cursor:
        if connection.vendor == "postgresql":
            # locks each table for a moment
            for model in store.models():
                cursor.execute(f'VACUUM FULL "{model._meta.db_table}"')
        elif connection.vendor == "sqlite":
            cursor.execute("VACUUM")


class Command(BaseCommand):
    help = "Move the daily and weekly numbers from the database into the files in HISTORY_DIR, or back"

    def add_arguments(self, parser):
        parser.add_argument("--back", action="store_true", help="From the files into the database")
        parser.add_argument("--keep", action="store_true", help="Only copy, remove nothing")
        parser.add_argument("--check", action="store_true", help="Only read all files and count what is in them")

    def handle(self, *args, back=False, keep=False, check=False, **options):
        if not store.on():
            raise CommandError("Set HISTORY_DIR first")
        if check:
            return self.count()
        for model in store.models():
            began, table = time.monotonic(), model._meta.db_table
            moved, kept = self.back(model) if back else self.move(model, keep)
            self.stdout.write(f"{table}: {moved} rows in {time.monotonic() - began:.0f}s")
            if kept:
                self.stdout.write(f"{table}: {kept} days were in the files already with other numbers, those stay")
        if back:
            if not keep:
                for site_id in store.site_ids():
                    store.drop_site(site_id)
                self.stdout.write("All rows are in the database. Now empty HISTORY_DIR in the settings and restart the app.")
            return
        if not keep:
            shrink()
        self.stdout.write(f"Files: {store.size() / 1e6:.1f} MB")

    def move(self, model, keep):
        moved = kept = 0
        for site_id in list(_db(model).order_by().values_list("site_id", flat=True).distinct()):
            for days in list(_parts(_db(model).filter(site_id=site_id))):
                rows, other = to_files(model, site_id, days, keep)
                moved, kept = moved + rows, kept + other
        return moved, kept

    def back(self, model):
        moved = 0
        known = set(Site.all_objects.values_list("pk", flat=True))
        for site_id in [s for s in store.site_ids() if s in known]:
            for days in list(_parts(model.objects.filter(site_id=site_id))):
                moved += to_database(model, site_id, days)
        return moved, 0

    # reads every column of every file
    def count(self):
        for model in store.models():
            table = _table(model)
            texts = {f"max_{c}": Max(Cast(c, TextField())) for c in _cols(model)}
            sites, rows, last = 0, 0, None
            for site_id in store.site_ids():
                if store.files(model._meta.db_table, site_id):
                    got = model.objects.filter(site_id=site_id).aggregate(n=Count("*"), last=Max(table.day), **texts)
                    sites, rows, last = sites + 1, rows + got["n"], max(filter(None, (last, got["last"])), default=None)
            if sites:
                self.stdout.write(f"{model._meta.db_table}: {rows} rows of {sites} sites, the last day is {last}")
        without = Site.objects.exclude(pk__in=store.site_ids()).count()
        self.stdout.write(f"active sites without files: {without}")
