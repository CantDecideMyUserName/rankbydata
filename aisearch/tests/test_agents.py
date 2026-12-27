import json
from unittest import mock

from django.utils import timezone

from ask import tools as ask_tools
from ask.tests.base import MINE, THEIRS, AskCase
from tracker.mcp import tools
from tracker.models import GscTypeSiteDay, Site
from tracker.tests.test_mcp import DOMAIN, OTHER, Base

from . import world as w

NO_SEARCHES = "Google does not share queries for AI answers."
AI = {"search_type": "ai", "range": "28d"}


class McpTests(Base):
    def setUp(self):
        super().setUp()
        w.ai(self.site)

    def test_totals_and_rows(self):
        out = self.ok("get_search_traffic", domain=DOMAIN, group_by="country", **AI)
        self.assertEqual((out["totals"]["clicks"], out["totals"]["clicks_prev"]), (84, 84))
        self.assertEqual((out["totals"]["position"], out["totals"]["position_prev"]), (None, None))
        self.assertEqual([(r["clicks"], r["position"]) for r in out["rows"]], [(56, None), (28, None)])
        for group, n in (("page", 2), ("device", 2), ("date", 28)):
            rows = self.ok("get_search_traffic", domain=DOMAIN, group_by=group, **AI)["rows"]
            self.assertEqual((len(rows), {r["position"] for r in rows}), (n, {None}), group)
        rows = self.ok("list_pages", domain=DOMAIN, **AI)["rows"]
        self.assertEqual([(r["label"], r["clicks"], r["position"]) for r in rows], [("/shop/a", 56, None), ("/blog/b", 28, None)])

    def test_searches_are_refused_in_plain_words(self):
        self.assertEqual(self.err("list_queries", domain=DOMAIN, **AI), NO_SEARCHES)
        for more in ({"group_by": "query"}, {"branded": "split"}, {"group_by": "topic_cluster"}):
            self.assertEqual(self.err("get_search_traffic", domain=DOMAIN, **more, **AI), NO_SEARCHES, more)

    def test_days_before_the_first_day(self):
        out = self.ok("get_search_traffic", domain=DOMAIN, search_type="ai", start="2026-05-18", end="2026-06-14")
        self.assertIsNone(out["compare"])
        self.assertFalse(out["totals"].get("clicks_prev"))
        self.assertIn("18 May 2026", " ".join(out["notes"]))

    def test_description(self):
        for name in ("get_search_traffic", "list_queries", "list_pages"):
            field = tools.TOOLS[name]["inputSchema"]["properties"]["search_type"]
            self.assertEqual(field["enum"], ["web", "ai", "ai_disc", "discover"])
            for words in ("AI Overviews and AI Mode", "part of web", "no position", "18 May 2026", "part of discover"):
                self.assertIn(words, field["description"])

    def test_web_is_untouched_and_other_sites_are_apart(self):
        self.assertEqual(self.ok("get_search_traffic", domain=DOMAIN, range="28d")["totals"]["clicks"], 1120)
        self.assertEqual(self.ok("get_search_traffic", domain=OTHER, **AI)["totals"]["clicks"], 0)


class AskTests(AskCase):
    def setUp(self):
        super().setUp()
        end = timezone.localdate() - 3 * w.DAY
        w.ai(self.mine, start=end - 59 * w.DAY, end=end)
        w.ai(self.theirs, start=end - 59 * w.DAY, end=end, times=777)
        self.request = mock.Mock(user=self.me, META={})

    def run_tool(self, name, **args):
        text, sources, ok = ask_tools.run(self.request, self.mine, name, args)
        return json.loads(text), sources, ok

    def test_reads_ai_answers(self):
        got, (link,), ok = self.run_tool("get_performance", type="ai", split="country")
        self.assertTrue(ok)
        self.assertEqual(got["data"]["totals"]["clicks"], 84)
        self.assertNotIn("position", got["data"]["totals"])
        self.assertIn("Google AI answers", link["label"])
        self.assertIn("type=ai", link["href"])
        got, (link,), ok = self.run_tool("get_top", type="ai", what="pages")
        self.assertEqual([r["clicks"] for r in got["data"]["rows"]], [56, 28])
        self.assertIn("type=ai", link["href"])

    def test_says_there_are_no_searches(self):
        got, sources, ok = self.run_tool("get_top", type="ai", what="queries")
        self.assertEqual((got, sources, ok), ({"error": NO_SEARCHES}, [], False))

    def test_web_stays_the_normal_answer(self):
        got, (link,), _ = self.run_tool("get_performance")
        self.assertEqual(got["data"]["totals"]["clicks"], 280)
        self.assertNotIn("type=", link["href"])

    def test_not_for_another_persons_site(self):
        self.assertTrue(GscTypeSiteDay.objects.filter(site=Site.objects.get(domain=THEIRS)).exists())
        for name, args in (("get_performance", {"type": "ai"}), ("get_top", {"type": "ai", "what": "pages"})):
            text, sources, ok = ask_tools.run(self.request, self.theirs, name, args)
            self.assertFalse(ok)
            self.assertNotIn("777", text)
        self.assertEqual(MINE, self.mine.domain)
