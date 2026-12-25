from django.test import SimpleTestCase

from datakeys.providers.base import Ask, Reply
from datakeys.providers.serpstack import Serpstack

from .case import ToolChecks

# from docs.apilayer.com/serpstack, 2026-12-24, second page filled in
FIRST = {"request": {"success": True, "total_time_taken": 1.23}, "search_information": {"total_results": 12345678},
         "organic_results": [{"position": 1, "title": "McDonald's Official Website", "url": "https://www.mcdonalds.com/",
                              "domain": "www.mcdonalds.com", "snippet": "Order McDonald's for delivery or pickup."}],
         "answer_box": {"featured_snippets": [{"type": "text"}]}, "related_questions": [{"question": "Who owns it?"}], "ads": []}
SECOND = {"request": {"success": True}, "organic_results": [
    {"position": 1, "title": "Mine", "url": "https://mine.example/burger", "domain": "mine.example"}]}
WORD = {"keywords": ("mcdonalds",), "domain": "mine.example"}


class SerpstackTests(ToolChecks, SimpleTestCase):
    tool = Serpstack
    values = {"key": "9b1deb4d3b7d4bad9bdd2b0d7b3dcb6d"}

    def test_positions(self):
        answer = self.ask("positions", {"/search": [Reply(200, {}, FIRST), Reply(200, {}, SECOND)]}, depth=20, country="GB",
                          **WORD)
        row = answer.data[0]
        self.assertEqual((row["position"], row["url"], row["depth"], answer.cost), (2, "https://mine.example/burger", 20, 2))
        self.assertEqual(row["features"], ["people_also_ask", "featured_snippet"])
        self.assertEqual([c["params"] for c in self.sent], [
            {"access_key": self.values["key"], "query": "mcdonalds", "gl": "gb", "hl": "en", "device": "desktop", "page": n}
            for n in (1, 2)])

    def test_cost(self):
        self.assertEqual([Serpstack.cost("positions", Ask(depth=d)) for d in (10, 20, 50, 100)], [1, 2, 5, 10])

    def test_no_free_call_checks_the_key(self):
        self.assertFalse(Serpstack.free_check)
        self.assertIsNone(Serpstack(self.values).check())

    def test_errors(self):
        for status, number, code in ((200, 101, "key_refused"), (401, 107, "account"), (429, 104, "no_credit"),
                                     (403, 105, "not_in_plan"), (429, 106, "too_many"), (200, 310, "refused"), (503, 503, "down")):
            reply = Reply(status, {}, {"success": False, "error": {"code": number, "type": "x", "info": "x"}})
            self.assertEqual(self.refused("positions", {"/search": reply}, **WORD), code)
