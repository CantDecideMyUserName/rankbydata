import threading
import time
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from competitors import favicon, jobs
from competitors.diff import compare
from competitors.models import Change, CheckRun, Competitor, MonitoredPage, Snapshot
from tracker.models import Site

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20


class Base(TestCase):
    def setUp(self):
        cache.clear()
        patcher = mock.patch("competitors.favicon.fetch_icon", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create_user("owner", password="not-used-123", is_staff=True)
        self.client.force_login(self.user)
        self.site = Site.objects.create(name="Mine", domain="mine.com")
        self.comp = Competitor.objects.create(site=self.site, name="Rival", domain="rival.com")
        now = timezone.now()
        self.run = CheckRun.objects.create(
            competitor=self.comp, started=now - timedelta(minutes=2), finished=now, source="sitemap",
            pages_found=5, pages_checked=5,
        )
        self.n = 0

    def url(self, name, *args):
        return reverse("competitors:" + name, args=[self.site.domain, *args])

    def page(self, path, comp=None):
        comp = comp or self.comp
        return MonitoredPage.objects.create(
            competitor=comp, url="https://%s%s" % (comp.domain, path), first_seen=timezone.now(),
            last_checked=timezone.now(), last_status=200,
        )

    def snap(self, page, title, text, meta=""):
        self.n += 1
        return Snapshot.objects.create(
            page=page, fetched_at=timezone.now(), http_status=200, title=title, meta_description=meta,
            main_text=text, content_hash="h%s" % self.n,
        )

    def change(self, path, kind=Change.UPDATED, comp=None, run=None, days=0, label=Change.UNKNOWN,
               summary="", reviewed=False, group=None, old=("Old", "a\nb"), new=("New", "a\nc"), detail=None):
        page = self.page(path, comp)
        before = self.snap(page, *old) if old else None
        after = self.snap(page, *new) if new else None
        stats, rows, diff_hash = ({}, {}, "")
        if kind == Change.UPDATED and before and after:
            stats, rows, diff_hash = compare(before, after)
        return Change.objects.create(
            competitor=comp or self.comp, page=page, check_run=run or self.run, kind=kind,
            detected_at=timezone.now() - timedelta(days=days), field_stats=stats, diff=rows,
            diff_hash=diff_hash, before=before, after=after, sitewide_group=group, triage_label=label,
            triage_summary=summary, reviewed_at=timezone.now() if reviewed else None, detail=detail or {},
        )


class ActionTests(Base):

    @mock.patch("competitors.jobs.subprocess.Popen")
    def test_spawn_detaches(self, popen):
        popen.return_value.pid = 99
        popen.return_value.poll.return_value = None
        self.assertEqual(jobs.spawn(["--site", "mine.com"]), 99)
        args, kwargs = popen.call_args
        self.assertEqual(args[0][-3:], ["check_competitors", "--site", "mine.com"])
        self.assertTrue(kwargs["start_new_session"])
        popen.return_value.wait.assert_not_called()
        popen.return_value.communicate.assert_not_called()


@override_settings(COMPETITORS_ICONS=True)
class FaviconTests(Base):
    def setUp(self):
        super().setUp()
        self.idle()
        cache.clear()
        self.addCleanup(self.idle)

    def idle(self):
        end = time.monotonic() + 5
        while favicon._running:
            self.assertLess(time.monotonic(), end, "icons still loading")
            time.sleep(0.005)

    def test_letter_fallback(self):
        resp = self.client.get(self.url("favicon", self.comp.pk))
        self.assertEqual(resp["Content-Type"], "image/svg+xml")
        self.assertIn(b">R</text>", resp.content)
        self.assertIn("sandbox", resp["Content-Security-Policy"])

    def test_real_icon_served(self):
        answer = threading.Event()

        def slow(domain):
            answer.wait(5)
            return "image/png", PNG

        with mock.patch("competitors.favicon.fetch_icon", side_effect=slow) as fetch:
            self.addCleanup(answer.set)
            # nobody waits for the other site
            for _ in range(3):
                resp = self.client.get(self.url("site_favicon"))
                self.assertIn(b">M</text>", resp.content)
            answer.set()
            self.idle()
            resp = self.client.get(self.url("site_favicon"))
        self.assertEqual(resp["Content-Type"], "image/png")
        self.assertEqual(resp.content, PNG)
        self.assertEqual(fetch.call_count, 1)

    def test_failed_icon_is_tried_again_after_an_hour(self):
        now = time.time()
        with mock.patch("competitors.favicon.fetch_icon", side_effect=RuntimeError("boom")) as fetch, \
                self.assertLogs("competitors.favicon", "ERROR"), \
                mock.patch("time.time") as clock:
            for later, calls in ((0, 1), (3500, 1), (3700, 2)):
                clock.return_value = now + later
                self.assertIsNone(favicon.get_icon("slow.example"))
                self.idle()
                self.assertEqual(fetch.call_count, calls)

    def test_only_a_few_at_once(self):
        answer, peak = threading.Event(), []

        def slow(domain):
            peak.append(favicon._running)
            answer.wait(5)

        with mock.patch("competitors.favicon.fetch_icon", side_effect=slow) as fetch:
            self.addCleanup(answer.set)
            for i in range(20):
                favicon.get_icon("s%d.example" % i)
            answer.set()
            self.idle()
        self.assertEqual(fetch.call_count, 20)
        self.assertLessEqual(max(peak), favicon.THREADS)

    def test_sniff_rejects_markup(self):
        self.assertEqual(favicon.sniff(PNG), "image/png")
        self.assertEqual(favicon.sniff(b"\x00\x00\x01\x00rest"), "image/x-icon")
        self.assertIsNone(favicon.sniff(b"<svg onload=alert(1)>"))
        self.assertIsNone(favicon.sniff(b"<!doctype html>"))
