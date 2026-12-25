from django.test import SimpleTestCase

from datakeys.providers.base import Ask, Reply
from datakeys.providers.searchapi import SearchApi

from .case import ToolChecks

# from searchapi.io/docs/google-rank-tracking, 2026-12-24, cut short, addresses filled in
FOUND = {"search_metadata": {"id": "search_vj5ZaQR3o4eAJ6K8bGLrPx2D", "status": "Success", "created_at": "2025-10-13T10:47:15Z"},
         "search_parameters": {"engine": "google_rank_tracking", "q": "chatgpt", "num": "100"},
         "organic_results": [
             {"position": 1, "title": "ChatGPT", "link": "https://chatgpt.com/", "domain": "chatgpt.com",
              "displayed_link": "https://chatgpt.com", "sitelinks": {"inline": [{"title": "Log in"}]}},
             {"position": 2, "title": "Hidden", "link": "https://www.google.com/goto?url=CAES", "link_token": "CAES",
              "domain": "www.mine.example", "displayed_link": "https://www.mine.example \u203a chat"}]}
ACCOUNT = {"account": {"current_month_usage": 4800, "monthly_allowance": 10000, "remaining_credits": 0, "remaining_searches": 5200},
           "api_usage": {"searches_this_hour": 250, "hourly_rate_limit": 200000},
           "subscription": {"period_start": "2024-12-04T00:34:59Z", "period_end": "2025-01-04T00:34:59Z"}}
SEARCH = "/api/v1/search"


class SearchApiTests(ToolChecks, SimpleTestCase):
    tool = SearchApi
    values = {"key": "Ab3dE6gH9jK2mN5pQ8sT1vW4"}

    def test_positions(self):
        answer = self.ask("positions", {SEARCH: FOUND}, keywords=("chatgpt",), domain="mine.example", country="GB",
                          language="zh-CN", device="mobile", depth=100)
        row, sent = answer.data[0], self.sent[0]
        self.assertEqual((row["position"], row["url"], row["depth"], row["checked"], answer.cost, len(self.sent)),
                         (2, "", 10, "2025-10-13", 1, 1))
        self.assertEqual((row["results"][1]["domain"], row["features"]), ("mine.example", ["sitelinks"]))
        self.assertEqual(sent["params"], {"engine": "google_rank_tracking", "q": "chatgpt", "gl": "gb", "hl": "zh-cn",
                                          "device": "mobile", "num": 100})
        self.assertEqual(sent["headers"]["Authorization"], "Bearer " + self.values["key"])

    def test_cost(self):
        self.assertEqual([SearchApi.cost("positions", Ask(depth=d)) for d in (10, 100)], [1, 1])

    def test_balance(self):
        self.assertEqual(self.ask("balance", {"/api/v1/me": ACCOUNT}).data, {"left": 5200, "total": 10000, "resets": "2025-01-04"})

    def test_errors(self):
        for status, code in ((400, "refused"), (401, "key_refused"), (429, "too_many"), (503, "down")):
            self.assertEqual(self.refused("positions", {SEARCH: Reply(status)}, keywords=("a",)), code)
