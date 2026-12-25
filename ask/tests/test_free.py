from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from ask import free, keys, limits
from ask.models import AiUse, AskSlot
from tracker.models import GoogleConnection, Portfolio

from .base import CLAUDE_KEY, MINE, OPENAI_KEY, SERVER_KEY, THEIRS, AskCase

URL, AGREE = "/api/ai-key/", "/api/ai-key/agree/"


class FreeTests(AskCase):
    def state(self):
        return self.client.get(URL).json()["free"]

    def test_consent_comes_first(self):
        message = self.refused(self.ask(), 409, "ai_consent_needed")
        self.assertIn("Host AI", message)
        self.assertEqual(self.script.opened, [])
        # the panel sends no body
        body = self.client.generic("POST", AGREE).json()
        self.assertTrue(body["free"]["agreed"])
        self.assertEqual(self.lines(self.ask())[-1]["type"], "done")
        self.assertEqual(self.script.opened, [("Server", SERVER_KEY, "house-model")])
        self.assertIsNone(self.client.delete(AGREE).json()["free"]["agreed"])
        self.refused(self.ask(), 409, "ai_consent_needed")
        self.assertEqual(len(self.script.opened), 1)

    def test_a_new_company_needs_a_new_yes(self):
        self.agree()
        with override_settings(AI_HOST_NAME="Someone Else"):
            self.assertIsNone(self.state()["agreed"])
            self.assertIn("Someone Else", self.refused(self.ask(), 409, "ai_consent_needed"))
            # an old screen shows the old name
            self.refused(self.send("POST", AGREE, {"provider": "Host AI"}), 409, "ai_consent_needed")
            self.send("POST", AGREE, {"provider": "Someone Else"})
            self.assertEqual(self.lines(self.ask())[-1]["type"], "done")
        self.refused(self.ask(), 409, "ai_consent_needed")

    @override_settings(AI_HOST_NAME="")
    def test_an_unnamed_company_gets_nothing(self):
        self.agree()
        self.assertIsNone(self.state())
        self.refused(self.ask(), 409, "no_ai_key")
        self.refused(self.send("POST", AGREE), 409, "no_ai_key")
        with override_settings(DEEPSEEK_BASE_URL="https://api.deepseek.com/v1"):
            self.assertEqual(self.state()["provider"], "DeepSeek")
        self.client.force_login(self.boss)
        self.assertEqual(self.lines(self.ask(domain="house.example"))[-1]["type"], "done")
        self.assertEqual(self.state()["provider"], "")

    def test_only_answers_count(self):
        self.agree()
        self.lines(self.ask())
        self.assertEqual((self.state()["used"], self.state()["left"]), (1, 2))
        for bad in ("ai_failed", "", RuntimeError("x"), "ai_declined"):
            self.script.turns = [bad]
            with self.assertLogs(level="WARNING") if isinstance(bad, Exception) else mock.MagicMock():
                self.assertEqual(self.lines(self.ask())[-1]["type"], "error")
        self.assertEqual(self.state()["used"], 1)

    def test_leaving_early(self):
        self.agree()
        # texts read before leaving
        for read, used in ((0, 0), (1, 0), (20, 1)):
            self.script.turns = ["Clicks fell from 560 to 280 in the last month. " * 12]
            res = self.ask()
            stream = iter(res.streaming_content)
            while read:
                read -= b'"type": "text"' in next(stream)
            res.close()
            self.assertEqual(self.state()["used"], used)

    def test_used_up(self):
        self.agree()
        for _ in range(3):
            self.assertEqual(self.lines(self.ask())[-1]["type"], "done")
        message = self.refused(self.ask(), 409, "free_used_up")
        self.assertIn("own AI key", message)
        self.assertEqual(self.state(), {**self.state(), "limit": 3, "used": 3, "left": 0})
        self.assertEqual(len(self.script.opened), 3)
        # no point asking for consent
        free.withdraw(self.me)
        self.refused(self.ask(), 409, "free_used_up")

    def test_own_key_takes_over(self):
        self.agree()
        self.lines(self.ask())
        self.send("PUT", URL, {"provider": "claude", "key": CLAUDE_KEY})
        self.script.opened.clear()
        for _ in range(4):
            self.assertEqual(self.lines(self.ask())[-1]["type"], "done")
        self.assertEqual({(name, key) for name, key, _ in self.script.opened}, {("Claude", CLAUDE_KEY)})
        self.assertEqual(self.state()["used"], 1)
        # saving the key was the consent
        free.withdraw(self.me)
        self.assertEqual(self.lines(self.ask())[-1]["type"], "done")
        self.client.delete(URL)
        self.refused(self.ask(), 409, "ai_consent_needed")

    def test_two_requests_for_the_last_one(self):
        self.agree()
        AiUse.objects.update(free_used=2)
        # both saw one left
        with mock.patch.object(free, "left", return_value=1):
            first = self.ask()
            self.assertEqual(first.status_code, 200)
            AskSlot.objects.all().delete()
            self.refused(self.ask(), 409, "free_used_up")
        self.assertEqual(AiUse.objects.get(user=self.me).free_used, 3)
        self.lines(first)
        self.assertEqual(AiUse.objects.get(user=self.me).free_used, 3)

    def test_reserve_never_passes_the_limit(self):
        self.assertEqual([free.reserve(self.me) for _ in range(5)], [True] * 3 + [False] * 2)
        for _ in range(5):
            free.refund(self.me.pk)
        self.assertEqual(AiUse.objects.get(user=self.me).free_used, 0)

    def test_a_killed_request_gives_its_question_back(self):
        slot = limits.take_slot(self.me, counted=True)
        self.assertEqual(self.state()["used"], 1)
        AskSlot.objects.update(expires=timezone.now() - timedelta(seconds=1))
        limits._clear_stale()
        limits.free_slot(slot, refund=True)
        self.assertEqual(self.state()["used"], 0)

    def test_admins_are_not_counted(self):
        self.client.force_login(self.boss)
        for _ in range(5):
            self.assertEqual(self.lines(self.ask(domain="house.example"))[-1]["type"], "done")
        self.assertEqual(self.state(), {"limit": None, "used": 0, "left": None, "provider": "Host AI", "agreed": True})
        self.assertFalse(AiUse.objects.exists())

    def test_an_admin_needs_the_people_consent(self):
        self.client.force_login(self.boss)
        self.refused(self.ask(domain=THEIRS), 409, "ai_owner_consent")
        self.agree(self.boss)
        self.refused(self.ask(domain=THEIRS), 409, "ai_owner_consent")
        self.assertEqual(self.script.opened, [])
        self.agree(self.other)
        self.assertEqual(self.lines(self.ask(domain=THEIRS))[-1]["type"], "done")

    def test_data_left_by_a_person_stays_off(self):
        GoogleConnection.objects.filter(owner=self.other).delete()
        self.theirs.refresh_from_db()
        self.assertEqual((self.theirs.google_conn, self.theirs.gsc_property), (None, ""))
        self.client.force_login(self.boss)
        self.refused(self.ask(domain=THEIRS), 409, "ai_owner_consent")
        self.assertEqual(self.script.opened, [])

    def test_a_shared_site_uses_the_viewers_consent(self):
        folder = Portfolio.objects.create(owner=self.boss, name="Clients")
        folder.sites.set([self.house, self.theirs])
        folder.shared_with.add(self.me)
        self.refused(self.ask(domain="house.example"), 409, "ai_consent_needed")
        self.agree()
        self.assertEqual(self.lines(self.ask(domain="house.example"))[-1]["type"], "done")
        self.refused(self.ask(domain=THEIRS), 409, "ai_owner_consent")

    @override_settings(DEEPSEEK_API_KEY="")
    def test_no_key_anywhere(self):
        self.agree()
        self.refused(self.ask(), 409, "no_ai_key")
        self.refused(self.send("POST", AGREE), 409, "no_ai_key")
        self.assertIsNone(self.state())
        self.client.force_login(self.boss)
        self.refused(self.ask(domain="house.example"), 409, "no_ai_key")

    def test_consent_is_personal_and_goes_with_the_account(self):
        self.agree(self.other)
        self.refused(self.ask(), 409, "ai_consent_needed")
        self.own_key(key=OPENAI_KEY, provider="openai")
        get_user_model().objects.filter(pk=self.other.pk).delete()
        self.assertFalse(AiUse.objects.filter(user_id=self.other.pk).exists())
        self.assertEqual(keys.find(self.me).hint, OPENAI_KEY[-4:])
        self.assertEqual(self.lines(self.ask(domain=MINE))[-1]["type"], "done")
