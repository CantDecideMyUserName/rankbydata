from django.test import SimpleTestCase

from datakeys.providers.base import Reply
from datakeys.providers.domdetailer import DomDetailer

from .case import ToolChecks

# answers copied from domdetailer.com/openapi.yaml, 2026-12-25
FOUND = {"domain": "domdetailer.com", "metrics": {
    "page_count": 364, "links_in": 504, "links_out": 2114, "backlinks_follow": 469, "backlinks_nofollow": 35, "nofollow_ratio": 6.9,
    "ref_domains": 215, "links_from_gov": 0, "links_from_edu": 0}, "backlinks": [
        {"anchor": "Domdetailer.com", "title": "Domdetailer.com", "nf": 1, "source": "https://bestfew.com/elementor-test/",
         "target": "https://domdetailer.com/"},
        {"anchor": "DomDetailer Homepage", "title": "https://domdetailer.com/", "nf": 0,
         "source": "https://docu.gsa-online.de/proxy_scraper/url_metrics", "target": "https://domdetailer.com/"}]}


class DomDetailerTests(ToolChecks, SimpleTestCase):
    tool = DomDetailer
    values = {"key": "0123456789abcdef"}

    def part(self, name, limit=100):
        got = self.ask("backlinks", {"/getBacklinks.php": FOUND}, domain="domdetailer.com", part=name, limit=limit)
        sent = self.sent[0]
        self.assertEqual((sent["headers"]["apikey"], sent["params"]["domain"], got.cost), ("0123456789abcdef", "domdetailer.com", 1))
        self.assertNotIn("0123456789abcdef", str(sent["params"]) + sent["url"])
        return got.data

    def test_totals(self):
        totals = self.part("summary")["totals"]
        self.assertEqual((totals["links"], totals["domains"], totals["follow"], totals["nofollow"], totals["score"]),
                         (504, 215, 469, 35, None))

    def test_lists(self):
        got = self.part("links")
        self.assertEqual((got["total"], [r["follow"] for r in got["links"]], got["links"][1]["anchor"]),
                         (504, [False, True], "DomDetailer Homepage"))
        self.assertNotIn("onePerDomain", self.sent[0]["params"])
        self.assertEqual(len(self.part("links", limit=1)["links"]), 1)
        got = self.part("domains")
        self.assertEqual((got["total"], [r["domain"] for r in got["domains"]]), (215, ["bestfew.com", "docu.gsa-online.de"]))
        self.assertEqual(self.sent[0]["params"]["onePerDomain"], 1)

    def test_balance(self):
        self.assertEqual(self.ask("balance", {"/checkBalance.php": ["UnitsLeft", 92921]}).data["left"], 92921)
        self.assertEqual(self.sent[0]["params"], {"app": "RankByData"})

    def test_errors(self):
        for status, said, why in ((400, "missing_parameter", "refused"), (401, "invalid_api_key", "key_refused"),
                                  (402, "not_enough_credits", "no_credit"), (404, "account_not_found", "key_refused"),
                                  (429, "rate_limited", "too_many"), (502, "upstream_error", "down")):
            answer = Reply(status, {}, {"error": said, "message": "No"})
            self.assertEqual(self.refused("balance", {"/checkBalance.php": answer}), why)
