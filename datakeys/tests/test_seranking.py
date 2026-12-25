from django.test import SimpleTestCase

from datakeys import providers
from datakeys.providers.base import Reply, ToolError
from datakeys.providers.seranking import SERanking

from .case import ToolChecks

# answers copied from seranking.com/api/data and github.com/seranking/openapi, 2026-12-24, long ones cut
TASKS = [{"id": 3005401, "query": "seo report", "device": "desktop", "location_id": 41012, "google_ads_location_id": 2250,
          "language_code": "fr", "is_completed": False, "added": "2025-11-18 16:12:21"}]
SERP = {"request_metadata": {"keyword": "seo report", "device": "desktop", "location_id": 31808, "language_code": "fr",
                             "crawled_at": "2025-11-18 16:12:29"},
        "summary": {"total_results": 1520000000, "organic_items_count": 100,
                    "SERP_features": ["people_also_ask", "bads", "related_searches", "reviews", "video"]},
        "items": [{"type": "organic", "rank_absolute": 1, "rank_group": 1, "domain": "www.seoptimer.com",
                   "url": "https://www.seoptimer.com/", "title": "SEOptimer: Analyze Websites With Free SEO Audit ..."},
                  {"type": "organic", "rank_absolute": 2, "rank_group": 2, "domain": "aioseo.com",
                   "url": "https://aioseo.com/seo-analyzer/", "title": "SEO Checker"},
                  {"type": "ads", "rank_absolute": 3, "rank_group": 1, "title": "An ad"},
                  {"type": "organic", "rank_absolute": 110, "rank_group": 100, "domain": "ahrefs.com",
                   "url": "https://ahrefs.com/site-audit", "title": "Site Audit"}]}
VOLUME = [{"is_data_found": True, "keyword": "seo platform", "volume": 160, "cpc": 3.87, "competition": 0.06, "difficulty": 31,
           "intents": ["C", "I"], "history_trend": {"2024-06-01": 70, "2024-07-01": 70, "2025-05-01": 300}},
          {"is_data_found": False, "keyword": "nothing here"}]
IDEAS = {"total": 35, "keywords": [
    {"keyword": "can you cook with avocado oil", "volume": 480, "cpc": 1.2, "difficulty": 6, "competition": 0.4, "intents": ["I"],
     "serp_features": ["sge", "people_also_ask"]}]}
RANKED = [{"block_type": None, "block_position": 4, "keyword": "ranking", "position": 4, "prev_pos": 4, "volume": 22400, "cpc": 0,
           "competition": 0, "url": "https://seranking.com/", "difficulty": 59, "traffic": 836, "traffic_percent": 2.09, "price": 0,
           "serp_features": ["sitelinks", "video", "sge", "related_searches"], "intents": ["I", "N"]}]
GAP = [{"keyword": "403", "volume": 33100, "cpc": 0.11, "competition": 0.05, "difficulty": 96, "intents": ["I"],
        "serp_features": ["video", "images", "knowledge_graph", "sge"], "position": 25, "price": 7.81, "traffic": 71,
        "url": "https://www.wix.com/encyclopedia/definition/error-403"}]
SUMMARY = {"summary": [{"target": "seranking.com", "backlinks": 22407, "refdomains": 2329, "nofollow_backlinks": 3718,
                        "dofollow_backlinks": 18689, "inlink_rank": 24, "domain_inlink_rank": 68, "anchors": 720}]}
LINKS = {"backlinks": [{"url_from": "https://zoekmachine-optimalisatie-seo.beginthier.nl/", "url_to": "https://www.seranking.com/",
                        "title": "Zoekmachine Optimalisatie (SEO)", "anchor": "SEO software tools", "alt": None, "nofollow": False,
                        "image": False, "inlink_rank": 67, "domain_inlink_rank": 77, "first_seen": "2021-11-05",
                        "last_visited": "2023-06-01"}]}
LOST = {"new_lost_backlinks": [{
    "new_lost_date": "2023-01-15", "new_lost_type": "lost", "url_from": "http://technicalproducts.org/category/seoandperformance",
    "url_to": "https://www.seranking.com/", "title": "SEO & Performance", "anchor": "SE Ranking", "alt": None, "nofollow": False,
    "image": False, "reason_lost": "link_removed", "inlink_rank": 1, "domain_inlink_rank": -1, "first_seen": "2023-01-15"}]}
DOMAINS = {"refdomains": [{"refdomain": "daveyandkrista.com", "backlinks": 1, "dofollow_backlinks": 1, "first_seen": "2022-06-30",
                           "domain_inlink_rank": 73}]}
ANCHORS = {"anchors": [{"anchor": "SE Ranking", "backlinks": 1844, "refdomains": 445, "dofollow_backlinks": 1595}]}
COUNT = {"new_lost_backlinks_count": [{"date": "2023-01-16", "new": 5, "lost": 0}]}
CUMULATIVE = {"backlinks_count": [{"date": "2023-01-16", "backlinks": 5}, {"date": "2023-01-15", "backlinks": 5}]}
PLAN = {"subscription_info": {"status": "active", "start_date": "2024-01-18 14:20:02", "expiraton_date": "2024-02-18 14:20:02",
                              "units_limit": 5000000, "units_left": 4975033}}
NO_MONEY = {"error": {"code": 403, "message": "Insufficient funds",
                      "description": "Your current credit balance is too low to process this request."}}


class SERankingTests(ToolChecks, SimpleTestCase):
    tool = SERanking
    values = {"key": "0123abcd-secret-key"}
    france = {"country": "FR", "language": "fr"}

    def test_off_until_they_agree(self):
        self.assertNotIn("seranking", providers.offered())
        with self.settings(DATAKEYS_CONSENT=["seranking"]):
            self.assertIn("seranking", providers.offered())

    def test_positions_are_waited_for(self):
        results = [Reply(200, {}, {"status": "processing"}), Reply(429), Reply(200, {}, SERP)]
        got = self.ask("positions", {"/classic/tasks": TASKS, "/results_advanced": results}, keywords=("seo report",),
                       domain="aioseo.com", depth=20, **self.france)
        row = got.data[0]
        self.assertEqual((row["position"], row["url"], row["checked"], got.cost), (2, "https://aioseo.com/seo-analyzer/", "2025-11-18", 10))
        self.assertEqual((len(row["results"]), row["features"]), (2, ["people_also_ask", "ads", "related_searches", "reviews", "video"]))
        self.assertEqual(self.sent[0]["data"], {"search_engine": "google", "device": "desktop", "language_code": "fr",
                                                "query": ["seo report"], "google_ads_location_id": 2250})
        self.assertEqual(self.sent[0]["headers"]["Authorization"], "Token 0123abcd-secret-key")

    def test_a_check_that_never_ends_may_be_charged(self):
        with self.assertRaises(providers.base.ToolError) as caught:
            self.ask("positions", {"/classic/tasks": TASKS, "/results_advanced": {"status": "processing"}}, keywords=("seo report",),
                     **self.france)
        self.assertEqual((caught.exception.code, caught.exception.charged), ("down", None))

    def test_volume(self):
        got = self.ask("volume", {"/v1/keywords/export": VOLUME}, keywords=("seo platform", "nothing here"), country="GB")
        self.assertEqual(len(got.data), 1)
        row = got.data[0]
        self.assertEqual((row["volume"], row["cpc"], row["difficulty"], row["intent"], got.cost),
                         (160, 3.87, 31, ["commercial", "informational"], None))
        self.assertEqual(row["history"][-1], {"month": "2025-05", "volume": 300})
        self.assertEqual(self.sent[0]["params"], {"source": "uk"})

    def test_ideas_and_questions(self):
        got = self.ask("ideas", {"/v1/keywords/similar": IDEAS}, keyword="avocado", limit=50)
        self.assertEqual((got.data["total"], got.data["rows"][0]["features"], got.cost), (35, ["ai_overview", "people_also_ask"], 10))
        self.ask("ideas", {"/v1/keywords/questions": IDEAS}, keyword="avocado", kind="questions")

    def test_domains(self):
        row = self.ask("site_keywords", {"/v1/domain/keywords": RANKED}, domain="seranking.com").data["rows"][0]
        self.assertEqual((row["position"], row["before"], row["traffic"]), (4, 4, 836))
        row = self.ask("compare", {"/keywords/comparison": GAP}, domain="seranking.com", rival="wix.com").data["rows"][0]
        self.assertEqual((row["position"], row["ours"], self.sent[0]["params"]["domain"], self.sent[0]["params"]["compare"],
                          self.sent[0]["params"]["diff"]), (25, None, "wix.com", "seranking.com", 1))

    def test_backlinks(self):
        def part(name, answers):
            return self.ask("backlinks", answers, domain="seranking.com", part=name, limit=100)

        totals = part("summary", {"/backlinks/summary": SUMMARY}).data["totals"]
        self.assertEqual((totals["links"], totals["follow"], totals["score"]), (22407, 18689, 68))
        got = part("trend", {"/history/count": COUNT, "/history/cumulative": CUMULATIVE})
        self.assertEqual((got.data["trend"][-1]["new_links"], got.data["trend"][0]["date"], got.cost), (5, "2023-01-15", 23))
        self.assertEqual(part("domains", {"/refdomains": DOMAINS}).data["domains"][0]["score"], 73)
        self.assertEqual(part("anchors", {"/anchors": ANCHORS}).data["anchors"][0]["domains"], 445)
        link = part("links", {"/backlinks/all": LINKS}).data["links"][0]
        self.assertEqual((link["follow"], link["score"], link["last_seen"]), (True, 77, "2023-06-01"))
        link = part("lost", {"/backlinks/history": LOST}).data["links"][0]
        self.assertEqual((link["lost"], link["new"], link["score"], self.sent[0]["params"]["new_lost_type"]), (True, None, None, "lost"))

    def test_half_a_trend_is_paid(self):
        with self.assertRaises(ToolError) as caught:
            self.ask("backlinks", {"/history/count": COUNT, "/history/cumulative": Reply(429, {}, {})}, domain="a.example", part="trend")
        self.assertIsNone(caught.exception.charged)

    def test_score_and_balance(self):
        got = self.ask("authority", {"/authority/domain": {"pages": [{"url": "seranking.com", "domain_inlink_rank": 68}]}}, domain="a.example")
        self.assertEqual((got.data["score"], got.data["name"]), (68, "Domain InLink Rank"))
        for spelling in ("expiraton_date", "expiration_date"):
            info = dict(PLAN["subscription_info"])
            info[spelling] = info.pop("expiraton_date")
            got = self.ask("balance", {"/v1/account/subscription": {"subscription_info": info}})
            self.assertEqual(got.data, {"left": 4975033, "total": 5000000, "resets": "2024-02-18"})

    def test_errors(self):
        for reply, code in ((Reply(401, {}, {"error_description": "Authentication failed."}), "key_refused"), (Reply(402), "no_credit"),
                            (Reply(403, {}, NO_MONEY), "no_credit"), (Reply(400, {}, {"error": "Insufficient funds"}), "no_credit"),
                            (Reply(403), "not_in_plan"), (Reply(400), "refused"), (Reply(244), "refused"), (Reply(429), "too_many"),
                            (Reply(503), "down")):
            self.assertEqual(self.refused("authority", {"/domain": reply}, domain="a.example"), code)
