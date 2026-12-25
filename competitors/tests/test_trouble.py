from datetime import timedelta
from unittest import mock

import requests
from django.test import override_settings
from django.utils import timezone

from competitors import check, fetch
from competitors.check import Checker
from competitors.extract import extract
from competitors.models import Change, CheckRun, MonitoredPage
from competitors.review import status_rows
from tracker.notify import page_alerts

from .helpers import HTML, TEXT
from .test_capture import Base, page

DOWN = (500, HTML, "")
GONE = (404, HTML, "")
PDF = (200, {"Content-Type": "application/pdf"}, "%PDF-1.7")


class Days(Base):
    def setUp(self):
        super().setUp()
        self.now = timezone.now()

    def site_of(self, n, **special):
        self.fake.pages = {"/p%03d" % i: page("P%d" % i, "Text %d" % i) for i in range(n)}

    # each check a day later
    def day(self, **kw):
        self.now += timedelta(days=1)
        with mock.patch("django.utils.timezone.now", return_value=self.now):
            return self.check(**kw)

    def put(self, answer, *paths):
        for p in paths:
            self.fake.pages[p] = answer

    def told(self, run, *paths):
        rows = run.changes.values_list("page__url", flat=True)
        self.assertEqual(sorted(rows), sorted(self.url(p) for p in paths))

    def live(self, path):
        return MonitoredPage.objects.get(url=self.url(path))


class FailingPagesTests(Days):
    def test_broken_folder_does_not_stop_the_site(self):
        self.site_of(60)
        self.day()
        folder = ["/p%03d" % i for i in range(20, 32)]
        self.put(DOWN, *folder)
        run = self.day()
        self.assertEqual((run.note, run.pages_checked, run.pages_failed), ("", 48, 12))
        self.told(run, *folder)
        self.assertEqual(set(run.changes.values_list("severity", flat=True)), {Change.CRITICAL})
        self.assertEqual(len(set(run.changes.values_list("sitewide_group", flat=True)) - {None}), 1)
        for _ in range(3):
            run = self.day()
            self.assertEqual((run.note, run.pages_checked, run.changes.count()), ("", 48, 0))
        self.put(page("P40", head='<meta name="robots" content="noindex">'), "/p040")
        self.put(GONE, "/p050")
        self.told(self.day(), "/p040", "/p050")

    def test_scattered_failures_never_blind_the_check(self):
        for answer in (DOWN, [fetch.requests.Timeout()]):
            with self.subTest(answer=answer):
                CheckRun.objects.all().delete()
                MonitoredPage.objects.all().delete()
                self.site_of(120)
                self.day()
                self.put(answer, *["/p%03d" % i for i in range(0, 110, 10)])
                for _ in range(4):
                    run = self.day()
                    self.assertEqual((run.note, run.pages_checked, run.pages_failed), ("", 109, 11))

    def test_failed_pages_wait_their_turn(self):
        self.site_of(12)
        self.day()
        self.put([fetch.requests.Timeout()], *["/p%03d" % i for i in range(4)])
        asked = set()
        for _ in range(4):
            self.day(max_pages=4)
            asked |= {u for u in self.adapter.urls() if "/p" in u}
        self.assertEqual(len(asked), 12)

    def test_stops_when_good_pages_fail_too(self):
        self.site_of(40)
        self.day()
        self.fake.pages = {p: DOWN for p in self.fake.pages}
        run = self.day()
        self.assertEqual((run.note, run.partial, run.changes.count()), (check.STOPPED, True, 0))
        self.assertLess(len(self.adapter.calls), 60)
        self.site_of(40)
        run = self.day()
        self.assertEqual((run.note, run.pages_checked, run.changes.count()), ("", 40, 0))


class TimeLimitTests(Days):
    # 10 s a request, as with a crawl delay
    def slow_day(self):
        self.now += timedelta(days=1)
        fetcher, self.adapter, _ = self.fake.fetcher(delay=10)
        with mock.patch("django.utils.timezone.now", return_value=self.now):
            return Checker(self.comp, fetcher=fetcher).execute()

    @override_settings(COMPETITORS_MAX_RUN_SECONDS=600)
    def test_server_errors_are_told_on_a_big_site(self):
        self.site_of(80)
        with override_settings(COMPETITORS_MAX_RUN_SECONDS=6000):
            self.slow_day()
        bad = ["/p005", "/p030", "/p070"]
        self.put(DOWN, *bad)
        seen = []
        for _ in range(4):
            run = self.slow_day()
            seen += run.changes.values_list("page__url", flat=True)
        self.assertEqual(sorted(seen), [self.url(p) for p in bad])

    @override_settings(COMPETITORS_MAX_RUN_SECONDS=300)
    def test_left_over_pages_are_told_next_day(self):
        self.site_of(60)
        with override_settings(COMPETITORS_MAX_RUN_SECONDS=6000):
            self.slow_day()
        bad = ["/p%03d" % i for i in range(20, 25)]
        self.put(DOWN, *bad)
        seen, runs = [], []
        while not any(self.live(p).trouble for p in bad):
            run = self.slow_day()
            seen += run.changes.values_list("page__url", flat=True)
        self.assertLess(len(seen), 5)
        for _ in range(3):
            run = self.slow_day()
            asked = [u for u in self.adapter.urls() if "/p" in u]
            runs.append(asked)
            seen += run.changes.values_list("page__url", flat=True)
        self.assertEqual(sorted(seen), [self.url(p) for p in bad])
        # good pages first, then these
        self.assertFalse(set(runs[0][:15]) & {self.url(p) for p in bad})

    # a server that never ends its answer
    @override_settings(COMPETITORS_MAX_RUN_SECONDS=600)
    def test_second_requests_keep_both_limits(self):
        self.site_of(60)
        self.day()
        limits, ends = [], []

        def watch(seconds):
            limits.append((clock.now, seconds))
            return real(seconds)

        def hang(request):
            clock.now += limits[-1][1]
            raise requests.Timeout()

        real = fetch.Watchdog
        self.put(DOWN, "/p000", "/p001", "/p002")
        for i in range(10, 60):
            self.put(hang, "/p%03d" % i)
        for _ in range(3):
            limits.clear()
            self.now += timedelta(days=1)
            fetcher, self.adapter, clock = self.fake.fetcher(delay=1)
            began = clock.now
            with mock.patch("django.utils.timezone.now", return_value=self.now), \
                    mock.patch("competitors.fetch.Watchdog", side_effect=watch):
                run = Checker(self.comp, fetcher=fetcher).execute()
            self.assertLessEqual(max(s for _, s in limits), 30)
            self.assertLessEqual(max(at + s for at, s in limits), began + 600)
            self.assertLessEqual(clock.now, began + 601)
            ends += run.changes.filter(severity=Change.CRITICAL).values_list("page__url", flat=True)
        self.assertEqual(sorted(ends), [self.url("/p%03d" % i) for i in range(3)])

    def test_failed_pages_do_not_count_as_read_for_links(self):
        self.site_of(6)
        self.put(DOWN, "/p000")
        self.put(GONE, "/p001")
        self.put(PDF, "/p002")
        with mock.patch("competitors.check.extract", side_effect=self.too_complex):
            self.day()
        read = MonitoredPage.objects.filter(links_read=True).values_list("url", flat=True)
        self.assertEqual(sorted(read), [self.url("/p004"), self.url("/p005")])
        self.site_of(6)
        self.day()
        self.assertEqual(MonitoredPage.objects.filter(links_read=True).count(), 6)

    @staticmethod
    def too_complex(content, url, *args):
        if url.endswith("/p003"):
            raise check.TooComplex
        return extract(content, url, *args)


class BlockedTests(Days):
    def test_only_our_bot_is_blocked(self):
        self.day()
        for robots in ("User-agent: RankByDataBot\nDisallow: /\n", (403, TEXT, "")):
            with self.subTest(robots=robots):
                if isinstance(robots, str):
                    self.fake.robots = robots
                else:
                    self.fake.extra[self.url("/robots.txt")] = robots
                run = self.day()
                self.assertEqual((run.note, run.partial, run.pages_checked), (check.BLOCKED, True, 0))
                self.assertFalse(run.changes.exclude(page__is_file=True).exists())
        self.assertEqual(check.BLOCKED, "robots.txt does not allow reading this site")

    def test_every_site_problem_reaches_the_email(self):
        for note in (check.STOPPED, check.SITE_DOWN, check.NO_ROBOTS, check.BLOCKED, check.REFUSED, check.MISSING):
            self.assertIn(note, page_alerts._reasons())


class OtherTroubleTests(Days):
    def setUp(self):
        super().setUp()
        self.site_of(20)
        self.day()

    def test_redirect_loop(self):
        self.put((302, {"Location": self.url("/p003")}, ""), "/p003")
        run = self.day()
        change = self.only(run)
        self.assertEqual((change.kind, change.severity, change.triage_label),
                         (Change.STATUS_CHANGE, Change.CRITICAL, Change.MEANINGFUL))
        self.assertIn("edirect loop", change.triage_summary)
        self.assertEqual(self.day().changes.count(), 0)
        self.put(page("P3", "Text 3"), "/p003")
        self.assertIn("Works again", self.only(self.day()).triage_summary)
        self.assertEqual(self.day().changes.count(), 0)

    def test_login_and_refusal_after_two_checks(self):
        for code, words in ((401, "Page asks for a login"), (403, "Page refuses visitors"),
                            (418, "Page refuses visitors")):
            with self.subTest(code=code):
                self.put((code, HTML, ""), "/p004")
                self.assertEqual(self.day().changes.count(), 0)
                change = self.only(self.day())
                self.assertEqual((change.kind, change.severity), (Change.STATUS_CHANGE, Change.IMPORTANT))
                self.assertEqual(change.triage_summary, "%s (%d)" % (words, code))
                self.assertEqual(change.detail["status"], [200, code])
                self.assertEqual(self.day().changes.count(), 0)
                self.put(page("P4", "Text 4"), "/p004")
                self.assertIn("Works again", self.only(self.day()).triage_summary)

    def test_one_refusal_is_nothing(self):
        ok = self.fake.pages["/p004"]
        for _ in range(2):
            self.put((403, HTML, ""), "/p004")
            self.assertEqual(self.day().changes.count(), 0)
            self.put(ok, "/p004")
            self.assertEqual(self.day().changes.count(), 0)

    def test_page_becomes_a_file(self):
        self.put(PDF, "/p005")
        change = self.only(self.day())
        self.assertEqual((change.kind, change.severity), (Change.STATUS_CHANGE, Change.IMPORTANT))
        self.assertEqual(change.triage_summary, "Page is now a PDF file")
        self.assertEqual(status_rows(change), [{"label": "File type", "before": "Web page", "after": "application/pdf"}])
        self.assertEqual(self.day().changes.count(), 0)
        self.put(page("P5", "Text 5"), "/p005")
        self.assertEqual(self.only(self.day()).triage_summary, "Page is a web page again")

    def test_firewall_against_our_bot(self):
        ok = dict(self.fake.pages)
        self.put((403, HTML, ""), *["/p%03d" % i for i in range(5, 15)])
        for _ in range(3):
            run = self.day()
            self.assertEqual((run.note, run.partial, run.changes.count()), (check.REFUSED, True, 0))
        self.fake.pages = ok
        run = self.day()
        self.assertEqual((run.note, run.changes.count()), ("", 0))

    def test_refused_pages_do_not_block_the_queue(self):
        self.put((403, HTML, ""), *["/p%03d" % i for i in range(8)])
        asked = set()
        for _ in range(6):
            self.day(max_pages=5)
            asked |= {u for u in self.adapter.urls() if "/p" in u}
        self.assertEqual(len(asked), 20)


class RemovedTests(Days):
    def setUp(self):
        super().setUp()
        self.site_of(20)
        self.day()

    def test_one_404_is_asked_again(self):
        ok = (200, HTML, self.fake.pages["/p002"])
        self.put([GONE, ok], "/p002")
        run = self.day()
        self.assertEqual((run.changes.count(), run.pages_checked, run.pages_failed), (0, 20, 0))
        self.put(GONE, "/p002")
        run = self.day()
        change = self.only(run)
        self.assertEqual((change.kind, change.severity, change.detail["status"]),
                         (Change.REMOVED, Change.CRITICAL, [200, 404]))
        self.assertEqual((run.pages_checked, run.pages_failed), (20, 0))
        self.assertEqual(self.adapter.urls().count(self.url("/p002")), 2)

    def test_bad_deploy_is_a_site_problem(self):
        ok = dict(self.fake.pages)
        self.put(GONE, *["/p%03d" % i for i in range(3, 20)])
        run = self.day()
        self.assertEqual((run.note, run.partial, run.changes.count()), (check.MISSING, True, 0))
        self.fake.pages = ok
        run = self.day()
        self.assertEqual((run.note, run.changes.count(), run.pages_checked), ("", 0, 20))

    def test_lasting_removal_is_one_row(self):
        self.put(GONE, *["/p%03d" % i for i in range(3, 20)])
        self.day()
        run = self.day()
        self.assertEqual((run.note, run.changes.count()), ("", 17))
        self.assertEqual(run.changes.values("sitewide_group").distinct().count(), 1)
        self.assertEqual(self.day().changes.count(), 0)

    def test_page_back_after_leaving_the_sitemap(self):
        ok = self.fake.pages["/p002"]
        self.put(GONE, "/p002")
        listed = self.fake.routes()[self.url("/sitemap.xml")]
        self.day()
        self.fake.extra[self.url("/sitemap.xml")] = (listed[0], listed[1], listed[2].replace(
            "<url><loc>%s</loc></url>" % self.url("/p002"), ""))
        self.assertEqual(self.day().changes.count(), 0)
        self.put(ok, "/p002")
        change = self.only(self.day())
        self.assertEqual((change.kind, change.detail["status"]), (Change.STATUS_CHANGE, [404, 200]))
        self.assertEqual(change.triage_summary, "Works again, it was removed (404)")
        self.assertIsNone(self.live("/p002").removed_at)

    def test_removed_page_is_left_alone_after_two_weeks(self):
        self.put(GONE, "/p002")
        listed = self.fake.routes()[self.url("/sitemap.xml")]
        self.day()
        self.fake.extra[self.url("/sitemap.xml")] = (listed[0], listed[1], listed[2].replace(
            "<url><loc>%s</loc></url>" % self.url("/p002"), ""))
        self.now += timedelta(days=12)
        self.day()
        self.assertIn(self.url("/p002"), self.adapter.urls())
        self.now += timedelta(days=2)
        self.day()
        self.assertNotIn(self.url("/p002"), self.adapter.urls())

    def test_removed_page_gets_a_redirect(self):
        self.put(GONE, "/p002")
        self.day()
        self.put((301, {"Location": "https://other.example.org/x"}, ""), "/p002")
        change = self.only(self.day())
        self.assertEqual(change.detail["redirect_to"], ["", "https://other.example.org/x"])
        self.assertIsNone(self.live("/p002").removed_at)
