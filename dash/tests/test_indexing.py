import re
from datetime import timedelta
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from google.auth.exceptions import RefreshError

from accounts.tests.fake import LoginMixin
from tracker.indexing import rotation
from tracker.indexing.advice import REASONS, advice
from tracker.indexing.discovery import FetchError
from tracker.indexing.status import NOT_INDEXED, status_of
from tracker.models import IndexDay
from tracker.sources import creds
from tracker.tests.test_indexing import DOMAIN, Data, res
from tracker.tests.test_notify import OFF


class AdviceTests(SimpleTestCase):
    def test_googles_words(self):
        for text, title, planned in (
            ("Crawled - currently not indexed", "Read, not listed", False),
            ("Discovered \u2013 currently not indexed", "Found, not read yet", False),
            ("Excluded by \u2018noindex\u2019 tag", "Set to stay off Google", True),
            ("Duplicate, Google chose different canonical than user", "Google lists another page", False),
            ("Not found (404)", "Page not found", False),
            ("Page with redirect", "Redirects", True),
        ):
            with self.subTest(text):
                got = advice(status_of({"coverage_state": text}), text)
                self.assertEqual((got["title"], got["planned"]), (title, planned))

    def test_every_reason_says_what_to_do(self):
        for start, title, means, todo, planned in REASONS:
            self.assertTrue(means.endswith(".") and todo.endswith(".") and title, start)
            self.assertIsNone(re.search("[\u2013\u2014]", means + todo + title), start)
        for status in (*NOT_INDEXED, "excluded"):
            self.assertTrue(advice(status, "Words Google has not used before")["todo"], status)
        self.assertIsNone(advice("indexed", "Submitted and indexed"))


@override_settings(**OFF)
class ReasonTests(LoginMixin, Data):
    def setUp(self):
        super().setUp()
        self.build()

    def get(self, path="reasons/", **params):
        r = self.client.get(f"/api/s/{DOMAIN}/indexing/{path}", params)
        return r.status_code, r.json()

    def test_one_row_per_reason_fixes_first(self):
        for n in range(3):
            page = self.page(f"/moved-{n}", first_seen=self.now - timedelta(days=60))
            rotation.record(page, res(cov="Page with redirect", verdict="NEUTRAL"), now=self.now)
        for back in (0, 1):
            IndexDay.objects.create(site=self.site, date=timezone.localdate() - timedelta(days=back), total=5)
        code, r = self.get()
        self.assertEqual((code, r["days"], r["first_day"]),
                         (200, 2, (timezone.localdate() - timedelta(days=1)).isoformat()))
        self.assertEqual([(x["title"], x["count"], x["planned"]) for x in r["rows"]],
                         [("Found, not read yet", 1, False), ("Read, not listed", 1, False), ("Redirects", 3, True)])
        self.assertEqual((r["rows"][1]["impressions"], [p["label"] for p in r["rows"][1]["pages"]]),
                         (320, ["/rates/crawled"]))

    def test_reason_opens_its_pages(self):
        page = self.page("/gone", first_seen=self.now - timedelta(days=60))
        rotation.record(page, res(cov="Not found (404)", verdict="FAIL", fetch="NOT_FOUND"), now=self.now)
        other = self.page("/broken", first_seen=self.now - timedelta(days=60))
        rotation.record(other, res(cov="Server error (5xx)", verdict="FAIL", fetch="SERVER_ERROR"), now=self.now)
        _, r = self.get("pages/", st="error", reason="Not found (404)")
        self.assertEqual([x["label"] for x in r["rows"]], ["/gone"])
        r = self.client.get(f"/api/s/{DOMAIN}/indexing/pages/export.csv", {"st": "error", "reason": "Not found (404)"})
        self.assertEqual(len(r.content.decode().splitlines()), 2)

    def test_page_history_has_the_advice(self):
        self.assertEqual(self.get("history/", url=self.p_crawl.url)[1]["advice"]["title"], "Read, not listed")
        self.assertIsNone(self.get("history/", url=self.p_ok.url)[1]["advice"])
        self.assertIsNone(self.get("history/", url=self.p_pending.url)[1]["advice"])

    def test_changes_come_in_short_pages(self):
        rotation.record(self.p_ok, res(cov="Page with redirect", verdict="NEUTRAL"), now=self.now)
        _, r = self.get("movements/", range="28d", per="1")
        self.assertEqual((len(r["rows"]), r["pagination"]["pages"], r["pagination"]["total"]), (1, 2, 2))
        self.assertEqual(self.get("movements/", range="28d", per="x")[0], 400)

    def test_check_now_says_when_google_refuses(self):
        for e, text in ((RefreshError("Google refused the sign-in."), creds.RECONNECT),
                        (FileNotFoundError("/srv/keys/bot.json"), "The last try failed. It is tried again later.")):
            with self.subTest(e), mock.patch("tracker.sources.inspection.inspect", side_effect=e):
                r = self.client.post(f"/api/s/{DOMAIN}/indexing/inspect/", {"url": self.p_crawl.url},
                                     content_type="application/json")
            self.assertEqual((r.status_code, r.json()["error"]["message"]), (502, text))

    def test_read_again_without_a_google_sign_in(self):
        for e, text in ((RefreshError("Google refused the sign-in."), creds.RECONNECT),
                        (FileNotFoundError("/srv/keys/bot.json"), "The last try failed. It is tried again later.")):
            with self.subTest(e), mock.patch("tracker.sources.inspection.list_sitemaps", side_effect=e), \
                    mock.patch("tracker.indexing.discovery.Fetcher.get", side_effect=FetchError("Timed out.")):
                r = self.client.post(f"/api/s/{DOMAIN}/indexing/sitemaps/refresh/", {}, content_type="application/json")
            self.assertEqual((r.status_code, r.json()["errors"][0]),
                             (200, {"url": "Search Console sitemaps", "error": text}))

    def test_nothing_checked(self):
        self.site.index_pages.all().delete()
        self.assertEqual(self.get(), (200, {"ok": True, "rows": [], "days": 0, "first_day": None}))

    def test_another_person_gets_404(self):
        self.client.logout()
        self.assertEqual(self.get()[0], 401)
        self.log_in_as("other@example.com")
        self.assertEqual(self.get()[0], 404)
