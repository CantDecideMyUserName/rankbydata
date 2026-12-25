import os
import subprocess
import sys
from datetime import timedelta
from io import StringIO
from unittest import mock
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from competitors import actions, conf, jobs
from competitors.models import CheckRun, Competitor
from tracker.models import BingConnection, GoogleConnection, Site

from .helpers import hold_check

COMMAND = "competitors.management.commands.check_competitors"


class FakeProc:
    def __init__(self, polls=0, code=0):
        self.polls, self.code = polls, code
        self.killed = False

    def poll(self):
        if self.killed or self.polls == 0:
            return self.code
        self.polls -= 1

    def kill(self):
        self.killed = True

    def wait(self):
        pass


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        # other test runs share /tmp
        for target, value in (("tracker.connections.service.db_tag", uuid4().hex), ("signal.signal", None)):
            patcher = mock.patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.users = 0

    def owned_site(self, domain, user=None, **kw):
        self.users += 1
        user = user or User.objects.create_user("user%s" % self.users, **kw)
        return Site.objects.create(name=domain, domain=domain, bing_conn=BingConnection.objects.create(
            owner=user, secret="x"))

    def watch(self, site, domain, last=None, **kw):
        c = Competitor.objects.create(site=site, name=domain, domain=domain, **kw)
        if last is not None:
            started = timezone.now() - timedelta(days=last)
            CheckRun.objects.create(competitor=c, started=started, finished=started)
        return c


class JobTests(Base):
    def setUp(self):
        super().setUp()
        # a test keeps one connection
        kept = mock.patch(COMMAND + ".close_old_connections")
        kept.start()
        self.addCleanup(kept.stop)

    def job(self, start, *args):
        out, err = StringIO(), StringIO()
        ids = []

        def child(argv):
            ids.append(int(argv[argv.index("--competitor") + 1]))
            return start(Competitor.objects.get(pk=ids[-1]))

        with mock.patch("competitors.jobs.child", side_effect=child), mock.patch(COMMAND + ".POLL", 0.001), \
                mock.patch("competitors.jobs.at_once", return_value=conf.get("JOB_CHECKS")):
            try:
                call_command("check_competitors", *args, stdout=out, stderr=err)
                code = 0
            except CommandError as e:
                code = str(e)
        self.assertEqual(len(ids), len(set(ids)))
        return code, list(Competitor.objects.in_bulk(ids)[pk].domain for pk in ids), out.getvalue(), err.getvalue()

    @override_settings(COMPETITORS_MAX_RUN_SECONDS=0.1, COMPETITORS_KILL_MARGIN=0.2, COMPETITORS_JOB_CHECKS=1)
    def test_a_check_that_hangs_is_stopped_and_the_next_one_runs(self):
        site = self.owned_site("a.com")
        stuck, fine = self.watch(site, "stuck.com", last=2), self.watch(site, "fine.com", last=1)
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

        def start(c):
            done = timezone.now() if c == fine else None
            CheckRun.objects.create(competitor=c, started=timezone.now(), finished=done, pages_checked=25)
            return proc if c == stuck else FakeProc()

        code, order, _, err = self.job(start)
        self.assertEqual((code, order), ("1 competitor checks failed.", ["stuck.com", "fine.com"]))
        self.assertEqual(err, "stuck.com: stopped\n")
        self.assertEqual(proc.returncode, -9)
        run = stuck.runs.first()
        self.assertTrue(run.finished and run.partial)
        self.assertEqual((run.note, run.pages_checked), ("Interrupted", 25))
        self.assertEqual(fine.runs.first().note, "")

    def test_a_check_that_dies_is_closed(self):
        c = self.watch(self.owned_site("a.com"), "dies.com")
        other = CheckRun.objects.create(competitor=c, started=timezone.now() - timedelta(hours=7))

        def start(c):
            CheckRun.objects.create(competitor=c, started=timezone.now())
            return FakeProc(code=-9)

        code, _, _, err = self.job(start)
        self.assertEqual((code, err), ("1 competitor checks failed.", "dies.com: ended with code -9\n"))
        self.assertTrue(c.runs.first().partial)
        # its lock is free, so it died too
        other.refresh_from_db()
        self.assertEqual((other.note, other.partial), ("Interrupted", True))
        with mock.patch("competitors.jobs.spawn", return_value=1):
            self.assertTrue(actions.start_check(c.site, c)[0])

    def test_a_stopped_job_closes_its_checks(self):
        c = self.watch(self.owned_site("a.com"), "slow.com")
        proc = FakeProc(polls=1000)

        def start(c):
            CheckRun.objects.create(competitor=c, started=timezone.now())
            return proc

        with mock.patch("time.sleep", side_effect=SystemExit(1)), self.assertRaises(SystemExit):
            self.job(start)
        self.assertTrue(proc.killed)
        self.assertEqual(c.runs.first().note, "Interrupted")

    @override_settings(COMPETITORS_JOB_CHECKS=3)
    def test_several_at_once_never_two_on_one_domain(self):
        for n in range(4):
            site = self.owned_site("s%s.com" % n)
            for domain in ("shared.com", "www.shared.com", "own%s.com" % n):
                self.watch(site, domain)
        live, most = {}, []

        def start(c):
            for proc in [p for p in live if p.polls == 0]:
                del live[proc]
            hosts = [h for other in live.values() for h in other.hosts]
            self.assertTrue(c.hosts.isdisjoint(hosts))
            proc = FakeProc(polls=5)
            live[proc] = c
            most.append(len(live))
            return proc

        code, order, _, _ = self.job(start)
        self.assertEqual((code, len(order), max(most)), (0, 12, 3))

    def test_accounts_take_turns_oldest_first(self):
        big, small, new = (self.owned_site(d) for d in ("big.com", "small.com", "new.com"))
        for n in range(4):
            self.watch(big, "big%s.com" % n, last=20 - n)
        self.watch(small, "small0.com", last=1)
        self.watch(small, "small1.com", last=3)
        self.watch(new, "new0.com")
        with override_settings(COMPETITORS_JOB_CHECKS=1):
            order = self.job(lambda c: FakeProc())[1]
        self.assertEqual(
            order, ["new0.com", "big0.com", "small1.com", "big1.com", "small0.com", "big2.com", "big3.com"])

    def test_a_free_place_goes_to_the_account_with_fewest(self):
        big, small = self.owned_site("big.com"), self.owned_site("small.com")
        rows = [self.watch(big, "a.com"), self.watch(big, "b.com"), self.watch(big, "c.com"), self.watch(small, "d.com")]
        for c in rows:
            c.account = c.site.bing_conn.owner_id
        self.assertEqual(jobs.pick(rows[1:], rows[:1]), rows[3])
        self.assertEqual(jobs.pick(rows[1:3], [rows[0], rows[3]]), rows[1])
        self.assertIsNone(jobs.pick([], rows))

    def test_a_domain_checked_elsewhere_waits(self):
        site = self.owned_site("a.com")
        busy, free = self.watch(site, "busy.com", last=5), self.watch(site, "free.com", last=1)
        other = self.watch(self.owned_site("b.com"), "www.busy.com", active=False)
        end = hold_check(self, other)
        by_hand = CheckRun.objects.create(competitor=other, started=timezone.now())

        def start(c):
            if c == free:
                by_hand.finished = timezone.now()
                by_hand.save()
                end()
            return FakeProc()

        self.assertEqual(self.job(start)[:2], (0, ["free.com", "busy.com"]))
        by_hand.finished = None
        by_hand.save()
        hold_check(self, other)
        code, order, out, _ = self.job(lambda c: FakeProc())
        self.assertEqual((code, order), (0, ["free.com"]))
        self.assertIn("busy.com: a check is already running", out)

    def test_nothing_new_starts_when_time_is_up(self):
        self.watch(self.owned_site("a.com"), "late.com")
        with override_settings(COMPETITORS_JOB_SECONDS=30 * 60 + 500):
            code, order, out, _ = self.job(lambda c: FakeProc())
        self.assertEqual((code, order), (0, []))
        self.assertIn("Out of time, 1 checks left.", out)

    def test_a_late_check_gets_the_time_that_is_left(self):
        c = self.watch(self.owned_site("a.com"), "late.com")
        with override_settings(COMPETITORS_JOB_SECONDS=30 * 60 + 1000), \
                mock.patch("competitors.jobs.child", return_value=FakeProc()) as child:
            call_command("check_competitors", "--no-triage", "--max-pages", "7", stdout=StringIO())
        argv = child.call_args.args[0]
        self.assertEqual(argv[:4], ["--here", "--competitor", str(c.pk), "--seconds"])
        self.assertTrue(990 <= int(argv[4]) <= 1000)
        self.assertEqual(argv[5:], ["--max-pages", "7", "--no-triage"])

    def test_removed_and_paused_while_waiting(self):
        site = self.owned_site("a.com")
        self.watch(site, "first.com", last=3)
        gone, paused = self.watch(site, "gone.com", last=2), self.watch(site, "paused.com", last=1)

        def start(c):
            Competitor.objects.filter(pk=gone.pk).delete()
            Competitor.objects.filter(pk=paused.pk).update(active=False)
            return FakeProc()

        with override_settings(COMPETITORS_JOB_CHECKS=1):
            self.assertEqual(self.job(start)[:2], (0, ["first.com"]))

    def test_how_many_at_once(self):
        with mock.patch("competitors.jobs.connection") as connection:
            for vendor, want in (("postgresql", 4), ("sqlite", 1)):
                connection.vendor = vendor
                self.assertEqual(jobs.at_once(), want)

    def test_limits_of_a_check(self):
        with mock.patch("os.nice"), mock.patch("signal.alarm") as alarm, \
                mock.patch("resource.setrlimit", side_effect=ValueError) as limit:
            jobs.limit_self(70)
        alarm.assert_called_once_with(70)
        self.assertEqual(limit.call_args.args[1], (450 * 2**20,) * 2)


class PlaceTests(Base):
    def setUp(self):
        super().setUp()
        self.held = []
        self.addCleanup(self.let_go)
        patcher = mock.patch("competitors.jobs.spawn", side_effect=self.spawn)
        self.spawned = patcher.start()
        self.addCleanup(patcher.stop)

    # running checks keep their locks
    def spawn(self, args, keep_fds=()):
        for fd in keep_fds:
            self.held.append(os.dup(fd))
        return 1

    def let_go(self):
        for fd in self.held:
            os.close(fd)

    def start(self, site, domain=None):
        cache.clear()
        return actions.start_check(site, domain and self.watch(site, domain))

    def test_two_at_once_for_one_account(self):
        user = User.objects.create_user("shop")
        one, two = self.owned_site("one.com", user), self.owned_site("two.com", user)
        self.assertTrue(self.start(one, "a.com")[0])
        self.assertTrue(self.start(two, "b.com")[0])
        self.assertEqual(
            self.start(one, "c.com"), (False, "You already have 2 checks running. Try again when one ends."))
        self.assertFalse(jobs.is_pending(one))
        self.assertTrue(self.start(self.owned_site("other.com"), "d.com")[0])
        self.assertEqual(self.spawned.call_count, 3)

    @override_settings(COMPETITORS_MAX_RUNNING=3)
    def test_limit_for_the_whole_server(self):
        for n in range(3):
            self.assertTrue(self.start(self.owned_site("s%s.com" % n), "x.com")[0])
        self.assertEqual(
            self.start(self.owned_site("late.com"), "x.com"),
            (False, "Too many checks are running right now. Try again in a few minutes."))
        self.assertEqual(self.spawned.call_count, 3)

    def wait(self, site, domain):
        cache.clear()
        c = self.watch(site, domain)
        started = actions.start_check(site, c)[0] or actions.wait_turn(c)
        return c, started

    def waiting(self):
        return list(Competitor.objects.filter(waiting__isnull=False).order_by("waiting").values_list("domain", flat=True))

    # the oldest check ends
    def end(self):
        first, self.held[:] = self.held[:2], self.held[2:]
        copies = ",".join(str(os.dup(fd)) for fd in first)
        for fd in first:
            os.close(fd)
        with mock.patch(COMMAND + ".Command.check_all"):
            call_command("check_competitors", "--competitor", "1", "--places", copies)

    def started(self):
        return [Competitor.objects.get(pk=call.args[0][1]).domain for call in self.spawned.call_args_list]

    def test_the_next_one_starts_when_a_check_ends(self):
        user = User.objects.create_user("shop")
        one, two = self.owned_site("one.com", user), self.owned_site("two.com", user)
        got = [self.wait(s, d)[1] for s, d in ((one, "a.com"), (one, "b.com"), (one, "c.com"), (two, "d.com"))]
        self.assertEqual((got, self.waiting()), ([True, True, False, False], ["c.com", "d.com"]))
        self.end()
        self.assertEqual((self.started(), self.waiting()), (["a.com", "b.com", "c.com"], ["d.com"]))
        self.end()
        self.end()
        self.assertEqual((self.started()[3:], self.waiting()), (["d.com"], []))

    @override_settings(COMPETITORS_MAX_RUNNING=1)
    def test_waits_for_another_account(self):
        self.wait(self.owned_site("one.com"), "a.com")
        self.assertFalse(self.wait(self.owned_site("two.com"), "b.com")[1])
        paused = self.wait(self.owned_site("three.com"), "c.com")[0]
        Competitor.objects.filter(pk=paused.pk).update(active=False)
        self.end()
        self.assertEqual(self.started(), ["a.com", "b.com"])
        self.end()
        self.assertEqual(self.started(), ["a.com", "b.com"])

    def test_two_checks_that_end_together(self):
        user = User.objects.create_user("shop")
        site = self.owned_site("one.com", user)
        for d in ("a.com", "b.com", "c.com", "d.com", "e.com"):
            self.wait(site, d)
        real, other = jobs._start, []

        # the other job looks at the same moment
        def start(*args):
            if not other:
                other.append(1)
                jobs.start_waiting()
            return real(*args)

        for fd in self.held:
            os.close(fd)
        self.held.clear()
        with mock.patch("competitors.jobs._start", side_effect=start):
            jobs.start_waiting()
        self.assertEqual(sorted(self.started()[2:]), ["d.com", "e.com"])
        self.assertEqual((self.waiting(), len(self.held)), (["c.com"], 4))

    def test_a_start_that_fails_keeps_the_place_in_the_queue(self):
        site = self.owned_site("one.com", User.objects.create_user("shop"))
        c = self.watch(site, "a.com")
        with mock.patch("competitors.jobs.spawn", side_effect=OSError("no memory")):
            with self.assertLogs("competitors.actions", "ERROR"):
                self.assertFalse(actions.wait_turn(c))
            with self.assertRaises(OSError):
                jobs.start_waiting()
        self.assertEqual(self.waiting(), ["a.com"])
        self.assertEqual((jobs.start_waiting(), self.waiting()), (1, []))

    def test_removed_meanwhile(self):
        site = self.owned_site("one.com", User.objects.create_user("shop"))
        gone = self.wait(site, "a.com") and self.wait(site, "b.com") and self.wait(site, "c.com")[0]
        self.wait(site, "d.com")
        gone.delete()
        self.end()
        self.assertEqual(self.started(), ["a.com", "b.com", "d.com"])

    def test_a_killed_check_leaves_nobody_behind(self):
        site = self.owned_site("one.com", User.objects.create_user("shop"))
        for d in ("a.com", "b.com", "c.com"):
            self.wait(site, d)
        with mock.patch("tracker.connections.service.start_backfill", return_value=[]):
            out = StringIO()
            call_command("account_cleanup", "--hourly", stdout=out)
            self.assertIn("started 0 waiting checks", out.getvalue())
            for fd in self.held[:2]:
                os.close(fd)
            del self.held[:2]
            call_command("account_cleanup", "--hourly", stdout=out)
        self.assertIn("started 1 waiting checks", out.getvalue())
        self.assertEqual(self.started()[2:], ["c.com"])

    def test_waits_for_the_same_domain(self):
        site, other = self.owned_site("one.com"), self.owned_site("two.com")
        with mock.patch("competitors.running.is_running", return_value=True):
            self.assertFalse(self.wait(site, "a.com")[1])
        self.assertTrue(self.wait(other, "b.com")[1])
        self.assertEqual(self.waiting(), ["a.com"])
        self.end()
        self.assertEqual(self.started(), ["b.com", "a.com"])

    def test_places_come_back(self):
        site = self.owned_site("one.com")
        with mock.patch("competitors.jobs.spawn", return_value=1) as spawn:
            for n in range(6):
                self.assertTrue(self.start(site, "x%s.com" % n)[0])
        self.assertEqual(spawn.call_count, 6)


class LockTests(Base):
    def test_a_check_keeps_its_place_until_it_ends(self):
        site = self.owned_site("one.com")
        procs = []
        real = subprocess.Popen

        def popen(cmd, **kw):
            procs.append(real([sys.executable, "-c", "input()"], **{**kw, "stdin": subprocess.PIPE}))
            return procs[-1]

        with mock.patch("competitors.jobs.subprocess.Popen", side_effect=popen):
            answers = []
            for n in range(3):
                cache.clear()
                answers.append(actions.start_check(site, self.watch(site, "x%s.com" % n))[0])
            self.assertEqual(answers, [True, True, False])
            for proc in procs:
                proc.kill()
                proc.communicate()
            cache.clear()
            self.assertTrue(actions.start_check(site, Competitor.objects.first())[0])
        procs[-1].kill()
        procs[-1].communicate()


@override_settings(COMPETITORS_MAX_COMPETITORS=3)
class CountTests(Base):
    TOO_MANY = "You can monitor up to 3 sites. Remove one to add another."

    def add(self, site, domain):
        return actions.add_competitor(site, {"domain": domain, "scope": "all"})

    def test_all_sites_of_an_account_count_together(self):
        user = User.objects.create_user("shop")
        one, two = self.owned_site("one.com", user), self.owned_site("two.com", user)
        two.google_conn = GoogleConnection.objects.create(owner=user, name="g", client_email="g@x.com", secret="x")
        two.save()
        self.add(one, "a.com")
        first = self.add(two, "b.com")
        actions.monitor_own(two)
        for call in (lambda: self.add(one, "c.com"), lambda: self.add(two, "c.com"), lambda: actions.monitor_own(one)):
            with self.assertRaisesMessage(actions.BadInput, self.TOO_MANY):
                call()
        self.assertEqual(Competitor.objects.count(), 3)
        # already there
        self.assertTrue(actions.monitor_own(two).is_own_site)
        actions.delete_competitor(first)
        self.add(one, "c.com")
        self.add(self.owned_site("other.com"), "a.com")

    def test_admins_and_server_sites_have_no_limit(self):
        for site in (self.owned_site("boss.com", is_staff=True), Site.objects.create(name="S", domain="server.com")):
            for n in range(5):
                self.add(site, "x%s.com" % n)
        self.assertEqual(Competitor.objects.count(), 10)

    @override_settings(COMPETITORS_MAX_PAGES=500)
    def test_page_limit(self):
        def save(c, pages):
            return actions.update_competitor(c, {"name": "x", "scope": "all", "max_pages": pages}).max_pages

        mine = self.watch(self.owned_site("one.com"), "a.com")
        self.assertEqual(save(mine, "500"), 500)
        with self.assertRaisesMessage(actions.BadInput, "Up to 500 pages."):
            save(mine, "501")
        self.assertEqual(save(self.watch(self.owned_site("boss.com", is_staff=True), "a.com"), "20000"), 20000)
