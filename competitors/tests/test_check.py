from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import DataError
from django.test import TestCase, override_settings
from django.utils import timezone

from competitors import fetch
from competitors.check import Checker, sitewide_threshold
from competitors.extract import extract
from competitors.models import Change, CheckRun, Competitor, ExclusionRule, MonitoredPage, Snapshot
from tracker.models import Site

from .helpers import HTML, FakeSite, hold_check, html, public_dns


def pages():
    return MonitoredPage.objects.filter(is_file=False)


def snaps():
    return Snapshot.objects.filter(page__is_file=False)


def page(title, text, extra=""):
    return html(title=title, body="<main><h1>%s</h1><p>%s</p>%s</main>" % (title, text, extra))


@override_settings(DEEPSEEK_API_KEY="")
class CheckTests(TestCase):
    def setUp(self):
        patcher = public_dns()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.site = Site.objects.create(name="Mine", domain="mine.com")
        self.comp = Competitor.objects.create(site=self.site, name="Example", domain="https://Example.com/")
        self.fake = FakeSite("example.com")
        self.fake.pages = {
            "/": page("Home", "Welcome"),
            "/a": page("A", "Alpha text"),
            "/b": page("B", "Beta text"),
        }

    def run_check(self, **kw):
        fetcher, adapter, clock = self.fake.fetcher()
        self.adapter, self.clock = adapter, clock
        return Checker(self.comp, fetcher=fetcher, **kw).execute()

    def test_domain_normalised(self):
        self.assertEqual(self.comp.domain, "example.com")
        self.assertEqual(self.comp.hosts, {"example.com", "www.example.com"})

    def test_first_run_is_baseline_then_quiet(self):
        run = self.run_check()
        self.assertTrue(run.baseline)
        self.assertEqual((run.source, run.pages_found, run.pages_checked, run.pages_failed), ("sitemap", 3, 3, 0))
        self.assertFalse(run.partial)
        self.assertEqual(pages().count(), 3)
        self.assertEqual(snaps().count(), 3)
        self.assertEqual(Change.objects.count(), 0)

        run2 = self.run_check()
        self.assertFalse(run2.baseline)
        self.assertEqual(run2.pages_checked, 3)
        self.assertEqual(Change.objects.count(), 0)
        self.assertEqual(snaps().count(), 3)

    def test_pages_with_a_very_long_address_are_left_out(self):
        self.fake.pages["/" + "x" * fetch.MAX_URL] = page("Long", "Text")
        self.assertEqual(self.run_check().pages_checked, 3)
        self.assertEqual(pages().count(), 3)

    def test_changes_detected(self):
        self.run_check()
        self.fake.pages["/a"] = page("A2", "Alpha text", "<p>New para</p>")
        self.fake.pages["/c"] = page("C", "Gamma")
        self.fake.pages["/b"] = (404, HTML, "gone")
        run = self.run_check()
        kinds = {c.page.url.rsplit("/", 1)[1]: c for c in run.changes.all()}
        self.assertEqual(kinds["a"].kind, Change.UPDATED)
        self.assertEqual(kinds["a"].field_stats, {"title": [-1, 1], "headings": [-1, 1], "main_text": [-1, 2]})
        self.assertIsNotNone(kinds["a"].before)
        self.assertEqual(kinds["c"].kind, Change.NEW_PAGE)
        self.assertEqual(kinds["b"].kind, Change.REMOVED)
        self.assertIsNotNone(MonitoredPage.objects.get(url="https://example.com/b").removed_at)

        self.fake.pages["/b"] = page("B", "Beta text")
        run = self.run_check()
        change = run.changes.get()
        self.assertEqual(change.kind, Change.STATUS_CHANGE)
        self.assertIsNone(MonitoredPage.objects.get(url="https://example.com/b").removed_at)

    def test_redirect_status_change(self):
        self.run_check()
        self.fake.pages["/a"] = (301, {"Location": "https://other.com/a"}, "")
        run = self.run_check()
        change = run.changes.get()
        self.assertEqual(change.kind, Change.STATUS_CHANGE)
        self.assertEqual(change.detail["status"], [200, 301])
        self.assertEqual(change.detail["redirect_to"], ["", "https://other.com/a"])

    def test_robots_blocked_page_is_failure(self):
        self.fake.robots = "User-agent: *\nDisallow: /b\n"
        run = self.run_check()
        self.assertEqual(run.pages_failed, 1)
        self.assertTrue(run.partial)
        self.assertEqual(run.failures, [{"url": "https://example.com/b", "reason": fetch.ROBOTS}])
        self.assertNotIn("https://example.com/b", self.adapter.urls())

    def test_failure_reasons(self):
        self.fake.pages["/missing"] = (404, HTML, "")
        self.fake.pages["/err"] = (500, HTML, "")
        run = self.run_check()
        reasons = {f["url"].rsplit("/", 1)[1]: f["reason"] for f in run.failures}
        self.assertEqual(reasons, {"missing": "404", "err": "5xx"})
        self.assertEqual(run.pages_checked, 3)

    def test_robots_unreachable_stops(self):
        self.fake.extra["https://example.com/robots.txt"] = (503, {}, "")
        run = self.run_check()
        self.assertTrue(run.partial)
        self.assertEqual(run.pages_checked, 0)
        self.assertIn("robots.txt", run.note)

    def test_conditional_requests(self):
        self.fake.pages["/a"] = (200, dict(HTML, ETag='"v1"', **{"Last-Modified": "Sat, 21 Nov 2026 10:00:00 GMT"}),
                                 page("A", "Alpha text"))
        self.run_check()
        self.fake.pages["/a"] = (304, {}, "")
        run = self.run_check()
        headers = dict((u, h) for u, h, _ in self.adapter.calls)["https://example.com/a"]
        self.assertEqual(headers["If-None-Match"], '"v1"')
        self.assertEqual(headers["If-Modified-Since"], "Sat, 21 Nov 2026 10:00:00 GMT")
        self.assertEqual(run.pages_checked, 3)
        self.assertEqual(run.changes.count(), 0)

    def test_rate_limit_between_all_requests(self):
        self.run_check()
        times = [t for _, _, t in self.adapter.calls]
        self.assertGreaterEqual(len(times), 5)
        self.assertTrue(all(b - a >= 1.5 for a, b in zip(times, times[1:])))

    def test_scope_and_url_exclusions(self):
        self.fake.pages.update({"/blog/one": page("One", "x"), "/blog/tag/t": page("T", "y")})
        self.comp.scope = Competitor.SCOPE_PREFIXES
        self.comp.scope_prefixes = ["https://example.com/blog/"]
        self.comp.save()
        ExclusionRule.objects.create(site=self.site, kind=ExclusionRule.URL, value="/blog/tag/")
        run = self.run_check()
        self.assertEqual(list(pages().values_list("url", flat=True)), ["https://example.com/blog/one"])
        self.assertEqual(run.pages_found, 1)

    def test_selector_exclusion_rule(self):
        self.fake.pages["/a"] = page("A", "Alpha", '<div class="widget">5 new reviews today</div>')
        ExclusionRule.objects.create(site=self.site, competitor=self.comp, kind=ExclusionRule.SELECTOR, value=".widget")
        self.run_check()
        self.fake.pages["/a"] = page("A", "Alpha", '<div class="widget">6 fresh reviews now</div>')
        run = self.run_check()
        self.assertEqual(run.changes.count(), 0)

    def test_crawl_fallback(self):
        self.fake.sitemap = False
        self.fake.pages = {
            "/": html(body='<a href="/a">A</a> <a href="https://www.example.com/b">B</a> '
                           '<a href="https://other.com/x">X</a> <a href="/file.pdf">PDF</a> '
                           '<a href="/c" rel="nofollow">C</a>'),
            "/a": html(body='<a href="/d">D</a>'),
            "/d": html(body="leaf"),
        }
        self.fake.extra["https://www.example.com/b"] = (200, HTML, html(body="b"))
        self.fake.extra["https://www.example.com/robots.txt"] = (200, {}, "User-agent: *\nDisallow:\n")
        run = self.run_check()
        self.assertEqual(run.source, "crawl")
        urls = set(pages().values_list("url", flat=True))
        self.assertEqual(urls, {"https://example.com/", "https://example.com/a", "https://www.example.com/b",
                                "https://example.com/d"})
        self.assertNotIn("https://other.com/x", self.adapter.urls())

    def test_max_pages_cap(self):
        self.fake.pages.update({"/p%s" % i: page("P%s" % i, "x") for i in range(10)})
        run = self.run_check(max_pages=4)
        self.assertTrue(run.capped)
        self.assertEqual(run.pages_checked, 4)
        self.assertEqual(run.pages_found, 13)
        run = self.run_check(max_pages=4)
        self.assertEqual(run.changes.count(), 0)
        self.assertEqual(pages().count(), 13)
        self.assertEqual(pages().filter(last_checked__isnull=False).count(), 8)

    def fetched(self):
        urls = [u for u in self.adapter.urls() if not u.endswith((".txt", ".xml"))]
        return [u.rsplit("/", 1)[1] for u in urls]

    def test_capped_runs_rotate_and_find_new_pages(self):
        self.fake.pages = {"/p%s" % i: page("P%s" % i, "x") for i in range(10)}
        self.run_check(max_pages=3)
        for _ in range(3):
            run = self.run_check(max_pages=3)
            self.assertEqual(run.changes.count(), 0)
        self.assertEqual(pages().filter(last_checked__isnull=True).count(), 0)
        self.fake.pages["/zz-new"] = page("New", "Fresh")
        run = self.run_check(max_pages=3)
        self.assertEqual(self.fetched()[0], "zz-new")
        self.assertEqual(list(run.changes.values_list("kind", flat=True)), [Change.NEW_PAGE])
        self.assertEqual(len(set(self.fetched())), 3)

    def test_raising_cap_does_not_report_new_pages(self):
        self.fake.pages.update({"/p%s" % i: page("P%s" % i, "x") for i in range(7)})
        self.run_check(max_pages=3)
        run = self.run_check(max_pages=10)
        self.assertEqual(run.pages_checked, 10)
        self.assertEqual(run.changes.count(), 0)

    def test_page_failing_on_baseline_is_not_new(self):
        self.fake.pages["/b"] = [(503, {}, "")]
        run = self.run_check()
        self.assertEqual(run.pages_failed, 1)
        self.fake.pages["/b"] = page("B", "Beta text")
        run = self.run_check()
        self.assertEqual(run.changes.count(), 0)
        self.assertIsNotNone(MonitoredPage.objects.get(url="https://example.com/b").last_checked)

    def test_wider_scope_is_not_new(self):
        self.fake.pages.update({"/blog/one": page("One", "x"), "/shop/a": page("Shop", "y")})
        self.comp.scope = Competitor.SCOPE_PREFIXES
        self.comp.scope_prefixes = ["/blog/"]
        self.comp.save()
        rule = ExclusionRule.objects.create(site=self.site, kind=ExclusionRule.URL, value="/blog/two")
        self.fake.pages["/blog/two"] = page("Two", "z")
        self.run_check()
        self.comp.scope = Competitor.SCOPE_ALL
        self.comp.save()
        rule.delete()
        run = self.run_check()
        self.assertEqual(run.pages_checked, 6)
        self.assertEqual(run.changes.count(), 0)
        self.fake.pages["/blog/three"] = page("Three", "w")
        self.fake.pages["/shop/b"] = page("Shop B", "v")
        run = self.run_check()
        new = sorted(run.changes.filter(kind=Change.NEW_PAGE).values_list("page__url", flat=True))
        self.assertEqual(new, ["https://example.com/blog/three", "https://example.com/shop/b"])

    def test_new_page_after_incomplete_discovery_is_quiet(self):
        self.fake.extra["https://example.com/sitemap.xml"] = [(503, {}, "")]
        self.fake.sitemap = True
        self.run_check()
        self.fake.extra.pop("https://example.com/sitemap.xml")
        run = self.run_check()
        self.assertEqual(run.changes.count(), 0)

    def test_bad_page_does_not_stop_the_run(self):
        real = extract

        def boom(html, url, *args, **kwargs):
            if url.endswith("/a"):
                raise DataError("PostgreSQL text fields cannot contain NUL (0x00) bytes")
            return real(html, url, *args, **kwargs)

        with mock.patch("competitors.check.extract", side_effect=boom), self.assertLogs("competitors.check", "ERROR"):
            run = self.run_check()
        self.assertEqual(run.pages_checked, 2)
        self.assertEqual(run.failures, [{"url": "https://example.com/a", "reason": "processing error"}])
        self.assertFalse(Snapshot.objects.filter(page__url="https://example.com/a").exists())
        self.assertIsNone(MonitoredPage.objects.get(url="https://example.com/a").last_checked)
        run = self.run_check()
        self.assertEqual((run.pages_checked, run.pages_failed, run.changes.count()), (3, 0, 0))

    @override_settings(COMPETITORS_MAX_NODES=60)
    def test_page_with_too_many_tags_is_a_failure(self):
        self.fake.pages["/a"] = page("A", "Alpha", "<p>x</p>" * 60)
        run = self.run_check()
        self.assertEqual((run.pages_checked, run.pages_failed), (2, 1))
        self.assertEqual(run.failures, [{"url": "https://example.com/a", "reason": "too complex"}])

    def test_nul_in_page_is_stored_clean(self):
        self.fake.pages["/a"] = (200, HTML, b"<title>A\x00B</title><main><p>x\x00y</p></main>")
        self.fake.pages["/b"] = (200, dict(HTML, ETag='"v\x00"'), page("B", "Beta text"))
        run = self.run_check()
        self.assertEqual(run.pages_failed, 0)
        snap = Snapshot.objects.get(page__url="https://example.com/a")
        self.assertEqual((snap.title, snap.main_text), ("A B", "x y"))
        self.assertEqual(MonitoredPage.objects.get(url="https://example.com/b").etag, '"v"')

    def test_same_domain_on_other_site_waits(self):
        other = Site.objects.create(name="Other", domain="other.com")
        twin = Competitor.objects.create(site=other, name="Twin", domain="www.example.com")
        end = hold_check(self, twin)
        CheckRun.objects.create(competitor=twin, started=timezone.now() - timedelta(minutes=5))
        self.assertIsNone(self.run_check())
        self.assertIsNone(CheckRun.objects.get().finished)
        end()
        self.assertIsNotNone(self.run_check())

    def test_crawl_reports_new_pages_after_full_crawl(self):
        self.fake.sitemap = False
        self.fake.pages = {
            "/": html(body='<a href="/a">A</a> <a href="/gone">Gone</a>'),
            "/a": page("A", "Alpha"),
            "/gone": (404, HTML, ""),
        }
        run = self.run_check()
        self.assertEqual((run.source, run.discovery["complete"]), ("crawl", True))
        self.fake.pages["/"] = html(body='<a href="/a">A</a> <a href="/gone">Gone</a> <a href="/b">B</a>')
        self.fake.pages["/b"] = page("B", "Beta")
        run = self.run_check()
        new = run.changes.filter(kind=Change.NEW_PAGE).values_list("page__url", flat=True)
        self.assertEqual(list(new), ["https://example.com/b"])

    def test_capped_crawl_is_quiet_next_time(self):
        self.fake.sitemap = False
        self.fake.pages = {"/": html(body="".join('<a href="/p%s">P</a>' % i for i in range(6)))}
        self.fake.pages.update({"/p%s" % i: page("P%s" % i, "x") for i in range(6)})
        run = self.run_check(max_pages=3)
        self.assertFalse(run.discovery["complete"])
        self.fake.pages["/"] = html(body="".join('<a href="/p%s">P</a>' % i for i in range(7)))
        self.fake.pages["/p6"] = page("P6", "x")
        run = self.run_check(max_pages=3)
        self.assertFalse(run.changes.filter(kind=Change.NEW_PAGE).exists())

    def test_soft_404_sitemap_falls_back_to_crawl(self):
        self.fake.sitemap = False
        self.fake.extra["https://example.com/sitemap.xml"] = (200, HTML, page("Not found", "Sorry"))
        self.fake.pages = {"/": html(body='<a href="/a">A</a>'), "/a": page("A", "Alpha")}
        run = self.run_check()
        self.assertEqual(run.source, "crawl")
        self.assertEqual(run.pages_checked, 2)
        self.assertFalse(run.partial)

    def test_unreadable_sitemap_keeps_known_pages(self):
        self.run_check()
        self.fake.extra["https://example.com/sitemap.xml"] = [(503, {}, "")]
        run = self.run_check()
        self.assertEqual(run.source, "sitemap")
        self.assertEqual(run.pages_checked, 3)
        self.assertTrue(run.partial)
        self.assertEqual(run.note, "Sitemap could not be read")

    def test_empty_site_is_partial(self):
        self.fake.sitemap = False
        self.fake.pages = {}
        self.fake.extra["https://example.com/"] = (200, HTML, html(body="<p>Nothing</p>"))
        self.comp.scope = Competitor.SCOPE_PREFIXES
        self.comp.scope_prefixes = ["/blog/"]
        self.comp.save()
        run = self.run_check()
        self.assertTrue(run.partial)
        self.assertEqual(run.note, "No pages found")

    def test_redirect_into_blocked_path(self):
        self.fake.robots = "User-agent: *\nDisallow: /private/\n"
        self.fake.pages["/a"] = (301, {"Location": "/private/a"}, "")
        run = self.run_check()
        self.assertEqual(run.failures, [{"url": "https://example.com/a", "reason": fetch.ROBOTS}])
        self.assertNotIn("https://example.com/private/a", self.adapter.urls())

    def test_running_check_is_skipped(self):
        end = hold_check(self, self.comp)
        stale = CheckRun.objects.create(competitor=self.comp, started=timezone.now() - timedelta(minutes=5))
        self.assertIsNone(self.run_check())
        # its process is gone
        end()
        run = self.run_check()
        self.assertTrue(run.baseline)
        stale.refresh_from_db()
        self.assertEqual(stale.note, "Interrupted")

    def test_snapshot_history_is_short(self):
        self.run_check()
        for i in range(8):
            self.fake.pages["/a"] = page("A", "Alpha version %s" % i)
            self.run_check()
        self.assertEqual(Snapshot.objects.filter(page__url="https://example.com/a").count(), 5)
        self.assertEqual(Change.objects.filter(page__url="https://example.com/a").count(), 8)

    def test_command(self):
        out = StringIO()
        fetcher, _, _ = self.fake.fetcher()
        with mock.patch("competitors.check.Fetcher", return_value=fetcher), \
                mock.patch("competitors.jobs.limit_self") as limit:
            call_command("check_competitors", "--here", "--site", "mine.com", "--no-triage", "--seconds", "50", stdout=out)
        limit.assert_called_once_with(50 + 30 * 60 + 60)
        self.assertEqual(fetcher.deadline, 1050)
        self.assertIn("example.com: baseline, found 3, checked 3, failed 0", out.getvalue())


@override_settings(DEEPSEEK_API_KEY="")
class SitewideTests(TestCase):
    def setUp(self):
        patcher = public_dns()
        patcher.start()
        self.addCleanup(patcher.stop)
        site = Site.objects.create(name="Mine", domain="mine.com")
        self.comp = Competitor.objects.create(site=site, name="Example", domain="example.com")
        self.fake = FakeSite("example.com")
        self.fake.pages = {"/p%s" % i: page("P%s" % i, "Body %s" % i, "<p>Footer 2025 edition</p>") for i in range(12)}

    def run_check(self):
        fetcher, _, _ = self.fake.fetcher(delay=0)
        return Checker(self.comp, fetcher=fetcher).execute()

    def test_threshold(self):
        self.assertEqual(sitewide_threshold(1000), 10)
        self.assertEqual(sitewide_threshold(20), 4)
        self.assertEqual(sitewide_threshold(5), 3)

    def test_same_diff_on_many_pages_grouped(self):
        self.run_check()
        for i in range(12):
            self.fake.pages["/p%s" % i] = page("P%s" % i, "Body %s" % i, "<p>Footer 2026 edition</p>")
        self.fake.pages["/p0"] = page("P0", "Body 0 rewritten", "<p>Footer 2026 edition</p>")
        run = self.run_check()
        changes = run.changes.all()
        self.assertEqual(changes.count(), 12)
        grouped = changes.exclude(sitewide_group=None)
        self.assertEqual(grouped.count(), 11)
        self.assertEqual(len(set(grouped.values_list("sitewide_group", flat=True))), 1)
        self.assertIsNone(changes.get(page__url="https://example.com/p0").sitewide_group)


class TriageHookTests(TestCase):
    def setUp(self):
        patcher = public_dns()
        patcher.start()
        self.addCleanup(patcher.stop)
        site = Site.objects.create(name="Mine", domain="mine.com")
        self.comp = Competitor.objects.create(site=site, name="Example", domain="example.com")
        self.fake = FakeSite("example.com")
        self.fake.pages = {"/a": page("A", "Alpha")}

    def run_check(self, **kw):
        fetcher, _, _ = self.fake.fetcher(delay=0)
        return Checker(self.comp, fetcher=fetcher, **kw).execute()

    @override_settings(DEEPSEEK_API_KEY="k")
    def test_triage_runs_after_changes_only(self):
        with mock.patch("competitors.triage.triage_run") as triage_run:
            self.run_check()
            triage_run.assert_not_called()
            self.fake.pages["/a"] = page("A", "Alpha two")
            self.run_check(triage=False)
            triage_run.assert_not_called()
            self.fake.pages["/a"] = page("A", "Alpha three")
            run = self.run_check()
            triage_run.assert_called_once_with(run)
