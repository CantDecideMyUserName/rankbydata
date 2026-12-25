import csv
import io
import json
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts import removal
from accounts.tests.fake import PASSWORD
from measure.models import Answer, AnswerKey, AnswerPrompt, AnswerSite, SpeedRecord, SpeedSite
from tracker.models import BingConnection, Site

from .base import SiteMixin

TABLES = {"speed_site", "speed_record", "answer_site", "answer_prompt", "answer"}


class DataTests(SiteMixin, TestCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        setting = override_settings(EXPORT_DIR=Path(folder.name) / "exports")
        setting.enable()
        self.addCleanup(setting.disable)
        patch = mock.patch("tracker.connections.service.spawn")
        patch.start()
        self.addCleanup(patch.stop)
        self.fill(self.site, self.me, "mine")
        bob = User.objects.create_user("bob")
        conn = BingConnection.objects.create(owner=bob, secret="x")
        self.other = Site.objects.create(name="Bob", domain="bob.example", bing_conn=conn)
        self.fill(self.other, bob, "bobs")

    def fill(self, site, user, word):
        SpeedSite.objects.create(site=site, origin=f"https://{site.domain}")
        SpeedRecord.objects.create(site=site, url=f"https://{site.domain}/{word}", device="PHONE")
        AnswerKey.objects.create(user=user, company="claude", secret=f"gAAAA-{word}-key", hint="WXYZ")
        AnswerSite.objects.create(site=site, by=user, names=[word])
        q = AnswerPrompt.objects.create(site=site, text=f"{word} question?")
        Answer.objects.create(site=site, prompt=q, company="claude", text=f"{word} answer")

    def rows(self):
        return {m.__name__: m.objects.count() for m in apps.get_app_config("measure").get_models()}

    def test_the_download_has_all_of_it(self):
        self.client.post("/api/account/export/", "{}", content_type="application/json")
        call_command("account_export", "--user", str(self.me.pk))
        res = self.client.get("/api/account/export/file/")
        zf = zipfile.ZipFile(io.BytesIO(b"".join(res.streaming_content)))
        names = {n.removeprefix("sites/shop.example/").removesuffix(".csv") for n in zf.namelist()}
        self.assertLessEqual(TABLES, names)
        rows = list(csv.DictReader(io.StringIO(zf.read("sites/shop.example/answer.csv").decode())))
        self.assertEqual([r["text"] for r in rows], ["mine answer"])
        keys = json.loads(zf.read("account.json"))["ai_answer_keys"]
        self.assertEqual([k["company"] for k in keys], ["claude"])
        everything = b"".join(zf.read(n) for n in zf.namelist()).decode()
        self.assertNotIn("gAAAA", everything)
        self.assertNotIn("bobs", everything)

    def test_a_removed_site_leaves_nothing(self):
        removal.remove_site(self.site)
        removal.purge_sites()
        # the key belongs to the person
        self.assertEqual(self.rows(), {n: 2 if n == "AnswerKey" else 1 for n in self.rows()})
        self.assertEqual(Answer.objects.get().text, "bobs answer")

    def test_a_deleted_account_leaves_nothing(self):
        res = self.client.post("/api/account/delete/", json.dumps({"password": PASSWORD, "confirm": "walker@example.com"}),
                               content_type="application/json")
        self.assertLess(res.status_code, 300, res.content)
        call_command("account_cleanup", stdout=io.StringIO())
        self.assertFalse(User.objects.filter(pk=self.me.pk).exists())
        self.assertEqual(self.rows(), dict.fromkeys(self.rows(), 1))
