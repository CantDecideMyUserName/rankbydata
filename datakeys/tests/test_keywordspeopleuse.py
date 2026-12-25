from django.test import SimpleTestCase

from datakeys.providers.base import Reply
from datakeys.providers.keywordspeopleuse import KeywordsPeopleUse

from .case import ToolChecks

# shapes from their help pages and API reference, 2026-12-25
ASKED = {"cached": False, "searchesLeft": 148, "payAsYouGoCreditsLeft": 0, "renewalDate": "2026-11-21", "result": {
    "question": "cold brew coffee", "related": ["cold brew ratio"], "children": [
        {"question": "Is cold brew coffee stronger?", "answer": "Yes", "link": "https://a.example/", "children": [
            {"question": "Is cold brew less acidic?", "answer": "Yes", "link": "https://b.example/"}]},
        {"question": "Is cold brew less acidic?", "answer": "Yes", "link": "https://b.example/"}]}}
MADE = {"cached": True, "searchesLeft": 147, "renewalDate": "2026-11-21", "result": {"question": "cold brew", "children": [
    {"question": "cold brew coffee", "children": [{"question": "cold brew coffee maker"}]}, {"question": "cold brew ratio"}]}}


class KeywordsPeopleUseTests(ToolChecks, SimpleTestCase):
    tool = KeywordsPeopleUse
    values = {"key": "sk_0123456789abcdef"}

    def test_questions(self):
        got = self.ask("ideas", {"/alsoask": ASKED}, keyword="cold brew coffee", kind="questions", country="GB")
        self.assertEqual([r["keyword"] for r in got.data["rows"]], ["Is cold brew coffee stronger?", "Is cold brew less acidic?"])
        self.assertEqual((got.data["total"], got.cost), (2, 1))
        sent = self.sent[0]
        self.assertEqual((sent["method"], sent["params"], sent["headers"]["x-api-key"]),
                         ("GET", {"q": "cold brew coffee", "hl": "en", "gl": "gb"}, "sk_0123456789abcdef"))

    def test_ideas(self):
        got = self.ask("ideas", {"/clustering": MADE}, keyword="cold brew", limit=2)
        self.assertEqual([r["keyword"] for r in got.data["rows"]], ["cold brew coffee", "cold brew coffee maker"])
        self.assertEqual((got.data["total"], got.cost), (3, 1))
        self.assertEqual(self.refused("ideas", {}, keyword="kold brygg", language="sv"), "refused")

    def test_nothing_found_is_free(self):
        for empty in ({}, None, {"question": "zzz", "children": []}):
            got = self.ask("ideas", {"/alsoask": {**ASKED, "result": empty}}, keyword="zzz", kind="questions")
            self.assertEqual((got.data["rows"], got.cost), ([], 0))

    def test_errors(self):
        for status, said, why in ((403, "Invalid API Key", "key_refused"), (400, "Invalid plan params", "account"), (400, "No", "refused"),
                                  (429, "Pro plan limit reached", "no_credit"), (429, "Daily API limit reached", "too_many"),
                                  (429, "API rate limit: max 5 requests per minute", "too_many"), (500, "No", "down")):
            answer = Reply(status, {}, {"error": said})
            self.assertEqual(self.refused("ideas", {"/alsoask": answer}, keyword="a", kind="questions"), why)
