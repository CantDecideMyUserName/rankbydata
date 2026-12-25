from django.test import SimpleTestCase

from datakeys.providers.base import Ask, Reply
from datakeys.providers.serpapi import SerpApi

from .case import ToolChecks


# from serpapi.com/search-api, 2026-12-24, cut short, addresses filled in
def page(*links, **more):
    return {"search_metadata": {"id": "61afb3ace7d08a685b3ddae5", "status": "Success", "created_at": "2021-12-07 19:19:08 UTC"},
            "search_parameters": {"engine": "google", "q": "Coffee", "device": "desktop"},
            "organic_results": [{"position": i, "title": f"Title {i}", "link": link, "displayed_link": shown}
                                for i, (link, shown) in enumerate(links, 1)], **more}


GOTO = "https://www.google.com/goto?url=CAESFQHxCmVd"
FIRST = page(("https://en.wikipedia.org/wiki/Coffee", "https://en.wikipedia.org \u203a wiki \u203a Coffee"),
             (GOTO, "https://www.coffeebean.com \u203a shop"),
             related_questions=[{"question": "What are 5 types of coffee?"}], local_results={"places": [{"position": 1}]},
             answer_box={"type": "organic_result", "title": "Coffee"}, top_stories=[], related_searches=[{"query": "Coffee near me"}])
SECOND = page(("https://www.mine.example/coffee", "https://www.mine.example \u203a coffee"))
NOTHING = {"search_metadata": {"status": "Success", "created_at": "2021-12-07 19:19:08 UTC"},
           "search_information": {"organic_results_state": "Fully empty"},
           "error": "Google hasn't returned any results for this query."}
ACCOUNT = {"account_id": "5ac54d6adefb2f1dba1663f5", "api_key": "SECRET_API_KEY", "plan_id": "bigdata", "searches_per_month": 30000,
           "plan_searches_left": 5958, "extra_credits": 0, "total_searches_left": 5958, "plan_renewal_date": "2026-09-11"}
WORD = {"keywords": ("coffee",), "domain": "mine.example"}


class SerpApiTests(ToolChecks, SimpleTestCase):
    tool = SerpApi
    values = {"key": "a1b2c3" * 10}

    def test_positions(self):
        answer = self.ask("positions", {"/search": [Reply(200, {}, FIRST), Reply(200, {}, SECOND)]},
                          country="GB", language="he", device="mobile", depth=20, **WORD)
        row = answer.data[0]
        self.assertEqual((row["position"], row["url"], row["depth"], row["checked"], row["live"], answer.cost),
                         (3, "https://www.mine.example/coffee", 20, "2021-12-07", True, 2))
        self.assertEqual(row["results"][1], {"position": 2, "domain": "coffeebean.com", "url": "", "title": "Title 2"})
        self.assertEqual(row["features"], ["people_also_ask", "local_pack", "related_searches", "featured_snippet"])
        asked = [c["params"] for c in self.sent]
        self.assertEqual([p["start"] for p in asked], [0, 10])
        self.assertEqual({k: asked[0][k] for k in ("engine", "q", "gl", "hl", "device")},
                         {"engine": "google", "q": "coffee", "gl": "gb", "hl": "iw", "device": "mobile"})

    def test_stops_where_google_stops(self):
        answer = self.ask("positions", {"/search": [Reply(200, {}, FIRST), Reply(200, {}, NOTHING)]}, depth=100, **WORD)
        row = answer.data[0]
        self.assertEqual((row["position"], row["depth"], answer.cost, len(self.sent)), (None, 10, 2, 2))
        row = self.ask("positions", {"/search": NOTHING}, **WORD).data[0]
        self.assertEqual((row["position"], row["results"], row["depth"]), (None, [], 10))

    def test_keeps_pages_already_paid(self):
        answer = self.ask("positions", {"/search": [Reply(200, {}, SECOND), Reply(503)]}, depth=50, **WORD)
        self.assertEqual((answer.data[0]["position"], answer.data[0]["depth"], answer.cost), (1, 10, 1))

    def test_hidden_addresses_are_not_called_missing(self):
        hidden = page((GOTO, "20+ comments"), (GOTO, "4 years ago"), ("https://a.example/", "https://a.example"))
        self.assertEqual(self.refused("positions", {"/search": hidden}, **WORD), "failed")
        self.assertEqual(self.ask("positions", {"/search": hidden}, keywords=("coffee",), domain="a.example").data[0]["position"], 3)

    def test_cost(self):
        self.assertEqual([SerpApi.cost("positions", Ask(depth=d)) for d in (10, 20, 50, 100)], [1, 2, 5, 10])

    def test_balance(self):
        self.assertEqual(self.ask("balance", {"/account": ACCOUNT}).data, {"left": 5958, "total": 30000, "resets": "2026-09-11"})

    def test_errors(self):
        for reply, code in ((Reply(401, {}, {"error": "Invalid API key."}), "key_refused"),
                            (Reply(429, {}, {"error": "Your account has run out of searches."}), "no_credit"),
                            (Reply(429, {}, {"error": "You are exceeding your hourly limit."}), "too_many"),
                            (Reply(400, {}, {"error": "Missing query `q` parameter."}), "refused"),
                            (Reply(403), "account"), (Reply(503), "down")):
            self.assertEqual(self.refused("positions", {"/search": reply}, **WORD), code)
