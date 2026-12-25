from django.test import SimpleTestCase

from datakeys.providers.base import Reply
from datakeys.providers.dataforseo import DataForSEO

from .case import ToolChecks


# from docs.dataforseo.com, 2026-12-24, cut short, some addresses and titles filled in
def body(result, cost, status=20000, task=20000):
    return {"version": "0.1.20241227", "status_code": status, "status_message": "Ok.", "time": "0.1845 sec.", "cost": cost,
            "tasks_count": 1, "tasks_error": 0, "tasks": [
                {"id": "03112200-1535-0607-0000-8ccb9470ba14", "status_code": task, "status_message": "Ok.", "cost": cost,
                 "result_count": 1, "path": ["v3"], "data": {}, "result": result}]}


SERP = body([{
    "keyword": "dataforseo serp api", "type": "organic", "se_domain": "google.com", "location_code": 2840, "language_code": "en",
    "check_url": "https://www.google.com/search?q=dataforseo%20serp%20api&hl=en&gl=US", "datetime": "2026-10-30 10:18:41 +00:00",
    "item_types": ["ai_overview", "organic", "people_also_ask", "related_searches"], "items_count": 5, "items": [
        {"type": "ai_overview", "rank_group": 1, "rank_absolute": 4},
        {"type": "organic", "rank_group": 1, "rank_absolute": 1, "domain": "dataforseo.com", "title": "Google SERP API",
         "url": "https://dataforseo.com/apis/serp-api"},
        {"type": "organic", "rank_group": 2, "rank_absolute": 2, "domain": "docs.dataforseo.com", "title": "SERP API",
         "url": "https://docs.dataforseo.com/v3/serp/overview/"},
        {"type": "people_also_ask", "rank_group": 1, "rank_absolute": 9},
        {"type": "organic", "rank_group": 8, "rank_absolute": 10, "domain": "solutionsreview.com",
         "title": "27 of the Best CRM Software Companies", "url": "https://solutionsreview.com/crm/best-crm-software/"}]}], 0.004)
INFO = {"last_updated_time": "2025-03-06 03:08:24 +00:00", "competition": 1, "competition_level": "HIGH", "cpc": 6.45,
        "search_volume": 1220000, "monthly_searches": [{"year": 2025, "month": 2, "search_volume": 1220000},
                                                       {"year": 2025, "month": 1, "search_volume": 1220000},
                                                       {"year": 2024, "month": 12, "search_volume": 1500000}]}
IPHONE = {"keyword": "iphone", "keyword_info": INFO, "keyword_properties": {"keyword_difficulty": 89},
          "serp_info": {"serp_item_types": ["organic", "people_also_ask", "top_stories", "knowledge_graph"]},
          "search_intent_info": {"main_intent": "informational"}}
VOLUME = body([{"items_count": 1, "items": [IPHONE]}], 0.0201)
IDEAS = body([{"seed_keyword": "phone", "total_count": 3488300, "items": [
    {"keyword": "phone", "keyword_info": {"search_volume": 368000, "cpc": 5.98, "competition": 1},
     "keyword_properties": {"keyword_difficulty": 83}, "search_intent_info": {"main_intent": "navigational"}}]}], 0.0101)
RANKED = body([{"target": "dataforseo.com", "total_count": 3696, "items": [
    {"keyword_data": {"keyword": "1000 keywords", "keyword_info": {"search_volume": 140, "cpc": None},
                      "keyword_properties": {"keyword_difficulty": 7}, "search_intent_info": {"main_intent": "commercial"}},
     "ranked_serp_element": {"serp_item": {
         "type": "organic", "rank_group": 1, "rank_absolute": 1, "domain": "dataforseo.com", "etv": 42.56,
         "url": "https://dataforseo.com/free-seo-stats/top-1000-keywords"}}}]}], 0.011)
GAP = body([{"target1": "mom.com", "target2": "quora.com", "total_count": 1, "items": [
    {"keyword_data": {"keyword": "math games", "keyword_info": {"search_volume": 5000000, "cpc": 0.12},
                      "keyword_properties": {"keyword_difficulty": 60}},
     "first_domain_serp_element": {"type": "organic", "rank_group": 64, "etv": 10500,
                                   "url": "https://mom.com/kids/cool-math-games-for-kids"}, "second_domain_serp_element": None}]}], 0.0101)
SUMMARY = body([{"target": "explodingtopics.com", "first_seen": "2020-01-18 11:50:58 +00:00", "rank": 371, "backlinks": 41245,
                 "broken_backlinks": 209, "broken_pages": 265, "referring_domains": 12372, "referring_main_domains": 11438,
                 "referring_pages": 38786}], 0.024036)
HISTORY = body([{"target": "ibm.com", "items_count": 2, "items": [
    {"date": "2020-08-31 00:00:00 +00:00", "rank": 598, "backlinks": 7960551, "new_backlinks": 528250, "lost_backlinks": 243962,
     "new_referring_domains": 3439, "lost_referring_domains": 860, "referring_domains": 191515},
    {"date": "2020-09-30 00:00:00 +00:00", "rank": 600, "backlinks": 8231030, "new_backlinks": 407125, "lost_backlinks": 155261,
     "new_referring_domains": 4555, "lost_referring_domains": 751, "referring_domains": 196837}]}], 0.0243)
DOMAINS = body([{"target": "backlinko.com", "total_count": 131, "items": [
    {"type": "backlinks_referring_domain", "domain": "menaccessories.net", "rank": 302, "backlinks": 9864,
     "first_seen": "2021-10-16 16:46:16 +00:00", "lost_date": None}]}], 0.02015)
LINKS = body([{"target": "forbes.com", "mode": "as_is", "total_count": 42671699, "items": [
    {"type": "backlink", "domain_from": "www.opencart.com", "url_from": "https://www.opencart.com/", "is_new": False, "is_lost": False,
     "url_to": "http://www.forbes.com/sites/brentgleeson/2014/09/05/3-steps-to-launch-your-first-ecommerce-website/", "rank": 862,
     "domain_from_rank": 716, "page_from_title": "OpenCart", "first_seen": "2019-01-21 18:17:01 +00:00",
     "last_seen": "2023-04-11 16:16:52 +00:00", "item_type": "image", "dofollow": True, "anchor": None, "alt": "Forbes",
     "url_to_status_code": 301, "url_to_redirect_target":
         "https://www.forbes.com/sites/brentgleeson/2014/09/05/3-steps-to-launch-your-first-ecommerce-website/"}]}], 0.02003)
ANCHORS = body([{"target": "forbes.com", "total_count": 83736, "items": [
    {"type": "backlinks_anchor", "anchor": "news", "rank": 277, "backlinks": 4186, "referring_domains": 835}]}], 0.02012)
USER = body([{"login": "name@example.com", "money": {"total": 100, "balance": 41.27}}], 0)


class DataForSeoTests(ToolChecks, SimpleTestCase):
    tool = DataForSEO
    values = {"login": "name@example.com", "password": "0123456789abcdef"}
    where = {"country": "US", "language": "en"}

    def sent_task(self):
        return self.sent[0]["data"][0]

    def test_positions(self):
        path = "/v3/serp/google/organic/live/advanced"
        got = self.ask("positions", {path: SERP}, keywords=("dataforseo serp api",), domain="solutionsreview.com", depth=20, **self.where)
        row = got.data[0]
        # place among normal results
        self.assertEqual((row["position"], row["checked"], row["live"], got.cost), (8, "2026-10-30", True, 0.004))
        self.assertEqual(row["features"], ["ai_overview", "people_also_ask", "related_searches"])
        self.assertEqual(len(row["results"]), 3)
        self.assertEqual(self.sent_task(), {"keyword": "dataforseo serp api", "device": "desktop", "depth": 20, "location_code": 2840,
                                            "language_code": "en"})
        self.assertEqual(self.sent[0]["auth"], ("name@example.com", "0123456789abcdef"))
        self.assertNotIn("0123456789abcdef", str({k: v for k, v in self.sent[0].items() if k != "auth"}))

    def test_nothing_found_is_not_an_error(self):
        got = self.ask("positions", {"advanced": body(None, 0.002, task=40102)}, keywords=("zzz",), domain="a.example", **self.where)
        self.assertEqual((got.data[0]["position"], got.data[0]["results"]), (None, []))

    def test_volume(self):
        got = self.ask("volume", {"/keyword_overview/live": VOLUME}, keywords=("iphone",), **self.where)
        row = got.data[0]
        self.assertEqual((row["volume"], row["cpc"], row["difficulty"], row["competition"], row["intent"], got.cost),
                         (1220000, 6.45, 89, 1, ["informational"], 0.0201))
        self.assertEqual(row["history"][0], {"month": "2024-12", "volume": 1500000})
        self.assertEqual(row["trend"], [100, 81, 81])
        self.assertEqual(row["features"], ["people_also_ask", "top_stories", "knowledge_panel"])

    def test_ideas_and_questions(self):
        got = self.ask("ideas", {"/keyword_suggestions/live": IDEAS}, keyword="phone", limit=50, **self.where)
        self.assertEqual((got.data["total"], got.data["rows"][0]["volume"]), (3488300, 368000))
        self.assertNotIn("filters", self.sent_task())
        self.ask("ideas", {"/keyword_suggestions/live": IDEAS}, keyword="phone", kind="questions", limit=50, **self.where)
        self.assertRegex(self.sent_task()["filters"][0][2], r"^\^\(what\|why\|how")
        self.assertEqual(self.refused("ideas", {}, keyword="phone", kind="questions", country="JP", language="ja"), "refused")

    def test_site_keywords(self):
        got = self.ask("site_keywords", {"/ranked_keywords/live": RANKED}, domain="dataforseo.com", **self.where)
        row = got.data["rows"][0]
        self.assertEqual((row["keyword"], row["position"], row["traffic"], row["cpc"], got.data["total"]), ("1000 keywords", 1, 43, None, 3696))

    def test_compare_asks_for_their_words(self):
        got = self.ask("compare", {"/domain_intersection/live": GAP}, domain="quora.com", rival="mom.com", **self.where)
        sent = self.sent_task()
        self.assertEqual((sent["target1"], sent["target2"], sent["intersections"]), ("mom.com", "quora.com", False))
        self.assertEqual((got.data["rows"][0]["position"], got.data["rows"][0]["ours"]), (64, None))

    def test_backlinks(self):
        def part(name, path, answer):
            return self.ask("backlinks", {path: answer}, domain="a.example", part=name, limit=100).data

        totals = part("summary", "/summary/live", SUMMARY)["totals"]
        self.assertEqual((totals["links"], totals["domains"], totals["broken"], totals["follow"]), (41245, 12372, 209, None))
        trend = part("trend", "/history/live", HISTORY)["trend"]
        self.assertEqual((trend[1]["date"], trend[1]["links"], trend[1]["lost_domains"]), ("2020-09-30", 8231030, 751))
        self.assertEqual(part("domains", "/referring_domains/live", DOMAINS)["domains"][0]["links"], 9864)
        link = part("links", "/backlinks/backlinks/live", LINKS)["links"][0]
        self.assertEqual((link["anchor"], link["image"], link["status"], link["score"], link["last_seen"]),
                         ("Forbes", True, 301, 716, "2023-04-11"))
        for name, asked in (("new", ("filters", ["is_new", "=", True])), ("broken", ("filters", ["is_broken", "=", True])),
                            ("lost", ("backlinks_status_type", "lost"))):
            part(name, "/backlinks/backlinks/live", LINKS)
            self.assertEqual(self.sent_task()[asked[0]], asked[1])
        self.assertEqual(part("anchors", "/anchors/live", ANCHORS)["anchors"], [{"anchor": "news", "links": 4186, "domains": 835}])

    def test_score_and_balance(self):
        self.assertEqual(self.ask("authority", {"/summary/live": SUMMARY}, domain="a.example").data["name"], "DataForSEO Rank")
        got = self.ask("balance", {"/v3/appendix/user_data": USER})
        self.assertEqual((got.data["left"], got.data["total"], self.sent[0]["method"]), (41.27, 100, "GET"))

    def test_errors(self):
        for status, code in ((40100, "key_refused"), (40104, "account"), (40200, "no_credit"), (40202, "too_many"),
                             (40204, "not_in_plan"), (40501, "refused"), (50000, "down")):
            for reply in (body(None, 0, status=status), body(None, 0, task=status), Reply(500, {}, body(None, 0, status=status))):
                self.assertEqual(self.refused("volume", {"/live": reply}, keywords=("a",), **self.where), code, status)
        self.assertEqual(self.refused("volume", {"/live": Reply(401, {}, body(None, 0, status=40100))}, keywords=("a",), **self.where),
                         "key_refused")

    def test_cost(self):
        from datakeys.providers.base import Ask
        for depth, price in ((10, 0.004), (20, 0.006), (100, 0.022)):
            self.assertAlmostEqual(self.tool.cost("positions", Ask(depth=depth)), price)
        self.assertAlmostEqual(self.tool.cost("backlinks", Ask(part="summary")), 0.024036)
        self.assertAlmostEqual(self.tool.cost("volume", Ask(keywords=("a",) * 700)), 0.096)
