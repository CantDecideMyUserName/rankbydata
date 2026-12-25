import os
import signal
from datetime import date, timedelta
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from tracker.mcp import jobs
from tracker.models import Site, SyncRun
from tracker.running import open_runs
from tracker.sources import gsc


class RunningTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="X", domain="x.test", gsc_property="sc-domain:x.test")

    def left(self, start=None, **ago):
        run = SyncRun.objects.create(site=self.site, source="gsc", start_date=start)
        SyncRun.objects.filter(pk=run.pk).update(started=timezone.now() - timedelta(**ago))
        return run

    def sync(self, fetch):
        with mock.patch.object(gsc, "fetch", side_effect=fetch):
            call_command("sync", "--site", "x.test", "--source", "gsc", "--no-reports", stdout=mock.MagicMock())

    def test_a_cut_off_daily_sync_counts_for_45_minutes(self):
        run = self.left(date.today() - timedelta(days=5), minutes=40)
        self.assertEqual(jobs.busy([self.site], ["gsc"]), [("x.test", "gsc")])
        SyncRun.objects.filter(pk=run.pk).update(started=timezone.now() - timedelta(minutes=50))
        self.assertEqual(jobs.busy([self.site], ["gsc"]), [])

    def test_a_first_import_may_take_hours(self):
        self.left(date.today() - timedelta(days=486), hours=3)
        self.left(None, hours=3)
        self.assertEqual(open_runs().count(), 2)
        SyncRun.objects.update(started=timezone.now() - timedelta(hours=3, minutes=20))
        self.assertEqual(open_runs().count(), 0)

    def test_the_next_sync_closes_what_was_left(self):
        run = self.left(date.today(), minutes=5)
        other = Site.objects.create(name="Y", domain="y.test")
        theirs = SyncRun.objects.create(site=other, source="gsc")
        self.sync(lambda *a, **k: iter(()))
        run.refresh_from_db()
        theirs.refresh_from_db()
        self.assertTrue(run.finished)
        self.assertFalse(run.ok)
        self.assertIsNone(theirs.finished)
        self.assertEqual(jobs.busy([self.site], ["gsc"]), [])

    def test_a_stopped_sync_closes_its_run(self):
        for sig, error in ((signal.SIGTERM, SystemExit), (signal.SIGHUP, SystemExit), (signal.SIGINT, KeyboardInterrupt)):
            SyncRun.objects.all().delete()
            old = signal.signal(sig, signal.SIG_DFL if sig != signal.SIGINT else signal.default_int_handler)
            try:
                with self.assertRaises(error):
                    self.sync(lambda *a, **k: os.kill(os.getpid(), sig) or iter(()))
                self.assertIs(signal.getsignal(sig), signal.SIG_DFL if sig != signal.SIGINT else signal.default_int_handler)
            finally:
                signal.signal(sig, old)
            run = SyncRun.objects.get()
            self.assertTrue(run.finished, sig)
            self.assertFalse(run.ok, sig)

    def test_nohup_keeps_a_sync_going(self):
        old = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        try:
            self.sync(lambda *a, **k: os.kill(os.getpid(), signal.SIGHUP) or iter(()))
        finally:
            signal.signal(signal.SIGHUP, old)
        self.assertFalse(SyncRun.objects.filter(ok=False).exists())
