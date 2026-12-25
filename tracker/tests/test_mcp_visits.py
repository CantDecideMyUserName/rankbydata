import json
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase

from bots import engine, report
from bots.models import CLOUDFLARE, FAKE, REAL, BotCloudflare
from datakeys import jobs, live
from datakeys.fake import Fake
from datakeys.models import DataJob, LivePosition, LiveSetting
from datakeys.providers.base import Terms
from datakeys.tests.case import WithFake
from measure import answers
from measure.askers import Reply
from measure.models import Answer, AnswerPrompt, AnswerSite
from measure.tests.test_answers import AnswerMixin
from tracker.mcp import auth, tools, tools_visits
from tracker.models import BingConnection, Keyword, Site

SHOP, THEIRS = "shop.example", "theirs.example"
READS = {"get_ai_answers": {}, "get_ai_answer": {"question_id": 1}, "get_ai_bot_visits": {}, "get_live_positions": {},
         "get_live_position": {"id": 1}}
CHANGES = {"add_ai_questions": {"questions": ["Which shop is best?"]}, "delete_ai_question": {"question_id": 1},
           "run_ai_questions": {}, "update_ai_answers_settings": {"on": False}, "start_position_check": {},
           "update_position_settings": {"every": "daily"}}


class ToolCase(AnswerMixin, TestCase):
    def setUp(self):
        super().setUp()
        other = User.objects.create_user("other")
        self.other = Site.objects.create(name="Theirs", domain=THEIRS,
                                         bing_conn=BingConnection.objects.create(owner=other, secret="x"))
        self.raw = self.make("change")

    def make(self, level, user=None, sites=()):
        return auth.new_key(user or self.me, "k", level=level, sites=sites)[1]

    def tool(self, name, /, raw=None, **args):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": name, "arguments": {"domain": SHOP, **args}}}
        r = Client().post("/mcp/", json.dumps(body), content_type="application/json",
                          HTTP_AUTHORIZATION=f"Bearer {raw or self.raw}").json()
        self.assertIn("result", r, r)
        return r["result"]

    def ok(self, name, /, **args):
        r = self.tool(name, **args)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        return r["structuredContent"]

    def err(self, name, /, **args):
        r = self.tool(name, **args)
        self.assertTrue(r["isError"], r)
        return r["content"][0]["text"]

    def would(self, name, /, **args):
        r = self.ok(name, **args)
        self.assertTrue(r.get("needs_confirm"), r)
        return r["would"]

    # what the dashboard says to this
    def screen(self, method, path, data=None):
        r = self.send(method, f"/api/s/{SHOP}/{path}", data)
        self.assertGreaterEqual(r.status_code, 400, r.content)
        return r.json()["error"]["message"]


class AccessTests(ToolCase):
    def test_all_are_covered_here(self):
        self.assertEqual({n for n, t in tools_visits.TOOLS.items() if t["level"] == "read"}, set(READS))
        self.assertEqual({n for n, t in tools_visits.TOOLS.items() if t["level"] == "change"}, set(CHANGES))

    def test_someone_elses_site(self):
        for name, args in {**READS, **CHANGES}.items():
            for more in ({}, {"confirm": True}) if tools.TOOLS[name]["confirm"] else ({},):
                self.assertIn(f"Site not found: {THEIRS}", self.err(name, **{**args, **more, "domain": THEIRS}), name)

    def test_a_key_for_other_sites(self):
        second = Site.objects.create(name="Two", domain="two.example", bing_conn=self.conn)
        raw = self.make("change", sites=[second])
        for name, args in {**READS, **CHANGES}.items():
            self.assertIn("Site not found", self.err(name, raw=raw, **args), name)
        self.assertEqual(self.ok("get_ai_answers", raw=raw, domain="two.example")["domain"], "two.example")

    def test_a_read_key_cannot_change(self):
        raw = self.make("read")
        for name, args in CHANGES.items():
            self.assertEqual(self.err(name, raw=raw, **args, **({"confirm": True} if tools.TOOLS[name]["confirm"] else {})),
                             tools.READ_ONLY, name)
        self.assertFalse(AnswerPrompt.objects.exists() or AnswerSite.objects.exists() or LiveSetting.objects.exists())

    def test_what_spends_asks_first(self):
        self.assertEqual({n for n in CHANGES if tools.TOOLS[n]["confirm"]}, set(CHANGES) - {"delete_ai_question"})


class AnswerTests(ToolCase):
    def test_the_summary_and_one_answer(self):
        self.on(country="GB")
        answers.check(self.site)
        r = self.ok("get_ai_answers", by_date=True)
        self.assertEqual((r["totals"]["asked"], r["totals"]["named"], r["totals"]["place"]), (1, 1, 2.0))
        self.assertEqual([p["url"] for p in r["own_pages"]], ["https://shop.example/a"])
        self.assertEqual([s["host"] for s in r["other_sites"]], ["foo.com"])
        s = r["settings"]
        self.assertEqual((s["on"], s["used_this_month"], s["limit"], s["can_change_settings"]), (True, 1, 100, True))
        self.assertEqual([a["id"] for a in s["assistants"] if a["on"]], ["perplexity"])
        self.assertEqual([d["assistants"]["perplexity"]["asked"] for d in r["by_date"]], [1])
        text = json.dumps(r)
        self.assertNotIn("4321", text)
        self.assertNotIn("hint", text)
        q = r["questions"][0]
        self.assertEqual((q["question"], q["latest"][0]["assistant"]), ("Which shop is best?", "perplexity"))
        one = self.ok("get_ai_answer", question_id=q["question_id"])
        self.assertEqual((one["answer"]["answer_id"], one["answer"]["text"][:6], one["earlier_answers"]),
                         (q["latest"][0]["answer_id"], "1. Foo", []))
        self.assertEqual(self.err("get_ai_answer", question_id=999), "There is no such question.")

    def test_an_earlier_answer(self):
        self.on()
        answers.check(self.site)
        self.age(days=8)
        old = Answer.objects.get()
        self.replies["perplexity"] = Reply("Nothing here", "m", [], True)
        answers.check(self.site)
        r = self.ok("get_ai_answer", question_id=old.prompt_id)
        self.assertEqual((r["answer"]["text"], [e["answer_id"] for e in r["earlier_answers"]]), ("Nothing here", [old.pk]))
        self.assertEqual(self.ok("get_ai_answer", question_id=old.prompt_id, answer_id=old.pk)["answer"]["text"][:6], "1. Foo")

    def test_the_other_reports(self):
        self.on()
        answers.check(self.site)
        Answer.objects.update(tone="good", tone_text="Shop is quick.")
        r = self.ok("get_ai_answers", report="tone", tone="good")
        self.assertEqual((r["total"], r["sentences"][0]["sentence"]), (1, "Shop is quick."))
        self.assertEqual(self.ok("get_ai_answers", report="tone", tone="bad")["total"], 0)
        self.assertIn("Send host", self.err("get_ai_answers", report="source"))
        r = self.ok("get_ai_answers", report="source", host="foo.com")
        self.assertEqual((r["pages"][0]["url"], r["questions"][0]["assistants"]), ("https://foo.com/x", ["perplexity"]))
        self.query("how to clean a red shoe", 20, self.history(120), 0, 90)
        r = self.ok("get_ai_answers", report="suggestions")
        self.assertEqual([s["text"] for s in r["suggestions"]], ["How to clean a red shoe?"])

    def test_adding_asks_first_when_it_will_be_paid(self):
        # off: nothing is spent
        self.assertEqual(self.ok("add_ai_questions", questions=["Which shop is best?"]), {"added": 1})
        self.on(prompts=())
        text = self.would("add_ai_questions", questions=["Which shop is best?", "Who sells red shoes?"])
        self.assertIn("Add 1 question. Perplexity will be asked every week on your AI keys", text)
        self.assertIn("about 9 calls a month, with a limit of 100", text)
        self.assertEqual(AnswerPrompt.objects.count(), 1)
        self.assertEqual(self.ok("add_ai_questions", questions=["Who sells red shoes?"], confirm=True), {"added": 1})
        for bad in ([], ["x"], [f"Question number {n}?" for n in range(60)]):
            self.assertEqual(self.err("add_ai_questions", questions=bad), self.screen("post", "ai-answers/questions/", {"texts": bad}))

    def test_delete(self):
        self.on()
        answers.check(self.site)
        pk = AnswerPrompt.objects.get().pk
        self.assertEqual(self.ok("delete_ai_question", question_id=pk), {"deleted": True})
        self.assertFalse(Answer.objects.exists())
        self.assertEqual(self.err("delete_ai_question", question_id=pk), "There is no such question.")

    def test_ask_now(self):
        self.assertEqual(self.err("run_ai_questions"), self.screen("post", "ai-answers/ask/"))
        self.on(("claude", "perplexity"), prompts=("One question?", "Two questions?"), tone=True)
        text = self.would("run_ai_questions")
        self.assertIn("Ask 2 questions to Claude and Perplexity. That takes about 4 calls on your AI keys. 0 of 100 calls", text)
        self.assertIn("read the tone", text)
        self.assertEqual(self.spawned, [])
        r = self.ok("run_ai_questions", confirm=True)
        self.assertEqual((r["started"], r["calls"]), (True, 4))
        self.assertEqual(self.spawned, [["ask_ai_answers", "--site", SHOP, "--now"]])
        pk = AnswerPrompt.objects.first().pk
        self.assertIn("Ask 1 question to", self.would("run_ai_questions", question_id=pk))
        with mock.patch("measure.answers.busy", return_value=True):
            self.assertFalse(self.ok("run_ai_questions")["started"])
        # only what is left this month
        AnswerSite.objects.update(limit=3)
        self.assertIn("about 3 calls", self.would("run_ai_questions"))
        AnswerSite.objects.update(month=answers.month(), used=3)
        self.assertEqual(self.err("run_ai_questions"), "This month's limit is used up.")

    def test_asking_is_limited_like_on_screen(self):
        self.on()
        said = [self.tool("run_ai_questions", confirm=True) for _ in range(13)]
        self.assertEqual([r["isError"] for r in said], [False] * 12 + [True])

    def test_settings(self):
        self.key("perplexity")
        self.assertEqual(self.err("update_ai_answers_settings"), "Send something to change.")
        self.assertEqual(self.err("update_ai_answers_settings", on=True), "Pick an assistant first.")
        new = {"on": True, "assistants": ["perplexity"], "every": "day", "limit": 40}
        self.assertEqual(self.err("update_ai_answers_settings", **new), "Add a question first.")
        AnswerPrompt.objects.create(site=self.site, text="Which shop is best?")
        text = self.would("update_ai_answers_settings", **new)
        self.assertIn("Ask 1 question to Perplexity every day. That takes about 31 calls a month on your AI keys, with a "
                      "limit of 40.", text)
        self.assertIn("starts at once", text)
        self.assertEqual((AnswerSite.objects.count(), self.spawned), (0, []))
        s = self.ok("update_ai_answers_settings", **new, confirm=True)["settings"]
        self.assertEqual((s["on"], s["every_days"], s["limit"]), (True, 1, 40))
        self.assertEqual(self.spawned, [["ask_ai_answers", "--site", SHOP, "--now"]])
        # names cost nothing, a limit can
        self.assertEqual(self.ok("update_ai_answers_settings", names=["Shop"])["settings"]["names"], ["Shop"])
        self.assertIn("limit of 90", self.would("update_ai_answers_settings", limit=90))
        self.assertIn("1 to 10,000", self.err("update_ai_answers_settings", limit=99999))
        self.assertFalse(self.ok("update_ai_answers_settings", on=False)["settings"]["on"])


class TeamTests(ToolCase):
    def test_a_member_asks_but_never_changes_the_settings(self):
        from teams.models import Member, Team
        self.on()
        helper = User.objects.create_user("helper", "helper@example.com")
        team = Team.objects.create(owner=self.me)
        place = Member.objects.create(team=team, user=helper, role="member", all_sites=True)
        with mock.patch("tracker.mcp.auth.allowed", return_value=True):
            raw = self.make("change", helper)
            self.assertIn("on the site owner's AI keys", self.would("run_ai_questions", raw=raw))
            self.assertEqual(self.err("update_ai_answers_settings", raw=raw, on=False, confirm=True),
                             "Only the owner of this site can change this.")
            Member.objects.filter(pk=place.pk).update(role="viewer")
            self.assertFalse(self.ok("get_ai_answers", raw=raw)["settings"]["can_change_settings"])
            for name, args in CHANGES.items():
                self.assertIn("You can see this site but not change this", self.err(name, raw=raw, **args), name)


class BotTests(ToolCase):
    NOW = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)

    def seed(self):
        for n in range(3):
            engine.store(self.site, CLOUDFLARE, date(2026, 12, 24) - timedelta(days=n),
                         {("gptbot", REAL, 200): 10, ("claudebot", REAL, 404): 2, ("gptbot", FAKE, 200): 1},
                         {("gptbot", REAL, 200, "/a"): 6, ("gptbot", REAL, 200, "/b"): 4, ("claudebot", REAL, 404, "/gone"): 2})

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch("bots.engine.today", return_value=self.NOW.date()))
        self.enterContext(mock.patch.object(report, "today", return_value=self.NOW.date()))

    def test_nothing_yet(self):
        self.assertIn("can connect Cloudflare", self.ok("get_ai_bot_visits")["note"])
        BotCloudflare.objects.create(site=self.site, zone="0" * 32, zone_name=SHOP, plan="Free", secret="sealed-token")
        r = self.ok("get_ai_bot_visits")
        self.assertNotIn("can connect", r["note"])
        self.assertNotIn("sealed-token", json.dumps(r))

    def test_visits(self):
        self.seed()
        r = self.ok("get_ai_bot_visits", by_date=True)
        self.assertEqual((r["source"], r["totals"]["visits"], r["totals"]["fakes"], r["totals"]["gone"]), ("cloudflare", 36, 3, 6))
        self.assertEqual([(b["id"], b["company"], b["visits"]) for b in r["bots"]],
                         [("gptbot", "openai", 30), ("claudebot", "anthropic", 6)])
        self.assertEqual([(p["path"], p["visits"]) for p in r["pages"]], [("/a", 18), ("/b", 12)])
        self.assertEqual([(p["path"], p["kind"]) for p in r["problems"]], [("/gone", "gone")])
        self.assertEqual([d["visits"] for d in r["by_date"]], [{"gptbot": 10, "claudebot": 2}] * 3)
        self.assertEqual((len(self.ok("get_ai_bot_visits", limit=1)["pages"]), r["pages_total"]), (1, 2))
        self.assertEqual(self.ok("get_ai_bot_visits", start="2026-12-23", end="2026-12-23")["totals"]["visits"], 12)

    def test_one_bot(self):
        self.seed()
        r = self.ok("get_ai_bot_visits", bot="claudebot")
        self.assertEqual((r["pages"], [p["path"] for p in r["problems"]]), ([], ["/gone"]))
        self.assertEqual(self.err("get_ai_bot_visits", bot="nobot"), "This bot is not in the list.")
        self.assertIn("both start and end", self.err("get_ai_bot_visits", start="2026-12-23"))


class LiveTests(WithFake, ToolCase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(jobs, "sleep"))
        self.words = [Keyword.objects.create(site=self.site, text=t) for t in ("trail pass refund", "trail pass rates")]
        LiveSetting.objects.create(site=self.site, country="GB", language="en", depth=10)

    def check(self, **args):
        r = self.ok("start_position_check", confirm=True, **args)
        live.after(jobs.run(r["check"]["id"]))
        return r

    def test_no_key(self):
        self.assertEqual(self.err("start_position_check"), self.screen("post", "data-quote/", {"job": "positions"}))
        r = self.ok("get_live_positions")
        self.assertEqual((r["keywords"], r["uses"], r["tracked_keywords"]), ([], None, 2))
        self.assertIn("needs a key", r["notes"][0])

    def test_the_price_is_agreed_first(self):
        self.add_key(self.me)
        text = self.would("start_position_check")
        self.assertIn("Look up 2 keywords on Google from United Kingdom on a computer. This uses about $0.008 of your Test tool "
                      "account. $5.00 is left of the monthly limit.", text)
        self.assertIn("send cost: 0.008 with confirm: true", text)
        # yes alone is no price
        self.assertIn("send cost: 0.008", self.err("start_position_check", confirm=True))
        self.assertIn("about $0.008", self.err("start_position_check", confirm=True, cost=0.004))
        self.assertIn("about $0.008", self.err("start_position_check", confirm=True, cost="lots"))
        self.assertEqual((DataJob.objects.count(), self.spawned), (0, []))
        r = self.ok("start_position_check", confirm=True, cost=0.008)
        self.assertEqual((r["started"], r["check"]["state"], r["check"]["total"]), (True, "waiting", 2))
        self.assertEqual(self.spawned, [["data_jobs", "--job", str(r["check"]["id"])]])
        self.assertEqual(self.ok("get_live_positions")["checks"][0]["state"], "waiting")

    def test_positions(self):
        self.add_key(self.me)
        self.check(cost=0.004, ids=[self.words[0].pk])
        r = self.ok("get_live_positions", include_history=True)
        self.assertEqual((r["total"], r["tracked_keywords"], r["checks"], r["settings"]["depth"]), (1, 2, [], 10))
        self.assertEqual(r["uses"], {"tool": "Test tool", "keywords": 2, "one_check": "$0.008", "a_month": None})
        row = r["keywords"][0]
        self.assertEqual((row["keyword"], row["keyword_id"], row["tool"], len(row["history"])),
                         ("trail pass refund", self.words[0].pk, "Test tool", 1))
        self.assertNotIn("test-key", json.dumps(r))
        one = self.ok("get_live_position", id=row["id"])
        self.assertEqual((one["keyword"], len(one["results"]), one["position"]), ("trail pass refund", 10, row["position"]))
        self.assertEqual(self.err("get_live_position", id=999), "Not found.")
        # checked just now, so free
        self.assertIn("Look up 1 keyword on", text := self.would("start_position_check"))
        self.assertIn("1 keyword checked in the last 12 hours is left out", text)
        self.assertFalse(self.ok("start_position_check", ids=[self.words[0].pk])["started"])
        self.assertEqual(DataJob.objects.count(), 1)

    def test_a_tool_that_forbids_ai_agents(self):
        self.add_key(self.me)
        self.check(cost=0.008)
        with mock.patch.object(Fake, "terms", Terms(source="https://example.com/", read="2026-12-24", note="No agents.")):
            r = self.ok("get_live_positions")
            said = "Test tool does not allow its results to go to an AI agent. Read them in Rank by Data."
            self.assertEqual((r["keywords"], r["total"], r["notes"]), ([], 0, [said]))
            self.assertEqual(self.err("get_live_position", id=LivePosition.objects.first().pk), said)
            Keyword.objects.create(site=self.site, text="trail pass 2027")
            self.assertIn(said, self.would("start_position_check"))
            # the screen still shows them
            self.assertEqual(len(self.client.get(f"/api/s/{SHOP}/live-positions/").json()["rows"]), 2)

    def test_more_than_the_limit(self):
        self.add_key(self.me, limit=0.005)
        self.assertIn("Raise the limit", self.err("start_position_check"))
        self.assertIn("monthly limit", self.err("start_position_check", confirm=True, cost=1))
        self.assertFalse(DataJob.objects.exists())

    def test_settings(self):
        self.add_key(self.me)
        self.assertEqual(self.err("update_position_settings"), "Send something to change.")
        self.assertEqual(self.err("update_position_settings", country="XX"), "Pick a country.")
        self.assertEqual(self.err("update_position_settings", depth=15), "Pick how many results.")
        self.assertEqual(self.ok("update_position_settings", device="mobile")["settings"]["device"], "mobile")
        text = self.would("update_position_settings", every="daily")
        self.assertIn("Check the tracked keywords daily, from United Kingdom on a phone, through the first 10 results. 2 "
                      "keywords now, so about $0.2433 a month of your Test tool account.", text)
        self.assertEqual(LiveSetting.objects.get().every, "hand")
        r = self.ok("update_position_settings", every="daily", confirm=True)
        self.assertEqual((r["settings"]["every"], r["uses"]["a_month"]), ("daily", "$0.2433"))
        self.assertIsNotNone(LiveSetting.objects.get().next_run)
        self.assertEqual(self.ok("update_position_settings", every="hand")["settings"]["next"], None)

    def test_a_server_admin_never_spends_a_customers_credits(self):
        self.add_key(self.me)
        raw = self.make("change", User.objects.create_user("boss", is_staff=True))
        for args in ({}, {"confirm": True, "cost": 9}):
            self.assertIn("Only people who can change this site", self.err("start_position_check", raw=raw, **args))
        self.assertFalse(self.ok("get_live_positions", raw=raw)["can_check"])
