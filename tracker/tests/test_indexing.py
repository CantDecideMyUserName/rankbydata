import gzip
import io
import socket
import socketserver
import threading
import time
import tracemalloc
from datetime import date, datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from tracker.analytics import indexing as idx
from tracker.indexing import discovery, rotation
from tracker.indexing.status import status_of
from tracker.models import (
    ContentGroup, GscPageDay, GscSiteDay, IndexDay, IndexInspection, IndexPage, IndexSetting, IndexSitemap, Note, Site,
)
from tracker.sources import inspection

DOMAIN = "example.co.uk"
PROP = f"sc-domain:{DOMAIN}"
NOW = datetime(2026, 11, 23, 9, 0, tzinfo=dt_timezone.utc)
U = f"https://{DOMAIN}"


def res(cov="Submitted and indexed", verdict="PASS", crawl=None, fetch="SUCCESSFUL", canon="", rich=None):
    return {"verdict": verdict, "coverage_state": cov, "indexing_state": "INDEXING_ALLOWED", "robots_state": "ALLOWED",
            "page_fetch_state": fetch, "last_crawl": crawl, "google_canonical": canon, "user_canonical": canon,
            "crawled_as": "MOBILE", "rich_results": rich or {}}


CRAWLED = dict(cov="Crawled - currently not indexed", verdict="NEUTRAL")
DISCOVERED = dict(cov="Discovered - currently not indexed", verdict="NEUTRAL")
UNKNOWN = dict(cov="URL is unknown to Google", verdict="NEUTRAL")


def urlset(*urls, lastmod=None):
    mod = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
    body = "".join(f"<url><loc>{u}</loc>{mod}</url>" for u in urls)
    return f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'.encode()


def smindex(*urls):
    body = "".join(f"<sitemap><loc>{u}</loc></sitemap>" for u in urls)
    return f'<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</sitemapindex>'.encode()


class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get(self, url, max_bytes=None):
        self.calls.append(url)
        v = self.pages.get(url)
        if v is None:
            raise discovery.FetchError("Failed with status 404.", 404)
        if isinstance(v, Exception):
            raise v
        return 200, v


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Example", domain=DOMAIN, gsc_property=PROP)
        self.user = User.objects.create_user("owner", password="x", is_staff=True)
        self.client.force_login(self.user)
        rotation.PACE_SECONDS, self._pace = 0, rotation.PACE_SECONDS

    def tearDown(self):
        rotation.PACE_SECONDS = self._pace

    def setting(self, **kw):
        s, _ = IndexSetting.objects.get_or_create(site=self.site)
        for k, v in {"enabled": True, **kw}.items():
            setattr(s, k, v)
        s.save()
        return s

    def page(self, path, first_seen=None, active=True, site=None):
        return IndexPage.objects.create(site=site or self.site, url=f"{U}{path}", first_seen=first_seen or NOW,
                                        active=active)

    def api(self, name, *args):
        return reverse(f"rt:api:{name}", args=[DOMAIN, *args])


class StatusTests(TestCase):
    def test_mapping(self):
        cases = [
            (res(), "indexed"),
            (res(cov="Indexed, not submitted in sitemap", verdict="NEUTRAL"), "indexed"),
            (res(cov="Indexed, though blocked by robots.txt", verdict="NEUTRAL"), "indexed"),
            (res(cov="Not found (404)", verdict="FAIL", fetch="NOT_FOUND"), "error"),
            (res(cov="Server error (5xx)", verdict="FAIL", fetch="SUCCESSFUL"), "error"),
            (res(cov="Soft 404", verdict="FAIL"), "error"),
            (res(cov="Something", verdict="FAIL", fetch="SOFT_404"), "error"),
            (res(**CRAWLED), "crawled"),
            (res(**DISCOVERED), "discovered"),
            (res(**UNKNOWN), "unknown"),
            (res(cov="Excluded by 'noindex' tag", verdict="FAIL"), "excluded"),
            (res(cov="Page with redirect", verdict="NEUTRAL"), "excluded"),
            (res(cov="Alternate page with proper canonical tag", verdict="NEUTRAL"), "excluded"),
        ]
        for result, want in cases:
            self.assertEqual(status_of(result), want, result["coverage_state"])

    def test_request_link(self):
        link = idx.inspect_link(PROP, f"{U}/a b")
        self.assertEqual(link, "https://search.google.com/search-console/inspect?resource_id="
                               "sc-domain%3Aexample.co.uk&id=https%3A%2F%2Fexample.co.uk%2Fa%20b")
        self.assertEqual(idx.inspect_link("", f"{U}/"), "")


class FakeResponse:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data

    def json(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data


class SourceTests(TestCase):
    RAW = {"inspectionResult": {
        "indexStatusResult": {"verdict": "PASS", "coverageState": "Submitted and indexed",
                              "robotsTxtState": "ALLOWED", "indexingState": "INDEXING_ALLOWED",
                              "lastCrawlTime": "2026-11-01T10:20:30Z", "pageFetchState": "SUCCESSFUL",
                              "googleCanonical": f"{U}/", "userCanonical": f"{U}/", "crawledAs": "MOBILE"},
        "richResultsResult": {"verdict": "PASS", "detectedItems": [
            {"richResultType": "Breadcrumbs", "items": [{"name": "x", "issues": [{"issueMessage": "m"}]}]},
            {"richResultType": "FAQ", "items": [{"name": "y"}]}]}}}

    def session(self, resp):
        s = mock.Mock()
        s.post.return_value = resp
        s.get.return_value = resp
        return mock.patch("tracker.sources.google.session", return_value=s), s

    def test_inspect_normalizes(self):
        p, s = self.session(FakeResponse(200, self.RAW))
        with p:
            out = inspection.inspect(PROP, f"{U}/")
        body = s.post.call_args.kwargs["json"]
        self.assertEqual(body, {"inspectionUrl": f"{U}/", "siteUrl": PROP, "languageCode": "en-GB"})
        self.assertEqual(s.post.call_args.args[0], inspection.INSPECT_URL)
        self.assertEqual(out["coverage_state"], "Submitted and indexed")
        self.assertEqual(out["last_crawl"], datetime(2026, 11, 1, 10, 20, 30, tzinfo=dt_timezone.utc))
        self.assertEqual(out["rich_results"], {"verdict": "PASS", "types": ["Breadcrumbs", "FAQ"], "issues": 1})
        self.assertEqual(out["crawled_as"], "MOBILE")

    def test_inspect_no_rich_results(self):
        raw = {"inspectionResult": {"indexStatusResult": {"coverageState": "URL is unknown to Google",
                                                          "verdict": "NEUTRAL"}}}
        p, _ = self.session(FakeResponse(200, raw))
        with p:
            out = inspection.inspect(PROP, f"{U}/")
        self.assertEqual(out["rich_results"], {})
        self.assertIsNone(out["last_crawl"])

    def test_errors(self):
        p, _ = self.session(FakeResponse(429, {"error": {"message": "Quota exceeded for quota metric"}}))
        with p, self.assertRaises(inspection.QuotaError):
            inspection.inspect(PROP, f"{U}/")
        p, _ = self.session(FakeResponse(403, {"error": {"message": "You do not own this site."}}))
        with p, self.assertRaisesMessage(RuntimeError, "Google answered 403: You do not own this site."):
            inspection.inspect(PROP, f"{U}/")
        p, _ = self.session(FakeResponse(400, {"error": {"message": "Invalid URL."}}))
        with p, self.assertRaisesMessage(inspection.PageError, "Google answered 400: Invalid URL."):
            inspection.inspect(PROP, f"{U}/")

    def test_list_sitemaps(self):
        data = {"sitemap": [{"path": f"{U}/sitemap.xml", "isSitemapsIndex": True, "errors": "2", "warnings": "0",
                             "lastDownloaded": "2026-11-20T00:00:00Z"}, {"isPending": True}]}
        p, s = self.session(FakeResponse(200, data))
        with p:
            out = inspection.list_sitemaps(PROP)
        self.assertIn("/sites/sc-domain%3Aexample.co.uk/sitemaps", s.get.call_args.args[0])
        self.assertEqual(out, [{"url": f"{U}/sitemap.xml", "is_index": True, "errors": 2, "warnings": 0,
                                "last_downloaded": "2026-11-20T00:00:00Z"}])


class RecordTests(Base):
    def test_store_on_change(self):
        p = self.page("/a")
        first = rotation.record(p, res(**CRAWLED), now=NOW)
        self.assertTrue(first.is_new)
        self.assertEqual(first.previous_status, "")
        same = rotation.record(p, res(**CRAWLED, crawl=NOW), now=NOW + timedelta(days=2))
        self.assertFalse(same.is_new)
        self.assertEqual(same.pk, first.pk)
        same.refresh_from_db()
        self.assertEqual(same.checks, 2)
        self.assertEqual(same.checked_at, NOW + timedelta(days=2))
        self.assertEqual(same.inspected_at, NOW)
        self.assertEqual(same.last_crawl, NOW)
        moved = rotation.record(p, res(crawl=NOW), now=NOW + timedelta(days=3))
        self.assertTrue(moved.is_new)
        self.assertEqual(moved.previous_status, "crawled")
        p.refresh_from_db()
        self.assertEqual(p.latest_id, moved.pk)
        self.assertEqual(IndexInspection.objects.count(), 2)

    def test_canonical_and_rich_changes_store_rows(self):
        p = self.page("/a")
        rotation.record(p, res(canon=f"{U}/a"), now=NOW)
        rotation.record(p, res(canon=f"{U}/b"), now=NOW + timedelta(days=1))
        rotation.record(p, res(canon=f"{U}/b", rich={"verdict": "PASS", "types": ["FAQ"]}),
                        now=NOW + timedelta(days=2))
        rotation.record(p, res(canon=f"{U}/b", rich={"verdict": "PASS", "types": ["FAQ", "Breadcrumbs"]}),
                        now=NOW + timedelta(days=3))
        self.assertEqual(IndexInspection.objects.filter(page=p).count(), 3)
        self.assertEqual(p.inspections.first().rich_results["types"], ["FAQ", "Breadcrumbs"])

    def test_dashes_become_hyphens(self):
        p = self.page("/a")
        row = rotation.record(p, res(cov="Discovered \u2013 currently not indexed", verdict="NEUTRAL"), now=NOW)
        self.assertEqual((row.status, row.coverage_state), ("discovered", "Discovered - currently not indexed"))
        same = rotation.record(p, res(**DISCOVERED), now=NOW + timedelta(days=1))
        self.assertFalse(same.is_new)

    def test_long_values_are_clipped(self):
        p = self.page("/a")
        row = rotation.record(p, res(cov="x" * 400, verdict="NEUTRAL"), now=NOW)
        self.assertEqual(len(row.coverage_state), 200)


class QuotaTests(Base):
    def test_pacific_day_and_cap(self):
        self.assertEqual(rotation.quota_day(datetime(2026, 11, 23, 7, 0, tzinfo=dt_timezone.utc)), date(2026, 11, 22))
        self.assertEqual(rotation.quota_day(datetime(2026, 11, 23, 9, 0, tzinfo=dt_timezone.utc)), date(2026, 11, 23))
        s = self.setting(daily_limit=5000)
        self.assertEqual(rotation.quota_left(s, NOW), rotation.QUOTA_CAP)
        s = self.setting(daily_limit=3)
        self.assertEqual(rotation.quota_left(s, NOW), 3)

    def test_take_and_reset(self):
        s = self.setting(daily_limit=2)
        self.assertTrue(rotation.take_quota(s, NOW))
        self.assertTrue(rotation.take_quota(s, NOW))
        self.assertFalse(rotation.take_quota(s, NOW))
        self.assertEqual(rotation.quota_left(s, NOW), 0)
        tomorrow = NOW + timedelta(days=1)
        self.assertEqual(rotation.quota_left(s, tomorrow), 2)
        self.assertTrue(rotation.take_quota(s, tomorrow))
        s.refresh_from_db()
        self.assertEqual((s.quota_day, s.quota_used), (date(2026, 11, 24), 1))

    def test_shared_property(self):
        s = self.setting(daily_limit=2000)
        blog = Site.objects.create(name="Blog", domain=f"blog.{DOMAIN}", gsc_property=PROP)
        other = Site.objects.create(name="Other", domain="other.com", gsc_property="sc-domain:other.com")
        b = IndexSetting.objects.create(site=blog, enabled=True, daily_limit=2000)
        o = IndexSetting.objects.create(site=other, enabled=True, daily_limit=2000)
        IndexSetting.objects.filter(pk=s.pk).update(quota_day=date(2026, 11, 23), quota_used=1999)
        s.refresh_from_db()
        self.assertEqual(rotation.quota_left(b, NOW), 1)
        self.assertEqual(rotation.quota_left(o, NOW), 2000)
        self.assertTrue(rotation.take_quota(b, NOW))
        self.assertFalse(rotation.take_quota(b, NOW))
        self.assertFalse(rotation.take_quota(s, NOW))
        self.assertTrue(rotation.take_quota(o, NOW))
        self.assertEqual(rotation.quota_left(s, NOW + timedelta(days=1)), 2000)


class RotationTests(Base):
    def test_due_order(self):
        old_new = self.page("/new-old", first_seen=NOW - timedelta(days=5))
        new_new = self.page("/new-new", first_seen=NOW - timedelta(days=1))
        stale = self.page("/stale", first_seen=NOW - timedelta(days=9))
        older = self.page("/older", first_seen=NOW - timedelta(days=9))
        fresh = self.page("/fresh", first_seen=NOW - timedelta(days=9))
        self.page("/gone", first_seen=NOW, active=False)
        rotation.record(stale, res(), now=NOW - timedelta(days=2))
        rotation.record(older, res(), now=NOW - timedelta(days=3))
        rotation.record(fresh, res(), now=NOW - timedelta(hours=5))
        due = rotation.due_pages(self.site, 10, now=NOW)
        self.assertEqual([p.url for p in due], [new_new.url, old_new.url, older.url, stale.url])
        self.assertEqual(len(rotation.due_pages(self.site, 2, now=NOW)), 2)
        self.assertEqual(rotation.due_pages(self.site, 0, now=NOW), [])

    def test_inspect_site(self):
        s = self.setting(daily_limit=10)
        for i in range(4):
            self.page(f"/p{i}", first_seen=NOW - timedelta(days=i))
        with mock.patch("tracker.sources.inspection.inspect", return_value=res()) as m:
            out = rotation.inspect_site(self.site, limit=3, now=NOW)
        self.assertEqual(m.call_count, 3)
        self.assertEqual(out, {"inspected": 3, "changed": 3, "failed": 0, "quota_left": 7, "stopped": ""})
        s.refresh_from_db()
        self.assertEqual(s.quota_used, 3)
        self.assertEqual(s.last_run, NOW)
        day = IndexDay.objects.get(site=self.site)
        self.assertEqual(day.counts, {"indexed": 3, "pending": 1})
        self.assertEqual(day.total, 4)

    def test_failures_count_and_retry_later(self):
        s = self.setting(daily_limit=10)
        a, b = self.page("/a"), self.page("/b", first_seen=NOW - timedelta(days=1))
        with mock.patch("tracker.sources.inspection.inspect", side_effect=[RuntimeError("Google answered 500."), res()]):
            out = rotation.inspect_site(self.site, now=NOW)
        self.assertEqual((out["inspected"], out["failed"]), (1, 1))
        s.refresh_from_db()
        self.assertEqual(s.quota_used, 2)
        self.assertEqual(s.last_error, "Google answered 500.")
        a.refresh_from_db()
        self.assertIsNone(a.latest_id)
        self.assertEqual(a.last_attempt, NOW)
        self.assertEqual(rotation.due_pages(self.site, 5, now=NOW), [])
        later = NOW + timedelta(hours=rotation.RECHECK_HOURS + 1)
        self.assertEqual([p.pk for p in rotation.due_pages(self.site, 5, now=later)], [a.pk, b.pk])

    def test_rejected_pages_move_back(self):
        self.setting(daily_limit=12)
        pages = [self.page(f"/p{i:02}") for i in range(20)]
        bad = {p.url for p in pages[7:12]}

        def fake(prop, url):
            if url in bad:
                raise RuntimeError("Google answered 403.")
            return res()

        seen = set()
        for day in range(4):
            with mock.patch("tracker.sources.inspection.inspect", side_effect=fake) as m:
                out = rotation.inspect_site(self.site, now=NOW + timedelta(days=day))
            seen.update(c.args[1] for c in m.call_args_list)
            if day:
                self.assertGreater(out["inspected"], 0, day)
        self.assertEqual(seen, {p.url for p in pages})
        self.assertEqual(IndexPage.objects.filter(site=self.site, latest__isnull=False).count(), 15)

    def test_page_errors_do_not_stop(self):
        self.setting(daily_limit=50)
        for i in range(8):
            self.page(f"/p{i}")
        errs = [inspection.PageError("Google answered 400.")] * 6 + [res(), res()]
        with mock.patch("tracker.sources.inspection.inspect", side_effect=[res()] + errs) as m:
            out = rotation.inspect_site(self.site, now=NOW)
        self.assertEqual(m.call_count, 8)
        self.assertEqual((out["inspected"], out["failed"], out["stopped"]), (2, 6, ""))
        with mock.patch("tracker.sources.inspection.inspect", side_effect=inspection.PageError("bad")) as m:
            out = rotation.inspect_site(self.site, now=NOW + timedelta(days=1))
        self.assertEqual((m.call_count, out["stopped"]), (rotation.MAX_FAILS, "errors"))

    def test_quota_error_stops_for_the_day(self):
        s = self.setting(daily_limit=10)
        for i in range(3):
            self.page(f"/p{i}")
        with mock.patch("tracker.sources.inspection.inspect", side_effect=inspection.QuotaError("429")) as m:
            out = rotation.inspect_site(self.site, now=NOW)
        self.assertEqual(m.call_count, 1)
        self.assertEqual(out["stopped"], "quota")
        self.assertEqual(out["quota_left"], 0)
        s.refresh_from_db()
        self.assertEqual(s.quota_used, 10)

    def test_repeated_errors_stop(self):
        self.setting(daily_limit=50)
        for i in range(8):
            self.page(f"/p{i}")
        with mock.patch("tracker.sources.inspection.inspect", side_effect=RuntimeError("bad")) as m:
            out = rotation.inspect_site(self.site, now=NOW)
        self.assertEqual(m.call_count, rotation.MAX_FAILS)
        self.assertEqual(out["stopped"], "errors")

    def test_no_property(self):
        self.site.gsc_property = ""
        self.site.save()
        self.setting()
        self.page("/a")
        with mock.patch("tracker.sources.inspection.inspect") as m:
            out = rotation.inspect_site(self.site, now=NOW)
        m.assert_not_called()
        self.assertEqual(out["stopped"], "not_connected")


class Resp:
    def __init__(self, status, body=b"", location=None):
        self.status_code = status
        self.headers = {"location": location} if location else {}
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, size):
        yield self.body


class FetcherGuardTests(TestCase):
    def fetch(self, *responses):
        session = mock.Mock(headers={})
        session.get.side_effect = list(responses)

        def resolve(host, port):
            return ["93.184.216.34"] if host.endswith(DOMAIN) else ["127.0.0.1"]

        with mock.patch("competitors.fetch.resolve_host", side_effect=resolve):
            f = discovery.Fetcher(sleep=lambda s: None, session=session)
            try:
                return f.get(f"{U}/sitemap.xml"), session
            except discovery.FetchError as e:
                return e, session

    def test_redirect_on_site_followed(self):
        out, s = self.fetch(Resp(301, location=f"https://www.{DOMAIN}/sitemap.xml"), Resp(200, urlset(f"{U}/a")))
        self.assertEqual(out[0], 200)
        self.assertEqual([c.args[0] for c in s.get.call_args_list], [f"{U}/sitemap.xml",
                                                                     f"https://www.{DOMAIN}/sitemap.xml"])
        self.assertTrue(all(c.kwargs["allow_redirects"] is False for c in s.get.call_args_list))

    def test_redirect_to_private_address_refused(self):
        for target in ("http://127.0.0.1:8796/internal-admin", "http://localhost/admin",
                       "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/s.xml"):
            out, s = self.fetch(Resp(302, location=target))
            self.assertIsInstance(out, discovery.FetchError, target)
            self.assertEqual(str(out), discovery.UNSAFE, target)
            self.assertEqual(s.get.call_count, 1, target)

    def test_redirect_loop(self):
        out, _ = self.fetch(Resp(302, location=f"{U}/b.xml"), Resp(302, location=f"{U}/sitemap.xml"))
        self.assertEqual(str(out), "Redirect loop.")


class SlowServerTests(SimpleTestCase):
    HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: text/xml\r\n"

    def setUp(self):
        for p in (mock.patch("tracker.indexing.discovery.check_url"),
                  mock.patch("competitors.fetch.ip_allowed", return_value=True),
                  mock.patch.object(discovery, "MAX_SECONDS", 0.2)):
            p.start()
            self.addCleanup(p.stop)

    def serve(self, head):
        stop = threading.Event()

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                try:
                    self.request.sendall(head)
                    while not stop.wait(0.05):
                        self.request.sendall(b"a")
                except OSError:
                    pass

        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(stop.set)
        return f"http://127.0.0.1:{server.server_address[1]}/s.xml"

    def test_one_file_has_a_time_limit(self):
        close = self.HEAD + b"Connection: close\r\n"
        for head in (self.HEAD + b"Content-Length: 9000\r\n\r\n", self.HEAD + b"\r\n", self.HEAD + b"X-A: ",
                     close + b"Content-Length: 9000\r\n\r\n", close + b"Transfer-Encoding: chunked\r\n\r\n"):
            url, start = self.serve(head), time.monotonic()
            with self.subTest(head), self.assertRaisesMessage(discovery.FetchError, discovery.TOO_SLOW):
                discovery.Fetcher().get(url)
            self.assertLess(time.monotonic() - start, 3)

    def test_the_whole_call_has_a_time_limit(self):
        url, start = self.serve(self.HEAD + b"\r\n"), time.monotonic()
        with mock.patch.object(discovery, "WEB_SECONDS", 0.6):
            out = discovery.validate([f"{url}?{n}" for n in range(9)])
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual([out[0]["error"], out[-1]["error"]], [discovery.TOO_SLOW, discovery.NO_TIME])

    def test_addresses_that_do_not_answer(self):
        def connect(sock, address):
            time.sleep(0.1)
            raise TimeoutError

        found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))] * 200
        start = time.monotonic()
        with mock.patch("socket.getaddrinfo", return_value=found), \
                mock.patch.object(socket.socket, "connect", connect), \
                self.assertRaisesMessage(discovery.FetchError, discovery.TOO_SLOW):
            discovery.Fetcher().get("http://slow.test/s.xml")
        self.assertLess(time.monotonic() - start, 3)


class ParseLimitTests(SimpleTestCase):
    def xml(self, body, root="urlset"):
        return f"<{root}>{body}</{root}>".encode()

    def test_extension_tags(self):
        body = f"""<url><loc>{U}/a</loc><lastmod>2026-11-01</lastmod>
            <image:image><image:loc>{U}/a.png</image:loc><image:caption>A</image:caption></image:image>
            <video:video><video:thumbnail_loc>{U}/v.png</video:thumbnail_loc><video:tag>x</video:tag></video:video>
            <news:news><news:publication><news:name>N</news:name></news:publication></news:news>
            <xhtml:link rel="alternate" hreflang="de" href="{U}/de/a"/></url><url><loc> {U}/b </loc></url>"""
        spaces = " ".join(f'xmlns:{n}="http://example.com/{n}"' for n in ("image", "video", "news", "xhtml"))
        data = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" {spaces}>{body}</urlset>'.encode()
        self.assertEqual(discovery.parse(data), ("urlset", [
            (f"{U}/a", datetime(2026, 11, 1, tzinfo=dt_timezone.utc)), (f"{U}/b", None)]))

    def test_too_many_tags(self):
        with mock.patch.object(discovery, "MAX_TAGS", 5000):
            for body in ("<a/>" * 6000, "<url>" + "<a/>" * 6000 + "</url>", "<a>" * 20 + "</a>" * 20,
                         "".join(f"<a{n}/>" for n in range(2000)),
                         "<a " + " ".join(f"a{n}='>'" for n in range(130000)) + "/>"):
                with self.subTest(body[:20]), self.assertRaisesMessage(discovery.NotSitemap, discovery.TOO_COMPLEX):
                    discovery.parse(self.xml(body))

    def test_unknown_tags_are_not_kept(self):
        for body in ("<a/>" * 40000, "<url><loc>x</loc>" + "<a>b</a>" * 40000 + "</url>"):
            data = self.xml(body)
            tracemalloc.start()
            try:
                discovery.parse(data)
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            self.assertLess(peak, 2 * 1024 * 1024)

    def test_stops_at_the_most_urls(self):
        with mock.patch.object(discovery, "MAX_URLS", 3):
            self.assertEqual(len(discovery.parse(urlset(*[f"{U}/{n}" for n in range(9)]))[1]), 3)
            self.assertEqual(len(discovery.parse("\r".join([f"{U}/a"] * 9).encode())[1]), 3)
        lines = "".join(f"Sitemap: {U}/{n}.xml\n" for n in range(900)).encode()
        self.assertEqual(len(discovery.robots_sitemaps(FakeFetcher({f"{U}/robots.txt": lines}), DOMAIN)), 500)


class DiscoveryTests(Base):
    def test_parse(self):
        kind, entries = discovery.parse(urlset(f"{U}/a", lastmod="2026-11-01"))
        self.assertEqual(kind, "urlset")
        self.assertEqual(entries[0][0], f"{U}/a")
        self.assertEqual(entries[0][1], datetime(2026, 11, 1, tzinfo=dt_timezone.utc))
        self.assertEqual(discovery.parse(gzip.compress(smindex(f"{U}/s1.xml")))[0], "index")
        self.assertEqual(discovery.parse(f"{U}/a\n{U}/b\n".encode())[1], [(f"{U}/a", None), (f"{U}/b", None)])
        for bad in (b"<html><body>hi</body></html>", b"hello", b"<urlset><url>"):
            with self.assertRaises(discovery.NotSitemap):
                discovery.parse(bad)
        bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaa">]><urlset><url><loc>&a;</loc></url></urlset>'
        with self.assertRaises(discovery.NotSitemap):
            discovery.parse(bomb)

    def test_clean_url(self):
        hosts = discovery.hosts_of(DOMAIN)
        self.assertEqual(discovery.clean_url(f"{U}/a#top", hosts), f"{U}/a")
        self.assertEqual(discovery.clean_url(f"https://WWW.{DOMAIN}/A?x=1", hosts), f"https://www.{DOMAIN}/A?x=1")
        self.assertEqual(discovery.clean_url(f"https://{DOMAIN}", hosts), f"{U}/")
        self.assertIsNone(discovery.clean_url("https://other.com/a", hosts))
        self.assertIsNone(discovery.clean_url(f"ftp://{DOMAIN}/a", hosts))
        self.assertIsNone(discovery.clean_url(f"{U}/" + "x" * 700, hosts))
        self.assertIsNone(discovery.clean_url(f"https://{DOMAIN}:6379/sitemap.xml", hosts))
        self.assertIsNone(discovery.clean_url(f"https://admin:pw@{DOMAIN}/s.xml", hosts))
        self.assertIsNone(discovery.clean_url(f"https://{DOMAIN}:99999/s.xml", hosts))
        self.assertEqual(discovery.clean_url(f"https://{DOMAIN}:443/s.xml", hosts), f"https://{DOMAIN}:443/s.xml")

    def test_gsc_first_with_index_expansion(self):
        self.setting()
        f = FakeFetcher({
            f"{U}/sitemap.xml": smindex(f"{U}/s1.xml", f"{U}/s2.xml", "https://cdn.other.com/s3.xml"),
            f"{U}/s1.xml": urlset(f"{U}/a", f"https://www.{DOMAIN}/b", "https://other.com/x", f"{U}/a#frag"),
            f"{U}/s2.xml": gzip.compress(urlset(f"{U}/c", f"{U}/a")),
        })
        listed = [{"url": f"{U}/sitemap.xml", "is_index": True, "last_downloaded": "", "errors": 0, "warnings": 0}]
        with mock.patch("tracker.sources.inspection.list_sitemaps", return_value=listed):
            out = discovery.refresh(self.site, now=NOW, fetcher=f)
        self.assertEqual(out, {"sitemaps": 1, "pages": 3, "new": 3, "dropped": 0, "errors": []})
        self.assertEqual(list(IndexPage.objects.order_by("id").values_list("url", flat=True)),
                         [f"{U}/a", f"https://www.{DOMAIN}/b", f"{U}/c"])
        sm = IndexSitemap.objects.get()
        self.assertEqual((sm.origin, sm.is_index, sm.url_count, sm.last_status), ("gsc", True, 4, 200))
        self.assertNotIn(f"{U}/robots.txt", f.calls)
        self.assertEqual(IndexDay.objects.get(site=self.site).counts, {"pending": 3})

    def test_robots_then_default(self):
        f = FakeFetcher({f"{U}/robots.txt": f"User-agent: *\nSitemap: {U}/pages.xml\nsitemap: https://x.com/s.xml\n".encode(),
                         f"{U}/pages.xml": urlset(f"{U}/a")})
        with mock.patch("tracker.sources.inspection.list_sitemaps", return_value=[]):
            out = discovery.refresh(self.site, now=NOW, fetcher=f)
        self.assertEqual(out["pages"], 1)
        self.assertEqual(list(IndexSitemap.objects.values_list("url", "origin")), [(f"{U}/pages.xml", "robots")])
        f = FakeFetcher({f"{U}/sitemap.xml": urlset(f"{U}/a", f"{U}/b")})
        with mock.patch("tracker.sources.inspection.list_sitemaps", side_effect=RuntimeError("Google answered 500.")):
            out = discovery.refresh(self.site, now=NOW, fetcher=f)
        self.assertEqual(out["pages"], 2)
        self.assertEqual(out["errors"][0]["url"], "Search Console sitemaps")
        self.assertEqual(list(IndexSitemap.objects.values_list("origin", flat=True)), ["default"])

    def test_custom_wins_and_unselected_skipped(self):
        IndexSitemap.objects.create(site=self.site, url=f"{U}/mine.xml", origin="custom")
        IndexSitemap.objects.create(site=self.site, url=f"{U}/off.xml", origin="custom", selected=False)
        f = FakeFetcher({f"{U}/mine.xml": urlset(f"{U}/m"), f"{U}/off.xml": urlset(f"{U}/o")})
        with mock.patch("tracker.sources.inspection.list_sitemaps") as gsc:
            out = discovery.refresh(self.site, now=NOW, fetcher=f)
        gsc.assert_not_called()
        self.assertEqual(out["pages"], 1)
        self.assertEqual(f.calls, [f"{U}/mine.xml"])

    def test_cap_drop_and_history(self):
        s = self.setting(max_pages=2)
        sm = IndexSitemap.objects.create(site=self.site, url=f"{U}/mine.xml", origin="custom")
        f = FakeFetcher({sm.url: urlset(f"{U}/a", f"{U}/b", f"{U}/c")})
        discovery.refresh(self.site, now=NOW, fetcher=f)
        self.assertEqual(list(IndexPage.objects.filter(active=True).values_list("url", flat=True)), [f"{U}/a", f"{U}/b"])
        a = IndexPage.objects.get(url=f"{U}/a")
        rotation.record(a, res(), now=NOW)
        s.max_pages = 5
        s.save()
        later = NOW + timedelta(days=2)
        f.pages[sm.url] = urlset(f"{U}/b", f"{U}/c", f"{U}/d", lastmod="2026-11-20")
        out = discovery.refresh(self.site, now=later, fetcher=f)
        self.assertEqual((out["new"], out["dropped"], out["pages"]), (1, 1, 3))
        a.refresh_from_db()
        self.assertFalse(a.active)
        self.assertEqual(a.inspections.count(), 1)
        b = IndexPage.objects.get(url=f"{U}/b")
        self.assertEqual((b.first_seen, b.last_seen_in_sitemap), (NOW, later))
        self.assertEqual(b.sitemap_lastmod, datetime(2026, 11, 20, tzinfo=dt_timezone.utc))
        self.assertTrue(IndexPage.objects.get(url=f"{U}/c").active)
        self.assertEqual(IndexSetting.objects.get(site=self.site).discovered_at, later)

    def test_failed_sitemap_keeps_pages(self):
        sm = IndexSitemap.objects.create(site=self.site, url=f"{U}/mine.xml", origin="custom")
        f = FakeFetcher({sm.url: urlset(f"{U}/a")})
        discovery.refresh(self.site, now=NOW, fetcher=f)
        f.pages[sm.url] = discovery.FetchError("Failed with status 403.", 403)
        out = discovery.refresh(self.site, now=NOW, fetcher=f)
        self.assertEqual(out["pages"], 1)
        self.assertEqual(out["errors"], [{"url": sm.url, "error": "Failed with status 403."}])
        sm.refresh_from_db()
        self.assertEqual((sm.last_status, sm.last_error), (403, "Failed with status 403."))
        summary = idx.summary(self.site)
        self.assertEqual(summary["sitemap_errors"], [{"url": sm.url, "status": 403, "error": "Failed with status 403."}])

    def test_failed_child_keeps_its_pages(self):
        sm = IndexSitemap.objects.create(site=self.site, url=f"{U}/index.xml", origin="custom")
        f = FakeFetcher({sm.url: smindex(f"{U}/s1.xml", f"{U}/s2.xml"), f"{U}/s1.xml": urlset(f"{U}/a"),
                         f"{U}/s2.xml": urlset(f"{U}/b")})
        discovery.refresh(self.site, now=NOW, fetcher=f)
        del f.pages[f"{U}/s2.xml"]
        out = discovery.refresh(self.site, now=NOW, fetcher=f)
        self.assertEqual(out["pages"], 2)
        sm.refresh_from_db()
        self.assertTrue(sm.last_error.startswith("1 of 2 child sitemaps failed."))

    def test_none_selected_turns_pages_off(self):
        sm = IndexSitemap.objects.create(site=self.site, url=f"{U}/mine.xml", origin="custom")
        f = FakeFetcher({sm.url: urlset(f"{U}/a")})
        discovery.refresh(self.site, now=NOW, fetcher=f)
        sm.selected = False
        sm.save()
        out = discovery.refresh(self.site, now=NOW, fetcher=f)
        self.assertEqual((out["pages"], out["dropped"]), (0, 1))

    def test_validate(self):
        f = FakeFetcher({f"{U}/ok.xml": urlset(f"{U}/a", f"{U}/b"), f"{U}/idx.xml": smindex(f"{U}/ok.xml"),
                         f"{U}/empty.xml": urlset(), f"{U}/page": b"<html></html>"})
        out = {r["url"]: r for r in discovery.validate([f"{U}/ok.xml", f"{U}/idx.xml", f"{U}/empty.xml",
                                                        f"{U}/page", f"{U}/missing.xml"], fetcher=f)}
        self.assertEqual((out[f"{U}/ok.xml"]["ok"], out[f"{U}/ok.xml"]["count"]), (True, 2))
        self.assertTrue(out[f"{U}/idx.xml"]["is_index"])
        self.assertFalse(out[f"{U}/empty.xml"]["ok"])
        self.assertEqual(out[f"{U}/page"]["error"], "This is not a sitemap.")
        self.assertEqual((out[f"{U}/missing.xml"]["status"], out[f"{U}/missing.xml"]["ok"]), (404, False))


class Data(Base):
    def build(self):
        now = timezone.now()
        self.now = now
        self.setting(daily_limit=100, last_run=now)
        base = now - timedelta(days=60)
        self.p_ok = self.page("/ok", first_seen=base)
        self.p_old = self.page("/old-crawl", first_seen=base)
        self.p_crawl = self.page("/rates/crawled", first_seen=base)
        self.p_new = self.page("/blog/new", first_seen=now - timedelta(days=3))
        self.p_pending = self.page("/pending", first_seen=now - timedelta(days=1))
        self.p_off = self.page("/off", first_seen=base, active=False)
        rotation.record(self.p_ok, res(crawl=now - timedelta(days=2)), now=now - timedelta(days=10))
        rotation.record(self.p_old, res(crawl=now - timedelta(days=120)), now=now - timedelta(days=10))
        rotation.record(self.p_crawl, res(crawl=now - timedelta(days=4)), now=now - timedelta(days=30))
        rotation.record(self.p_crawl, res(**CRAWLED, crawl=now - timedelta(days=4)), now=now - timedelta(days=5))
        rotation.record(self.p_new, res(**DISCOVERED), now=now - timedelta(days=2))
        rotation.record(self.p_off, res(), now=now - timedelta(days=10))
        day = GscPageDay.objects
        last = timezone.localdate() - timedelta(days=3)
        day.create(site=self.site, date=last, page=self.p_crawl.url, clicks=5, impressions=300, position=8)
        day.create(site=self.site, date=last - timedelta(days=5), page=self.p_crawl.url, clicks=1, impressions=20,
                   position=8)
        day.create(site=self.site, date=last - timedelta(days=40), page=self.p_crawl.url, clicks=50, impressions=900,
                   position=8)
        day.create(site=self.site, date=last, page=self.p_new.url, clicks=0, impressions=40, position=20)
        day.create(site=self.site, date=last, page=self.p_ok.url, clicks=9, impressions=100, position=3)
        GscSiteDay.objects.create(site=self.site, date=last, clicks=14, impressions=440, position=8)


class AnalyticsTests(Data):
    def test_summary(self):
        self.build()
        s = idx.summary(self.site)
        self.assertTrue(s["enabled"])
        self.assertIsNone(s["unavailable"])
        self.assertEqual(s["counts"], {"indexed": 2, "crawled": 1, "discovered": 1, "unknown": 0, "excluded": 0,
                                       "error": 0, "pending": 1})
        self.assertEqual(s["progress"], {"inspected": 4, "pending": 1, "pct": 80.0})
        self.assertEqual(s["index_pct"], 50.0)
        self.assertEqual(s["pages"]["active"], 5)
        self.assertEqual(s["quota"]["limit"], 100)
        self.assertEqual(s["cadence_days"], 1)
        states = {(x["status"], x["coverage_state"]): x["count"] for x in s["states"]}
        self.assertEqual(states[("indexed", "Submitted and indexed")], 2)

    def test_off_states(self):
        s = idx.summary(self.site)
        self.assertEqual(s["unavailable"]["code"], "not_enabled")
        self.assertEqual(s["progress"]["pct"], 0)
        self.site.gsc_property = ""
        self.site.save()
        self.assertEqual(idx.summary(self.site)["unavailable"]["code"], "not_connected")
        self.assertEqual(idx.weekly_digest(self.site, date(2026, 11, 16), date(2026, 11, 22)),
                         {"domain": DOMAIN, "name": "Example", "enabled": False})

    def test_pages_rows_and_filters(self):
        self.build()
        out = idx.pages(self.site, {})
        self.assertEqual(out["counts"]["all"], 5)
        self.assertEqual(out["counts"]["not_indexed"], 2)
        self.assertEqual(out["counts"]["risk"], 1)
        self.assertEqual(out["counts"]["recent"], 1)
        self.assertEqual([r["label"] for r in out["rows"]][:2], ["/rates/crawled", "/blog/new"])
        self.assertEqual(out["rows"][-1]["status"], "pending")
        crawled = out["rows"][0]
        self.assertEqual((crawled["clicks"], crawled["impressions"]), (6, 320))
        self.assertEqual(crawled["coverage_state"], "Crawled - currently not indexed")
        self.assertTrue(crawled["inspect_url"].startswith("https://search.google.com/search-console/inspect?"))
        self.assertEqual([r["label"] for r in idx.pages(self.site, {"st": "not_indexed"})["rows"]],
                         ["/rates/crawled", "/blog/new"])
        self.assertEqual([r["label"] for r in idx.pages(self.site, {"risk": "1"})["rows"]], ["/old-crawl"])
        self.assertEqual([r["label"] for r in idx.pages(self.site, {"recent": "1"})["rows"]], ["/blog/new"])
        self.assertEqual([r["label"] for r in idx.pages(self.site, {"q": "RATES"})["rows"]], ["/rates/crawled"])
        self.assertEqual([r["label"] for r in idx.pages(self.site, {"st": "pending"})["rows"]], ["/pending"])
        by_clicks = idx.pages(self.site, {"sort": "clicks"})
        self.assertEqual((by_clicks["dir"], by_clicks["rows"][0]["label"]), ("desc", "/ok"))
        asc = idx.pages(self.site, {"sort": "last_crawl", "dir": "asc"})["rows"]
        self.assertEqual(asc[0]["label"], "/old-crawl")
        self.assertIsNone(asc[-1]["last_crawl"])
        paged = idx.pages(self.site, {"per": "2", "page": "9"})
        self.assertEqual(paged["pagination"], {"page": 3, "per": 2, "pages": 3, "total": 5})
        self.assertEqual(len(paged["rows"]), 1)
        for bad in ({"st": "nope"}, {"sort": "x"}, {"dir": "up"}, {"page": "x"}, {"group": "abc"}):
            with self.assertRaises(idx.ParamError):
                idx.pages(self.site, bad)

    def test_group_and_priority(self):
        self.build()
        g = ContentGroup.objects.create(site=self.site, name="Rates", priority=True,
                                        rules=[{"field": "page", "op": "contains", "value": "/rates/"}])
        q = ContentGroup.objects.create(site=self.site, name="Queries",
                                        rules=[{"field": "query", "op": "contains", "value": "trail"}])
        self.assertEqual([r["label"] for r in idx.pages(self.site, {"group": str(g.pk)})["rows"]], ["/rates/crawled"])
        self.assertEqual([r["label"] for r in idx.pages(self.site, {"priority": "1"})["rows"]], ["/rates/crawled"])
        out = idx.pages(self.site, {"group": str(q.pk)})
        self.assertEqual(out["rows"], [])
        self.assertEqual(out["warnings"], ["Queries has no page rules, so no pages match."])
        with self.assertRaises(idx.ParamError):
            idx.pages(self.site, {"group": "999"})

    def test_movements_and_history(self):
        self.build()
        today = timezone.localdate()
        out = idx.movements(self.site, today - timedelta(days=27), today)
        self.assertEqual(out["pagination"]["total"], 1)
        row = out["rows"][0]
        self.assertEqual((row["label"], row["before"], row["after"]), ("/rates/crawled", "indexed", "crawled"))
        self.assertEqual((row["before_label"], row["after_label"]),
                         ("Submitted and indexed", "Crawled - currently not indexed"))
        self.assertTrue(row["critical"] and row["lost"])
        rotation.record(self.p_new, res(cov="Discovered - currently not indexed", verdict="NEUTRAL", canon=f"{U}/x"),
                        now=self.now - timedelta(days=1))
        self.assertEqual(idx.movements(self.site, today - timedelta(days=27), today)["pagination"]["total"], 1)
        every = idx.movements(self.site, today - timedelta(days=27), today, critical_only=False)
        self.assertEqual(every["pagination"]["total"], 2)
        self.assertEqual(every["rows"][0]["changes"], ["Google canonical", "Your canonical"])
        self.assertEqual(idx.movements(self.site, today - timedelta(days=3), today)["pagination"]["total"], 0)
        h = idx.history(self.site, self.p_crawl.url)
        self.assertEqual([r["status"] for r in h["rows"]], ["crawled", "indexed"])
        self.assertEqual(h["status"], "crawled")
        self.assertIsNone(idx.history(self.site, f"{U}/nope"))

    def test_action_items(self):
        self.assertEqual(idx.action_items(self.site), {"enabled": False, "total": 0, "items": []})
        self.build()
        out = idx.action_items(self.site)
        self.assertTrue(out["enabled"])
        self.assertEqual(out["total"], 2)
        first = out["items"][0]
        self.assertEqual(first["label"], "/rates/crawled")
        self.assertEqual(first["status_label"], "Crawled - currently not indexed")
        self.assertEqual(first["status_title"], "Read, not listed")
        self.assertEqual(first["why"], "Not indexed for 5 days.")
        self.assertEqual(first["since"], timezone.localdate(self.now - timedelta(days=5)).isoformat())
        ContentGroup.objects.create(site=self.site, name="Blog", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/blog/"}])
        out = idx.action_items(self.site, limit=1)
        self.assertEqual([x["label"] for x in out["items"]], ["/blog/new"])
        self.assertTrue(out["items"][0]["priority"])

    def test_index_pct_by_site(self):
        self.build()
        other = Site.objects.create(name="Other", domain="other.com", gsc_property="sc-domain:other.com")
        IndexSetting.objects.create(site=other, enabled=True)
        IndexPage.objects.create(site=other, url="https://other.com/", first_seen=NOW)
        off = Site.objects.create(name="Off", domain="off.com", gsc_property="sc-domain:off.com")
        IndexSetting.objects.create(site=off, enabled=False)
        rotation.record(IndexPage.objects.create(site=off, url="https://off.com/", first_seen=NOW), res(), now=NOW)
        with CaptureQueriesContext(connection) as q:
            out = idx.index_pct_by_site([self.site.pk, other.pk, off.pk])
        self.assertLessEqual(len(q), 2)
        self.assertEqual(set(out), {self.site.pk})
        self.assertEqual(out[self.site.pk], {"pct": 50.0, "indexed": 2, "missing": 2, "total": 4, "pending": 1,
                                             "as_of": timezone.localdate(self.now).isoformat()})
        self.assertEqual(idx.index_pct_by_site([]), {})

    def test_weekly_digest(self):
        self.build()
        today = timezone.localdate()
        start, end = today - timedelta(days=6), today
        IndexDay.objects.create(site=self.site, date=start - timedelta(days=1), total=4, counts={"indexed": 3})
        rotation.record(self.p_new, res(), now=self.now - timedelta(hours=1))
        d = idx.weekly_digest(self.site, start, end)
        self.assertTrue(d["enabled"])
        self.assertEqual((d["indexed"], d["total"], d["index_pct"], d["indexed_change"]), (3, 4, 75.0, 0))
        self.assertEqual([x["label"] for x in d["deindexed"]], ["/rates/crawled"])
        self.assertEqual(d["deindexed"][0]["before"], "Submitted and indexed")
        self.assertEqual([x["label"] for x in d["newly_indexed"]], ["/blog/new"])
        self.assertEqual([x["label"] for x in d["at_risk"]], ["/old-crawl"])
        self.assertEqual(d["recent_not_indexed_total"], 0)
        for key in ("deindexed_total", "newly_indexed_total", "at_risk_total"):
            self.assertEqual(d[key], 1)

    def test_weekly_recovered_page_not_lost(self):
        self.build()
        today = timezone.localdate()
        start, end = today - timedelta(days=6), today
        rotation.record(self.p_ok, res(**CRAWLED), now=self.now - timedelta(days=4))
        rotation.record(self.p_ok, res(), now=self.now - timedelta(days=2))
        rotation.record(self.p_old, res(**CRAWLED), now=self.now - timedelta(days=4))
        rotation.record(self.p_old, res(**DISCOVERED), now=self.now - timedelta(days=3))
        d = idx.weekly_digest(self.site, start, end)
        lost = {x["label"]: x for x in d["deindexed"]}
        self.assertNotIn("/ok", lost)
        self.assertEqual(lost["/old-crawl"]["after"], "Discovered - currently not indexed")
        self.assertIn("/ok", [x["label"] for x in d["newly_indexed"]])
        rotation.record(self.p_new, res(), now=self.now - timedelta(days=1))
        rotation.record(self.p_new, res(**CRAWLED), now=self.now - timedelta(hours=1))
        d = idx.weekly_digest(self.site, start, end)
        self.assertNotIn("/blog/new", [x["label"] for x in d["newly_indexed"]])

    def test_old_pages_tracked_late_are_not_new(self):
        self.build()
        today = timezone.localdate()
        start, end = today - timedelta(days=6), today
        old = datetime(2023, 1, 1, tzinfo=dt_timezone.utc)
        late = self.now - timedelta(days=2)
        posts = [IndexPage.objects.create(site=self.site, url=f"{U}/blog/{i}", first_seen=late, sitemap_lastmod=old)
                 for i in range(3)]
        fresh = IndexPage.objects.create(site=self.site, url=f"{U}/blog/fresh", first_seen=late,
                                         sitemap_lastmod=late - timedelta(days=1))
        for p in posts[:2] + [fresh]:
            rotation.record(p, res(), now=self.now - timedelta(days=1))
        rotation.record(posts[2], res(**DISCOVERED), now=self.now - timedelta(days=1))
        d = idx.weekly_digest(self.site, start, end)
        self.assertEqual([x["label"] for x in d["newly_indexed"]], ["/blog/fresh"])
        self.assertNotIn("/blog/2", [x["label"] for x in d["recent_not_indexed"]])
        self.assertIn("/blog/new", [x["label"] for x in d["recent_not_indexed"]])

    def test_mcp(self):
        self.build()
        o = idx.mcp_overview(self.site)
        self.assertEqual((o["enabled"], o["total"], o["index_pct"], o["at_risk_total"]), (True, 5, 50.0, 1))
        self.assertEqual(o["at_risk"][0]["label"], "/old-crawl")
        self.assertEqual([r["label"] for r in idx.mcp_status(self.site, status="not_indexed")],
                         ["/rates/crawled", "/blog/new"])
        self.assertEqual([r["label"] for r in idx.mcp_status(self.site, url=self.p_ok.url)], ["/ok"])
        self.assertEqual([r["label"] for r in idx.mcp_status(self.site, url="rates")], ["/rates/crawled"])
        self.assertEqual(len(idx.mcp_status(self.site, limit=2)), 2)
        with self.assertRaises(idx.ParamError):
            idx.mcp_status(self.site, status="bogus")

    def test_chart_and_ranges(self):
        today = date(2026, 11, 23)
        IndexDay.objects.create(site=self.site, date=today - timedelta(days=2), total=3, counts={"indexed": 3})
        IndexDay.objects.create(site=self.site, date=today - timedelta(days=40), total=1, counts={"pending": 1})
        start, end = idx.range_of(self.site, "28d", today)
        self.assertEqual((start, end), (today - timedelta(days=27), today))
        out = idx.chart(self.site, start, end)
        self.assertEqual(out["range"]["days"], 28)
        self.assertEqual(out["days"], [{"date": "2026-11-21", "total": 3, "counts": {"indexed": 3}}])
        self.assertEqual([s["id"] for s in out["statuses"]][-1], "pending")
        self.assertEqual(idx.range_of(self.site, "all", today)[0], today - timedelta(days=40))
        with self.assertRaises(idx.ParamError):
            idx.range_of(self.site, "2y", today)


class ApiTests(Data):
    def test_summary_chart_pages(self):
        self.build()
        r = self.client.get(self.api("indexing_summary"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["index_pct"], 50.0)
        self.assertEqual(self.client.get(self.api("indexing_chart") + "?range=7d").json()["range"]["days"], 7)
        self.assertEqual(self.client.get(self.api("indexing_chart") + "?range=9y").status_code, 400)
        r = self.client.get(self.api("indexing_pages") + "?st=not_indexed&per=1")
        self.assertEqual(r.json()["pagination"]["total"], 2)
        self.assertEqual(self.client.get(self.api("indexing_pages") + "?st=nope").json()["error"]["code"], "bad_input")
        r = self.client.get(reverse("rt:api:indexing_summary", args=["nope.com"]))
        self.assertEqual(r.status_code, 404)

    def test_export(self):
        self.build()
        self.page("/=cmd", first_seen=self.now - timedelta(days=50))
        r = self.client.get(self.api("indexing_export") + "?st=all")
        self.assertEqual(r.status_code, 200)
        text = r.content.decode()
        lines = text.splitlines()
        self.assertEqual(lines[0], "URL,Status,Last crawl,Rich results,Last inspection,Clicks,Impressions")
        self.assertEqual(len(lines), 7)
        self.assertIn("Crawled - currently not indexed", text)
        self.assertNotIn("\u2013", text)
        r = self.client.get(self.api("indexing_export") + "?q=rates")
        self.assertEqual(len(r.content.decode().splitlines()), 2)

    def test_movements_history(self):
        self.build()
        r = self.client.get(self.api("indexing_movements") + "?range=28d")
        self.assertEqual(r.json()["pagination"]["total"], 1)
        self.assertTrue(r.json()["critical"])
        r = self.client.get(self.api("indexing_movements") + "?range=28d&critical=0")
        self.assertFalse(r.json()["critical"])
        r = self.client.get(self.api("indexing_history") + f"?url={self.p_crawl.url}")
        self.assertEqual(len(r.json()["rows"]), 2)
        self.assertEqual(self.client.get(self.api("indexing_history") + f"?url={U}/x").status_code, 404)
        self.assertEqual(self.client.get(self.api("indexing_history")).status_code, 400)

    def post(self, name, data, *args, method="post"):
        return getattr(self.client, method)(self.api(name, *args), data=data, content_type="application/json")

    def test_inspect_now(self):
        self.build()
        with mock.patch("tracker.sources.inspection.inspect", return_value=res()) as m:
            r = self.post("indexing_inspect", {"url": self.p_crawl.url})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["row"]["status"], "indexed")
        m.assert_called_once_with(PROP, self.p_crawl.url)
        self.assertEqual(self.post("indexing_inspect", {"url": f"{U}/zzz"}).status_code, 404)
        IndexSetting.objects.filter(site=self.site).update(daily_limit=1)
        with mock.patch("tracker.sources.inspection.inspect", return_value=res()) as m:
            r = self.post("indexing_inspect", {"url": self.p_crawl.url})
        m.assert_not_called()
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (429, "quota"))
        self.assertEqual(r.json()["error"]["message"], "Today's Google checks are used up. More tomorrow.")
        IndexSetting.objects.filter(site=self.site).update(enabled=False)
        self.assertEqual(self.post("indexing_inspect", {"url": self.p_crawl.url}).json()["error"]["code"],
                         "not_enabled")

    def test_settings(self):
        r = self.client.get(self.api("indexing_settings"))
        self.assertEqual((r.json()["enabled"], r.json()["daily_limit"], r.json()["max_pages"]), (False, 500, 5000))
        r = self.post("indexing_settings", {"enabled": True, "daily_limit": 1900, "max_pages": "300"}, method="put")
        self.assertEqual(r.status_code, 200)
        s = IndexSetting.objects.get(site=self.site)
        self.assertEqual((s.enabled, s.daily_limit, s.max_pages), (True, 1900, 300))
        for bad in ({"daily_limit": 2001}, {"daily_limit": 0}, {"max_pages": 5001}, {"enabled": "yes"},
                    {"daily_limit": True}, {"max_pages": "abc"}):
            self.assertEqual(self.post("indexing_settings", bad, method="put").status_code, 400, bad)
        self.site.gsc_property = ""
        self.site.save()
        r = self.post("indexing_settings", {"enabled": True}, method="put")
        self.assertEqual(r.json()["error"]["code"], "not_connected")

    def test_sitemaps_api(self):
        auto = IndexSitemap.objects.create(site=self.site, url=f"{U}/sitemap.xml", origin="gsc")
        r = self.client.get(self.api("indexing_sitemaps"))
        self.assertEqual(r.json()["mode"], "auto")
        r = self.post("indexing_sitemaps", {"urls": ["https://evil.com/s.xml"]})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["errors"][0]["url"], "https://evil.com/s.xml")
        ok = [{"url": f"{U}/mine.xml", "ok": True, "status": 200, "count": 3, "is_index": False, "error": ""}]
        with mock.patch("tracker.indexing.discovery.validate", return_value=ok) as v:
            r = self.post("indexing_sitemaps", {"urls": f"{U}/mine.xml"})
        v.assert_called_once_with([f"{U}/mine.xml"])
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["mode"], "custom")
        bad = [{"url": f"{U}/x.xml", "ok": False, "status": 403, "count": 0, "is_index": False,
                "error": "Failed with status 403."}]
        with mock.patch("tracker.indexing.discovery.validate", return_value=bad):
            r = self.post("indexing_sitemaps", {"urls": [f"{U}/x.xml"]})
        self.assertEqual(r.json()["error"]["errors"], [{"url": f"{U}/x.xml", "error": "Failed with status 403."}])
        self.assertFalse(IndexSitemap.objects.filter(url=f"{U}/x.xml").exists())
        with mock.patch("tracker.indexing.discovery.validate", return_value=bad):
            r = self.post("indexing_sitemaps_validate", {"urls": [f"{U}/x.xml", "nope"]})
        self.assertEqual([x["ok"] for x in r.json()["results"]], [False, False])
        r = self.post("indexing_sitemap", {"selected": False}, auto.pk, method="patch")
        self.assertFalse(r.json()["item"]["selected"])
        self.assertEqual(self.post("indexing_sitemap", {"selected": "no"}, auto.pk, method="patch").status_code, 400)
        self.assertEqual(self.client.delete(self.api("indexing_sitemap", auto.pk)).status_code, 400)
        mine = IndexSitemap.objects.get(url=f"{U}/mine.xml")
        self.assertEqual(self.client.delete(self.api("indexing_sitemap", mine.pk)).status_code, 200)
        self.assertEqual(self.client.delete(self.api("indexing_sitemap", 9999)).status_code, 404)

    def test_refresh(self):
        out = {"sitemaps": 1, "pages": 0, "new": 0, "dropped": 0, "errors": []}
        with mock.patch("tracker.indexing.discovery.refresh", return_value=out) as m:
            r = self.post("indexing_sitemaps_refresh", {})
        m.assert_called_once()
        self.assertEqual(r.json()["sitemaps"], 1)
        self.assertIn("summary", r.json())

    def test_too_many_sitemap_checks(self):
        out = {"sitemaps": 1, "pages": 0, "new": 0, "dropped": 0, "errors": []}
        asks = [("indexing_sitemaps", {"urls": [f"{U}/a.xml"]}), ("indexing_sitemaps_validate", {"urls": [f"{U}/a.xml"]}),
                ("indexing_sitemaps_refresh", {})]
        with mock.patch("tracker.api.indexing.SITEMAP_LIMITS", ((3, 10 ** 10, "a minute"),)), \
                mock.patch("tracker.indexing.discovery.validate", return_value=[]) as v, \
                mock.patch("tracker.indexing.discovery.refresh", return_value=out) as r:
            self.assertEqual([self.post(*a).status_code for a in asks], [201, 200, 200])
            for a in asks:
                resp = self.post(*a)
                self.assertEqual((resp.status_code, resp.json()["error"]), (
                    429, {"code": "rate_limited", "message": "Too many sitemap checks. Try again in a minute."}))
            self.assertEqual((v.call_count, r.call_count), (2, 1))
            self.assertEqual(self.client.get(self.api("indexing_sitemaps")).status_code, 200)
            self.client.force_login(User.objects.create_user("second", password="x", is_staff=True))
            self.assertEqual(self.post(*asks[1]).status_code, 200)

    def test_logged_out_and_methods(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.api("indexing_pages")).status_code, 401)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.api("indexing_inspect")).status_code, 405)


class CommandTests(Base):
    def run_cmd(self, *args):
        out = io.StringIO()
        call_command("inspect_urls", *args, stdout=out)
        return out.getvalue()

    def test_nothing_on(self):
        self.assertIn("Nothing to do", self.run_cmd())

    def test_dry_run_calls_nothing(self):
        self.setting(discovered_at=timezone.now())
        self.page("/a")
        with mock.patch("tracker.sources.inspection.inspect") as m, \
                mock.patch("tracker.indexing.discovery.refresh") as d:
            out = self.run_cmd("--dry-run")
        m.assert_not_called()
        d.assert_not_called()
        self.assertIn(f"{U}/a", out)

    def test_run_with_limit(self):
        self.setting(discovered_at=timezone.now(), daily_limit=50)
        for i in range(5):
            self.page(f"/p{i}")
        with mock.patch("tracker.sources.inspection.inspect", return_value=res()) as m:
            out = self.run_cmd("--limit", "2", "--site", DOMAIN)
        self.assertEqual(m.call_count, 2)
        self.assertIn("2 checked", out)

    def test_discovery_once_a_day(self):
        self.setting()
        found = {"sitemaps": 1, "pages": 1, "new": 1, "dropped": 0, "errors": []}
        with mock.patch("tracker.indexing.discovery.refresh", return_value=found) as d, \
                mock.patch("tracker.sources.inspection.inspect", return_value=res()):
            self.run_cmd("--limit", "0")
            IndexSetting.objects.filter(site=self.site).update(discovered_at=timezone.now())
            self.run_cmd("--limit", "0")
            self.run_cmd("--discover-only")
        self.assertEqual(d.call_count, 2)
        # no web limit here
        self.assertIsNone(d.call_args.kwargs["fetcher"].until)

    def test_off_site_and_failures(self):
        IndexSetting.objects.create(site=self.site, enabled=False)
        self.assertIn("off", self.run_cmd("--site", DOMAIN))
        with self.assertRaises(CommandError):
            self.run_cmd("--site", "nope.com")
        self.setting(discovered_at=timezone.now())
        self.page("/a")
        with mock.patch("tracker.sources.inspection.inspect", side_effect=RuntimeError("bad")):
            with self.assertRaises(CommandError):
                self.run_cmd()


class NoteMarkersTests(Base):
    def test_notes_endpoint_used_by_chart(self):
        Note.objects.create(site=self.site, date=date(2026, 11, 20), title="Launch")
        r = self.client.get(reverse("rt:api:notes", args=[DOMAIN]) + "?start=2026-11-01&end=2026-11-23")
        self.assertEqual([n["title"] for n in r.json()["items"]], ["Launch"])
