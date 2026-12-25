from datetime import date, datetime, timedelta, timezone
from unittest import mock

from django.test import TestCase

from datakeys.providers.base import Reply
from datakeys.providers.bing import Bing

from .case import ToolChecks


# answers in the form of learn.microsoft.com/en-us/bingwebmaster, 2026-12-24
def stamp(day):
    return f"/Date({int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)})/"


def weeks(counts, last=None):
    last = last or datetime.now(timezone.utc).date()
    return {"d": [{"__type": "KeywordStats:#Microsoft.Bing.Webmaster.Api", "BroadImpressions": n * 2, "Impressions": n, "Query": "dog beds",
                   "Date": stamp(last - timedelta(days=7 * i))} for i, n in reversed(list(enumerate(reversed(counts))))]}


def word(text, n):
    return {"__type": "Keyword:#Microsoft.Bing.Webmaster.Api", "BroadImpressions": n * 3, "Impressions": n, "Query": text}


SITES = {"d": [{"IsVerified": True, "Url": "https://www.example.com/"}, {"IsVerified": False, "Url": "https://other.example/"}]}
COUNTS = [{"d": {"Links": [{"Count": 2, "Url": "https://www.example.com/a"}], "TotalPages": 2}},
          {"d": {"Links": [{"Count": 14, "Url": "https://www.example.com/b"}], "TotalPages": 2}}]


def replies(bodies):
    return [Reply(200, {}, b) for b in bodies]


def links(*pages, total=1):
    return {"d": {"Details": [{"AnchorText": "beds", "Url": p} for p in pages], "TotalPages": total}}


# the daily count is in the database
class BingTests(ToolChecks, TestCase):
    tool = Bing
    values = {"key": "bing-key-0123456789abcdef"}

    def test_volume_is_the_last_four_weeks(self):
        data = self.ask("volume", {"/GetKeywordStats": weeks([100, 597, 606, 602, 610])}, keywords=("dog beds",), country="GB").data
        self.assertEqual(data[0]["volume"], 597 + 606 + 602 + 610)
        self.assertEqual(self.sent[0]["params"], {"apikey": self.values["key"], "q": "dog beds", "country": "gb", "language": "en-GB"})
        self.assertEqual(self.sent[0]["headers"].get("Authorization"), None)

    def test_months_are_whole(self):
        data = self.ask("volume", {"/GetKeywordStats": weeks([70] * 7, last=date(2026, 6, 21))}, keywords=("dog beds",)).data
        # an old last week says nothing about now
        self.assertIsNone(data[0]["volume"])
        self.assertEqual([(m["month"], m["volume"]) for m in data[0]["history"]], [("2026-05", 310)])

    def test_no_searches_known(self):
        self.assertEqual(self.ask("volume", {"/GetKeywordStats": {"d": []}}, keywords=("zz",)).data, [])

    def test_norwegian(self):
        self.ask("volume", {"/GetKeywordStats": {"d": []}}, keywords=("seng",), country="NO", language="no")
        self.assertEqual(self.sent[0]["params"]["language"], "nb-NO")

    def test_ideas(self):
        found = {"d": [word("cheap dog beds", 210), word("what is the best dog bed", 40), word("dog beds uk", 900)]}
        data = self.ask("ideas", {"/GetRelatedKeywords": found}, keyword="dog beds", limit=2).data
        self.assertEqual([(r["keyword"], r["volume"]) for r in data["rows"]], [("dog beds uk", 900), ("cheap dog beds", 210)])
        self.assertEqual(data["total"], 3)
        asked = self.sent[0]["params"]
        # both days count
        self.assertEqual(date.fromisoformat(asked["endDate"]) - date.fromisoformat(asked["startDate"]), timedelta(days=Bing.days["ideas"] - 1))
        self.assertEqual((asked["country"], asked["language"]), ("us", "en-US"))
        data = self.ask("ideas", {"/GetRelatedKeywords": found}, keyword="dog beds", kind="questions").data
        self.assertEqual([r["keyword"] for r in data["rows"]], ["what is the best dog bed"])

    def test_nothing_known_about_a_word(self):
        # Bing answers with an empty name
        found = {"d": [word(None, 0), word("dog beds uk", 9)]}
        for kind, names in (("ideas", ["dog beds uk"]), ("questions", [])):
            data = self.ask("ideas", {"/GetRelatedKeywords": found}, keyword="dog beds", kind=kind).data
            self.assertEqual((data["total"], [r["keyword"] for r in data["rows"]]), (len(names), names))
        self.assertEqual(self.ask("ideas", {"/GetRelatedKeywords": {"d": None}}, keyword="zz").data["rows"], [])

    def test_a_day_has_an_end(self):
        with mock.patch.object(Bing, "day", 2):
            for _ in range(2):
                self.ask("ideas", {"/GetRelatedKeywords": {"d": []}}, keyword="dog beds")
            self.assertEqual(Bing(self.values).used_today(), 2)
            # no canned answer: a call would fail
            self.assertEqual(self.refused("ideas", {}, keyword="dog beds"), "limit")
        self.assertEqual(Bing({"key": "another-key-0001"}).used_today(), 0)

    def test_links_of_the_own_site(self):
        answers = {"/GetUserSites": SITES, "/GetLinkCounts": replies(COUNTS)}
        data = self.ask("backlinks", answers, domain="example.com", part="summary").data
        self.assertEqual((data["totals"]["links"], data["totals"]["pages"]), (16, 2))
        self.assertEqual([c["params"].get("page") for c in self.sent], [None, 0, 1])
        answers = {"/GetUserSites": SITES, "/GetLinkCounts": replies(COUNTS),
                   "/GetUrlLinks": replies([links("https://blog.example/1", total=2), links("https://news.example/2"),
                                            links("https://blog.example/3", total=2)])}
        data = self.ask("backlinks", answers, domain="example.com", part="links", limit=3).data
        self.assertEqual([(r["from"], r["to"]) for r in data["links"]],
                         [("https://blog.example/1", "https://www.example.com/b"), ("https://news.example/2", "https://www.example.com/a"),
                          ("https://blog.example/3", "https://www.example.com/b")])
        # whether they are followed is unknown
        self.assertIsNone(data["links"][0]["follow"])
        self.assertEqual(data["total"], 16)

    def test_only_sites_bing_verified(self):
        for domain in ("other.example", "nobody.example"):
            self.assertEqual(self.refused("backlinks", {"/GetUserSites": SITES}, domain=domain, part="summary"), "refused")

    def test_refusals(self):
        for status, body, code in ((400, {"ErrorCode": 3, "Message": "ERROR!!! InvalidApiKey"}, "key_refused"),
                                   (400, {"ErrorCode": 4, "Message": "x"}, "too_many"),
                                   (400, {"ErrorCode": 17, "Message": "x"}, "too_many"), (400, {"ErrorCode": 8, "Message": "x"}, "refused"),
                                   (200, {"ErrorCode": 14, "Message": "x"}, "refused"), (503, None, "down"), (429, None, "too_many"),
                                   (200, {"odd": 1}, "failed")):
            with self.subTest(status=status, body=body):
                self.assertEqual(self.refused("volume", {"/GetKeywordStats": Reply(status, {}, body)}, keywords=("a",)), code)

    def test_name_says_bing(self):
        self.assertIn("Bing", Bing.name)
        self.assertTrue(all("Bing" in n for n in Bing.notes.values()))
        # these numbers never pass as Google's
        self.assertFalse(Bing.terms.ai or Bing.terms.share)
        self.assertEqual(set(Bing.last_choice), set(Bing.jobs()))
