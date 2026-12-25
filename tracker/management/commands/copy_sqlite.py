from pathlib import Path

from django.apps import apps
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, connections, models, transaction
from django.db.models import Count, Max, Min, Sum
from django.db.models.functions import Cast

from tracker.history import store
from tracker.models import SyncRun

SOURCE = "copy_source"
CHUNK = 20000
# migrate fills these itself
SEEDED = {"django_content_type", "auth_permission"}


def tables():
    return [m for m in apps.get_models(include_auto_created=True) if m._meta.managed and not m._meta.proxy]


def clean(value):
    # PostgreSQL text has no NUL
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def fingerprint(model, alias, files=False):
    aggs = {"all_rows": Count("*")}
    for f in model._meta.concrete_fields:
        if isinstance(f, models.BooleanField):
            aggs[f"sum_{f.attname}"] = Sum(Cast(f.attname, models.IntegerField()))
        elif isinstance(f, (models.IntegerField, models.FloatField, models.ForeignKey)) and not f.primary_key:
            if isinstance(f.target_field if f.is_relation else f, (models.IntegerField, models.FloatField)):
                aggs[f"sum_{f.attname}"] = Sum(Cast(f.attname, models.FloatField()))
        elif isinstance(f, models.DateField):
            aggs[f"min_{f.attname}"], aggs[f"max_{f.attname}"] = Min(f.attname), Max(f.attname)
    rows = model.objects.all() if files else model._base_manager.using(alias)
    return rows.order_by().aggregate(**aggs)


def same(a, b):
    if isinstance(a, float) or isinstance(b, float):
        a, b = a or 0, b or 0
        return abs(a - b) <= 1e-9 * max(abs(a), abs(b), 1)
    return a == b


class Command(BaseCommand):
    help = "Copy every table from a SQLite file into this app's PostgreSQL database, then compare totals."

    def add_arguments(self, parser):
        parser.add_argument("path", help="SQLite file to read. It is not changed.")
        parser.add_argument("--replace", action="store_true", help="Empty the target tables first.")
        parser.add_argument("--check", action="store_true", help="Only compare totals, copy nothing.")

    def handle(self, *args, **opts):
        path = Path(opts["path"]).resolve()
        if not path.is_file():
            raise CommandError(f"No file at {path}.")
        if connection.vendor != "postgresql":
            raise CommandError("Set DB_NAME so the app uses PostgreSQL, then run this again.")
        base = connections.settings["default"]
        connections.settings[SOURCE] = {**base, "ENGINE": "django.db.backends.sqlite3", "NAME": f"file:{path}?mode=ro",
                                        "OPTIONS": {"uri": True, "timeout": 30}}
        try:
            self.same_schema()
            self.has_history(path)
            if opts["check"]:
                self.compare(files=store.on())
                return
            with transaction.atomic():
                self.copy_all(opts["replace"])
                self.compare()
            if store.on():
                self.move_history()
            with connection.cursor() as cur:
                cur.execute("ANALYZE")
        finally:
            connections[SOURCE].close()
            del connections[SOURCE]
            del connections.settings[SOURCE]

    def same_schema(self):
        def applied(alias):
            with connections[alias].cursor() as cur:
                if "django_migrations" not in connections[alias].introspection.table_names(cur):
                    return set()
                cur.execute("SELECT app, name FROM django_migrations")
                return set(cur.fetchall())

        have, want = applied(SOURCE), applied("default")
        labels = {c.label for c in apps.get_app_configs()}
        missing = sorted(f"{a}.{n}" for a, n in have ^ want if a in labels)
        if missing:
            raise CommandError(f"Run migrate on both databases first. Different: {', '.join(missing)}")

    # that computer keeps them in files
    def has_history(self, path):
        synced = SyncRun.objects.using(SOURCE).filter(ok=True, rows__gt=0).exists()
        if synced and not any(m._base_manager.using(SOURCE).exists() for m in store.models()):
            raise CommandError(
                f"{path} lacks the daily numbers. The other computer has HISTORY_DIR in its settings, so they are "
                "in files there. Run manage.py move_history --back on it, then copy the database again.")

    # the files of the old sites go
    def move_history(self):
        for site_id in store.site_ids():
            store.drop_site(site_id)
        self.stdout.write("Moving the daily numbers into files")
        call_command("move_history", stdout=self.stdout)
        self.compare(files=True)

    def copy_all(self, replace):
        todo = tables()
        names = [connection.ops.quote_name(m._meta.db_table) for m in todo]
        full = [m._meta.db_table for m in todo
                if m._meta.db_table not in SEEDED and m._base_manager.using("default").exists()]
        if store.on() and store.site_ids():
            full.append("the history files")
        if full and not replace:
            raise CommandError(f"The target has rows in {', '.join(full)}. Add --replace to empty it first.")
        with connection.cursor() as cur:
            cur.execute(f"TRUNCATE {', '.join(names)}")
            for model in todo:
                n = self.copy(cur, model)
                if n:
                    self.stdout.write(f"{model._meta.db_table}: {n:,}")
            for sql in connection.ops.sequence_reset_sql(self.style, todo):
                cur.execute(sql)

    def copy(self, cur, model):
        fields = model._meta.concrete_fields
        quote = connection.ops.quote_name
        cols = ", ".join(quote(f.column) for f in fields)
        preps = [f.get_db_prep_value for f in fields]
        rows = model._base_manager.using(SOURCE).order_by("pk").values_list(*(f.attname for f in fields))
        n = 0
        with cur.copy(f"COPY {quote(model._meta.db_table)} ({cols}) FROM STDIN") as out:
            for row in rows.iterator(chunk_size=CHUNK):
                out.write_row([None if v is None else p(clean(v), connection, True) for p, v in zip(preps, row)])
                n += 1
        return n

    def compare(self, files=False):
        bad = []
        for model in tables():
            a, b = fingerprint(model, SOURCE), fingerprint(model, "default", files and model in store.models())
            diff = [f"{k}: {a[k]} and {b[k]}" for k in a if not same(a[k], b[k])]
            if diff:
                bad.append(f"{model._meta.db_table} ({'; '.join(diff)})")
        if bad:
            raise CommandError("Totals differ, nothing was kept. " + ", ".join(bad))
        self.stdout.write(f"Totals match on {len(tables())} tables.")
