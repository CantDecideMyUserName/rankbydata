import json

from django.test import SimpleTestCase

from datakeys.providers.ahrefs import Ahrefs
from datakeys.providers.base import Ask, Reply

from .case import ToolChecks

# shapes from docs.ahrefs.com/api, 2026-12-24: the docs hold only 0 and "string", so values are made up
SPENT = {"X-Api-Units-Cost-Total-Actual": "69"}
SERP = {"positions": [
    {"position": 1, "url": "https://a.example/", "title": "A", "type": ["organic"], "update_date": "2026-12-20T03:10:00Z"},
    {"position": 1, "url": None, "title": None, "type": ["ai_overview"], "update_date": "2026-12-20T03:10:00Z"},
    {"position": 2, "url": "https://www.mine.example/x", "title": "Mine", "type": ["organic", "sitelink"],
     "update_date": "2026-12-20T03:10:00Z"},
    {"position": None, "url": None, "title": "How?", "type": ["question"], "update_date": "2026-12-20T03:10:00Z"}]}
WORDS = {"keywords": [{"keyword": "red shoes  men", "volume": 1200, "difficulty": 14, "cpc": 145, "serp_features": ["snippet", "image"],
                       "intents": {"informational": False, "commercial": True, "transactional": True, "branded": False}},
                      {"keyword": "odd", "volume": None, "difficulty": None, "cpc": None, "serp_features": [], "intents": {}}]}
RANKED = {"keywords": [{"keyword": "shoes", "best_position": 4, "best_position_prev": 7, "best_position_url": "https://mine.example/s",
                        "volume": 900, "keyword_difficulty": 20, "cpc": 90, "sum_traffic": 55, "serp_features": ["paid_top"]}]}
GAP = {"keywords": [{"keyword": "boots", "volume": 800, "cpc": 70, "keyword_difficulty": 11, "serp_features": [],
                     "target": {"position": None, "url": None},
                     "competitor_1": {"position": 3, "url": "https://rival.example/b", "traffic": 80}}]}
LINK = {"url_from": "https://b.example/post", "url_to": "https://mine.example/old", "title": "Post", "anchor": "mine",
        "is_image": False, "is_dofollow": True, "is_new": True, "is_lost": False, "domain_rating_source": 41.0,
        "first_seen_link": "2026-12-01T00:00:00Z", "last_seen": "2026-12-20T00:00:00Z"}
LIMITS = {"limits_and_usage": {
    "api_key_expiration_date": "2027-08-24", "subscription": "Standard", "units_limit_api_key": None, "units_limit_workspace": 500000,
    "units_usage_api_key": 1200, "units_usage_workspace": 2500, "usage_reset_date": "2027-01-10"}}


class AhrefsTests(ToolChecks, SimpleTestCase):
    tool = Ahrefs
    values = {"key": "ah-secret-key-0123456789"}

    def test_saved_page_is_not_called_live(self):
        got = self.ask("positions", {"/serp-overview": Reply(200, SPENT, SERP)}, keywords=("shoes",), domain="mine.example", country="GB")
        row = got.data[0]
        self.assertEqual((row["position"], row["live"], row["checked"], got.cost), (2, False, "2026-12-20", 69))
        self.assertEqual((len(row["results"]), row["features"]), (2, ["ai_overview", "sitelinks", "people_also_ask"]))
        self.assertEqual((self.sent[0]["params"]["country"], self.sent[0]["headers"]["Authorization"]),
                         ("gb", "Bearer ah-secret-key-0123456789"))

    def test_volume_in_dollars(self):
        got = self.ask("volume", {"/overview": Reply(200, SPENT, WORDS)}, keywords=("red shoes, men", "odd"))
        row = got.data[0]
        self.assertEqual((row["volume"], row["cpc"], row["difficulty"], row["intent"]), (1200, 1.45, 14, ["commercial", "transactional"]))
        self.assertIsNone(got.data[1]["cpc"])
        self.assertEqual(self.sent[0]["params"]["keywords"], "red shoes  men,odd")

    def test_a_word_with_a_comma_keeps_its_name(self):
        got = self.ask("volume", {"/overview": {"keywords": [{**WORDS["keywords"][0], "keyword": "a b"}]}}, keywords=("a,b",))
        self.assertEqual(got.data[0]["keyword"], "a,b")

    def test_ideas(self):
        self.ask("ideas", {"/matching-terms": WORDS}, keyword="shoes", kind="questions", limit=50)
        self.assertEqual((self.sent[0]["params"]["terms"], self.sent[0]["params"]["limit"]), ("questions", 50))

    def test_domains(self):
        row = self.ask("site_keywords", {"/organic-keywords": RANKED}, domain="mine.example").data["rows"][0]
        self.assertEqual((row["position"], row["before"], row["traffic"], row["features"], row["difficulty"]), (4, 7, 55, ["ads"], 20))
        row = self.ask("compare", {"/content-gap": GAP}, domain="mine.example", rival="rival.example").data["rows"][0]
        self.assertEqual((row["position"], row["ours"], row["traffic"]), (3, None, 80))
        self.assertEqual((self.sent[0]["method"], self.sent[0]["data"]["competitors"][0]["url"]), ("POST", "rival.example"))

    def test_backlinks(self):
        def part(name, answers):
            return self.ask("backlinks", answers, domain="mine.example", part=name, limit=100).data

        stats = {"metrics": {"live": 210, "all_time": 400, "live_refdomains": 33, "all_time_refdomains": 60}}
        self.assertEqual(part("summary", {"/backlinks-stats": stats})["totals"]["domains"], 33)
        trend = part("trend", {"/refdomains-history": {"refdomains": [{"date": "2026-11-01", "refdomains": 31}]}})["trend"]
        self.assertEqual((trend[0]["domains"], trend[0]["links"]), (31, None))
        row = part("domains", {"/refdomains": {"refdomains": [
            {"domain": "b.example", "domain_rating": 41.0, "links_to_target": 3, "dofollow_links": 2, "first_seen": "2026-01-02",
             "last_seen": None}]}})["domains"][0]
        self.assertEqual((row["score"], row["follow"]), (41, 2))
        anchors = {"anchors": [{"anchor": "mine", "links_to_target": 9, "refdomains": 4}]}
        self.assertEqual(part("anchors", {"/anchors": anchors})["anchors"][0]["domains"], 4)
        self.assertTrue(part("links", {"/all-backlinks": {"backlinks": [LINK]}})["links"][0]["follow"])
        part("lost", {"/all-backlinks": {"backlinks": [LINK]}})
        self.assertEqual(json.loads(self.sent[0]["params"]["where"]), {"field": "is_lost", "is": ["eq", True]})
        broken = {k: v for k, v in LINK.items() if k not in ("is_new", "is_lost")}
        row = part("broken", {"/broken-backlinks": {"backlinks": [{**broken, "http_code_target": 404}]}})["links"][0]
        self.assertEqual((row["status"], row["new"]), (404, None))

    def test_score_carries_the_name_they_ask_for(self):
        got = self.ask("authority", {"/domain-rating-free": {"domain_rating": {"domain_rating": 37.0, "license": "https://ahrefs.com/"}}},
                       domain="mine.example")
        self.assertEqual((got.data["score"], got.data["name"], got.data["link"], got.cost),
                         (37, "Domain Rating by Ahrefs", "https://ahrefs.com/", 0))

    def test_balance_and_checks(self):
        got = self.ask("balance", {"/limits-and-usage": LIMITS})
        self.assertEqual(got.data, {"left": 497500, "total": 500000, "resets": "2027-01-10"})
        none = {"limits_and_usage": {**LIMITS["limits_and_usage"], "units_limit_workspace": None}}
        self.assertIsNone(self.ask("balance", {"/limits-and-usage": none}).data["left"])

    def test_costs_follow_the_docs(self):
        self.assertEqual(Ahrefs.cost("volume", Ask(keywords=("a",))), 50)
        self.assertEqual(Ahrefs.cost("volume", Ask(keywords=("a",) * 100)), 2700)
        self.assertEqual(Ahrefs.cost("backlinks", Ask(part="links", limit=100)), 1100)
        self.assertEqual(Ahrefs.cost("authority", Ask()), 0)

    def test_errors(self):
        said = {"error": "API units limit reached, consider upgrading your plan"}
        for reply, code in ((Reply(401, {}, {"error": "string"}), "key_refused"), (Reply(403, {}, said), "no_credit"),
                            (Reply(403, {}, {"error": "Insufficient plan"}), "not_in_plan"), (Reply(429), "too_many"),
                            (Reply(400), "refused"), (Reply(500), "down")):
            self.assertEqual(self.refused("authority", {"/domain-rating-free": reply}, domain="a.example"), code)
