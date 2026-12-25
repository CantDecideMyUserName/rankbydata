from django.test import SimpleTestCase

from datakeys.providers.base import Reply
from datakeys.providers.keywordtool import KeywordTool

from .case import ToolChecks

# answers copied from keywordtool.io/api, 2026-12-24, long ones cut
TABLE = {"string": "table", "volume": 2740000, "m1": 2740000, "m1_month": 12, "m1_year": 2025, "m2": 2700000, "m2_month": 1,
         "m2_year": 2025, "trend": -0.33, "cpc": 0.3, "top_of_page_bid_low": 0.02, "top_of_page_bid_high": 0.46, "cmp": 0.85}
CHAIR = {"string": "chair", "volume": None, "m1": None, "m1_month": None, "m1_year": None, "cpc": None, "cmp": None}
NOTICE = {"message": "Search results could be incomplete, please try again later. This request was not counted against your quota.",
          "code": 10}
KEY = "0123456789abcdef0123456789abcdef01234567"


class KeywordToolTests(ToolChecks, SimpleTestCase):
    tool = KeywordTool
    values = {"key": KEY}

    def sent_to(self, path):
        self.assertTrue(self.sent[0]["url"].endswith(path))
        self.assertNotIn(KEY, self.sent[0]["url"] + str(self.sent[0]["params"]))
        self.assertEqual(self.sent[0]["data"]["apikey"], KEY)
        return self.sent[0]["data"]

    def test_volume(self):
        got = self.ask("volume", {"/volume/google": {"results": {"table": TABLE}, "total_keywords": 1}}, keywords=("table",), country="GB")
        row = got.data[0]
        self.assertEqual((row["volume"], row["cpc"], row["competition"], row["difficulty"], got.cost), (2740000, 0.3, 0.85, None, 1))
        self.assertEqual([h["month"] for h in row["history"]], ["2025-01", "2025-12"])
        asked = self.sent_to("/v2/search/volume/google")
        self.assertEqual((asked["keyword"], asked["metrics_location"], asked["metrics_language"], asked["metrics_currency"]),
                         (["table"], [2826], ["en"], "USD"))

    def test_volume_with_holes_is_free(self):
        got = self.ask("volume", {"/volume/google": {"notice": NOTICE, "results": {"chair": CHAIR, "table": TABLE}, "total_keywords": 2}},
                       keywords=("chair", "table"))
        self.assertEqual((got.data[0]["volume"], got.data[1]["volume"], got.cost), (None, 2740000, 0))

    def test_ideas(self):
        lists = {"table": [{**TABLE, "string": "table lamp", "volume": 5}, TABLE], "table a": [TABLE], "table b": []}
        got = self.ask("ideas", {"/suggestions/google": {"results": lists, "total_keywords": 3}}, keyword="table", country="IL",
                       language="he", limit=1)
        self.assertEqual((got.data["total"], [r["keyword"] for r in got.data["rows"]], got.cost), (2, ["table"], 1))
        asked = self.sent_to("/v2/search/suggestions/google")
        self.assertEqual((asked["type"], asked["country"], asked["language"], asked["metrics"]), ("suggestions", "IL", "iw", True))
        self.ask("ideas", {"/suggestions/google": {"results": [], "total_keywords": 0}}, keyword="table", kind="questions")
        self.assertEqual(self.sent[0]["data"]["type"], "questions")

    def test_balance(self):
        limits = {"minute": {"quota": 15, "used": 1, "remaining": 14}, "daily": {"quota": 50, "used": 8, "remaining": 42}}
        got = self.ask("balance", {"/quota": {"limits": limits}})
        self.assertEqual((got.data["left"], got.data["total"]), (42, 50))
        self.sent_to("/v2/quota")

    def test_errors(self):
        for code, why in ((4, "key_refused"), (5, "key_refused"), (6, "too_many"), (7, "too_many"), (44, "too_many"), (9, "no_credit"),
                          (43, "no_credit"), (37, "not_in_plan"), (14, "refused")):
            answer = Reply(404, {}, {"error": {"code": code, "message": "No"}})
            self.assertEqual(self.refused("volume", {"/volume/google": answer}, keywords=("a",)), why)
        busy = Reply(429, {}, {"error": {"code": 42960, "message": "Wait"}})
        self.assertEqual(self.refused("volume", {"/volume/google": busy}, keywords=("a",)), "too_many")
