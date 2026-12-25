from django.test import SimpleTestCase

from datakeys.providers.base import Ask, Reply
from datakeys.providers.keywordseverywhere import KeywordsEverywhere

from .case import ToolChecks

# answers copied from api.keywordseverywhere.com/docs, 2026-12-24, long ones cut
VOLUME = {"data": [{"vol": 390, "cpc": {"currency": "$", "value": "5.51"}, "keyword": "keywords tool", "competition": 0.33,
                    "trend": [{"month": "May", "year": 2019, "value": 480}, {"month": "April", "year": 2020, "value": 240}]},
                   {"vol": 0, "cpc": {"currency": "$", "value": "0.00"}, "keyword": "keyword planner", "competition": 0, "trend": []}],
          "credits": 7999731, "credits_consumed": 3, "time": 0.0047}
RELATED = {"data": ["climate change consequences", "climate change simple definition", "climate change pdf",
                    "climate change definition pdf", "climate change traduction"], "credits_consumed": 10, "time_taken": 0.01}
RANKED = {"data": [{"keyword": "example", "estimated_monthly_traffic": 1200, "serp_position": 12},
                   {"keyword": "example website", "estimated_monthly_traffic": 73, "serp_position": 1}],
          "credits_consumed": 10, "time_taken": 0.19}
LINKS = {"data": [{"anchor_text": "example.com", "domain_source": "reddit.com", "domain_target": "example.com",
                   "url_source": "https://www.reddit.com/r/dns/comments/1an8jx0/bind_reverse_lookup_failing",
                   "url_target": "http://example.com"}], "credits_consumed": 5, "time_taken": 2.02}


class KeywordsEverywhereTests(ToolChecks, SimpleTestCase):
    tool = KeywordsEverywhere
    values = {"key": "0123abcd-secret-key"}

    def test_volume(self):
        got = self.ask("volume", {"/v1/get_keyword_data": VOLUME}, keywords=("keywords tool", "keyword planner"), country="GB")
        row = got.data[0]
        self.assertEqual((row["volume"], row["cpc"], row["competition"], row["trend"], got.cost), (390, 5.51, 0.33, [100, 50], 3))
        self.assertEqual(row["history"][0], {"month": "2019-05", "volume": 480})
        self.assertEqual(self.sent[0]["data"], {"kw": ["keywords tool", "keyword planner"], "country": "uk", "currency": "usd",
                                                "dataSource": "gkp"})
        self.assertEqual(self.sent[0]["headers"]["Authorization"], "Bearer 0123abcd-secret-key")

    def test_other_countries_are_never_asked(self):
        self.assertEqual(self.refused("volume", {}, keywords=("a",), country="DE"), "refused")
        self.assertEqual(self.refused("site_keywords", {}, domain="example.com", country="DE"), "refused")
        self.assertEqual(self.refused("ideas", {}, keyword="a", kind="questions"), "refused")

    def test_ideas(self):
        got = self.ask("ideas", {"/v1/get_related_keywords": RELATED}, keyword="climate change", limit=50)
        self.assertEqual((len(got.data["rows"]), got.data["rows"][2]["keyword"], got.data["rows"][2]["volume"], got.cost),
                         (5, "climate change pdf", None, 10))
        self.assertEqual(self.sent[0]["data"], {"keyword": "climate change", "num": 50})

    def test_site_keywords(self):
        got = self.ask("site_keywords", {"/v1/get_domain_keywords": RANKED}, domain="example.com", limit=100)
        row = got.data["rows"][0]
        self.assertEqual((row["position"], row["traffic"], row["volume"], got.cost), (12, 1200, None, 10))

    def test_backlinks(self):
        got = self.ask("backlinks", {"/v1/get_domain_backlinks": LINKS}, domain="example.com", part="links")
        link = got.data["links"][0]
        self.assertEqual((link["to"], link["anchor"], link["follow"], got.cost), ("http://example.com", "example.com", None, 5))
        got = self.ask("backlinks", {"/v1/get_unique_domain_backlinks": LINKS}, domain="example.com", part="domains")
        self.assertEqual(got.data["domains"][0]["domain"], "reddit.com")
        self.assertEqual([KeywordsEverywhere.cost("backlinks", Ask(part=p, limit=100)) for p in ("domains", "links")], [500, 100])

    def test_balance(self):
        self.assertEqual(self.ask("balance", {"/v1/account/credits": [95597755]}).data["left"], 95597755)

    def test_errors(self):
        for reply, code in ((Reply(401, {}, {"message": "401 Missing Or Invalid API Key"}), "key_refused"),
                            (Reply(402, {}, {"message": "402 Insufficient Credits"}), "no_credit"),
                            (Reply(402, {}, {"message": "402 Subscription Required"}), "not_in_plan"),
                            (Reply(400), "refused"), (Reply(429), "too_many"), (Reply(500), "down")):
            self.assertEqual(self.refused("ideas", {"/v1/get_related_keywords": reply}, keyword="a"), code)
