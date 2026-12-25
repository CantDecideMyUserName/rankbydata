from django.test import SimpleTestCase

from datakeys.providers.base import Ask, Reply
from datakeys.providers.scrapingdog import Scrapingdog

from .case import ToolChecks

# from scrapingdog.com/documentation, 2026-12-24, cut short, second page filled in
FIRST = {"organic_results": [
    {"title": "Football", "link": "https://en.wikipedia.org/wiki/Football", "displayed_link": "https://en.wikipedia.org", "rank": 1},
    {"title": "FIFA", "link": "https://www.fifa.com/", "displayed_link": "https://www.fifa.com", "source": "FIFA", "rank": 2}],
    "relatedSearches": [{"query": "Football College", "link": "https://www.google.com/search?gl=us&q=Football+College"}]}
SECOND = {"organic_results": [{"title": "Mine", "link": "https://mine.example/football", "displayed_link": "https://mine.example",
                               "rank": 1}]}
WORD = {"keywords": ("football",), "domain": "mine.example"}


class ScrapingdogTests(ToolChecks, SimpleTestCase):
    tool = Scrapingdog
    values = {"key": "5eaa61a6e562fc52fe763tr516e4653"}

    def test_positions(self):
        answer = self.ask("positions", {"/google": [Reply(200, {}, FIRST), Reply(200, {}, SECOND)]}, depth=20, country="GB", **WORD)
        row = answer.data[0]
        self.assertEqual((row["position"], row["url"], row["depth"], answer.cost), (3, "https://mine.example/football", 20, 10))
        self.assertEqual(row["features"], ["related_searches"])
        self.assertEqual([c["params"] for c in self.sent], [
            {"api_key": self.values["key"], "query": "football", "country": "gb", "language": "en", "page": n} for n in (0, 1)])

    def test_phone_costs_double(self):
        answer = self.ask("positions", {"/google": SECOND}, device="mobile", **WORD)
        self.assertEqual((answer.cost, self.sent[0]["params"]["mob_search"]), (10, "true"))
        self.assertEqual([Scrapingdog.cost("positions", Ask(depth=d, device=v)) for d, v in ((10, "desktop"), (100, "desktop"),
                                                                                              (100, "mobile"))], [5, 50, 100])

    def test_balance(self):
        got = {"requestLimit": 200000, "requestUsed": 101, "pack": "standard", "validity": 29}
        self.assertEqual(self.ask("balance", {"/account": got}).data, {"left": 199899, "total": 200000, "resets": ""})

    def test_errors(self):
        for status, code in ((400, "refused"), (401, "key_refused"), (403, "not_in_plan"), (429, "too_many")):
            self.assertEqual(self.refused("positions", {"/google": Reply(status)}, **WORD), code)
