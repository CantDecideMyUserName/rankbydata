import os
import threading
import time
from collections import Counter
from datetime import date, timedelta
from io import StringIO
from types import SimpleNamespace
from unittest import mock, skipUnless
from urllib.parse import unquote

import requests
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.utils import timezone

from tracker import parallel
from tracker.connections import service
from tracker.indexing import rotation
from tracker.management.commands import sync as sync_command
from tracker.models import (
    GoogleConnection, GscCountryDay, GscDeviceDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay,
    GscTypePageDay, GscTypeSiteDay, IndexInspection, IndexPage, IndexSetting, Site, SyncRun,
)
from tracker.sources import creds, google, inspection, limits

TODAY = date.today()
SITES, ACCOUNTS = 200, 20
VALUES = {"date": TODAY.isoformat(), "query": "word", "page": "https://a.test/", "country": "aus", "device": "MOBILE"}


def reply(status, body):
    return SimpleNamespace(status_code=status, text=str(body), json=lambda: body)


# answers like Google, keeps count
class FakeGoogle:
    def __init__(self, delay=0.004, slow=(), denied=(), dead=(), full=()):
        self.delay, self.slow = delay, set(slow)
        self.denied, self.dead, self.full = set(denied), set(dead), set(full)
        self.lock, self.now, self.most = threading.Lock(), Counter(), Counter()
        self.calls, self.last = Counter(), {}

    def session(self):
        return self

    def post(self, url, json=None, timeout=None):
        prop = json.get("siteUrl") or unquote(url.split("/sites/")[1].split("/")[0])
        with self.lock:
            self.calls[prop] += 1
            self.now.update((prop, "all"))
            for k, n in self.now.items():
                self.most[k] = max(self.most[k], n)
        try:
            time.sleep(0.1 if prop in self.slow else self.delay)
            return self.answer(prop, json)
        finally:
            with self.lock:
                self.now.subtract((prop, "all"))
                self.last[prop] = time.monotonic()

    def answer(self, prop, body):
        if prop in self.dead:
            raise requests.ConnectionError("gone")
        if prop in self.denied:
            return reply(403, {"error": {"message": "User does not have sufficient permission"}})
        if prop in self.full:
            return reply(429, {"error": {"message": "Quota exceeded"}})
        if "inspectionUrl" in body:
            return reply(200, {"inspectionResult": {"indexStatusResult": {
                "verdict": "PASS", "coverageState": "Submitted and indexed"}}})
        row = {"keys": [VALUES[d] for d in body["dimensions"]], "clicks": 1, "impressions": 10, "position": 3.0}
        return reply(200, {"rows": [row]})


# Google's status feed is real
def no_feed(case):
    case.enterContext(mock.patch.object(sync_command.fetch_google_updates, "fetch_safely"))


def prop(n):
    return f"sc-domain:s{n}.test"


def make_sites(count, accounts=ACCOUNTS):
    user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
    conns = [GoogleConnection.objects.create(owner=user, name=f"A{n}", client_email=f"a{n}@example.com", secret="x")
             for n in range(accounts)]
    return Site.objects.bulk_create([
        Site(name=f"s{n}", domain=f"s{n}.test", gsc_property=prop(n), google_conn=conns[n % accounts])
        for n in range(count)])


def synced_before(sites):
    # so this is no backfill
    old, row = TODAY - timedelta(days=1), {"clicks": 1, "impressions": 5, "position": 2}
    for model, more in ((GscSiteDay, {}), (GscQueryDay, {"query": "old"}), (GscPageDay, {"page": "https://a.test/o"}),
                        (GscCountryDay, {"country": "usa"}), (GscDeviceDay, {"device": "DESKTOP"}),
                        (GscTypeSiteDay, {"search_type": "news"}), (GscTypeSiteDay, {"search_type": "ai"}),
                        (GscTypeSiteDay, {"search_type": "ai_disc"}),
                        (GscTypePageDay, {"search_type": "news", "page": "p"}),
                        (GscQueryPageDay, {"query": "old", "page": "p"})):
        model.objects.bulk_create([model(site=s, date=old, **row, **more) for s in sites])


class AheadTests(SimpleTestCase):
    def ask(self, n):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
            self.asked.append(n)
        time.sleep(0.02 if n % 3 else 0.002)
        with self.lock:
            self.now -= 1
        if n == self.bad:
            raise ValueError("no answer")
        return [n] * self.size

    def setUp(self):
        self.lock, self.now, self.most, self.asked, self.bad, self.size = threading.Lock(), 0, 0, [], None, 1

    def test_side_by_side_but_in_order(self):
        got = list(parallel.ahead(range(40), self.ask))
        self.assertEqual(got, [(n, [n]) for n in range(40)])
        self.assertEqual(self.most, parallel.FETCHERS)

    def test_big_answers_come_one_by_one(self):
        self.size = 10
        with mock.patch.object(parallel, "MOST_ROWS", 10):
            self.assertEqual(len(list(parallel.ahead(range(12), self.ask))), 12)
        self.assertEqual(self.most, 1)

    def test_an_error_comes_after_the_answers_before_it(self):
        self.bad, got = 5, []
        with self.assertRaisesMessage(ValueError, "no answer"):
            for n, _ in parallel.ahead(range(400), self.ask):
                got.append(n)
        self.assertEqual(got, [0, 1, 2, 3, 4])
        time.sleep(0.1)
        self.assertLess(len(self.asked), 30)

    def test_the_account_goes_with_every_request(self):
        with creds.use_connections(google=7):
            got = list(parallel.ahead(range(6), lambda n: [creds.current_google()]))
        self.assertEqual({x for _, found in got for x in found}, {7})


class RunTests(SimpleTestCase):
    def test_every_item_once_and_never_too_many(self):
        now, most, lock = Counter(), Counter(), threading.Lock()

        def work(n):
            with lock:
                now["all"] += 1
                most["all"] = max(most["all"], now["all"])
            time.sleep(0.002)
            with lock:
                now["all"] -= 1
            return n * 2

        done, left = parallel.run(range(200), work, 8)
        self.assertEqual(sorted((i, out) for i, out, _ in done), [(n, n * 2) for n in range(200)])
        self.assertEqual((left, most["all"]), ([], 8))

    def test_slow_and_broken_items_do_not_hold_up_the_rest(self):
        finished = []

        def work(item):
            group, n = item
            if group == "slow":
                time.sleep(0.3)
            if group == "broken":
                raise OSError("no")
            finished.append(group)

        items = [("slow", n) for n in range(12)] + [("broken", n) for n in range(12)] + [("good", n) for n in range(100)]
        with self.assertLogs("tracker.parallel", "ERROR"):
            done, _ = parallel.run(items, work, 8, group=lambda i: i[0])
        self.assertEqual(len(done), 124)
        self.assertEqual(sum(isinstance(e, OSError) for _, _, e in done), 12)
        # 12 slow ones came first
        self.assertEqual(finished[:100].count("good"), 100)

    def test_time_is_up(self):
        done, left = parallel.run(range(50), lambda n: time.sleep(0.02), 2, seconds=0.1)
        self.assertEqual(len(done) + len(left), 50)
        self.assertGreater(len(left), 20)

    def test_lock(self):
        with parallel.hold(["test-a"]) as first, parallel.hold(["test-a"]) as second, \
                parallel.hold(["test-a", "test-b"]) as third:
            self.assertEqual((first, second, third), (True, False, True))
        with parallel.hold(["test-a"]) as again:
            self.assertTrue(again)


    def test_a_big_person_lets_the_next_one_in(self):
        ended = []

        def add(name, count):
            sites = [SimpleNamespace(pk=f"{name}{n}", domain=name, google_conn_id=name) for n in range(count)]
            parallel.run_sites("test", sites, lambda s: time.sleep(0.05) or ended.append(s.domain), 1, slots="test",
                               lock_name=lambda s: s.pk, share=True)

        with mock.patch.object(parallel, "POLL", 0.02):
            big = threading.Thread(target=add, args=("big", 8))
            big.start()
            time.sleep(0.03)
            add("small", 1)
            big.join()
        self.assertEqual(len(ended), 9)
        self.assertLess(ended.index("small"), 4)


class LockNameTests(SimpleTestCase):
    def tags(self, name):
        with mock.patch.dict(connection.settings_dict, NAME=name):
            with mock.patch("os.getpid", return_value=1):
                one = service.site_lock("sync", 1)
            with mock.patch("os.getpid", return_value=2):
                return one, service.site_lock("sync", 1)

    def test_two_test_runs_do_not_share_locks(self):
        one, two = self.tags("file:memorydb_default?mode=memory&cache=shared")
        self.assertNotEqual(one, two)

    def test_every_process_shares_the_locks_of_a_real_database(self):
        one, two = self.tags("/srv/db.sqlite3")
        self.assertEqual(one, two)


class LimitTests(SimpleTestCase):
    def setUp(self):
        self.time = 1000.0
        limits._next.clear()
        self.addCleanup(limits._next.clear)
        self.enterContext(mock.patch.object(limits, "clock", lambda: self.time))
        self.enterContext(mock.patch.object(limits, "sleep", self.sleep))

    def sleep(self, seconds):
        self.time += seconds

    # most calls in a minute
    def busiest(self, kind, asks):
        times = []
        for account, name in asks:
            with creds.use_connections(google=account):
                limits.wait(kind, name)
            times.append(self.time)
        return max(sum(1 for t in times[i:i + 45000] if t < times[i] + 60) for i in range(0, len(times), 97))

    def test_google_limits(self):
        n = 5000
        self.assertLessEqual(self.busiest("search", [(k, "same") for k in range(n)]), 1200)
        self.assertLessEqual(self.busiest("search", [(1, f"p{k}") for k in range(n)]), 1200)
        self.assertLessEqual(self.busiest("search", [(k, f"q{k}") for k in range(60000)]), 40000)
        self.assertLessEqual(self.busiest("inspect", [(k, "same") for k in range(n)]), 600)
        self.assertLessEqual(self.busiest("inspect", [(k, f"p{k}") for k in range(30000)]), 15000)
        self.assertLessEqual(self.busiest("other", [(1, "")] * 1000), 200)

    def test_one_account_does_not_slow_another(self):
        for _ in range(700):
            limits._reserve(("search", "account", 1), 600, self.time)
        before = self.time
        with creds.use_connections(google=2):
            limits.wait("search", "other")
        self.assertEqual(self.time, before)

    def test_time_limit(self):
        with limits.time_limit(100):
            limits.check_time()
            with limits.time_limit(5000):
                self.time += 101
                for call in (lambda: google.post("https://www.googleapis.com/x", {}), lambda: google.get("https://x"),
                             lambda: inspection.inspect("sc-domain:a.test", "https://a.test/")):
                    self.assertRaises(limits.TimeUp, call)
        limits.check_time()


class SignInTests(TestCase):
    def test_slow_sign_in_blocks_only_itself(self):
        self.addCleanup(creds._google.clear)
        go, order = threading.Event(), []
        slow = SimpleNamespace(valid=False, token="slow", refresh=lambda r: go.wait(5) and order.append("slow"))
        creds._google[901] = (1, slow)
        creds._google[902] = (1, SimpleNamespace(valid=True, token="quick"))
        row = SimpleNamespace(updated=1, kind="bot", needs_reconnect=False, live=True)

        def token(conn):
            with creds.use_connections(google=conn):
                order.append(creds.google_token([]))

        with mock.patch.object(GoogleConnection.objects, "filter") as rows:
            rows.return_value.only.return_value.first.return_value = row
            first = threading.Thread(target=token, args=(901,))
            first.start()
            time.sleep(0.05)
            second = threading.Thread(target=token, args=(902,))
            second.start()
            second.join(2)
            self.assertEqual(order, ["quick"])
            go.set()
            first.join(2)
        self.assertEqual(order, ["quick", "slow", "slow"])


class OneByOneTests(TestCase):
    def setUp(self):
        no_feed(self)
        self.sites = make_sites(6, accounts=2)
        synced_before(self.sites)

    def sync(self, fake):
        out = StringIO()
        with mock.patch.object(google, "session", fake.session), mock.patch.object(google, "time"):
            try:
                call_command("sync", "--source", "gsc", "--datasets", "core", "--no-reports", "--workers", "1", stdout=out)
            except SystemExit as e:
                out.write(str(e))
        return out.getvalue()

    def test_failing_sites_do_not_stop_the_rest(self):
        text = self.sync(FakeGoogle(delay=0, denied=[prop(0)], dead=[prop(1)]))
        ok = SyncRun.objects.filter(ok=True).values_list("site__domain", flat=True)
        self.assertEqual(sorted(ok), [f"s{n}.test" for n in range(2, 6)])
        self.assertIn("2 sync runs failed", text)

    def test_busy_site_is_left_to_the_other_run(self):
        fd = service.lock(service.site_lock("sync", self.sites[2].pk))
        try:
            with mock.patch.object(parallel, "BUSY_WAIT", 0):
                text = self.sync(FakeGoogle(delay=0))
        finally:
            os.close(fd)
        self.assertIn("s2.test: skipped, another run is still working on it", text)
        self.assertFalse(SyncRun.objects.filter(site=self.sites[2]).exists())
        self.assertEqual(SyncRun.objects.filter(ok=True).count(), 5)

    def test_order(self):
        now = timezone.now()
        for n, (hours, ok) in enumerate(((6, True), (9, True), (7, False), (30, False), (8, True)), 1):
            run = SyncRun.objects.create(site=self.sites[n], source="gsc", ok=ok)
            SyncRun.objects.filter(pk=run.pk).update(started=now - timedelta(hours=hours))
        order = [s.domain[1] for s in sync_command.in_order(self.sites)]
        # old failures get their turn
        self.assertEqual(order, ["0", "4", "2", "5", "1", "3"])

    def test_site_that_takes_too_long(self):
        with mock.patch.object(sync_command, "SITE_SECONDS", -1):
            text = self.sync(FakeGoogle(delay=0))
        self.assertIn("this site took too long", text)
        self.assertEqual(SyncRun.objects.filter(ok=False, finished__isnull=False).count(), 6)

    def test_paused_or_removed_while_waiting(self):
        Site.objects.filter(pk=self.sites[0].pk).update(active=False)
        opts = {"backfill": False, "no_reports": True, "pending": False}
        self.assertEqual(sync_command.Command().run_site(self.sites[0], ["gsc"], opts, True, []), 0)
        self.assertFalse(SyncRun.objects.exists())


@skipUnless(connection.vendor == "postgresql", "SQLite takes one writer")
class ManySitesTests(TransactionTestCase):
    def setUp(self):
        no_feed(self)
        self.enterContext(mock.patch.object(google, "time"))
        self.enterContext(mock.patch.object(rotation, "PACE_SECONDS", 0))
        limits._next.clear()

    def use(self, fake):
        self.enterContext(mock.patch.object(google, "session", fake.session))
        return fake

    def test_sync_of_200_sites(self):
        sites = make_sites(SITES)
        synced_before(sites)
        # first in line: a slow account
        slow = [n for n in range(SITES) if n % ACCOUNTS == 0]
        others = [s for n, s in enumerate(sites) if n not in slow]
        SyncRun.objects.bulk_create([SyncRun(site=s, source="gsc", ok=True, finished=timezone.now()) for s in others])
        first = SyncRun.objects.count()
        fake = self.use(FakeGoogle(slow=map(prop, slow), denied=[prop(1)], dead=[prop(2)]))
        with self.assertRaisesMessage(SystemExit, "10 sync runs failed"):
            call_command("sync", "--source", "gsc", "--no-reports", "--workers", "8", stdout=StringIO())
        runs = SyncRun.objects.filter(pk__gt=0).order_by()
        self.assertEqual(runs.count() - first, SITES * 6)
        self.assertEqual(set(runs.filter(ok=False).values_list("site__domain", flat=True)), {"s1.test", "s2.test"})
        self.assertEqual(GscQueryDay.objects.filter(date=TODAY, query="word").count(), SITES - 2)
        self.assertEqual(GscQueryPageDay.objects.filter(date=TODAY).count(), SITES - 2)
        # never twice, never above 8
        self.assertLessEqual(max(fake.most[prop(n)] for n in range(SITES)), parallel.FETCHERS)
        self.assertLessEqual(fake.most["all"], 8 * parallel.FETCHERS)
        self.assertGreater(fake.most["all"], 2)
        # others keep half the places
        first_slow = min(fake.last[prop(n)] for n in slow)
        self.assertGreater(sum(fake.last[prop(n)] < first_slow for n in range(SITES)), 10)

    def test_two_runs_at_the_same_time(self):
        synced_before(make_sites(40))
        fake = self.use(FakeGoogle())

        def run():
            try:
                call_command("sync", "--source", "gsc", "--no-reports", "--workers", "6", stdout=StringIO())
            finally:
                connection.close()

        with mock.patch.object(parallel, "POLL", 0.01):
            both = [threading.Thread(target=run) for _ in range(2)]
            [t.start() for t in both]
            [t.join() for t in both]
        self.assertLessEqual(max(fake.most[prop(n)] for n in range(40)), parallel.FETCHERS)
        self.assertLessEqual(fake.most["all"], 6 * parallel.FETCHERS)
        self.assertEqual(SyncRun.objects.filter(ok=True).count(), 2 * 40 * 6)
        self.assertEqual(GscQueryDay.objects.filter(date=TODAY).count(), 40)

    def test_index_checks_of_200_sites(self):
        sites = make_sites(SITES)
        # two people with one property
        Site.objects.filter(pk=sites[5].pk).update(gsc_property=prop(4))
        now = timezone.now()
        IndexSetting.objects.bulk_create([IndexSetting(site=s, enabled=True, discovered_at=now) for s in sites])
        IndexPage.objects.bulk_create([IndexPage(site=s, url=f"https://{s.domain}/{k}", first_seen=now)
                                       for s in sites for k in range(4)])
        IndexSetting.objects.filter(site=sites[4]).update(
            quota_day=rotation.quota_day(), quota_used=rotation.QUOTA_CAP - 5, daily_limit=2000)
        fake = self.use(FakeGoogle(0.03, slow=[prop(0)], denied=[prop(1)], full=[prop(2)]))
        out = StringIO()
        call_command("inspect_urls", "--workers", "20", stdout=out)
        seen = Counter(IndexInspection.objects.values_list("page__site__domain", flat=True))
        for n in range(SITES):
            if n not in (1, 2, 4, 5):
                self.assertEqual(seen[f"s{n}.test"], 4, n)
        # both shared 5 checks
        self.assertEqual((seen["s4.test"] + seen["s5.test"], fake.calls[prop(4)]), (5, 5))
        self.assertEqual((seen["s1.test"], seen["s2.test"], fake.calls[prop(2)]), (0, 0, 1))
        self.assertEqual({fake.most[prop(n)] for n in range(SITES) if n != 5}, {1})
        self.assertLessEqual(fake.most["all"], 20)
        self.assertGreater(fake.most["all"], 6)

    def test_quota_is_exact_with_many_at_once(self):
        site = make_sites(1, accounts=1)[0]
        IndexSetting.objects.create(site=site, enabled=True, daily_limit=30)
        got = []

        def ask():
            try:
                for _ in range(10):
                    got.append(rotation.take_quota(IndexSetting.objects.select_related("site").get(site=site)))
            finally:
                connection.close()

        threads = [threading.Thread(target=ask) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((len(got), sum(got)), (80, 30))
