import json
from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from ask import free, limits, providers
from ask.models import AiKey, AiUse
from ask.tests.base import SERVER, Script, scripted
from measure import answers
from measure.askers import Reply
from measure.models import Answer, AnswerKey, AnswerSite
from tracker.crypto import encrypt
from tracker.models import AiSetupRun, GscPageDay, GscQueryDay, GscSiteDay

from .base import TeamMixin

OWNERS, MEMBERS = "sk-proj-OWNER-secret-key-0000001111", "sk-proj-MEMBER-secret-key-000002222"
LOOK = [("get_performance", {})]
TEXT = "<h2>Fees</h2><p>The fee is 250 pounds.</p>"


class MentionTests(TeamMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.ann, self.used = self.member(), []
        self.own = self.site("ann-own.example", self.ann)
        AiKey.objects.create(user=self.boss, provider="openai", model="gpt-6-luna", secret=encrypt(OWNERS), hint="1111",
                             added=timezone.now())
        AnswerKey.objects.create(user=self.ann, company="chatgpt", secret=encrypt(MEMBERS), hint="2222")
        self.enterContext(mock.patch("tracker.connections.service.spawn"))
        self.enterContext(mock.patch("measure.answers.ask", self.ask))
        self.setup(self.ann, companies={"chatgpt": "gpt-6.3-astra"}, every=1, limit=10000, on=True)

    def ask(self, company, key, model, prompt, country=""):
        self.used.append(key)
        return Reply("nothing", model)

    def setup(self, who, ok=200, **data):
        url = "s/ann-own.example/ai-answers/"
        if "companies" in data:
            self.send(who, "POST", f"{url}questions/", {"texts": ["Which shop is best?"]}, 201)
        return self.send(who, "POST", f"{url}setup/", data, ok).json()

    def move(self, team):
        self.send(self.ann, "PUT", "team/sites/ann-own.example/", {"team": team}, 200)

    def test_an_owner_never_pays_for_a_members_settings(self):
        self.move(self.boss.own_team.pk)
        answers.run()
        self.assertEqual(self.used, [])
        self.setup(self.ann, on=True, ok=403)

    def test_the_owner_decides_on_an_added_site(self):
        self.move(self.boss.own_team.pk)
        self.assertFalse(self.setup(self.boss, on=False)["setup"]["on"])
        self.setup(self.boss, limit=5, on=True)
        answers.run()
        self.assertEqual((self.used, AnswerSite.objects.get().by), ([OWNERS], self.boss))
        # and back again
        self.send(self.ann, "DELETE", "team/sites/ann-own.example/", ok=200)
        Answer.objects.all().delete()
        answers.check(self.own, forced=True)
        self.assertEqual(self.used, [OWNERS])


@override_settings(**SERVER)
class FreeTests(TeamMixin, TestCase):
    def setUp(self):
        super().setUp()
        day = timezone.localdate() - timedelta(days=3)
        row = {"site": self.one, "date": day, "clicks": 5, "impressions": 50, "position": 5}
        GscSiteDay.objects.create(**row)
        GscQueryDay.objects.create(**row, query="q")
        GscPageDay.objects.create(**row, page="https://one.example/a")
        free.agree(self.boss)
        self.enterContext(mock.patch("django.db.connection.close_if_unusable_or_obsolete"))

    def server(self, turns):
        script = Script(*turns)
        names = [c.__name__ for c in providers.CLASSES]
        for name in (*names, "Server"):
            self.enterContext(mock.patch.object(providers, name, scripted(getattr(providers, name), script)))
        self.enterContext(mock.patch.object(providers, "CLASSES", tuple(getattr(providers, n) for n in names)))
        return script

    def post(self, who, path, data, until=None):
        r = who.client.post(f"/api/s/one.example/{path}/", json.dumps(data), content_type="application/json")
        if r.status_code == 200:
            for part in r.streaming_content:
                if until and until in part:
                    break
            r.close()
        return r.status_code

    def ask(self, who, **kw):
        return self.post(who, "ask", {"question": "Hi?"}, **kw)

    def suggest(self, who):
        return self.post(who, "editor/suggest", {"task": "rewrite", "html": TEXT, "part": TEXT})

    def used(self, who=None):
        row = AiUse.objects.filter(user=who or self.boss).first()
        return row.free_used if row else 0

    def test_leaving_after_a_lookup_counts(self):
        self.server([LOOK, "The answer is short.", "The answer is short."])
        self.ask(self.boss, until=b'"text": "The')
        self.assertEqual(self.used(), 1)
        self.ask(self.boss, until=b'"text": "The')
        self.assertEqual(self.used(), 1)

    def test_a_cut_answer_counts_and_our_fault_does_not(self):
        script = self.server([])
        for turns, want in (([LOOK, "ai_cut_short"], 1), ([LOOK, "ai_down"], 1), (["ai_declined"], 1), ([LOOK, "Fine."], 2)):
            script.turns = list(turns)
            self.assertEqual(self.ask(self.boss), 200)
            self.assertEqual(self.used(), want, turns)

    def test_the_editor_counts_for_the_owner(self):
        self.server(["## Fees\n\nYou pay 250 pounds."] * 9)
        ann, bob = self.member(), self.member("bob@work.example")
        codes = [self.suggest(who) for who in (ann, bob, ann, bob)]
        self.assertEqual((codes, self.used(), self.used(ann)), ([200, 200, 200, 409], 3, 0))

    def test_the_editor_shares_the_team_limit(self):
        AiKey.objects.create(user=self.boss, provider="openai", model="gpt-6-luna", secret=encrypt(OWNERS), hint="1111",
                             added=timezone.now())
        self.server(["## Fees\n\nYou pay 250 pounds."] * 9)
        ann = self.member()
        with mock.patch.object(limits, "TEAM_A_DAY", 2):
            self.assertEqual([self.ask(ann), self.suggest(ann), self.suggest(ann), self.ask(ann)], [200, 200, 429, 429])

    @override_settings(AI_SETUP_DAILY=2)
    def test_ai_setup_counts_per_person(self):
        ann, codes = self.member(), []
        with mock.patch("tracker.ai.setup._launch"):
            for who in (self.boss, ann, ann, self.boss):
                codes.append(self.send(who, "POST", "s/one.example/ai/runs/", {"kind": "full"}).status_code)
                AiSetupRun.objects.update(status="done")
            self.assertEqual(codes, [202, 202, 429, 429])
            self.send(self.boss, "POST", "setup/ai/", {"domains": ["one.example"]}, 429)
