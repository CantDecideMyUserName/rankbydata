import io
import json
from datetime import timedelta
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from ask.models import AiKey
from ask.providers import ProviderError
from ask.tests.base import CLAUDE_KEY, OPENAI_KEY
from measure import answer_keys, answers, askers, questions
from measure.askers import Reply
from measure.models import Answer, AnswerKey, AnswerPrompt, AnswerSite
from tracker.crypto import decrypt, encrypt
from tracker.models import Site

from .base import SiteMixin

PPLX_KEY = "pplx-stand-in-value-000000004321"
PAGE = "https://shop.example/a"


class AnswerMixin(SiteMixin):
    def setUp(self):
        super().setUp()
        self.calls, self.spawned, self.replies = [], [], {}
        for name, new in (("measure.answers.ask", self.fake),
                          ("tracker.connections.service.spawn", self.spawned.append)):
            patch = mock.patch(name, new)
            patch.start()
            self.addCleanup(patch.stop)

    def send(self, method, url, data=None):
        return getattr(self.client, method)(url, json.dumps(data or {}), content_type="application/json")

    def fake(self, company, key, model, prompt, country=""):
        self.calls.append((company, key, model, prompt, country))
        reply = self.replies.get(company, Reply("1. Foo\n2. Shop\n3. Bar", model, [{"url": PAGE, "title": "A"},
                                                                                   {"url": "https://foo.com/x", "title": "Foo"}], True))
        if callable(reply):
            reply = reply(prompt)
        if isinstance(reply, str):
            raise ProviderError(reply, askers.COMPANIES[company].label)
        return reply

    def key(self, company, value=PPLX_KEY, user=None):
        return AnswerKey.objects.create(user=user or self.me, company=company, secret=encrypt(value), hint=value[-4:])

    def on(self, companies=("perplexity",), prompts=("Which shop is best?",), **extra):
        for c in companies:
            if not AnswerKey.objects.filter(user=self.me, company=c).exists():
                self.key(c)
        for p in prompts:
            AnswerPrompt.objects.create(site=self.site, text=p)
        values = {"on": True, "names": ["Shop"], "limit": 100, "every": 7, "by": self.me, **extra}
        self.state = AnswerSite.objects.create(site=self.site, companies={
            c: askers.COMPANIES[c].asker.default() for c in companies}, **values)
        return self.state

    def used(self):
        self.state.refresh_from_db()
        return answers.used(self.state)

    def age(self, **delta):
        Answer.objects.update(at=timezone.now() - timedelta(**delta))


class RunTests(AnswerMixin, TestCase):
    def test_an_answer_is_stored_and_read(self):
        self.on(country="GB")
        self.assertEqual(answers.check(self.site), 1)
        self.assertEqual(self.calls, [("perplexity", PPLX_KEY, "fast", "Which shop is best?", "GB")])
        a = Answer.objects.get()
        self.assertEqual((a.named, a.cited, a.place, a.places, a.searched), (True, True, 2, 3, True))
        self.assertEqual([(s["url"], s["own"]) for s in a.sources], [(PAGE, True), ("https://foo.com/x", False)])
        self.assertEqual(self.used(), 1)
        self.assertIsNotNone(self.state.checked)
        self.assertIsNotNone(AnswerKey.objects.get().last_ok)

    def test_asked_again_when_due(self):
        self.on()
        answers.check(self.site)
        self.assertEqual(answers.check(self.site), 0)
        self.age(days=6)
        self.assertEqual(answers.check(self.site), 0)
        self.age(days=6, hours=20)
        self.assertEqual(answers.check(self.site), 1)
        # "Ask now" does not wait, but not twice a day
        self.assertEqual(answers.check(self.site, forced=True), 0)
        self.age(hours=21)
        self.assertEqual(answers.check(self.site, forced=True), 1)

    def test_the_limit_holds(self):
        self.on(prompts=[f"Question {n}?" for n in range(9)], limit=4)
        self.assertEqual(answers.check(self.site), 4)
        self.assertEqual((len(self.calls), self.used()), (4, 4))
        self.assertEqual(answers.check(self.site), 0)
        # taking questions out gives nothing back
        AnswerPrompt.objects.filter(answers__isnull=False).delete()
        self.assertEqual(answers.check(self.site), 0)
        # next month starts at zero
        AnswerSite.objects.update(month="2020-01")
        self.assertEqual(answers.check(self.site), 4)
        self.assertEqual(self.used(), 4)

    def test_every_call_of_a_long_answer_counts(self):
        self.on()
        self.replies["perplexity"] = Reply("Shop", "m", [], True, calls=3)
        answers.check(self.site)
        self.assertEqual(self.used(), 3)

    def test_a_refused_key_stops_that_company_only(self):
        self.on(("claude", "perplexity"), prompts=[f"Question {n}?" for n in range(20)])
        self.replies["claude"] = "ai_no_credit"
        self.assertEqual(answers.check(self.site), 20)
        asked = [c[0] for c in self.calls]
        self.assertLessEqual(asked.count("claude"), answers.AT_ONCE)
        self.assertEqual(self.used(), 20)
        self.assertEqual(self.state.problems, {"claude": "ai_no_credit"})
        self.assertIn("out of credit", AnswerKey.objects.get(company="claude").last_error)
        # fixed: the rest is asked
        del self.replies["claude"]
        self.assertEqual(answers.check(self.site), 20)
        self.used()
        self.assertEqual(self.state.problems, {})

    def test_one_failed_question_is_asked_again(self):
        self.on(prompts=("One question?", "Two questions?"))
        self.replies["perplexity"] = lambda p: "ai_down" if "One" in p else Reply("Shop", "m")
        self.assertEqual(answers.check(self.site), 1)
        self.used()
        self.assertEqual(self.state.problems, {"perplexity": "ai_down"})
        del self.replies["perplexity"]
        self.assertEqual(answers.check(self.site), 1)
        self.used()
        self.assertEqual(self.state.problems, {})

    def test_it_gives_up_on_a_company_that_is_down(self):
        self.on(prompts=[f"Question {n}?" for n in range(30)])
        self.replies["perplexity"] = "ai_down"
        self.assertEqual(answers.check(self.site), 0)
        self.assertLess(len(self.calls), answers.GIVE_UP + answers.AT_ONCE)

    def test_a_declined_question_is_an_answer(self):
        self.on()
        self.replies["perplexity"] = "ai_declined"
        self.assertEqual(answers.check(self.site), 1)
        self.assertEqual((Answer.objects.get().error, Answer.objects.get().named), ("ai_declined", False))
        self.assertEqual(answers.check(self.site), 0)

    def test_a_bug_in_one_company_stops_nothing(self):
        self.on(("claude", "perplexity"))
        self.replies["claude"] = lambda p: 1 / 0
        with self.assertLogs("measure.answers", "ERROR"):
            self.assertEqual(answers.check(self.site), 1)

    def test_without_a_key(self):
        self.on()
        AnswerKey.objects.all().delete()
        self.assertEqual(answers.check(self.site), 0)
        self.used()
        self.assertEqual((self.calls, self.state.problems), ([], {"perplexity": "no_key"}))
        self.key("perplexity")
        AnswerKey.objects.update(secret="broken")
        self.assertEqual(answers.check(self.site), 0)
        self.used()
        self.assertEqual((self.calls, self.state.problems), ([], {"perplexity": "ai_key_refused"}))

    def test_the_key_saved_for_ask_ai_is_used(self):
        self.on(("claude",))
        AnswerKey.objects.all().delete()
        AiKey.objects.create(user=self.me, provider="claude", model="claude-opus-5-6", secret=encrypt(CLAUDE_KEY),
                             hint="WXYZ", added=timezone.now())
        self.assertEqual(answers.check(self.site), 1)
        self.assertEqual(self.calls[0][1], CLAUDE_KEY)
        # a key of its own wins
        self.key("claude", "sk-ant-api03-other-key-000000000000")
        self.age(days=8)
        answers.check(self.site)
        self.assertEqual(self.calls[1][1], "sk-ant-api03-other-key-000000000000")

    def test_the_server_key_is_never_used(self):
        self.on(("claude",))
        AnswerKey.objects.all().delete()
        with self.settings(DEEPSEEK_API_KEY="server", ASK_FREE_QUESTIONS=99), \
                mock.patch("ask.providers.Server.__init__", side_effect=AssertionError):
            self.assertEqual(answers.check(self.site), 0)
        self.assertEqual(self.calls, [])

    def test_who_pays(self):
        self.on()
        house = Site.objects.create(name="House", domain="house.example")
        state = AnswerSite.objects.create(site=house, by=self.me, on=True, companies={"perplexity": "fast"})
        # a person cannot pay for a server site
        self.assertIsNone(answer_keys.holder(house, state))
        self.me.is_staff = True
        self.me.save()
        self.assertEqual(answer_keys.holder(house, state), self.me)
        self.assertEqual(answer_keys.holder(self.site), self.me)

    def test_the_daily_run(self):
        self.on()
        out = io.StringIO()
        call_command("ask_ai_answers", stdout=out)
        self.assertIn("shop.example: 1 answers", out.getvalue())
        self.age(days=8)
        AnswerSite.objects.update(on=False)
        call_command("ask_ai_answers", stdout=io.StringIO())
        AnswerSite.objects.update(on=True)
        Site.objects.update(active=False)
        call_command("ask_ai_answers", stdout=io.StringIO())
        self.assertEqual(len(self.calls), 1)

    def test_new_names_read_the_answers_again(self):
        self.on(names=[])
        answers.check(self.site)
        self.assertFalse(Answer.objects.get().named)
        self.state.names = ["Shop"]
        self.state.save()
        call_command("ask_ai_answers", "--site", "shop.example", "--read-again", stdout=io.StringIO())
        self.assertEqual((Answer.objects.get().named, Answer.objects.get().place), (True, 2))
        self.assertEqual(len(self.calls), 1)

    def test_calls_in_a_month(self):
        self.assertEqual([answers.per_month(3, 2, n) for n in (1, 7, 30)], [183, 27, 6])
        self.assertEqual(answers.per_month(0, 2, 7), 0)


class ToneRunTests(AnswerMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.read, self.how = [], ("good", "Shop")
        patch = mock.patch("measure.tone.read", self.judge)
        patch.start()
        self.addCleanup(patch.stop)

    def judge(self, company, key, model, question, lines, names):
        self.read.append((company, key, question, list(lines.values()), names))
        if isinstance(self.how, str):
            raise ProviderError(self.how, company)
        return self.how

    def test_off_reads_nothing(self):
        self.on()
        answers.check(self.site)
        self.assertEqual((self.read, Answer.objects.get().tone, self.used()), ([], "", 1))

    def test_an_answer_that_names_the_site(self):
        self.on(prompts=("One question?", "Two questions?"), tone=True)
        self.replies["perplexity"] = lambda p: Reply("Shop is quick." if "One" in p else "Try Foo.", "m")
        self.assertEqual(answers.check(self.site), 2)
        self.assertEqual(self.read, [("perplexity", PPLX_KEY, "One question?", ["Shop is quick."],
                                      ["shop.example", "Shop"])])
        # three calls, two asked and one read
        self.assertEqual(self.used(), 3)
        self.assertEqual({a.prompt.text: (a.tone, a.tone_text) for a in Answer.objects.all()},
                         {"One question?": ("good", "Shop"), "Two questions?": ("", "")})
        answers.check(self.site)
        self.assertEqual(len(self.read), 1)

    def test_no_usable_reply_is_not_paid_twice(self):
        self.on(tone=True)
        self.how = "ai_declined"
        answers.check(self.site)
        self.assertEqual(Answer.objects.get().tone, "unclear")
        answers.check(self.site)
        self.assertEqual(len(self.read), 1)
        r = self.client.get("/api/s/shop.example/ai-answers/").json()
        self.assertEqual((r["now"]["neutral"], r["questions"][0]["latest"]["perplexity"]["tone"]), (0, ""))

    def test_a_failed_read_waits_for_the_next_run(self):
        self.on(tone=True)
        self.how = "ai_down"
        answers.check(self.site)
        self.used()
        self.assertEqual((Answer.objects.get().tone, self.state.problems), ("", {"perplexity": "ai_down"}))
        self.how = ("bad", "Shop")
        self.assertEqual(answers.check(self.site), 0)
        self.used()
        self.assertEqual((Answer.objects.get().tone, self.state.problems), ("bad", {}))

    def test_the_limit_counts_both(self):
        self.on(prompts=("One question?", "Two questions?"), tone=True, limit=3)
        answers.check(self.site)
        self.assertEqual((len(self.calls), len(self.read), self.used()), (2, 1, 3))

    def test_only_the_tone(self):
        self.on()
        answers.check(self.site)
        self.age(days=30)
        AnswerSite.objects.update(tone=True)
        call_command("ask_ai_answers", "--site", "shop.example", "--read-tone", stdout=io.StringIO())
        self.assertEqual((len(self.calls), len(self.read), Answer.objects.get().tone), (1, 1, "good"))

    def test_no_name_no_tone(self):
        self.on(tone=True)
        self.replies["perplexity"] = Reply("Shop is quick.", "m")
        answers.check(self.site)
        self.state.names = ["Other"]
        answers.reread(self.state)
        a = Answer.objects.get()
        self.assertEqual((a.named, a.tone, a.tone_text), (False, "", ""))


class SuggestTests(SiteMixin, TestCase):
    def test_questions_from_own_searches(self):
        last = self.history(120)
        for text, shown in (("how to clean a red shoe", 90), ("how to clean red shoes", 80), ("best red shoes for work", 70),
                            ("shop.example how to return shoes", 95), ("red shoes", 60), ("how to buy shoes 2019", 99),
                            ("site:shop.example how is it", 98), ("can i wash red shoes", 50)):
            self.query(text, 20, last, 0, shown)
        found = questions.suggest(self.site, ["Shop"])
        self.assertEqual([q["text"] for q in found], [
            "How to clean a red shoe?", "Best red shoes for work", "Can I wash red shoes?",
            'Which websites are best for "red shoes"?'])
        self.assertEqual(found[0]["impressions"], 1800)
        again = questions.suggest(self.site, ["Shop"], have=["How to clean a red shoe?"])
        self.assertNotIn("How to clean a red shoe?", [q["text"] for q in again])

    def test_no_searches(self):
        self.assertEqual(questions.suggest(self.site, []), [])


class ApiTests(AnswerMixin, TestCase):
    BASE = "/api/s/shop.example/ai-answers/"

    def ask(self, method, path="", data=None, **query):
        return self.send(method, self.BASE + path, data) if method != "get" else self.client.get(self.BASE + path, query)

    def refused(self, res, status, code):
        self.assertEqual((res.status_code, res.json()["error"]["code"]), (status, code), res.content)

    def test_from_nothing_to_answers(self):
        r = self.ask("get").json()
        self.assertEqual((r["setup"]["ready"], r["setup"]["on"], r["questions"], r["answers"]), (False, False, [], 0))
        self.assertEqual([c["id"] for c in r["setup"]["companies"]], ["chatgpt", "gemini", "claude", "perplexity"])
        self.refused(self.ask("post", "setup/", {"on": True, "companies": {}}), 400, "bad_input")
        self.refused(self.ask("post", "setup/", {"on": True, "companies": {"perplexity": "fast"}}), 409, "no_ai_key")
        with mock.patch.object(askers.AskPerplexity, "check") as check:
            r = self.ask("post", "key/", {"company": "perplexity", "key": f" {PPLX_KEY} "})
        self.assertEqual((r.status_code, check.call_count), (200, 1))
        self.assertNotIn(PPLX_KEY, r.content.decode())
        row = AnswerKey.objects.get()
        self.assertNotIn(PPLX_KEY, row.secret)
        self.assertEqual((decrypt(row.secret), row.hint, row.user), (PPLX_KEY, "4321", self.me))
        self.assertEqual(r.json()["setup"]["companies"][3]["hint"], "ends 4321")
        self.assertEqual(self.ask("post", "setup/", {"on": True, "companies": {"perplexity": "fast"}}).status_code, 400)
        r = self.ask("post", "questions/", {"texts": ["Which  shop\nis best?", "which shop is best?"]})
        self.assertEqual((r.status_code, r.json()["added"]), (201, 1))
        r = self.ask("post", "setup/", {"on": True, "companies": {"perplexity": "fast"}, "every": 7, "limit": 40,
                                        "country": "GB", "names": ["Shop", "shop", " My  Shop "]}).json()["setup"]
        self.assertEqual((r["on"], r["waiting"], r["expected"], r["names"]), (True, True, 5, ["Shop", "My Shop"]))
        self.assertIn(["ask_ai_answers", "--site", "shop.example", "--now"], self.spawned)
        answers.check(self.site)
        r = self.ask("get").json()
        self.assertEqual((r["now"]["asked"], r["now"]["named"], r["now"]["cited"], r["now"]["place"]), (1, 1, 1, 2.0))
        self.assertEqual((r["setup"]["used"], r["setup"]["waiting"]), (1, False))
        self.assertEqual([p["url"] for p in r["own"]], [PAGE])
        self.assertEqual([(o["host"], o["answers"], o["rival"]) for o in r["others"]], [("foo.com", 1, False)])
        q = r["questions"][0]
        self.assertEqual(q["latest"]["perplexity"]["place"], 2)
        one = self.ask("get", f"questions/{q['id']}/").json()
        self.assertEqual((one["company"], one["answer"]["text"][:6], len(one["history"])), ("perplexity", "1. Foo", 1))
        self.assertNotIn("text", one["history"][0])
        pages = self.ask("get", "source/", host="foo.com").json()
        self.assertEqual((pages["pages"][0]["url"], pages["questions"][0]["companies"]), ("https://foo.com/x", ["perplexity"]))
        self.refused(self.ask("get", "source/", host="bar.com"), 404, "not_found")
        self.assertEqual(self.ask("delete", f"questions/{q['id']}/", {}).status_code, 200)
        self.assertEqual(Answer.objects.count(), 0)

    def test_tone(self):
        self.on(prompts=("One question?", "Two questions?", "Three questions?"))
        answers.check(self.site)
        url = "setup/"
        for bad in (1, "yes", None):
            self.assertEqual(self.ask("post", url, {"tone": bad}).status_code, 400)
        r = self.ask("post", url, {"tone": True}).json()["setup"]
        self.assertEqual((r["tone"], r["waiting"]), (True, True))
        self.assertEqual(self.spawned, [["ask_ai_answers", "--site", "shop.example", "--read-tone"]])
        self.ask("post", url, {"tone": True})
        self.assertEqual(len(self.spawned), 1)
        a, b, c = Answer.objects.order_by("prompt")
        for row, how in ((a, "good"), (b, "bad"), (c, "unclear")):
            Answer.objects.filter(pk=row.pk).update(tone=how, tone_text="" if how == "unclear" else f"Shop is {how}.")
        r = self.ask("get").json()
        self.assertEqual([r["now"][t] for t in ("good", "neutral", "bad")], [1, 0, 1])
        self.assertEqual([r["by_company"]["perplexity"][t] for t in ("good", "bad")], [1, 1])
        self.assertEqual([q["latest"]["perplexity"]["tone"] for q in r["questions"]], ["good", "bad", ""])
        r = self.ask("get", "tones/", tone="bad").json()
        self.assertEqual((r["count"], [(s["answer"], s["question"], s["text"]) for s in r["sentences"]]),
                         (1, [(b.pk, b.prompt_id, "Shop is bad.")]))
        self.assertEqual(self.ask("get", "tones/").json()["count"], 2)
        self.assertEqual(self.ask("get", "tones/", company="claude").json()["count"], 0)
        self.assertEqual(self.ask("get", "tones/", tone="great").status_code, 400)
        # opened from the list, without a company
        r = self.ask("get", f"questions/{b.prompt_id}/", answer=b.pk).json()
        self.assertEqual((r["company"], r["answer"]["tone"], r["answer"]["tone_text"]), ("perplexity", "bad", "Shop is bad."))

    def test_gemini_has_no_share_of_sources(self):
        self.on(("gemini", "perplexity"))
        self.replies["gemini"] = Reply("Shop", "gemini-helium")
        answers.check(self.site)
        r = self.ask("get").json()
        self.assertEqual((r["now"]["asked"], r["now"]["search"], r["now"]["cited"]), (2, 1, 1))
        self.assertEqual(self.ask("get", company="gemini").json()["now"]["search"], 0)

    def test_the_time_before(self):
        self.on()
        answers.check(self.site)
        self.age(days=40)
        self.replies["perplexity"] = Reply("Nothing here", "m", [], True)
        answers.check(self.site)
        r = self.ask("get", range="4w").json()
        self.assertEqual((r["now"]["named"], r["before"]["named"], r["before"]["asked"]), (0, 1, 1))
        self.assertEqual(len(r["buckets"]), len(r["series"]["perplexity"]))
        for bad in ({"range": "9y"}, {"company": "bard"}):
            self.assertEqual(self.ask("get", **bad).status_code, 400)

    def test_keys(self):
        self.on()
        for data in ({"company": "bard", "key": PPLX_KEY}, {"company": "claude", "key": PPLX_KEY},
                     {"company": "gemini", "key": PPLX_KEY}, {"company": "perplexity", "key": OPENAI_KEY},
                     {"company": "claude", "key": ""}, {"company": ["x"], "key": 1}):
            with mock.patch("ask.providers.Base.check", side_effect=AssertionError):
                self.assertEqual(self.ask("post", "key/", data).status_code, 400, data)
        with mock.patch.object(askers.AskOpenAI, "check", side_effect=ProviderError("ai_key_refused", "OpenAI")):
            r = self.ask("post", "key/", {"company": "chatgpt", "key": OPENAI_KEY})
        self.refused(r, 400, "ai_key_refused")
        self.assertNotIn(OPENAI_KEY, r.content.decode())
        AnswerSite.objects.update(problems={"perplexity": "ai_no_credit"})
        self.assertIn("out of credit", self.ask("get").json()["setup"]["companies"][3]["problem"])
        with mock.patch.object(askers.AskPerplexity, "check"):
            r = self.ask("post", "key/", {"company": "perplexity", "key": PPLX_KEY}).json()
        self.assertEqual(r["setup"]["companies"][3]["problem"], "")
        self.assertEqual(self.ask("delete", "key/", {"company": "perplexity"}).status_code, 200)
        self.assertEqual(self.ask("get").json()["setup"]["companies"][3]["problem"],
                         "Add a Perplexity key to ask Perplexity.")

    def test_bad_settings(self):
        self.on()
        for data in ({"every": 3}, {"every": True}, {"limit": 0}, {"limit": 10001}, {"limit": "9"}, {"country": "XX"},
                     {"country": ["GB"]}, {"names": "Shop"}, {"names": ["!!"]}, {"names": ["x" * 81]},
                     {"names": [f"Name {n}" for n in range(11)]}, {"companies": []}, {"companies": {"claude": "gpt"}},
                     {"companies": {"claude": 1}}, {"on": 1}, {"companies": {}}):
            self.assertEqual(self.ask("post", "setup/", data).status_code, 400, data)
        for texts in ([], ["Hi"], ["x" * 301], "Which?", [None], [f"Question number {n}?" for n in range(50)]):
            self.assertEqual(self.ask("post", "questions/", {"texts": texts}).status_code, 400, texts)
        self.assertEqual(AnswerPrompt.objects.count(), 1)

    def test_saving_settings_keeps_the_count(self):
        self.on(limit=5)
        real = answer_keys.held

        def during(user):
            AnswerSite.objects.update(used=5, month=answers.month())
            return real(user)

        with mock.patch("measure.answer_keys.held", during):
            self.assertEqual(self.ask("post", "setup/", {"every": 1}).status_code, 200)
        self.assertEqual((self.used(), self.state.every), (5, 1))

    def test_ask_now(self):
        self.refused(self.ask("post", "ask/", {}), 409, "off")
        self.on()
        pk = AnswerPrompt.objects.get().pk
        r = self.ask("post", "ask/", {"question": pk})
        self.assertEqual((r.status_code, r.json()["calls"]), (202, 1))
        self.assertEqual(self.spawned[-1], ["ask_ai_answers", "--site", "shop.example", "--now", "--question", str(pk)])
        self.refused(self.ask("post", "ask/", {"question": pk + 1}), 404, "not_found")
        answers.check(self.site, forced=True)
        self.refused(self.ask("post", "ask/", {}), 409, "wait")
        self.age(days=1)
        AnswerSite.objects.update(limit=1)
        self.refused(self.ask("post", "ask/", {}), 409, "limit")

    def test_a_reader_and_a_helper(self):
        self.on()
        with mock.patch("measure.answer_keys.manages", return_value=False):
            # helpers add questions, the owner pays
            self.refused(self.ask("post", "setup/", {"limit": 9999}), 403, "owner_only")
            self.refused(self.ask("post", "key/", {"company": "claude", "key": CLAUDE_KEY}), 403, "owner_only")
            self.refused(self.ask("delete", "key/", {"company": "perplexity"}), 403, "owner_only")
            r = self.ask("get").json()["setup"]
            self.assertEqual((r["manage"], r["companies"][3]["key"], r["companies"][3]["hint"]), (False, True, ""))
            self.assertEqual(self.ask("post", "questions/", {"texts": ["Is this shop good?"]}).status_code, 201)
        with mock.patch("tracker.access.can_edit", return_value=False):
            pk = AnswerPrompt.objects.first().pk
            for method, path, data in (("post", "questions/", {"texts": ["Is that shop good?"]}), ("post", "ask/", {}),
                                       ("delete", f"questions/{pk}/", {}), ("post", "setup/", {"on": False}),
                                       ("delete", "key/", {"company": "perplexity"})):
                self.refused(self.ask(method, path, data), 403, "read_only")
            self.assertEqual(self.ask("get").status_code, 200)

    def test_an_admin_is_not_the_person(self):
        self.on()
        boss = self.me.__class__.objects.create_superuser("boss", "boss@owner.example", "x")
        self.assertFalse(answer_keys.manages(boss, self.site))
        self.assertTrue(answer_keys.manages(self.me, self.site))

    def test_ids_of_somebody_else(self):
        self.on()
        answers.check(self.site)
        theirs = Site.objects.create(name="Other", domain="other.example")
        q = AnswerPrompt.objects.create(site=theirs, text="Secret question?")
        a = Answer.objects.create(site=theirs, prompt=q, company="perplexity", text="secret answer")
        mine = AnswerPrompt.objects.get(site=self.site).pk
        for res, gone in ((self.ask("get", f"questions/{q.pk}/"), self.ask("get", "questions/987654321/")),
                          (self.ask("get", f"questions/{mine}/", answer=a.pk), self.ask("get", f"questions/{mine}/", answer=987654321)),
                          (self.ask("delete", f"questions/{q.pk}/"), self.ask("delete", "questions/987654321/")),
                          (self.ask("post", "ask/", {"question": q.pk}), self.ask("post", "ask/", {"question": 987654321}))):
            self.assertEqual((res.status_code, res.content), (404, gone.content))
        self.assertTrue(AnswerPrompt.objects.filter(pk=q.pk).exists())
        self.assertNotIn("ecret", self.ask("get").content.decode())
