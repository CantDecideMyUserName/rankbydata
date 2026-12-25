from datetime import date, timedelta

from accounts.tests.fake import LoginMixin
from tracker.models import ContentGroup, Ga4PageDay, Ga4SourceDay, Site
from tracker.tests.test_ga4 import CUR_START, THROUGH, Base as Data

CUR = [(("/a", "chatgpt.com"), (6, 3, 1, 0, 5)), (("/a", "gemini.google.com"), (2, 1, 0, 0, 2)),
       (("/b", "chatgpt.com"), (1, 1, 0, 0, 1)), (("/c", "perplexity.ai"), (1, 0, 0, 0, 1)),
       (("(not set)", "claude.ai"), (3, 0, 0, 0, 3))]
PREV = [(("/a", "chatgpt.com"), (3, 1, 0, 0, 3))]
BEFORE = PREV + [(("/c", "chatgpt.com"), (1, 1, 0, 0, 1))]


class Base(LoginMixin, Data):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.fake.replies[("landingPage", "sessionSource")] = self.rows
        self.fake.replies[("eventName", "sessionSource")] = lambda name, r, body: (
            [(("lead", "chatgpt.com"), (4, 3)), (("lead", "claude.ai"), (1, 1)),
             (("sale", "chatgpt.com"), (2, 2))] if name == "cur" else [(("lead", "chatgpt.com"), (1, 1))])

    def rows(self, name, r, body):
        return {"cur": CUR, "prev": PREV, "r2": BEFORE}[name]

    def get(self, path="", site=None, client=None, **params):
        params = {"range": "7d", "cmp": "prev", **params}
        r = (client or self.client).get(f"/api/s/{(site or self.site).domain}/ai-traffic/{path}", params)
        return r.status_code, r.json()


class OverviewTests(Base):
    def test_total_share_and_one_row_per_assistant(self):
        for n in range(3):
            Ga4SourceDay.objects.create(site=self.site, date=THROUGH - timedelta(days=n), source="gemini.google.com",
                                        medium="referral", sessions=4, engaged=1, key_events=1, revenue=0, users=4)
        code, r = self.get()
        self.assertEqual((code, r["source"], r["live"], self.fake.calls), (200, "source_day", False, []))
        self.assertEqual([(x["id"], x["label"]) for x in r["rows"]], [("chatgpt", "ChatGPT"), ("gemini", "Gemini")])
        chatgpt, gemini = r["rows"]
        self.assertEqual((chatgpt["cur"]["sessions"], chatgpt["prev"]["sessions"]), (35, 14))
        self.assertEqual((gemini["cur"]["sessions"], gemini["cur"]["key_events"], gemini["cur"]["eng_rate"]),
                         (12, 3, 0.25))
        self.assertEqual((r["total"]["cur"]["sessions"], r["total"]["prev"]["sessions"]), (47, 14))
        self.assertEqual(r["share"]["cur"], round(47 / 712, 4))
        self.assertEqual(r["series"]["cur"]["sessions"], [5, 5, 5, 5, 9, 9, 9])
        self.assertEqual(r["series"]["prev"]["sessions"], [2] * 7)
        self.assertEqual((chatgpt["series"]["sessions"], chatgpt["before"]["sessions"]), ([5] * 7, [2] * 7))
        self.assertIsNone(r["last"])

    def test_smaller_assistants_have_their_own_row(self):
        for n, source in enumerate(("chat.deepseek.com", "grok.com", "chat.mistral.ai", "l.meta.ai", "phind.com")):
            Ga4SourceDay.objects.create(site=self.site, date=THROUGH, source=source, medium="referral",
                                        sessions=9 - n, engaged=1, key_events=0, revenue=0, users=1)
        _, r = self.get()
        self.assertEqual([(x["label"], x["cur"]["sessions"]) for x in r["rows"]],
                         [("ChatGPT", 35), ("DeepSeek", 9), ("Grok", 8), ("Mistral", 7), ("Meta AI", 6), ("Other AI", 5)])

    def test_overlapping_comparison_is_not_counted_twice(self):
        end = (THROUGH - timedelta(days=2)).isoformat()
        _, r = self.get(cmp="custom", cstart=CUR_START.isoformat(), cend=end)
        self.assertEqual((r["total"]["cur"]["sessions"], r["total"]["prev"]["sessions"]), (35, 25))

    def test_no_visits_says_when_the_last_one_was(self):
        Ga4SourceDay.objects.filter(source="chatgpt.com", date__gte=date(2026, 10, 25)).delete()
        _, r = self.get()
        self.assertEqual((r["rows"], r["total"]["cur"]["sessions"], r["last"]), ([], 0, "2026-10-24"))
        Ga4SourceDay.objects.filter(source="chatgpt.com").delete()
        self.assertIsNone(self.get(range="14d")[1]["last"])

    def test_not_connected(self):
        site = Site.objects.create(name="New", domain="new.example")
        for path in ("", "pages/", "events/"):
            code, r = self.get(path, site)
            self.assertEqual((code, r["unavailable"]["code"]), (200, "not_connected"), path)


class PageTests(Base):
    def test_pages_by_assistant_with_new_ones(self):
        code, r = self.get("pages/")
        self.assertEqual((code, r["by_assistant"], r["unavailable"]), (200, True, None))
        self.assertEqual([(x["label"], x["cur"]["sessions"], x["new"]) for x in r["rows"]],
                         [("/a", 8, False), ("(not set)", 3, False), ("/b", 1, True), ("/c", 1, False)])
        a = r["rows"][0]
        self.assertEqual({k: v["cur"]["sessions"] for k, v in a["who"].items()}, {"chatgpt": 6, "gemini": 2})
        self.assertEqual((a["prev"]["sessions"], a["cur"]["key_events"], a["url"]),
                         (3, 1, f"https://{self.site.domain}/a"))
        self.assertEqual((r["new_rows"], r["total_rows"], r["since"]), (1, 4, "2026-10-17"))
        body = self.fake.live_bodies()[0]
        self.assertEqual([(d["name"], d["startDate"], d["endDate"]) for d in body["dateRanges"]],
                         [("cur", "2026-11-07", "2026-11-13"), ("prev", "2026-10-31", "2026-11-06"),
                          ("r2", "2026-10-17", "2026-11-06")])
        self.assertIn("chatgpt", body["dimensionFilter"]["filter"]["stringFilter"]["value"])

    def test_pages_of_a_starred_group_are_marked(self):
        ContentGroup.objects.create(site=self.site, name="A", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/a"}])
        _, r = self.get("pages/")
        self.assertEqual([x["label"] for x in r["rows"] if x["priority"]], ["/a"])

    def test_nothing_before_means_no_new_mark(self):
        _, r = self.get("pages/", range="custom", start="2026-10-17", end="2026-11-13", cmp="off")
        self.assertEqual((r["since"], r["new_rows"], r["rows"][0]["prev"]), (None, 0, None))

    def test_google_down_shows_stored_pages(self):
        for d, page, n in ((THROUGH, "/x", 3), (THROUGH, "/y", 1), (CUR_START - timedelta(days=9), "/x", 2)):
            Ga4PageDay.objects.create(site=self.site, date=d, page=page, channel="AI Assistant", sessions=n, engaged=1,
                                      key_events=0, revenue=0, users=1, views=n)
        self.fake.error = RuntimeError("500 down")
        code, r = self.get("pages/")
        self.assertEqual((code, r["by_assistant"], r["unavailable"]["code"]), (200, False, "live_error"))
        self.assertEqual([(x["label"], x["cur"]["sessions"], x["new"], x["who"]) for x in r["rows"]],
                         [("/x", 3, False, {}), ("/y", 1, True, {})])
        # a failed answer is not kept
        self.fake.error = None
        self.assertTrue(self.get("pages/")[1]["by_assistant"])


class EventTests(Base):
    def test_key_events_by_assistant(self):
        Ga4SourceDay.objects.filter(source="chatgpt.com", date=THROUGH).update(key_events=6)
        code, r = self.get("events/")
        self.assertEqual((code, r["has_key_events"]), (200, True))
        self.assertEqual([(x["label"], x["cur"], x["prev"], x["who"]) for x in r["rows"]],
                         [("lead", 5, 1, {"chatgpt": 4, "claude": 1}), ("sale", 2, 0, {"chatgpt": 2})])

    def test_no_key_events_asks_google_nothing(self):
        _, r = self.get("events/")
        self.assertEqual((r["rows"], self.fake.calls), ([], []))

    def test_google_down(self):
        Ga4SourceDay.objects.filter(source="chatgpt.com", date=THROUGH).update(key_events=6)
        self.fake.error = RuntimeError("500")
        self.assertEqual(self.get("events/")[1]["unavailable"]["code"], "live_error")


class AccessTests(Base):
    def test_another_person_gets_404(self):
        self.client.logout()
        self.log_in_as("other@example.com")
        for path in ("", "pages/", "events/"):
            self.assertEqual(self.get(path)[0], 404, path)
        self.client.logout()
        self.assertEqual(self.get()[0], 401)

    def test_only_reads(self):
        self.assertEqual(self.client.post(f"/api/s/{self.site.domain}/ai-traffic/").status_code, 405)
