from django.test import SimpleTestCase

from datakeys.providers.base import Ask, Reply
from datakeys.providers.zenserp import Zenserp

from .case import ToolChecks

# from zenserp.com, 2026-12-24, cut short, second page filled in
FIRST = {"query": {"q": "pied piper", "gl": "us", "hl": "en"}, "organic": [
    {"position": 1, "title": "Pied Piper of Hamelin - Wikipedia", "url": "https://en.wikipedia.org/wiki/Pied_Piper_of_Hamelin",
     "destination": "https://en.wikipedia.org/wiki/Pied_Piper_of_Hamelin", "description": "The Pied Piper of Hamelin is"},
    {"position": 2, "questions": [{"question": "What is the meaning of the Pied Piper?"}]},
    {"position": 3, "videos": [{"title": "Walt Disney's Fables", "url": "https://www.youtube.com/watch?v=UXOCHn7Vfec"}]}]}
SECOND = {"organic": [{"position": 1, "title": "Mine", "url": "https://mine.example/pied", "destination": "https://mine.example"}]}
SEARCH = "/api/v2/search"
WORD = {"keywords": ("pied piper",), "domain": "mine.example"}


class ZenserpTests(ToolChecks, SimpleTestCase):
    tool = Zenserp
    values = {"key": "0a1b2c3d-cbf4-11ec-babe-231cd33159ce"}

    def test_positions(self):
        answer = self.ask("positions", {SEARCH: [Reply(200, {}, FIRST), Reply(200, {}, SECOND)]}, depth=20, country="GB",
                          device="mobile", **WORD)
        row = answer.data[0]
        self.assertEqual((row["position"], row["url"], row["depth"], answer.cost), (2, "https://mine.example/pied", 20, 2))
        self.assertEqual(row["features"], ["people_also_ask", "video"])
        self.assertEqual([c["params"] for c in self.sent], [
            {"q": "pied piper", "gl": "gb", "hl": "en", "device": "mobile", "start": n} for n in (0, 10)])
        self.assertEqual(self.sent[0]["headers"]["apikey"], self.values["key"])

    def test_an_empty_page_ends_the_check_and_counts(self):
        answer = self.ask("positions", {SEARCH: [Reply(200, {}, FIRST), Reply(404)]}, depth=100, **WORD)
        self.assertEqual((answer.data[0]["position"], answer.data[0]["depth"], answer.cost), (None, 10, 2))

    def test_cost(self):
        self.assertEqual([Zenserp.cost("positions", Ask(depth=d)) for d in (10, 20, 50, 100)], [1, 2, 5, 10])

    def test_balance(self):
        self.assertEqual(self.ask("balance", {"/api/v2/status": {"remaining_requests": 1500}}).data["left"], 1500)

    def test_errors(self):
        for reply, code in ((Reply(403, {}, {"errors": ["Invalid API key."]}), "key_refused"),
                            (Reply(403, {}, {"error": "Not enough requests."}), "no_credit"),
                            (Reply(403, {}, {"error": "feature_not_in_plan"}), "not_in_plan"),
                            (Reply(400), "refused"), (Reply(429), "too_many"), (Reply(500), "down")):
            self.assertEqual(self.refused("positions", {SEARCH: reply}, **WORD), code)
