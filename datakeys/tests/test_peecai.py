from datetime import date, timedelta

from django.test import SimpleTestCase

from datakeys.providers.base import Reply
from datakeys.providers.peecai import PeecAi

from .case import ToolChecks

# shapes from https://api.peec.ai/customer/v1/openapi/json, read 2027-01-01
BRANDS = {"data": [
    {"id": "kw_915e742b-396d-4a86-ad57-8bc84e8c2232", "name": "Roasted Beans", "domains": ["roasted.example"],
     "aliases": ["Roasted"], "regex": None, "is_own": True, "color": "#3b82f6", "source": "manual"},
    {"id": "kw_22222222-396d-4a86-ad57-8bc84e8c2232", "name": "Rival Roasters", "domains": ["rival.example"],
     "aliases": [], "regex": None, "is_own": False, "color": "#ef4444", "source": "onboarding"}],
    "total_count": 2, "totalCount": 2}
REPORT = {"data": [
    {"brand": {"id": "kw_915e742b-396d-4a86-ad57-8bc84e8c2232", "name": "Roasted Beans"},
     "prompt": {"id": "pr_93f790de-5b7a-45ee-b782-61103c81f20d"},
     "share_of_voice": 1, "mention_count": 42, "visibility": 0.5, "visibility_count": 5, "visibility_total": 10,
     "win_rate": 0.4, "win_count": 2, "sentiment": 50, "sentiment_sum": 500, "sentiment_count": 10,
     "position": 1.5, "position_sum": 15, "position_count": 10},
    {"brand": {"id": "kw_915e742b-396d-4a86-ad57-8bc84e8c2232", "name": "Roasted Beans"},
     "prompt": {"id": "pr_22222222-5b7a-45ee-b782-61103c81f20d"},
     "mention_count": 3, "visibility": 0.08, "visibility_count": 1, "visibility_total": 12,
     "sentiment": 20, "position": 4}]}
PROMPTS = {"data": [
    {"id": "pr_93f790de-5b7a-45ee-b782-61103c81f20d", "messages": [{"content": "best cold brew coffee maker"}],
     "tags": [], "topic": None},
    {"id": "pr_22222222-5b7a-45ee-b782-61103c81f20d", "messages": [{"content": "cold brew vs iced coffee"}],
     "tags": [{"id": "tg_23abec5b-100a-4261-9ee7-1effe68f0149"}], "topic": None}]}
ANSWERS = {"/brands": BRANDS, "/reports/brands": REPORT, "/prompts": PROMPTS}


class PeecAiTests(ToolChecks, SimpleTestCase):
    tool = PeecAi
    values = {"key": "peec_0123456789abcdef", "project": "or_f45b94ba-5e35-4982-93ed-285e72ee14eb"}

    def test_prompts(self):
        got = self.ask("prompts", ANSWERS, limit=100)
        self.assertEqual(got.data["rows"], [
            {"prompt": "best cold brew coffee maker", "mentions": 42, "visibility": 0.5, "position": 1.5, "sentiment": 50},
            {"prompt": "cold brew vs iced coffee", "mentions": 3, "visibility": 0.08, "position": 4.0, "sentiment": 20}])
        # Peec never says what a call used, so the estimate stands
        self.assertEqual((got.data["total"], got.cost), (2, None))

    def test_only_my_own_brand_is_counted(self):
        self.ask("prompts", ANSWERS, limit=100)
        asked, report, wording = self.sent
        self.assertEqual((asked["method"], asked["params"]["project_id"]), ("GET", self.values["project"]))
        self.assertEqual(asked["headers"]["X-API-Key"], self.values["key"])
        self.assertEqual(report["data"]["filters"], [
            {"field": "brand_id", "operator": "in", "values": ["kw_915e742b-396d-4a86-ad57-8bc84e8c2232"]}])
        self.assertEqual((report["method"], report["data"]["dimensions"]), ("POST", ["prompt_id"]))
        self.assertEqual(wording["params"], {"project_id": self.values["project"], "limit": 100})

    def test_the_window_is_the_last_28_days(self):
        self.ask("prompts", ANSWERS, limit=100)
        end = date.today()
        self.assertEqual((self.sent[1]["data"]["start_date"], self.sent[1]["data"]["end_date"]),
                         ((end - timedelta(days=27)).isoformat(), end.isoformat()))

    def test_a_prompt_with_no_wording_is_dropped(self):
        answers = {**ANSWERS, "/prompts": {"data": [{"id": "pr_93f790de-5b7a-45ee-b782-61103c81f20d", "messages": []}]}}
        got = self.ask("prompts", answers, limit=100)
        self.assertEqual((got.data["rows"], got.data["total"]), ([], 2))

    def test_no_brand_of_mine_in_the_project(self):
        theirs = {"data": [r for r in BRANDS["data"] if not r["is_own"]], "total_count": 1, "totalCount": 1}
        self.assertEqual(self.refused("prompts", {**ANSWERS, "/brands": theirs}, limit=100), "account")

    def test_balance_is_a_free_key_check(self):
        got = self.ask("balance", {"/projects": {"data": []}})
        self.assertEqual((got.data, got.cost), ({"left": None, "total": None, "resets": ""}, 0))
        self.assertEqual(self.sent[0]["params"], {"limit": 1})

    def test_errors(self):
        for status, said, why in ((400, "project_id is required when using a company api key", "account"),
                                  (400, "limit must be a number", "refused"), (401, "Unauthorized", "key_refused"),
                                  (403, "Not on your plan", "not_in_plan"), (429, "Too Many Requests", "too_many"),
                                  (500, "Server error", "down")):
            answers = {**ANSWERS, "/brands": Reply(status, {}, {"message": said})}
            self.assertEqual(self.refused("prompts", answers, limit=100), why)
