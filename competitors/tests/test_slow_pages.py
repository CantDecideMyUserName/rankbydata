from datetime import timedelta
from unittest import mock

import requests
from django.test import override_settings

from competitors import check, fetch
from competitors.check import Checker
from competitors.models import Change, CheckRun, MonitoredPage
from competitors.review import status_rows

from .helpers import HTML
from .test_capture import page
from .test_trouble import DOWN, GONE, Days

BUSY = (503, {**HTML, "Retry-After": "120"}, "")
LIMITED = (429, {**HTML, "Retry-After": "120"}, "")


# time passes as on a real server
class Nights(Days):
    pause = 1.5

    def setUp(self):
        super().setUp()
        self.limit = 0
        real = fetch.Watchdog

        def watch(seconds):
            self.limit = seconds
            return real(3600)

        patch = mock.patch("competitors.fetch.Watchdog", side_effect=watch)
        patch.start()
        self.addCleanup(patch.stop)

    def hang(self, request):
        self.fake_clock.now += self.limit
        raise requests.Timeout()

    def night(self, **kw):
        self.now += timedelta(days=1)
        fetcher, self.adapter, self.fake_clock = self.fake.fetcher(delay=self.pause)
        self.began = self.fake_clock.now
        with mock.patch("django.utils.timezone.now", return_value=self.now):
            run = Checker(self.comp, fetcher=fetcher, triage=False, **kw).execute()
        self.took = self.fake_clock.now - self.began
        return run

    def unread(self, bad):
        read = MonitoredPage.objects.filter(is_file=False, last_checked=self.now).values_list("url", flat=True)
        return len({self.url(p) for p in self.fake.pages if p not in bad} - set(read))

    def asked(self, path):
        return self.adapter.urls().count(self.url(path))


@override_settings(COMPETITORS_MAX_RUN_SECONDS=1080)
class SlowPagesTests(Nights):
    # a tenth of the real size and time
    def nights(self, answer, bad, good, n=4):
        self.site_of(good + len(bad))
        with override_settings(COMPETITORS_MAX_RUN_SECONDS=10_800):
            self.night()
        self.put(answer, *bad)
        out = []
        for _ in range(n):
            self.night()
            out.append(self.unread(bad))
            self.assertLessEqual(self.took, 1081)
        return out

    def test_half_of_the_pages_never_answer(self):
        self.assertEqual(self.nights(self.hang, ["/p%03d" % i for i in range(0, 60, 2)], 30), [0] * 4)

    def test_pages_that_ask_to_wait(self):
        for bad in (range(6), range(0, 60, 10)):
            MonitoredPage.objects.all().delete()
            self.assertEqual(self.nights(BUSY, ["/p%03d" % i for i in bad], 54), [0] * 4)

    def test_pages_that_say_too_many_requests(self):
        self.assertEqual(self.nights(LIMITED, ["/p%03d" % i for i in range(0, 60, 10)], 54), [0] * 4)

    def test_many_server_errors(self):
        self.assertEqual(self.nights(DOWN, ["/p%03d" % i for i in range(10, 40)], 370), [0] * 4)


class OrderTests(Nights):
    def test_known_bad_pages_get_one_try_after_the_good_ones(self):
        self.site_of(30)
        self.night()
        bad = ["/p003", "/p010", "/p020"]
        for answer in (DOWN, self.hang, BUSY, GONE):
            self.put(answer, *bad)
            for _ in range(3):
                self.night()
            urls = [u for u in self.adapter.urls() if "/p0" in u]
            self.assertEqual(set(urls[:27]) & {self.url(p) for p in bad}, set())
            self.assertEqual([self.asked(p) for p in bad], [1, 1, 1])
            self.assertLessEqual(len(urls), 31)

    def test_a_new_failure_gets_more_tries_at_the_end(self):
        self.site_of(30)
        self.night()
        self.put([(502, HTML, ""), (502, HTML, ""), (200, HTML, page("P4", "Text 4"))], "/p004")
        run = self.night()
        self.assertEqual((run.changes.count(), run.pages_checked, run.pages_failed, run.failures), (0, 30, 0, []))
        self.assertEqual([u for u in self.adapter.urls()].index(self.url("/p005")), 7)
        self.assertGreater(self.took, 40)

    def test_a_capped_check_leaves_room_for_bad_pages(self):
        self.site_of(60)
        self.night()
        bad = ["/p%03d" % i for i in range(5)]
        self.put(DOWN, *bad)
        self.night()
        for _ in range(3):
            run = self.night(max_pages=20)
            self.assertTrue(run.capped)
            self.assertEqual(sum(self.asked(p) for p in bad), 2)
            self.assertEqual(run.pages_checked, 18)


class HostWaitTests(Nights):
    def gaps(self):
        at = [t for url, _, t in self.adapter.calls if "/p" in url]
        return [round(b - a) for a, b in zip(at, at[1:])]

    def limit_after(self, n, wait, status=429, until=None):
        pages, self.count = dict(self.fake.pages), 0
        free = [0.0]

        def answer(body):
            def send(request):
                now = self.fake_clock.now
                if now < free[0]:
                    self.early += 1
                    return status, {**HTML, "Retry-After": str(wait)}, ""
                self.count += 1
                if self.count % n == 0:
                    free[0] = now + wait
                    return status, {**HTML, "Retry-After": str(wait)}, ""
                return 200, HTML, body
            return send
        self.early = 0
        self.fake.pages = {p: answer(body) for p, body in pages.items()}

    def test_a_site_that_limits_us(self):
        self.site_of(60)
        self.night()
        self.limit_after(20, 100)
        run = self.night()
        self.assertEqual((run.note, run.pages_checked, run.pages_failed, run.changes.count()), ("", 60, 0, 0))
        self.assertEqual((self.early, sum(g >= 100 for g in self.gaps())), (0, 3))

    def test_a_whole_site_in_maintenance(self):
        self.site_of(60)
        self.night()
        self.limit_after(20, 200, status=503)
        run = self.night()
        self.assertEqual((run.note, run.pages_checked, run.pages_failed, run.changes.count()), ("", 60, 0, 0))
        self.assertLessEqual(self.early, 3)

    def test_a_longer_wait_ends_the_check(self):
        self.site_of(60)
        self.night()
        for status in (429, 503):
            pages = dict(self.fake.pages)
            self.limit_after(20, 5000, status=status)
            run = self.night()
            self.assertEqual((run.note, run.partial, run.changes.count()), (check.STOPPED, True, 0))
            self.assertLessEqual(self.early, 1)
            self.assertLess(self.took, 60)
            self.fake.pages = pages

    def test_one_page_with_a_long_wait_does_not_end_it(self):
        self.site_of(60)
        self.night()
        for status in (429, 503):
            self.put((status, {**HTML, "Retry-After": "5000"}, ""), "/p010")
            for _ in range(2):
                run = self.night()
                self.assertEqual((run.note, run.pages_checked), ("", 59))
                self.assertLess(self.took, 200)


class UnreadPagesTests(Nights):
    def test_told_once_after_three_nights(self):
        for answer, words in (
            ("hang", "no answer in time"), ([requests.ConnectionError()], "no connection"), (LIMITED, "too many requests (429)"),
            ((204, {}, ""), "an empty answer (204)"), ((300, HTML, ""), "a list of choices (300)"),
        ):
            with self.subTest(words):
                self.site_of(12)
                self.night()
                self.put(self.hang if answer == "hang" else answer, "/p004")
                told = [list(self.night().changes.all()) for _ in range(5)]
                self.assertEqual([len(t) for t in told], [0, 0, 1, 0, 0])
                change = told[2][0]
                self.assertEqual((change.kind, change.severity, change.triage_label),
                                 (Change.STATUS_CHANGE, Change.IMPORTANT, Change.MEANINGFUL))
                self.assertEqual(change.triage_summary, "Could not be read for 3 nights: " + words)
                self.assertEqual(status_rows(change), [
                    {"label": "Page", "before": "Could be read", "after": "Could not be read, " + words}])
                self.put(page("P4", "Text 4"), "/p004")
                self.assertEqual(self.only(self.night()).triage_summary, "Page can be read again")
                self.assertEqual(self.night().changes.count(), 0)

    def test_a_good_night_starts_again(self):
        self.site_of(12)
        self.night()
        ok = self.fake.pages["/p004"]
        for answer in (self.hang, self.hang, ok, self.hang, self.hang, ok):
            self.put(answer, "/p004")
            self.assertEqual(self.night().changes.count(), 0)

    def test_three_checks_on_one_day_are_one_night(self):
        self.site_of(12)
        self.night()
        self.put(self.hang, "/p004")
        for _ in range(4):
            self.assertEqual(self.night().changes.count(), 0)
            self.now -= timedelta(hours=23)
        self.now += timedelta(hours=23)
        self.night()
        self.assertEqual(self.night().changes.count(), 1)

    def test_other_failures_in_between_still_count(self):
        self.site_of(12)
        self.night()
        for answer, told in ((self.hang, 0), ((204, {}, ""), 0), ([requests.ConnectionError()], 1)):
            self.put(answer, "/p004")
            self.assertEqual(self.night().changes.count(), told)

    def test_a_site_that_is_down_is_not_told_page_by_page(self):
        self.site_of(12)
        self.night()
        self.put(self.hang, *list(self.fake.pages))
        for _ in range(4):
            self.assertEqual(self.night().changes.count(), 0)


class MostlyUnreadTests(Nights):
    def setUp(self):
        super().setUp()
        self.site_of(60)
        self.fake.pages["/"] = page("Home", "Hello")
        self.night()

    def test_told_the_first_night(self):
        for answer in (self.hang, [requests.ConnectionError()], (429, HTML, "")):
            with self.subTest(answer=answer):
                ok = dict(self.fake.pages)
                self.put(answer, *["/p%03d" % i for i in range(1, 60)])
                for _ in range(5):
                    run = self.night()
                    self.assertEqual((run.note, run.partial, run.changes.count()), (check.MOSTLY_UNREAD, True, 0))
                    self.assertEqual(run.discovery["lost"][:2], [59, 61])
                self.fake.pages = ok
                run = self.night()
                self.assertEqual((run.note, run.changes.count(), run.pages_failed), ("", 0, 0))

    def test_half_is_enough_less_is_not(self):
        self.put(self.hang, *["/p%03d" % i for i in range(31)])
        self.assertEqual(self.night().note, check.MOSTLY_UNREAD)
        self.put(page("P0", "Text 0"), "/p000")
        self.put(page("P1", "Text 1"), "/p001")
        runs = [self.night() for _ in range(3)]
        self.assertEqual([r.note for r in runs], [""] * 3)
        # the rest is told page by page
        self.assertEqual(sum(r.changes.count() for r in runs), 29)

    def test_refused_and_silent_together(self):
        self.put(self.hang, *["/p%03d" % i for i in range(25)])
        self.put((403, HTML, ""), *["/p%03d" % i for i in range(25, 35)])
        self.assertEqual(self.night().note, check.MOSTLY_UNREAD)


# nights are counted by time
class ManyChecksTests(Nights):
    def told_after(self, hours, checks):
        self.site_of(60)
        self.fake.pages["/"] = page("Home", "Hello")
        self.night()
        self.put(self.hang, "/p004")
        broke = self.now
        for _ in range(checks):
            self.now += timedelta(hours=hours) - timedelta(days=1)
            run = self.night()
            if run.changes.exists():
                (change,) = run.changes.all()
                return (self.now - broke) / timedelta(hours=1), change.detail["nights"]

    def test_any_time_between_checks(self):
        for hours, after, nights in ((24, 72, 3), (8, 72, 3), (1, 68, 3), (12, 72, 3), (23, 69, 3), (48, 96, 3), (168, 336, 8)):
            with self.subTest(hours):
                MonitoredPage.objects.all().delete()
                CheckRun.objects.all().delete()
                self.assertEqual(self.told_after(hours, 90), (after, nights))

    # the checks stood still, the page did not
    def test_a_pause_is_not_counted(self):
        self.site_of(60)
        self.night()
        self.put(self.hang, "/p004")
        self.now += timedelta(days=20)
        self.assertEqual([self.night().changes.count() for _ in range(3)], [0, 0, 1])
        self.assertEqual(Change.objects.get().detail["nights"], 3)


class HalfwayTests(Nights):
    # the outage begins after n pages
    def lost_after(self, n, home=True):
        count = [0]

        def answer(body):
            def send(request):
                count[0] += 1
                return GONE if count[0] > n else (200, HTML, body)
            return send
        return {p: body if p == "/" and not home else answer(body) for p, body in self.fake.pages.items()}

    def test_every_address_missing_from_half_way(self):
        self.site_of(60)
        self.fake.pages["/"] = page("Home", "Hello")
        self.night()
        ok = dict(self.fake.pages)
        self.fake.pages = self.lost_after(35)
        run = self.night()
        self.assertEqual((run.note, run.partial, run.changes.count()), (check.MISSING, True, 0))
        self.fake.pages = ok
        run = self.night()
        self.assertEqual((run.note, run.changes.count(), run.pages_checked), ("", 0, 61))

    def test_a_removed_folder_is_told(self):
        self.site_of(60)
        self.fake.pages["/"] = page("Home", "Hello")
        self.night()
        folder = ["/p%03d" % i for i in range(30, 55)]
        self.put(GONE, *folder)
        self.told(self.night(), *folder)

    def test_home_and_one_page_gone_for_good(self):
        self.site_of(60)
        self.fake.pages["/"] = page("Home", "Hello")
        self.night()
        self.put(GONE, "/", "/p004")
        run = self.night()
        self.assertEqual((run.note, run.changes.count()), (check.MISSING, 0))
        run = self.night()
        self.assertEqual(run.note, "")
        self.told(run, "/", "/p004")
