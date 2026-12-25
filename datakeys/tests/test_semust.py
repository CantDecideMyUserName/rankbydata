from unittest import mock

from django.test import SimpleTestCase

from datakeys.providers import base
from datakeys.providers.base import Ask, Reply, ToolError
from datakeys.providers.semust import Semust

from .case import Canned, ToolChecks

# answers copied from semust.com/en/docs/api, 2026-12-25, long ones cut
WORD = {"keyword": "seo tools", "search_volume": 12100, "cpc": 15.75, "competition": 85, "competition_level": "high", "country": "us",
        "language": "en", "intent": "commercial", "related_keywords": ["best seo tools"]}
RANKED = {"keyword": "18 arama motoru isimleri", "volume": 320, "cpc": None, "difficulty": 0, "intent": "informational", "position": 4,
          "url": "https://semust.com/blog/en-iyi-arama-motorlari", "traffic": 19}
GAP = {"keyword": "video indirme", "volume": 450000, "cpc": 0.15, "difficulty": 15, "intent": "transactional", "position": None, "url": None,
       "competitor_position": 38, "competitor_url": "https://www.magnadijital.com.tr/blog/"}
LINK = {"source_url": "https://blog.example.de/seo-tools", "source_domain": "blog.example.de", "target_url": "https://example.com/",
        "anchor_text": "example seo tools", "link_type": "text", "is_dofollow": True, "is_new": False, "is_live": True,
        "first_seen": "2024-02-12T03:09:59Z", "last_seen": "2026-08-16T18:51:04Z", "source_page_rate": 81, "source_domain_rate": 65,
        "source_page_title": "The best SEO tools in 2026"}
TOTALS = {"target": "example.com", "semust_rate": 78, "total_backlinks": 337785, "dofollow_backlinks": 291204, "nofollow_backlinks": 46581,
          "broken_backlinks": 812, "referring_domains": 12840, "referring_pages": 210433}
MONTH = {"date": "2026-08-01", "semust_rate": 78, "total_backlinks": 337785, "dofollow_backlinks": 291204, "referring_domains": 12840,
         "new_backlinks": 4210, "lost_backlinks": 3894, "new_referring_domains": 312, "lost_referring_domains": 287}
TASK = "4b7e2f1c-9a3d-4e8b-b6c2-0d5f8a1e7c39"
LATER = Reply(202, {}, {"success": True, "status": "pending", "task_id": TASK, "retry_after": 5})


def words(*rows):
    return {"success": True, "result_count": len(rows), "cost": 0.01, "data": list(rows)}


class SemustTests(ToolChecks, SimpleTestCase):
    tool = Semust
    values = {"user": "acme-api", "password": "0123456789abcdef"}

    def test_volume(self):
        got = self.ask("volume", {"/keyword-data": words(WORD)}, keywords=("seo tools", "best seo tools"))
        row = got.data[0]
        self.assertEqual((row["volume"], row["cpc"], row["competition"], row["intent"], row["difficulty"], got.cost),
                         (12100, 15.75, 0.85, ["commercial"], None, 0.02))
        self.assertEqual((len(self.sent), self.sent[0]["data"]), (2, {
            "keyword": "seo tools", "country": "US", "language": "en", "match_type": "exact_match", "limit": 1}))
        self.assertEqual((self.sent[0]["headers"]["SEMUST-API-USER"], self.sent[0]["headers"]["SEMUST-API-PASSWORD"]),
                         ("acme-api", "0123456789abcdef"))
        self.assertEqual(self.ask("volume", {"/keyword-data": words()}, keywords=("zzz",)).data, [])

    def test_ideas(self):
        got = self.ask("ideas", {"/keyword-data": words(WORD, {**WORD, "keyword": "best seo tools"})}, keyword="seo tools", limit=50)
        self.assertEqual(([r["keyword"] for r in got.data["rows"]], got.cost), (["seo tools", "best seo tools"], 0.01))
        self.assertEqual((self.sent[0]["data"]["match_type"], self.sent[0]["data"]["limit"]), ("broad", 50))
        self.assertEqual(self.refused("ideas", {}, keyword="seo tools", kind="questions"), "refused")

    def test_never_shows_turkish_by_mistake(self):
        answer = {"/keyword-data": words({**WORD, "language": "tr"})}
        self.assertEqual(self.refused("ideas", answer, keyword="seo", language="xx"), "refused")

    def test_site_keywords(self):
        answer = {"/domain-research": {"success": True, "total": 136, "count": 1, "items": [RANKED], "cost": 0.013596}}
        got = self.ask("site_keywords", answer, domain="semust.com", country="TR", language="tr", limit=3)
        row = got.data["rows"][0]
        self.assertEqual((got.data["total"], row["position"], row["traffic"], row["cpc"], row["difficulty"], got.cost),
                         (136, 4, 19, None, 0, 0.013596))
        self.assertEqual(self.sent[0]["data"], {"type": "keywords", "domain": "semust.com", "country": "TR", "language": "tr", "limit": 3})

    def test_compare(self):
        answer = {"/domain-research": {"success": True, "total": 228, "count": 1, "items": [GAP], "cost": 0.013464}}
        got = self.ask("compare", answer, domain="semust.com", rival="magnadijital.com.tr", country="TR", language="tr", limit=2)
        row = got.data["rows"][0]
        self.assertEqual((row["position"], row["url"], row["ours"], got.cost), (38, "https://www.magnadijital.com.tr/blog/", None, 0.013464))
        self.assertEqual((self.sent[0]["data"]["competitor"], self.sent[0]["data"]["mode"]), ("magnadijital.com.tr", "missing"))

    def part(self, name, answer, limit=100):
        return self.ask("backlinks", {"/backlinks": {"success": True, "cached": False, **answer}}, domain="example.com", part=name,
                        limit=limit)

    def test_totals_and_score(self):
        got = self.part("summary", {"cost": 0.02644, "total": 1, "result": TOTALS})
        totals = got.data["totals"]
        self.assertEqual((totals["links"], totals["nofollow"], totals["broken"], totals["score"], got.cost),
                         (337785, 46581, 812, 78, 0.02644))
        self.assertEqual(self.sent[0]["data"], {"target": "example.com", "type": "summary"})
        got = self.ask("authority", {"/backlinks": {"cost": 0.005, "result": TOTALS}}, domain="example.com")
        self.assertEqual((got.data["score"], got.data["max"], got.cost), (78, 100, 0.005))

    def test_trend(self):
        got = self.part("trend", {"cost": 0.026876, "results": [MONTH, {**MONTH, "date": "2026-07-01"}]})
        self.assertEqual(([r["date"] for r in got.data["trend"]], got.data["trend"][1]["lost_domains"]), (["2026-07-01", "2026-08-01"], 287))
        self.assertEqual(self.sent[0]["data"]["type"], "history")

    def test_links(self):
        for part, status in (("links", "live"), ("lost", "lost")):
            got = self.part(part, {"cost": 0.03036, "total": 337785, "results": [LINK]})
            row = got.data["links"][0]
            self.assertEqual((got.data["total"], row["score"], row["follow"], row["image"], row["first_seen"], row["lost"], got.cost),
                             (337785, 65, True, False, "2024-02-12", True if part == "lost" else None, 0.03036))
            self.assertEqual(self.sent[0]["data"], {"target": "example.com", "type": "backlinks", "status": status, "limit": 100})

    def test_waits_for_a_slow_answer(self):
        got = self.ask("volume", {"/keyword-data": LATER, f"/tasks/{TASK}": [LATER, Reply(200, {}, words(WORD))]}, keywords=("seo tools",))
        self.assertEqual((got.data[0]["volume"], len(self.sent)), (12100, 3))
        self.assertEqual(self.refused("volume", {"/keyword-data": LATER, f"/tasks/{TASK}": LATER}, keywords=("a",)), "down")

    def test_a_started_task_is_not_sent_again(self):
        for status in (429, 503):
            with self.assertRaises(ToolError) as caught:
                self.ask("volume", {"/keyword-data": LATER, f"/tasks/{TASK}": Reply(status, {}, {})}, keywords=("a",))
            self.assertIsNone(caught.exception.charged)

    def test_check_is_free(self):
        canned = Canned({"/tasks": {"success": True}})
        with mock.patch.object(base, "send", canned):
            self.assertIsNone(Semust(self.values).check())
        self.assertEqual((canned.sent[0]["method"], canned.sent[0]["url"]), ("GET", "https://data.semust.com/v1/tasks"))

    def test_costs(self):
        def cost(job, **ask):
            return Semust.cost(job, Ask(**ask))

        self.assertEqual((cost("volume", keywords=("a", "b")), cost("ideas", limit=10), cost("ideas", limit=100)), (0.02, 0.01, 0.03))
        self.assertEqual((cost("site_keywords", limit=100), cost("compare", limit=1000)), (0.0264, 0.1452))
        self.assertEqual((cost("backlinks", part="links", limit=100), cost("authority")), (0.03036, 0.02644))

    def test_errors(self):
        for status, said, why in ((401, "INVALID_CREDENTIALS", "key_refused"), (402, "INSUFFICIENT_CREDITS", "no_credit"),
                                  (403, "SERVICE_NOT_ENABLED", "not_in_plan"), (403, "IP_NOT_WHITELISTED", "account"),
                                  (400, "UNSUPPORTED_MARKET", "refused"), (429, "RATE_LIMIT_EXCEEDED", "too_many"),
                                  (503, "SERVICE_BUSY", "down")):
            answer = Reply(status, {}, {"error": "No", "code": said})
            self.assertEqual(self.refused("site_keywords", {"/domain-research": answer}, domain="a.example"), why)
