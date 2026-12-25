from unittest import mock

from django.test import SimpleTestCase

from datakeys.providers import base
from datakeys.providers.base import Reply, ToolError
from datakeys.providers.semrush import Semrush

from .case import Canned, ToolChecks


# answers copied from developer.semrush.com/api/v4, 2026-12-24, long ones cut
def body(data, **meta):
    return {"meta": {"request_id": "4fb1773ec2a8d61a0407f464599f897c", "status_code": 200, "success": True, **meta}, "data": data}


METRICS = {"search_volume": 60500, "cpc": 1245, "keyword_difficulty": 74, "competitive_density": 78,
           "intents": ["COMMERCIAL", "INFORMATIONAL"], "trends": [45, 52, 58, 65, 72, 78, 85, 88, 92, 95, 98, 100],
           "serp_features": ["FEATURED_SNIPPET", "ADS_BOTTOM"]}
IDEAS = [{"keyword": "seo tools", "metrics": METRICS, "relevance": 1},
         {"keyword": "best seo tools", "metrics": {**METRICS, "search_volume": 18200, "cpc": 1560, "keyword_difficulty": 68}}]
RANKED = [{"keyword": "seo tools", "volume": 2400, "position": 3, "traffic": 1850, "traffic_percent": 5.2,
           "cpc": {"value": 5.25, "currency": "USD"}, "competition_density": 85, "keyword_difficulty": 72,
           "url": "https://example.com/seo-tools", "domain": "example.com", "type": "ORGANIC", "position_previous": 4,
           "keyword_serp_features": ["FEATURED_SNIPPET"], "intents": ["INFORMATIONAL", "COMMERCIAL"],
           "trends": [45, 52, 58, 65, 72, 78, 85, 88, 92, 95, 98, 100]}]
SERP = [{"position": 1, "domain": "python.org", "url": "https://docs.python.org/3/tutorial/", "keyword_serp_features": ["FEATURED_SNIPPET"]},
        {"position": 2, "domain": "w3schools.com", "url": "https://www.w3schools.com/python/"},
        {"position": 3, "domain": "real-python.com", "url": "https://realpython.com/learning-paths/python-basics/"}]
GAP = [{"keyword": "project management tools", "volume": 2850, "competition_density": 65, "cpc": {"value": 3.25, "currency": "USD"},
        "keyword_difficulty": 42, "target": None, "intents": ["COMMERCIAL", "INFORMATIONAL"],
        "competitor": {"position": 3, "url": "https://competitor.com/tools/project-management"}}]
OVERVIEW = {"backlinks_count": 2341, "domains_count": 156, "follows_count": 1823, "nofollows_count": 518, "lost_count": 15,
            "new_count": 23, "score": 78, "urls_count": 267}
MONTHS = [{"backlinks_count": 1398, "domains_count": 95, "follows_count": 1001, "month_date": "2024-02-01", "score": 65},
          {"backlinks_count": 1254, "domains_count": 87, "follows_count": 892, "month_date": "2024-01-01", "score": 62}]
LINK = {"anchor": "visit our resources", "domain_score": 78, "page_score": 85, "first_seen_at": "2024-03-15T10:22:05",
        "last_seen_at": "2026-04-20T14:10:33", "is_image": False, "image_alt": "", "is_lost": False, "is_new": True,
        "is_nofollow": False, "redirect_url": "", "response_code": 200, "source_title": "Top Resources for Web Developers",
        "source_url": "https://blog.example.com/resources", "target_url": "https://example.com"}
DOMAIN = {"backlinks_count": 245, "domain": "techblog.com", "domain_score": 78, "first_seen_at": "2024-03-15T10:22:05",
          "last_seen_at": "2026-04-20T14:10:33", "is_follow": True, "is_lost": False, "is_new": False}
ANCHOR = {"anchor": "visit our site", "backlinks_count": 145, "domains_count": 23}
FORBIDDEN = {"meta": {"success": False, "status_code": 403}, "error": {"code": 403, "message": "Forbidden", "retryable": False}}


class SemrushTests(ToolChecks, SimpleTestCase):
    tool = Semrush
    values = {"key": "sm-secret-key-0123456789"}

    def test_volume(self):
        got = self.ask("volume", {"/keywords/v1/metrics": body(METRICS)}, keywords=("seo tools",), country="GB")
        row = got.data[0]
        self.assertEqual((row["volume"], row["cpc"], row["difficulty"], row["competition"]), (60500, 12.45, 74, 0.78))
        self.assertEqual((row["intent"], row["features"], row["trend"][-1]), (["commercial", "informational"], ["featured_snippet", "ads"], 100))
        self.assertEqual(self.sent[0]["params"], {"keyword": "seo tools", "country": "UK"})
        self.assertEqual(self.sent[0]["headers"]["Authorization"], "Apikey sm-secret-key-0123456789")

    def test_ideas(self):
        got = self.ask("ideas", {"/ideas/broad-match": body(IDEAS)}, keyword="seo tools", kind="questions", limit=100)
        self.assertEqual((got.data["rows"][1]["volume"], got.data["rows"][1]["cpc"], got.cost), (18200, 15.6, 80))
        self.assertEqual(self.sent[0]["params"]["is_question"], "true")

    def test_saved_page_is_not_called_live(self):
        got = self.ask("positions", {"/serp-results/monthly": body(SERP, month="2024-12")}, keywords=("python tutorial",),
                       domain="w3schools.com", country="GB", device="mobile")
        row = got.data[0]
        self.assertEqual((row["position"], row["live"], row["checked"], row["features"], got.cost), (2, False, "2024-12-01", ["featured_snippet"], 30))
        self.assertEqual((self.sent[0]["params"]["country"], self.sent[0]["params"]["device_type"]), ("GB", "MOBILE"))

    def test_domains(self):
        got = self.ask("site_keywords", {"/organic-search/keywords/monthly": body(RANKED)}, domain="example.com")
        row = got.data["rows"][0]
        self.assertEqual((row["position"], row["before"], row["cpc"], row["traffic"], got.cost), (3, 4, 5.25, 1850, 10))
        got = self.ask("compare", {"/keywords/gap/monthly": body(GAP)}, domain="example.com", rival="competitor.com")
        row = got.data["rows"][0]
        self.assertEqual((row["position"], row["ours"], row["volume"], got.cost), (3, None, 2850, 20))
        self.assertEqual((self.sent[0]["params"]["competitor_url"], self.sent[0]["params"]["intersection_type"]), ("competitor.com", "MISSING"))

    def test_backlinks(self):
        def part(name, answers):
            return self.ask("backlinks", answers, domain="example.com", part=name, limit=100)

        totals = part("summary", {"/backlinks/v1/overview": body(OVERVIEW)}).data["totals"]
        self.assertEqual((totals["domains"], totals["nofollow"], totals["score"], totals["score_name"]), (156, 518, 78, "Authority Score"))
        got = part("trend", {"/backlinks/v1/summary": body(MONTHS)})
        self.assertEqual(([r["date"] for r in got.data["trend"]], got.cost), (["2024-01-01", "2024-02-01"], 80))
        self.assertEqual(part("domains", {"/ref-domains": body([DOMAIN])}).data["domains"][0]["links"], 245)
        self.assertEqual(part("anchors", {"/anchors": body([ANCHOR])}).data["anchors"][0]["domains"], 23)
        got = part("new", {"/backlinks/v1/links": body([LINK])})
        link = got.data["links"][0]
        self.assertEqual((link["follow"], link["score"], link["first_seen"], link["redirect"], got.cost), (True, 78, "2024-03-15", "", 45))
        self.assertEqual(self.sent[0]["params"]["filter"], "is_new = true")

    def test_score(self):
        got = self.ask("authority", {"/backlinks/v1/overview": body(OVERVIEW)}, domain="example.com")
        self.assertEqual((got.data["score"], got.data["name"]), (78, "Authority Score"))

    def test_no_balance_to_read(self):
        self.assertFalse(Semrush.can("balance"))

    def test_errors(self):
        for reply, code in ((Reply(401), "key_refused"), (Reply(403, {}, FORBIDDEN), "not_in_plan"), (Reply(429), "too_many"),
                            (Reply(403, {}, {"error": {"message": "API units balance is zero"}}), "no_credit"),
                            (Reply(404), "refused"), (Reply(500), "down")):
            self.assertEqual(self.refused("authority", {"/overview": reply}, domain="a.example"), code)


class SemrushCheck(SimpleTestCase):
    def test_the_check_costs_nothing(self):
        countries = body([{"country": "us", "device": "DESKTOP"}, {"country": "gb", "device": "DESKTOP"}])
        canned = Canned({"/meta/countries": countries})
        with mock.patch.object(base, "send", canned):
            self.assertIsNone(Semrush({"key": "sm-secret"}).check())
        self.assertEqual(len(canned.sent), 1)
        with mock.patch.object(base, "send", Canned({"/meta/countries": Reply(401)})), self.assertRaises(ToolError):
            Semrush({"key": "sm-secret"}).check()
