import shutil
import tempfile
from datetime import date, timedelta
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase, TransactionTestCase, override_settings

from tracker.history import store
from tracker.management.commands import move_history
from tracker.models import GscPageDay, GscQueryDay, Site

FIRST = date(2026, 12, 29)


def day(n):
    return FIRST + timedelta(days=n)


class Base:
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        with override_settings(HISTORY_DIR=""):
            self.sites = [Site.objects.create(name=d, domain=d) for d in ("one.example", "two.example")]
            for site in self.sites:
                self.fill(site)
        files = override_settings(HISTORY_DIR=self.dir)
        files.enable()
        self.addCleanup(files.disable)

    def fill(self, site, days=range(7), clicks=1):
        for model in store.models():
            move_history._db(model).bulk_create([
                model(site=site, **{f.attname: self.value(f, n, i, clicks) for f in self.fields(model)})
                for n in days for i in range(3 if self.table(model).keys else 1)])

    def table(self, model):
        return store.TABLES[model._meta.db_table]

    def fields(self, model):
        return [f for name, f in self.table(model).fields.items() if name != "site_id"]

    def value(self, field, n, i, clicks):
        kind = field.get_internal_type()
        if field.null and i == 1:
            return None
        text = f"{i}\u00e9'\"\n"[:field.max_length]
        return {"DateField": day(n), "CharField": text, "FloatField": 1 / (i + 3), "BooleanField": i == 2,
                "JSONField": {"\u00e9": [i, 1.5, None]}}.get(kind, clicks if field.name == "clicks" else i + n)

    def rows(self, model, site=None):
        where = {} if site is None else {"site": site}
        table = self.table(model.model)
        return sorted(model.filter(**where).values_list(*table.fields), key=lambda r: r[:len(table.keys) + 2])

    def database(self, model, site=None):
        return self.rows(move_history._db(model), site)

    def files(self, model, site=None):
        return self.rows(model.objects, site)

    def move(self, *args):
        out = StringIO()
        call_command("move_history", *args, stdout=out)
        return out.getvalue()


class MoveTests(Base, TestCase):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(move_history, "shrink"), mock.patch.object(move_history, "ROWS", 7)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_needs_the_folder(self):
        with override_settings(HISTORY_DIR=""), self.assertRaisesMessage(CommandError, "Set HISTORY_DIR first"):
            self.move()

    def test_every_row_moves_there_and_back(self):
        before = {m: self.database(m) for m in store.models()}
        said = self.move()
        self.assertIn("tracker_gscqueryday: 42 rows", said)
        # Django calls a method named check
        self.assertNotIn("the last day is", said)
        for model in store.models():
            self.assertEqual(self.files(model), before[model])
            self.assertEqual(self.database(model), [])
        self.assertIn("empty HISTORY_DIR", self.move("--back"))
        for model in store.models():
            self.assertEqual(self.database(model), before[model])
        self.assertEqual(store.site_ids(), [])

    def test_keep_removes_nothing(self):
        before = self.database(GscQueryDay)
        self.move("--keep")
        self.assertEqual((self.database(GscQueryDay), self.files(GscQueryDay)), (before, before))
        self.move()
        self.move("--back", "--keep")
        self.assertEqual((self.database(GscQueryDay), self.files(GscQueryDay)), (before, before))

    def test_goes_on_where_it_stopped(self):
        before, real, calls = {m: self.database(m) for m in store.models()}, store.add, []

        def crash(*args):
            calls.append(args)
            if len(calls) == 5:
                raise OSError("No space left on device")
            return real(*args)

        for way in ((), ("--back",)):
            with mock.patch.object(store, "add", crash), mock.patch.object(
                    move_history, "to_database", side_effect=[1, 1, OSError]), self.assertRaises(OSError):
                self.move(*way)
            for model in store.models():
                both = [*self.database(model), *self.files(model)]
                self.assertCountEqual([r for n, r in enumerate(both) if r not in both[:n]], before[model])
            self.move(*way)
            for model in store.models():
                self.assertEqual(self.files(model) if not way else self.database(model), before[model])

    def test_rows_changed_meanwhile_are_not_removed(self):
        real = store.add

        def sync(table, site_id, rows):
            if table == "tracker_gscqueryday" and site_id == self.sites[0].pk and not self.late:
                self.late = True
                move_history._db(GscQueryDay).filter(site=self.sites[0], date=day(0)).delete()
                move_history._db(GscQueryDay).bulk_create([
                    GscQueryDay(site=self.sites[0], date=day(0), query="new", clicks=5, impressions=5, position=5)])
            return real(table, site_id, rows)

        self.late = False
        with mock.patch.object(store, "add", sync), self.assertRaisesMessage(CommandError, "run this again"):
            self.move()
        # the same connection, so its change is undone too
        self.assertEqual(len(self.database(GscQueryDay, self.sites[0])), 21)

    def test_a_file_that_differs_stops_it(self):
        with mock.patch.object(store, "add", lambda table, site_id, rows: rows.pop() and True), \
                self.assertRaisesMessage(CommandError, "the files differ, nothing was removed"):
            self.move()
        self.assertEqual(len(self.database(GscQueryDay)), 42)

    # somebody set HISTORY_DIR without moving
    def test_days_the_files_have_stay(self):
        one, two = self.sites
        GscQueryDay.objects.replace_days(one, day(5), day(9), [
            GscQueryDay(site=one, date=day(n), query="live", clicks=7, impressions=8, position=1.5) for n in (5, 9)])
        self.assertIn("1 days were in the files already with other numbers", self.move())
        got = self.files(GscQueryDay, one)
        self.assertEqual({r[1] for r in got}, {day(n) for n in (0, 1, 2, 3, 4, 5, 6, 9)})
        self.assertEqual([r[2] for r in got if r[1] == day(5)], ["live"])
        self.assertEqual(self.database(GscQueryDay), [])
        self.assertEqual(len(self.files(GscQueryDay, two)), 21)

    def test_back_takes_the_files_word(self):
        self.move()
        self.fill(self.sites[0], [2, 30], clicks=99)
        self.move("--back")
        got = self.database(GscQueryDay, self.sites[0])
        self.assertEqual({r[3] for r in got if r[1] == day(2)}, {1})
        self.assertEqual({r[3] for r in got if r[1] == day(30)}, {99})

    def test_back_leaves_deleted_sites_out(self):
        self.move()
        shutil.copytree(store.root() / str(self.sites[0].pk), store.root() / "999")
        self.move("--back")
        self.assertEqual(len(self.database(GscQueryDay)), 42)

    def test_check_counts_and_finds_broken_files(self):
        self.move()
        Site.objects.create(name="x", domain="no-files.example")
        out = self.move("--check")
        self.assertIn(f"tracker_gscquerypageday: 42 rows of 2 sites, the last day is {day(6)}", out)
        self.assertIn("active sites without files: 1", out)
        path = next(iter(store.files("tracker_gscpageday", self.sites[0].pk).values()))
        with open(path, "r+b") as f:
            f.truncate(200)
        with self.assertRaises(Exception):
            self.move("--check")


class ShrinkTests(Base, TransactionTestCase):
    def test_the_database_gives_the_space_back(self):
        self.move()
        self.assertEqual(self.database(GscQueryDay), [])
        self.assertEqual(len(self.files(GscQueryDay)), 42)
        # nothing left to do
        self.assertIn("tracker_gscqueryday: 0 rows", self.move())
        self.assertEqual(len(self.files(GscQueryDay)), 42)
