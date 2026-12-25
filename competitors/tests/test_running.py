import os
import shutil
import signal
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock, skipUnless

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from competitors import actions, check, db, feed, links, running
from competitors.models import Change, CheckRun, Competitor, MonitoredPage, Snapshot
from tracker.models import Site
from tracker.notify import page_alerts

from .helpers import hold_check
from .test_capture import Base, page

LOCKED = OperationalError("database is locked")


@mock.patch("competitors.jobs.limit_self", mock.Mock())
class LeftOverTests(Base):
    def left(self, **kw):
        return CheckRun.objects.create(competitor=self.comp, started=timezone.now() - timedelta(minutes=5), **kw)

    def test_a_killed_check_does_not_block_the_next(self):
        run = self.left()
        self.assertEqual(feed.running_runs(competitor=self.comp).count(), 0)
        run.refresh_from_db()
        self.assertEqual((run.note, run.partial, run.finished is None), ("Interrupted", True, False))
        self.left()
        with mock.patch("competitors.jobs.spawn") as spawn:
            self.assertTrue(actions.start_check(self.site, self.comp)[0])
        spawn.assert_called_once()

    def test_a_living_check_stays_open(self):
        end = hold_check(self, self.comp)
        self.left()
        self.assertEqual(feed.running_runs(competitor=self.comp).count(), 1)
        with mock.patch("competitors.jobs.spawn") as spawn:
            self.assertFalse(actions.start_check(self.site, self.comp)[0])
        spawn.assert_not_called()
        end()
        self.assertEqual(feed.running_runs(competitor=self.comp).count(), 0)

    # stopped after two pages
    def stop(self, call):
        self.check()
        self.fake.pages["/a"] = page("A", "New text")
        fetcher, _, _ = self.fake.fetcher(delay=0)
        real = fetcher.get

        def get(url, **kw):
            if url.endswith("/c"):
                call()
            return real(url, **kw)
        fetcher.get = get
        return mock.patch.object(check, "Fetcher", return_value=fetcher)

    def test_a_stopped_check_closes_its_run(self):
        for sig in (signal.SIGTERM, signal.SIGHUP):
            CheckRun.objects.all().delete()
            MonitoredPage.objects.all().delete()
            self.fake.pages["/a"] = page("A")
            old = signal.signal(sig, signal.SIG_DFL)
            try:
                with self.stop(lambda: os.kill(os.getpid(), sig)), mock.patch.object(links, "after_run") as told:
                    with self.assertRaises(SystemExit):
                        call_command("check_competitors", "--here", stdout=mock.Mock())
                self.assertIs(signal.getsignal(sig), signal.SIG_DFL)
            finally:
                signal.signal(sig, old)
            run = CheckRun.objects.latest("started")
            self.assertEqual((run.note, run.partial, run.finished is None), ("Interrupted", True, False))
            told.assert_not_called()
            # told once, by the next one
            run = self.check()
            self.assertEqual((run.note, run.pages_checked, Change.objects.count()), ("", 4, 1))

    def test_nohup_keeps_a_check_going(self):
        old = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        try:
            with self.stop(lambda: os.kill(os.getpid(), signal.SIGHUP)):
                call_command("check_competitors", "--here", stdout=mock.Mock())
        finally:
            signal.signal(signal.SIGHUP, old)
        self.assertEqual(CheckRun.objects.latest("started").note, "")


class NoLockTests(Base):
    def setUp(self):
        super().setUp()
        self.check()
        self.folder = tempfile.mkdtemp()
        patch = mock.patch.object(tempfile, "tempdir", self.folder)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.folder)
        self.path = os.path.join(self.folder, "rank-by-data-%s.lock" % running._lock_name(self.comp.domain))
        self.user = User.objects.create_user("owner", password="not-used-123", is_staff=True)

    def broken(self):
        Path(self.path).touch()
        os.chmod(self.path, 0)
        self.addCleanup(os.chmod, self.path, 0o600)
        self.addCleanup(Path(self.path).touch)

    def answers(self):
        self.client.force_login(self.user)
        base = "/api/s/mine.com/competitors/"
        return [self.client.get(base + path).status_code for path in ("", "check/", "%s/" % self.comp.pk)]

    def refused(self):
        with mock.patch.object(page_alerts, "after_run") as told, mock.patch.object(check.Fetcher, "_request") as asked:
            run = self.check()
        asked.assert_not_called()
        told.assert_called_once()
        self.assertEqual((run.note, run.partial, run.finished is None, run.pages_checked), (check.NO_LOCK, True, False, 0))
        self.assertEqual(self.answers(), [200] * 3)

    def test_a_lock_that_cannot_be_opened(self):
        self.broken()
        self.refused()
        self.assertIn(check.NO_LOCK, page_alerts._reasons())

    def test_a_folder_that_is_read_only(self):
        os.chmod(self.folder, 0o500)
        self.addCleanup(os.chmod, self.folder, 0o700)
        self.refused()

    def test_nobody_takes_over_a_living_check(self):
        run = CheckRun.objects.create(competitor=self.comp, started=timezone.now() - timedelta(minutes=5))
        self.broken()
        self.assertEqual(feed.running_runs(competitor=self.comp).count(), 1)
        self.assertEqual(self.answers(), [200] * 3)
        self.assertIsNone(self.check())
        run.refresh_from_db()
        self.assertIsNone(run.finished)
        # too old to be alive
        CheckRun.objects.filter(pk=run.pk).update(started=timezone.now() - timedelta(hours=7))
        self.assertEqual(feed.running_runs(competitor=self.comp).count(), 0)

    # the temp folder moved while a check ran
    def test_a_lock_in_another_folder(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        run = CheckRun.objects.create(competitor=self.comp, started=timezone.now() - timedelta(minutes=5))
        try:
            # or the file was deleted
            for lock in (["/elsewhere/x.lock", 7], [self.path, 7]):
                run.discovery = {"lock": [other.pid, *lock]}
                run.save()
                self.assertEqual(feed.running_runs(competitor=self.comp).count(), 1)
                self.assertIsNone(self.check())
        finally:
            other.kill()
            other.wait()
        self.assertEqual(feed.running_runs(competitor=self.comp).count(), 0)
        run.refresh_from_db()
        self.assertEqual(run.note, "Interrupted")
        self.assertEqual(self.check().note, "")

    # both looked before either wrote
    def test_two_folders_at_the_same_moment(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        real = check.take

        def late(domain):
            fd = real(domain)
            CheckRun.objects.create(competitor=self.comp, started=timezone.now(), discovery={"lock": [other.pid, "/elsewhere/x.lock", 7]})
            return fd

        try:
            with mock.patch.object(check, "take", late):
                self.assertIsNone(self.check())
            self.assertEqual(CheckRun.objects.filter(finished__isnull=True).count(), 1)
        finally:
            other.kill()
            other.wait()

    def test_a_running_check_says_where_its_lock_is(self):
        seen = []
        with mock.patch.object(check.Checker, "_execute", lambda c: seen.append(CheckRun.objects.get(pk=c.run.pk).discovery)):
            self.check()
        self.assertEqual(seen, [{"lock": [os.getpid(), self.path, os.stat(self.path).st_ino]}])

    def test_links_do_not_break_either(self):
        path = os.path.join(self.folder, "rank-by-data-%s.lock" % links._lock_name(self.comp))
        Path(path).touch()
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        self.assertIsNone(links.progress(self.comp))
        self.assertIsNone(links.check(self.comp))
        self.assertFalse(links.start(self.comp))


# another person watches the same domain
class SameDomainTests(Base):
    def setUp(self):
        super().setUp()
        other = Site.objects.create(name="Other", domain="other.com")
        self.twin = Competitor.objects.create(site=other, name="Twin", domain="www.example.com")

    def start(self, competitor=None):
        cache.clear()
        with mock.patch("competitors.jobs.spawn") as spawn:
            return (*actions.start_check(self.site, competitor), spawn.call_count)

    def test_it_says_so(self):
        end = hold_check(self, self.twin)
        CheckRun.objects.create(competitor=self.twin, started=timezone.now())
        busy = "A check of example.com is already running. Try again when it has finished."
        self.assertEqual(self.start(self.comp), (False, busy, 0))
        self.assertEqual(self.start(), (False, busy, 0))
        Competitor.objects.create(site=self.site, name="Third", domain="third.com")
        started, text, n = self.start()
        self.assertEqual((started, n), (True, 1))
        self.assertIn("A check of example.com is already running", text)
        end()
        self.assertEqual(self.start(self.comp)[0], True)


class LockedTests(TransactionTestCase):
    def setUp(self):
        patch = mock.patch("time.sleep")
        self.sleep = patch.start()
        self.addCleanup(patch.stop)
        self.site = Site.objects.create(name="Mine", domain="mine.com")

    def names(self):
        return list(Site.objects.order_by("pk").values_list("name", flat=True))

    def busy(self, times, error=LOCKED):
        errors = [error] * times

        def call():
            Site.objects.create(name="Two", domain="two.com")
            if errors:
                raise errors.pop()
            return "done"
        return call

    def test_a_locked_write_is_tried_again(self):
        self.assertEqual(db.write(self.busy(3)), "done")
        self.assertEqual((self.names(), self.sleep.call_count), (["Mine", "Two"], 3))

    def test_it_gives_up_and_leaves_nothing(self):
        for call in (self.busy(9), self.busy(1, OperationalError("no such table"))):
            with self.assertRaises(OperationalError):
                db.write(call)
            self.assertEqual(self.names(), ["Mine"])

    @skipUnless(connection.vendor == "sqlite", "only SQLite needs it")
    def test_the_first_statement_writes(self):
        with connection.execute_wrapper(lambda execute, sql, *a: seen.append(sql) or execute(sql, *a)):
            seen = []
            db.write(Site.objects.count)
        self.assertIn("UPDATE competitors_checkrun", seen[1 if seen[0].startswith("BEGIN") else 0])

    def test_watch_my_site_waits(self):
        real, errors = Competitor.monitor_own_site, [LOCKED, LOCKED]

        def monitor(site):
            made = real(site)
            if errors:
                raise errors.pop()
            return made
        with mock.patch.object(Competitor, "monitor_own_site", side_effect=monitor):
            actions.monitor_own(self.site)
        self.assertEqual(Competitor.objects.filter(is_own_site=True).count(), 1)


class LockedPageTests(Base):
    # every second write is locked once
    def test_no_page_is_lost(self):
        self.check()
        for path in "abcd":
            self.fake.pages["/" + path] = page(path.upper(), "New text", extra='<a href="/y">Y</a>')
        real, state = db.transaction.atomic, {"n": 0}
        kept = Snapshot.objects.create

        def create(**kw):
            made = kept(**kw)
            state["n"] += 1
            if state["n"] % 2:
                raise LOCKED
            return made

        def write(call, *args, **kw):
            for _ in range(3):
                try:
                    with real():
                        return call(*args, **kw)
                except OperationalError:
                    pass
        with mock.patch.object(check, "write", write), mock.patch.object(Snapshot.objects, "create", create):
            run = self.check()
        self.assertEqual((run.pages_checked, run.pages_failed, run.failures, run.changes.count()), (4, 0, [], 4))
        self.assertEqual(state["n"], 8)
        self.assertEqual(MonitoredPage.objects.filter(is_file=False, last_checked__gte=run.started).count(), 4)
        self.assertEqual(self.check().changes.count(), 0)


@override_settings(DEEPSEEK_API_KEY="")
@mock.patch("competitors.jobs.limit_self", mock.Mock())
class NightlyOrderTests(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Mine", domain="mine.com")
        self.all = [Competitor.objects.create(site=self.site, name=n, domain="%s.com" % n) for n in "abcde"]

    def ran(self, name, hours, note=""):
        start = timezone.now() - timedelta(hours=hours)
        comp = next(c for c in self.all if c.name == name)
        CheckRun.objects.create(competitor=comp, started=start, finished=start + timedelta(minutes=9), note=note)

    def order(self):
        seen = []

        def execute(checker):
            seen.append(checker.c.name)
        with mock.patch.object(check.Checker, "execute", execute):
            call_command("check_competitors", "--here", stdout=mock.Mock())
        return "".join(seen)

    def test_longest_waiting_first(self):
        self.assertEqual(self.order(), "abcde")
        for name, hours in (("a", 20), ("b", 22), ("c", 48), ("d", 24)):
            self.ran(name, hours)
        self.assertEqual(self.order(), "ecdba")

    def test_a_check_cut_off_is_not_finished(self):
        for name, hours in (("a", 20), ("b", 22), ("c", 48), ("d", 24), ("e", 23)):
            self.ran(name, hours)
        self.ran("c", 12, check.INTERRUPTED)
        self.assertEqual(self.order(), "cdeba")
        # one that always breaks blocks nobody
        self.ran("c", 2, check.INTERRUPTED)
        self.assertEqual(self.order(), "debac")

    def test_all_get_their_turn_when_the_night_is_short(self):
        seen = set()
        for night in range(3):
            for i, name in enumerate(self.order()[:2]):
                self.ran(name, 24 * (3 - night) - i)
                seen.add(name)
        self.assertEqual(seen, set("abcde"))
