import json
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts import exports, removal
from accounts.models import Removal
from ask import free, keys
from ask.models import AiKey, AiUse
from teams.models import Invite, Member, Team, TeamSite
from tracker import access
from tracker.api.common import BadInput
from tracker.crypto import encrypt
from tracker.models import Site

from .base import TeamMixin, User

AI = {"DEEPSEEK_API_KEY": "sk-stand-in", "DEEPSEEK_BASE_URL": "https://api.deepseek.com", "AI_HOST_NAME": "",
      "ASK_FREE_QUESTIONS": 2}


class SiteTests(TeamMixin, TestCase):
    def add(self, user, ok, **data):
        conn = (Site.objects.filter(google_conn__owner=user).first() or self.site("seed.example", user)).google_conn
        props = {"new.example": "sc-domain:new.example"}
        with mock.patch("accounts.api.conn_views.scan", return_value=(conn, props, {}, [])), \
                mock.patch("tracker.connections.service.start_backfill"):
            return self.send(user, "POST", f"account/connections/google/{conn.pk}/sites/",
                             {"sites": ["new.example"], **data}, ok)

    def test_new_sites_go_into_the_team_only_when_asked(self):
        ann = self.member()
        self.add(ann, 201, team=ann.place.team_id)
        new = Site.objects.get(domain="new.example")
        self.assertEqual((access.owner_of(new), access.role_on(self.boss, new)), (self.boss, "admin"))

    def test_a_viewer_cannot_add_sites(self):
        ann = self.member(role="viewer")
        self.add(ann, 404, team=ann.place.team_id)
        self.assertFalse(Site.objects.filter(domain="new.example").exists())


@override_settings(**AI)
class AiTests(TeamMixin, TestCase):
    def refused(self, user, site=None):
        with self.assertRaises(BadInput) as got:
            keys.choose(user, site or self.one, counted=True)
        return got.exception.code

    def key(self, user):
        return AiKey.objects.create(user=user, provider="claude", model="claude-opus-5-6", secret=encrypt("k" * 40),
                                    hint="kkkk", added=timezone.now())

    def test_the_owner_agrees(self):
        ann = self.member(role="viewer")
        free.agree(ann)
        self.assertEqual(self.refused(ann), "ai_owner_off")
        free.agree(self.boss)
        self.assertIsNone(keys.choose(ann, self.one, counted=True))
        AiUse.objects.filter(user=self.boss).update(free_used=2)
        self.assertEqual(self.refused(ann), "ai_owner_off")

    def test_the_owners_key_answers_and_stays_hidden(self):
        ann = self.member()
        mine, theirs = self.key(ann), self.key(self.boss)
        self.assertEqual(keys.choose(ann, self.one), theirs)
        # her own key never reads their site
        self.assertNotEqual(keys.choose(ann, self.one), mine)
        got = self.get(ann, "ai-key/?site=one.example")
        self.assertEqual((got["team"], got["key"]["provider"], got["key"]["hint"], got["off"]), (True, "claude", "", ""))
        self.assertNotIn("kkkk", json.dumps(got))
        self.assertEqual(self.get(ann, "ai-key/")["key"]["hint"], "ends kkkk")
        self.get(self.stranger, "ai-key/?site=one.example", ok=404)

    def test_her_own_site_uses_her_own(self):
        ann = self.member()
        own = self.site("ann.example", ann)
        free.agree(self.boss)
        self.assertEqual(self.refused(ann, own), "ai_consent_needed")
        free.agree(ann)
        self.assertIsNone(keys.choose(ann, own))

    def test_a_question_counts_for_the_owner_and_comes_back(self):
        from ask import limits
        from ask.models import AskSlot

        ann = self.member()
        free.agree(self.boss)
        used = lambda: list(AiUse.objects.filter(free_used__gt=0).values_list("user", "free_used"))  # noqa: E731
        limits.take_slot(ann, counted=True, holder=keys.holder(ann, self.one))
        self.assertEqual(used(), [(self.boss.pk, 1)])
        # as after a restart
        limits.free_slot(AskSlot.objects.get(), refund=True)
        self.assertEqual(used(), [])

    def test_the_team_shares_a_daily_limit_and_the_owner_is_never_locked_out(self):
        ann, cat = self.member(), self.member("cat@work.example", role="viewer")
        self.key(self.boss)
        ask = lambda who: self.send(who, "POST", "s/one.example/ask/", {"question": "Why?"})  # noqa: E731
        with mock.patch("ask.limits.TEAM_A_DAY", 2), mock.patch("ask.views.keys.connect", side_effect=BadInput("stop")):
            self.assertEqual([ask(p).status_code for p in (ann, cat, self.boss)], [400, 400, 400])
            res = ask(ann)
            self.assertEqual(res.status_code, 429)
            self.assertIn("Your team has asked its 2 questions for today", res.json()["error"]["message"])
            self.assertEqual([ask(self.boss).status_code for _ in range(3)], [400] * 3)


class DataTests(TeamMixin, TestCase):
    def test_the_download_holds_the_team(self):
        ann = self.member(sites=[self.one])
        self.invite("new@work.example")
        got = exports.account_json(self.boss)
        self.assertEqual([p["email"] for p in got["team"]["people"]], ["ann@work.example"])
        self.assertEqual([i["email"] for i in got["team"]["invites"]], ["new@work.example"])
        self.assertNotIn(Invite.objects.get().token_hash, str(got))
        own = self.site("ann.example", ann)
        TeamSite.objects.create(site=own, team=ann.place.team, added_by=ann)
        hers = exports.account_json(ann)
        self.assertEqual((hers["team"], hers["teams_joined"][0]["sites"]), (None, ["one.example"]))
        self.assertEqual(hers["sites_added_to_teams"][0]["site__domain"], "ann.example")
        self.assertNotIn("new@work.example", str(hers))

    def test_every_team_table_is_gone_after_removal(self):
        ann = self.member()
        TeamSite.objects.create(site=self.site("ann.example", ann), team=ann.place.team, added_by=ann)
        self.invite("new@work.example")
        removal.close(Removal.objects.create(user=self.boss))
        self.assertEqual([m.objects.count() for m in (Team, Member, Invite, TeamSite)], [0, 0, 0, 0])
        self.assertEqual([s.domain for s in access.sites_for(self.fresh(ann))], ["ann.example"])
        removal.erase(User.objects.get(pk=self.boss.pk))

    def test_a_member_who_closes_the_account_leaves_every_team(self):
        ann = self.member()
        own = self.site("ann.example", ann)
        TeamSite.objects.create(site=own, team=ann.place.team, added_by=ann)
        removal.close(Removal.objects.create(user=ann))
        self.assertEqual((Member.objects.count(), TeamSite.objects.count()), (0, 0))
        self.assertEqual(self.get(self.boss, "team/")["mine"]["people"], [])
