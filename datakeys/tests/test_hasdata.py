from django.test import SimpleTestCase

from datakeys.providers.base import Ask, Reply
from datakeys.providers.hasdata import HasData

from .case import ToolChecks


# from docs.hasdata.com, 2026-12-24, cut short
def page(rows, links="completed", **more):
    return {"requestMetadata": {"id": "59208867-8c59-46d7-a883-5c2700b0e0df", "status": "ok", "linkResolutionStatus": links},
            "organicResults": rows, **more}


WIKI = {"position": 1, "title": "Coffee", "link": "https://en.wikipedia.org/wiki/Coffee",
        "displayedLink": "https://en.wikipedia.org \u203a wiki \u203a Coffee", "source": "Wikipedia",
        "sitelinks": {"inline": [{"title": "Coffee bean", "link": "https://en.wikipedia.org/wiki/Coffee_bean"}]}}
REDDIT = {"position": 2, "title": "Coffee roasters or shops", "link": "https://www.google.com/goto?url=CAES",
          "displayedLink": "30+ comments  \u00b7  1 year ago", "source": "Reddit"}
KNOWN = {**REDDIT, "link": "https://www.reddit.com/r/austinfood/comments/18mb2bn/coffee_roasters/"}
SEARCH, LATER = "/scrape/google/serp", "/search/archive"
WORD = {"keywords": ("coffee",), "domain": "reddit.com"}


class HasDataTests(ToolChecks, SimpleTestCase):
    tool = HasData
    values = {"key": "0f8fad5b-d9cb-469f-a165-70867728950e"}

    def test_positions(self):
        first = page([WIKI], relatedQuestions=[{"question": "Where does coffee originate?"}], topStories=[],
                     answerBox={"type": "organicResult", "title": "Coffee"})
        answer = self.ask("positions", {SEARCH: [Reply(200, {}, first), Reply(200, {}, page([KNOWN]))]},
                          country="GB", device="mobile", depth=20, **WORD)
        row = answer.data[0]
        self.assertEqual((row["position"], row["url"], row["depth"], answer.cost), (2, KNOWN["link"], 20, 20))
        self.assertEqual(row["features"], ["people_also_ask", "featured_snippet", "sitelinks"])
        self.assertEqual(self.sent[1]["params"], {"q": "coffee", "gl": "gb", "hl": "en", "deviceType": "mobile", "start": 10})
        self.assertEqual(self.sent[0]["headers"]["x-api-key"], self.values["key"])

    def test_waits_for_hidden_links(self):
        answer = self.ask("positions", {SEARCH: page([WIKI, REDDIT], "inProgress"), LATER: [
            Reply(404), Reply(200, {}, page([WIKI, REDDIT], "inProgress")), Reply(200, {}, page([WIKI, KNOWN]))]}, **WORD)
        self.assertEqual((answer.data[0]["position"], answer.data[0]["url"], answer.cost, len(self.sent)), (2, KNOWN["link"], 10, 4))
        self.assertEqual(self.sent[1]["params"], {"requestId": "59208867-8c59-46d7-a883-5c2700b0e0df"})

    def test_cost(self):
        self.assertEqual([HasData.cost("positions", Ask(depth=d)) for d in (10, 50, 100)], [10, 50, 100])

    def test_balance(self):
        got = {"status": "ok", "data": {"totalCredits": 10000000, "availableCredits": 5473702, "concurrentRequests": 0}}
        self.assertEqual(self.ask("balance", {"/user/me/usage": got}).data, {"left": 5473702, "total": 10000000, "resets": ""})

    def test_errors(self):
        for status, code in ((400, "down"), (401, "key_refused"), (403, "no_credit"), (422, "refused"), (429, "too_many"), (504, "down")):
            self.assertEqual(self.refused("positions", {SEARCH: Reply(status)}, **WORD), code)
