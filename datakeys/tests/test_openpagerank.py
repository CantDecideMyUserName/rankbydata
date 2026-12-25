from django.test import SimpleTestCase

from datakeys.providers.base import Reply
from datakeys.providers.openpagerank import OpenPageRank

from .case import ToolChecks

# answers copied from keywordseverywhere.com/openpagerank/docs, 2026-12-24
SCORE = {"as_of": "2026-06-01", "count": 1, "invalid": [], "results": [
    {"domain": "github.com", "found": True, "open_page_rank": 9.67, "rank": 30, "referring_domains": 282833}]}
HOST = {"results": [{"domain": "github.com", "found": True, "open_page_rank": 9.5, "rank": 30, "referring_domains": 282833,
                     "hosts": [{"host": "pages.github.com", "found": True, "open_page_rank": 9.15, "rank": 1954}]}]}
USAGE = {"tier": "free", "monthly_domain_limit": 30000, "domains_used": 1234, "domains_remaining": 28766,
         "resets_at": "2026-07-01T00:00:00+00:00", "requests_per_minute": 60}


def error(status, kind):
    return Reply(status, {}, {"error": {"type": kind, "message": "Something about the key"}})


class OpenPageRankTests(ToolChecks, SimpleTestCase):
    tool = OpenPageRank
    values = {"key": "opr_live_0123abcd"}

    def test_score(self):
        got = self.ask("authority", {"/v1/domains/bulk": SCORE}, domain="github.com").data
        self.assertEqual((got["score"], got["max"], got["name"], got["rank"]), (9.67, 10, "Open Page Rank", 30))
        self.assertEqual(self.sent[0]["data"], {"domains": ["github.com"], "include_history": False})
        self.assertEqual(self.sent[0]["headers"]["Authorization"], "Bearer opr_live_0123abcd")

    def test_a_subdomain_has_its_own_score(self):
        got = self.ask("authority", {"/v1/domains/bulk": HOST}, domain="pages.github.com").data
        self.assertEqual((got["score"], got["rank"]), (9.15, 1954))

    def test_an_unknown_domain_has_no_score(self):
        for results in ([], [{"domain": "a.example", "found": False, "open_page_rank": None}]):
            got = self.ask("authority", {"/v1/domains/bulk": {"results": results}}, domain="a.example").data
            self.assertEqual((got["score"], got["rank"]), (None, None))

    def test_balance(self):
        got = self.ask("balance", {"/v1/usage": USAGE})
        self.assertEqual(got.data, {"left": 28766, "total": 30000, "resets": "2026-07-01"})

    def test_errors(self):
        for reply, code in ((error(401, "authentication_error"), "key_refused"), (error(403, "address_error"), "account"),
                            (error(429, "quota_error"), "no_credit"), (error(429, "rate_limit_error"), "too_many"),
                            (error(400, "invalid_request_error"), "refused"), (Reply(503), "down")):
            self.assertEqual(self.refused("authority", {"/v1/domains/bulk": reply}, domain="a.example"), code)
