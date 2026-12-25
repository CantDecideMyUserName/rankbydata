import csv
import io
import os
import shutil
import tempfile
import time
import zipfile
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts import exports
from accounts.models import DataExport
from tracker.history import store
from tracker.models import BingConnection, GscPageDay, GscQueryDay, GscQueryPageDay, Site

DAY = date(2026, 11, 28)


class Base(TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        changed = override_settings(HISTORY_DIR=str(self.dir / "history"), EXPORT_DIR=self.dir / "exports")
        changed.enable()
        self.addCleanup(changed.disable)
        self.ann = User.objects.create_user("ann", "ann@example.com", "x")
        conn = BingConnection.objects.create(owner=self.ann, name="b", secret="s")
        self.mine, self.other = [
            Site.objects.create(name=d, domain=d, bing_conn=c) for d, c in (("ann.example", conn), ("bob.example", None))]
        for site in (self.mine, self.other):
            for n in (4, 0, 2):
                day = DAY + timedelta(days=n)
                GscQueryDay.objects.bulk_create([
                    GscQueryDay(site=site, date=day, query=f"{q} {site.pk}", clicks=n, impressions=9, position=2.25)
                    for q in ("b", "=a", "c, \"d\"")])
                GscPageDay.objects.bulk_create([
                    GscPageDay(site=site, date=day, page="https://a/", clicks=n, impressions=9, position=1 / 3)])
                GscQueryPageDay.objects.bulk_create([
                    GscQueryPageDay(site=site, date=day, query="b", page="https://a/", clicks=n, impressions=9,
                                    position=1.5)])


class DownloadTests(Base):
    def download(self):
        row = DataExport.objects.create(user=self.ann, state="working")
        name, _ = exports.build(row)
        with zipfile.ZipFile(self.dir / "exports" / name) as zf:
            names = {Path(n).stem: n for n in zf.namelist() if n.endswith(".csv")}
            row.delete()
            return {k: list(csv.reader(io.StringIO(zf.read(n).decode()))) for k, n in names.items()}

    def test_it_holds_every_row_by_date(self):
        got = self.download()
        self.assertEqual(got["gsc_query_day"][0], ["date", "query", "clicks", "impressions", "position"])
        days = [str(DAY + timedelta(days=n)) for n in (0, 2, 4)]
        pk = self.mine.pk
        self.assertEqual(got["gsc_query_day"][1:], [
            [day, q, str(n), "9", "2.25"] for n, day in zip((0, 2, 4), days)
            for q in (f"'=a {pk}", f"b {pk}", f'c, "d" {pk}')])
        self.assertEqual([r[0] for r in got["gsc_page_day"][1:]], days)
        self.assertEqual(float(got["gsc_page_day"][1][4]), 1 / 3)
        self.assertEqual([r[:3] for r in got["gsc_query_page_day"][1:]], [[d, "b", "https://a/"] for d in days])

    def test_files_and_database_give_the_same(self):
        files = self.download()
        call_command("move_history", "--back", "--keep", stdout=StringIO())
        with override_settings(HISTORY_DIR=""):
            self.assertEqual(self.download(), files)


class TidyTests(Base):
    def clean(self):
        out = StringIO()
        call_command("account_cleanup", "--hourly", stdout=out)
        return out.getvalue()

    def test_deleted_sites_lose_their_files(self):
        pk = self.other.pk
        # past the signal
        Site.all_objects.filter(pk=pk)._raw_delete("default")
        self.assertEqual(store.site_ids(), [self.mine.pk, pk])
        self.assertIn("files of 1 deleted sites", self.clean())
        self.assertEqual(store.site_ids(), [self.mine.pk])
        self.assertEqual(GscQueryDay.objects.count(), 9)

    def test_trashed_and_new_sites_keep_theirs(self):
        Site.all_objects.filter(pk=self.other.pk).update(trashed_at="2026-12-01T00:00Z")
        listed = store.site_ids

        # added while the folders are read
        def listing():
            if not Site.objects.filter(domain="new.example").exists():
                site = Site.objects.create(name="new", domain="new.example")
                GscPageDay.objects.bulk_create([
                    GscPageDay(site=site, date=DAY, page="/", clicks=1, impressions=1, position=1)])
            return listed()

        with mock.patch.object(store, "site_ids", listing):
            self.assertIn("files of 0 deleted sites", self.clean())
        self.assertEqual(GscPageDay.objects.count(), 7)

    def test_an_empty_database_removes_nothing(self):
        Site.all_objects.all()._raw_delete("default")
        self.clean()
        self.assertEqual(len(store.site_ids()), 2)

    def test_leftovers_of_a_crash_go(self):
        folder = store.folder("tracker_gscpageday", self.mine.pk)
        left = folder / ".2026-12.4711.tmp"
        left.write_text("half")
        big, busy = self.dir / "history/.tmp/old.tmp", self.dir / "history/.tmp/busy.tmp"
        big.parent.mkdir(exist_ok=True)
        for f in (big, busy):
            f.write_text("x")
        os.utime(big, (time.time() - 90000,) * 2)
        self.clean()
        self.assertEqual([f.exists() for f in (left, big, busy)], [False, False, True])

    def test_replaced_files_go_later(self):
        folder = store.folder("tracker_gscpageday", self.mine.pk)
        GscPageDay.objects.replace_days(self.mine, DAY, DAY, [
            GscPageDay(site=self.mine, date=DAY, page="/", clicks=1, impressions=1, position=1)])
        self.clean()
        many = sorted(p.name for p in folder.glob("2026-11*.parquet"))
        self.assertGreater(len(many), 1)
        for f in folder.glob("*.parquet"):
            os.utime(f, (time.time() - 1000,) * 2)
        self.clean()
        self.assertEqual(sorted(p.name for p in folder.glob("2026-11*.parquet")), many[-1:])

    def test_without_files_nothing_changes(self):
        with override_settings(HISTORY_DIR=""):
            self.assertNotIn("removed the files", self.clean())
