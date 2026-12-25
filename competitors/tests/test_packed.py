from django.db import connection
from django.test import TestCase
from django.utils import timezone

from competitors.models import Change, CheckRun, Competitor, MonitoredPage, Snapshot
from tracker.models import Site


class PackedTests(TestCase):
    def setUp(self):
        site = Site.objects.create(name="Mine", domain="mine.com")
        self.comp = Competitor.objects.create(site=site, name="Example", domain="example.com")
        self.page = MonitoredPage.objects.create(competitor=self.comp, url="https://example.com/",
                                                 first_seen=timezone.now())

    def stored(self, model, column, pk):
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT {column} FROM {model._meta.db_table} WHERE id = %s", [pk])
            return cursor.fetchone()[0]

    def snapshot(self, text):
        return Snapshot.objects.create(page=self.page, fetched_at=timezone.now(), http_status=200, main_text=text).pk

    def test_texts_come_back_equal(self):
        long = "Flat whites and burr grinders. \u2615 " * 400
        for text in ("", "short", long, "z1: a page about codes", "z1:" + long):
            pk = self.snapshot(text)
            self.assertEqual(Snapshot.objects.get(pk=pk).main_text, text)
            self.assertEqual(Snapshot.objects.values_list("main_text", flat=True).get(pk=pk), text)
        pk = self.snapshot(long)
        self.assertLess(len(self.stored(Snapshot, "main_text", pk)), len(long) / 20)
        self.assertEqual(self.stored(Snapshot, "main_text", self.snapshot("short")), "short")

    def test_rows_from_before_stay_readable(self):
        pk, text = self.snapshot("x"), "An older page, never packed. " * 50
        with connection.cursor() as cursor:
            cursor.execute("UPDATE competitors_snapshot SET main_text = %s WHERE id = %s", [text, pk])
        self.assertEqual(Snapshot.objects.get(pk=pk).main_text, text)

    def test_diffs_come_back_equal(self):
        diff = {"main_text": [["-", "old line"], ["+", "new line"]] * 90}
        run = CheckRun.objects.create(competitor=self.comp, started=timezone.now())
        change = Change.objects.create(competitor=self.comp, page=self.page, check_run=run, kind=Change.UPDATED,
                                       diff=diff, detected_at=timezone.now())
        self.assertEqual(Change.objects.get(pk=change.pk).diff, diff)
        self.assertLess(len(self.stored(Change, "diff", change.pk)), 400)
