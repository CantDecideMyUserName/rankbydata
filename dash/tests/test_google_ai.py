from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from accounts.tests.fake import LoginMixin
from aisearch.tests import world as w


class GoogleAiPageTests(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.site = w.make_site()
        w.web(self.site, w.FIRST_DAY - 200 * w.DAY)
        w.ai(self.site)
        boss = get_user_model().objects.create_user("boss", password="pw-test-123", is_superuser=True, is_staff=True)
        self.client.force_login(boss)

    def get(self, section, **q):
        res = self.client.get(f"/api/s/x.test/{section}/?{urlencode(q, doseq=True)}")
        self.assertEqual(res.status_code, 200, section)
        return res.json()

    def test_the_page_has_room_for_the_line(self):
        self.assertContains(self.client.get("/x.test/google/?type=ai"), 'id="aw"', count=1)

    def test_ai_answers_come_second_in_the_menu(self):
        self.assertEqual([t["id"] for t in self.get("meta")["search_types"]][:2], ["web", "ai"])

    def test_the_share_uses_the_same_days(self):
        web = self.get("chart", range="3m")
        ai = self.get("chart", type="ai", cmp="off", range="custom", start=web["range"]["start"],
                      end=web["range"]["end"], g=web["range"]["granularity"])
        spans = [[(b["start"], b["end"]) for b in x["buckets"]] for x in (web, ai)]
        self.assertEqual(*spans)
        self.assertEqual(ai["totals"]["cur"]["clicks"] / web["totals"]["cur"]["clicks"], 0.3)

    def test_only_search_filters_are_marked_for_removal(self):
        f = ["query:contains:a", "pos:top3", "page:contains:shop", "country:include:gbr", "device:include:MOBILE"]
        level = {c["f"]: c["level"] for c in self.get("meta", type="ai", f=f)["chips"]}
        self.assertEqual([x for x in f if level[x] == "query"], f[:2])

    def test_early_dates_keep_their_name_and_say_why(self):
        meta = self.get("meta", type="ai", range="6m")
        self.assertIsNone(meta["compare"])
        self.assertTrue(next(c for c in meta["compare_options"] if c["id"] == "prev")["start"])
        rows = self.get("pages", type="ai", range="6m", tab="growing")
        self.assertEqual((rows["rows"], rows["comparable"]), ([], False))
        self.assertIn("first day of data (18 May 2026)", rows["notice"])

    def test_web_says_when_the_earlier_dates_are_part_empty(self):
        got = self.get("chart", range="6m")
        self.assertTrue(got["comparable"])
        self.site.gscsiteday_set.filter(date__lt=w.FIRST_DAY).delete()
        cache.clear()
        got = self.get("chart", range="6m")
        self.assertFalse(got["comparable"])
        self.assertIn("first day of data", got["warnings"][0])
