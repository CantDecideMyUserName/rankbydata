from importlib import import_module
from unittest import mock

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from datakeys import account, asks, jobs, keys, live
from datakeys.models import DataJob, DataKey, KeywordNumbers
from datakeys.providers import base
from datakeys.providers.base import Reply
from datakeys.providers.bing import Bing, reference
from datakeys.tests.case import Canned
from datakeys.tests.test_bing import weeks
from tracker.api.common import BadInput
from tracker.connections import actions
from tracker.crypto import encrypt
from tracker.models import BingConnection, Keyword, Site
from tracker.sources import creds

User = get_user_model()


class LinkTests(TestCase):
    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user("me", "me@mail.example")
        self.other = User.objects.create_user("other", "other@mail.example")

    def connect(self, user, secret="connected-key-0001", **data):
        return BingConnection.objects.create(owner=user, secret=encrypt(secret), **data)

    def go(self, answers, user=None):
        user = user or self.me
        site = Site.objects.filter(domain="mine.example").first()
        if site is None:
            site = Site.objects.create(name="Mine", domain="mine.example", bing_conn=user.bing_connections.first())
            self.word = Keyword.objects.create(site=site, text="dog beds")
        canned = Canned(answers)
        with mock.patch.object(base, "send", canned), mock.patch("tracker.connections.service.spawn"), \
                mock.patch.object(jobs, "sleep"):
            asked = asks.read(site, "volume", {}, live.setting(site))
            row, _ = jobs.start(user, site, "volume", asked, seen=0)
            if row:
                jobs.run(row.pk)
        self.sent = canned.sent
        return row and DataJob.objects.get(pk=row.pk)

    def shown(self, user):
        return next(t["key"] for t in account.page(user)["tools"] if t["slug"] == "bing")

    def test_a_connected_bing_answers(self):
        self.connect(self.me)
        self.assertEqual(keys.chosen(self.me, "volume").tool, "bing")
        self.assertEqual(self.go({"/GetKeywordStats": weeks([10, 10, 10, 10])}).state, "done")
        self.assertEqual(self.sent[0]["params"]["apikey"], "connected-key-0001")
        self.assertEqual(KeywordNumbers.objects.get().volume, 40)
        # Bing searches never pass as Google's
        self.word.refresh_from_db()
        self.assertIsNone(self.word.volume)
        site = self.word.site
        self.assertEqual(live.numbers(site, self.me, live.setting(site))["dog beds"]["engine"], "Bing")
        self.assertTrue(self.sent[0]["url"].startswith("https://ssl.bing.com/"))

    def test_a_repeated_question_is_not_sent(self):
        self.connect(self.me)
        for answer in (weeks([10, 10, 10, 10]), {"d": []}):
            KeywordNumbers.objects.all().delete()
            self.assertEqual(self.go({"/GetKeywordStats": answer}).state, "done")
            # a word without numbers too
            self.assertIsNone(self.go({}))
            self.assertEqual(self.sent, [])
        self.assertEqual(self.shown(self.me)["today"], 2)

    def test_the_account_says_whose_bing_it_is(self):
        self.connect(self.me)
        key = self.shown(self.me)
        self.assertEqual((key["linked"], key["today_text"]), (True, f"0 of {Bing.day:,} questions"))
        self.assertIsNone(self.shown(self.other))
        with mock.patch.object(base, "send", Canned({"/GetUserSites": {"d": []}})):
            keys.save(self.other, "bing", {"key": "typed-key-00000001"}, 10)
        key = self.shown(self.other)
        self.assertEqual((key["linked"], key["hint"], key["today"]), (False, "0001", 1))

    def test_a_refused_connection_says_what_to_do(self):
        self.connect(self.me)
        row = self.go({"/GetKeywordStats": Reply(400, {}, {"ErrorCode": 3, "Message": "ERROR!!! InvalidApiKey"})})
        self.assertEqual((row.state, row.error_code), ("failed", "key_refused"))
        self.assertIn("Connect Bing again", row.error)
        self.assertEqual(self.shown(self.me)["error"], row.error)

    def test_a_full_day_keeps_what_it_has(self):
        self.connect(self.me)
        self.go({"/GetKeywordStats": weeks([10, 10, 10, 10])})
        Keyword.objects.create(site=self.word.site, text="cat beds")
        with mock.patch.object(Bing, "day", 1):
            row = self.go({})
        self.assertEqual((row.state, row.error_code), ("failed", "limit"))
        self.assertIn("1 questions a day", row.error)
        self.assertEqual(KeywordNumbers.objects.get().text, "dog beds")
        # the connection itself is fine
        self.assertEqual(DataKey.objects.get().last_error, "")

    def test_an_account_sign_in_is_renewed_once(self):
        self.connect(self.me, kind=BingConnection.OAUTH)
        ended = Reply(400, {}, {"ErrorCode": 18, "Message": "x"})
        with mock.patch.object(creds, "bing_login", side_effect=[("old", None), ("fresh", None)]), \
                mock.patch.object(creds, "forget_current_bing") as forgot:
            self.assertEqual(self.go({"/GetKeywordStats": [ended, Reply(200, {}, weeks([1, 1, 1, 1]))]}).state, "done")
        forgot.assert_called_once()
        self.assertEqual([c["headers"]["Authorization"] for c in self.sent], ["Bearer old", "Bearer fresh"])
        self.assertTrue(all(c["url"].startswith("https://www.bing.com/webmaster/api.svc/json/") for c in self.sent))
        self.assertNotIn("apikey", self.sent[0]["params"])

    def test_a_lost_sign_in_asks_to_connect_again(self):
        conn = self.connect(self.me, kind=BingConnection.OAUTH, needs_reconnect=True)
        row = self.go({})
        self.assertEqual((row.state, row.error), ("failed", creds.BING_RECONNECT))
        self.assertEqual(DataKey.objects.get().last_error, creds.BING_RECONNECT)
        conn.save()
        self.assertEqual(DataKey.objects.get().last_error, "")

    def test_goes_with_the_connection(self):
        conn = self.connect(self.me)
        self.go({"/GetKeywordStats": weeks([10, 10, 10, 10])})
        actions.delete("bing", self.me, conn.pk)
        self.assertFalse(DataKey.objects.exists())
        self.assertFalse(KeywordNumbers.objects.exists())
        self.assertIsNone(keys.chosen(self.me, "volume"))
        self.connect(self.me)
        BingConnection.objects.all().delete()
        self.assertFalse(DataKey.objects.exists())

    def test_a_typed_key_is_left_alone(self):
        with mock.patch.object(base, "send", Canned({"/GetUserSites": {"d": []}})):
            keys.save(self.me, "bing", {"key": "typed-key-00000001"}, 10)
        typed = DataKey.objects.get().secret
        self.connect(self.me).delete()
        self.assertEqual(DataKey.objects.get().secret, typed)

    def test_nobody_reaches_another_connection(self):
        self.connect(self.other)
        for text in ("own_" + str(self.other.pk), reference(self.other.pk)[:-1] + "x"):
            with mock.patch.object(base, "send", side_effect=AssertionError("asked")), self.assertRaises(BadInput):
                keys.save(self.me, "bing", {"key": text}, 10)
        self.assertFalse(DataKey.objects.filter(user=self.me).exists())

    def test_gone_with_the_person(self):
        self.connect(self.me)
        self.me.delete()
        self.assertFalse(DataKey.objects.exists())

    def test_earlier_connections_are_linked(self):
        self.connect(self.me)
        BingConnection.objects.create(owner=self.other, secret="")
        DataKey.objects.all().delete()
        for _ in range(2):
            import_module("binglink.migrations.0001_connected").link(apps, None)
        self.assertEqual(list(DataKey.objects.values_list("user", "tool")), [(self.me.pk, "bing")])
