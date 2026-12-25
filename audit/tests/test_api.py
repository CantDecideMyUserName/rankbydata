import json
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import override_settings

from accounts import exports
from accounts.models import DataExport
from accounts.tests.fake import LoginMixin
from audit.models import Audit, Ignored, Problem
from tracker.models import BingConnection, Site

from .base import HOME, AuditCase


class ApiTests(LoginMixin, AuditCase):
    def setUp(self):
        super().setUp()
        self.ann = User.objects.create_user("ann", password="not-used-123")
        self.site.bing_conn = BingConnection.objects.create(owner=self.ann, secret="x")
        self.site.save()
        self.client.force_login(self.ann)

    def api(self, path="", method="get", data=None, site="mine.com"):
        extra = {"data": json.dumps(data), "content_type": "application/json"} if data is not None else {}
        return getattr(self.client, method)(f"/api/s/{site}/audit/{path}", **extra)

    def bad(self, path):
        return self.page(path, headings=[["h2", "x"]])

    def test_not_watched(self):
        self.own.delete()
        out = self.api().json()
        self.assertEqual((out["state"], out["running"]), ("off", None))
        self.assertEqual(self.api("check/").status_code, 409)
        self.spawn.assert_not_called()

    def test_waiting_for_the_first_read(self):
        self.own.runs.all().delete()
        out = self.api().json()
        self.assertEqual((out["state"], out["running"]), ("waiting", None))

    def test_a_new_read_starts_the_audit_once(self):
        for _ in range(3):
            self.assertEqual(self.api().json()["running"]["step"], "audit")
        self.spawn.assert_called_once_with(["audit_sites", "--site", "mine.com"])

    def test_page_and_lists(self):
        self.bad("/a")
        self.bad("/b")
        self.page("/c", title="")
        self.clicks("/b", clicks=7)
        self.audit()
        out = self.api().json()
        self.assertEqual((out["state"], out["pages"], out["clean"]), ("ready", 4, 3))
        self.assertEqual(out["levels"], {"critical": 0, "important": 1, "minor": 2})
        kind = out["checks"][0]
        self.assertEqual((kind["kind"], kind["pages"], kind["clicks"]), ("h1_none", 2, 7))
        self.assertTrue(kind["why"] and kind["fix"])
        rows = self.api("pages/?kind=h1_none").json()
        self.assertEqual([r["url"] for r in rows["rows"]], [f"{HOME}/b", f"{HOME}/a"])
        self.assertEqual(rows["task"]["pages"], 2)
        self.assertEqual(self.api("pages/?level=important").json()["total"], 1)
        self.assertEqual(self.api("pages/?q=/c").json()["rows"][0]["kind"], "title_none")
        self.assertEqual(self.api("pages/?show=fixed").json()["total"], 0)
        self.assertEqual(len(self.api("export/").json()["rows"]), 3)
        self.assertIn("fix", self.api("export/?kind=h1_none").json()["rows"][0])

    def test_bad_words(self):
        for path in ("pages/?kind=x", "pages/?show=x", "pages/?level=x"):
            self.assertEqual(self.api(path).status_code, 400, path)
        self.assertEqual(self.api("pages/?p=x").status_code, 200)

    def test_ignore_a_page_and_undo(self):
        self.bad("/a")
        self.bad("/b")
        self.audit()
        one = {"kind": "h1_none", "url": f"{HOME}/a"}
        for _ in range(2):
            self.assertEqual(self.api("ignore/", "post", one).status_code, 200)
        self.assertEqual(Ignored.objects.get().by, self.ann)
        self.assertEqual(self.api("pages/?kind=h1_none").json()["total"], 1)
        self.assertEqual(self.api("pages/?show=ignored").json()["total"], 1)
        self.assertEqual(self.api("ignore/", "delete", one).status_code, 200)
        self.assertEqual(self.api("pages/?kind=h1_none").json()["total"], 2)

    def test_ignore_for_the_whole_site(self):
        self.bad("/a")
        self.audit()
        self.assertEqual(self.api("ignore/", "post", {"kind": "h1_none"}).status_code, 200)
        self.assertEqual(self.api().json()["levels"]["minor"], 0)
        self.assertTrue(self.api("pages/?kind=h1_none&show=ignored").json()["whole"])
        self.api("ignore/", "delete", {"kind": "h1_none"})
        self.assertEqual(self.api().json()["levels"]["minor"], 1)

    def test_only_known_pages_and_kinds(self):
        for data, code in (({"kind": "x"}, 400), ({"kind": "h1_none", "url": f"{HOME}/zz"}, 404),
                           ({"kind": "h1_none", "url": 5}, 400), ({}, 400)):
            self.assertEqual(self.api("ignore/", "post", data).status_code, code, data)
        self.assertFalse(Ignored.objects.exists())

    def test_a_viewer_can_look_only(self):
        self.bad("/a")
        self.audit()
        with mock.patch("dash.api.audit.can_edit", return_value=False):
            self.assertFalse(self.api().json()["can_edit"])
            self.assertEqual(self.api("ignore/", "post", {"kind": "h1_none"}).status_code, 403)
            self.assertEqual(self.api("check/", "post", {}).status_code, 403)
            self.assertEqual(self.api("check/").status_code, 200)
        self.assertFalse(Ignored.objects.exists())

    def test_check_now(self):
        with mock.patch("competitors.actions.start_check", return_value=(True, "")) as go:
            self.assertEqual(self.api("check/", "post", {}).status_code, 200)
        go.assert_called_once_with(self.site, self.own)
        with mock.patch("competitors.actions.start_check", return_value=(False, "Already running")):
            out = self.api("check/", "post", {})
        self.assertEqual((out.status_code, out.json()["error"]["message"]), (409, "Already running"))

    def test_someone_else(self):
        self.client.force_login(User.objects.create_user("bob", password="not-used-123"))
        there = self.api()
        nowhere = self.api(site="nowhere.com")
        self.assertEqual((there.status_code, nowhere.status_code), (404, 404))
        self.assertEqual(there.json(), nowhere.json())

    def test_download_has_the_tables(self):
        self.bad("/a")
        self.audit()
        self.api("ignore/", "post", {"kind": "h1_none", "url": f"{HOME}/a"})
        with mock.patch("accounts.removal.own_sites", return_value=[self.site]), \
                tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            name, _ = exports.build(DataExport(user=self.ann))
            zf = zipfile.ZipFile(Path(folder) / name)
            for table in ("audit", "problem", "ignored"):
                self.assertIn(f"sites/mine.com/{table}.csv", zf.namelist())
            self.assertIn(f"{HOME}/a", zf.read("sites/mine.com/problem.csv").decode())

    def test_deleting_the_site_deletes_it_all(self):
        self.bad("/a")
        self.audit()
        self.api("ignore/", "post", {"kind": "h1_none"})
        Site.all_objects.get(pk=self.site.pk).delete()
        for model in (Audit, Problem, Ignored):
            self.assertFalse(model.objects.exists())

    def test_a_failed_start_is_not_shown_as_running(self):
        self.spawn.side_effect = OSError
        for _ in range(2):
            with self.assertLogs("audit.run") if not self.spawn.called else mock.MagicMock():
                self.assertIsNone(self.api().json()["running"])
        self.assertEqual(self.spawn.call_count, 1)
