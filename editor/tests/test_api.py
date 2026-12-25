import json
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone

from accounts import exports
from accounts.models import DataExport
from accounts.tests.fake import LoginMixin
from competitors.models import Change
from editor import clean
from editor.models import Draft, Version
from tracker.models import BingConnection, Site

from .base import HOME, EditorCase

TRAP = '<p onclick="x()">Hi <script>alert(1)</script><a href="javascript:alert(1)">there</a></p><img src=x onerror=x()>'
SAFE = "<p>Hi there</p>"


class ApiTests(LoginMixin, EditorCase):
    def setUp(self):
        super().setUp()
        self.ann = User.objects.create_user("ann", password="not-used-123")
        self.site.bing_conn = BingConnection.objects.create(owner=self.ann, secret="x")
        self.site.save()
        self.client.force_login(self.ann)

    def api(self, path="", method="get", data=None, site="mine.com"):
        if method == "get":
            return self.client.get(f"/api/s/{site}/editor/{path}", data or {})
        return self.client.generic(method.upper(), f"/api/s/{site}/editor/{path}", json.dumps(data or {}),
                                   content_type="application/json")

    def new(self, **data):
        res = self.api("drafts/", "post", {"page": f"{HOME}/sheds", **data})
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()["draft"]

    def test_start_page(self):
        out = self.api().json()
        self.assertTrue(out["watched"] and out["can_edit"])
        self.assertEqual(out["rows"][0]["page"], f"{HOME}/roofs")
        self.assertEqual([r["page"] for r in self.api(data={"q": "SHEDS IN"}).json()["rows"]], [f"{HOME}/sheds"])
        self.assertEqual(self.api(data={"p": "99"}).json()["page"], 1)
        self.new()
        self.assertEqual([d["page"] for d in self.api().json()["drafts"]], [f"{HOME}/sheds"])

    def test_start_without_a_watched_site(self):
        self.own.delete()
        out = self.api().json()
        self.assertEqual((out["watched"], out["rows"]), (False, []))
        self.assertEqual(self.api("open/", data={"query": "sheds"}).status_code, 200)

    def test_page_opens_with_its_live_text_and_saves_nothing(self):
        out = self.api("open/", data={"page": f"{HOME}/sheds"}).json()
        self.assertEqual((out["draft"]["id"], out["draft"]["title"]), (None, "Sheds in the rain"))
        self.assertEqual(out["draft"]["html"], out["live"]["html"])
        more = self.api("data/", data={"page": f"{HOME}/sheds"}).json()
        self.assertNotIn("phrases", more)
        self.assertEqual(more["state"], more["live"])
        self.assertFalse(Draft.objects.exists())

    def test_unknown_things_are_not_found(self):
        for path, data in (("open/", {"page": "https://other.com/"}), ("open/", {"page": "file:///etc/passwd"}),
                           ("open/", {"draft": "999"}), ("open/", {"draft": "\u00b2"}), ("open/", {"draft": "9" * 40}),
                           ("data/", {"draft": "x"}), ("drafts/999/", None), ("drafts/999/compare/", None)):
            res = self.api(path, data=data)
            self.assertEqual((res.status_code, res.json()["error"]["code"]), (404, "not_found"), (path, data))

    def test_saved_text_is_cleaned(self):
        draft = self.new(html=TRAP, title="  <b>T</b> \n x ")
        self.assertEqual((draft["html"], draft["title"]), (SAFE, "<b>T</b> x"))
        out = self.api(f"drafts/{draft['id']}/", "patch", {"html": TRAP + "<p>x</p>", "rev": draft["rev"]}).json()
        self.assertEqual(out["draft"]["html"], f"{SAFE}\n<p>x</p>")
        self.assertEqual(self.api("tidy/", "post", {"html": TRAP}).json()["html"], SAFE)

    def test_an_old_window_cannot_write_over(self):
        draft = self.new()
        path = f"drafts/{draft['id']}/"
        self.assertEqual(self.api(path, "patch", {"title": "One", "rev": draft["rev"]}).status_code, 200)
        for rev in (draft["rev"], None, "2", 0):
            res = self.api(path, "patch", {"title": "Two", "rev": rev})
            self.assertEqual((res.status_code, res.json()["error"]["code"]), (409, "changed"))
        self.assertEqual(Draft.objects.get().title, "One")

    def test_versions(self):
        draft = self.new(html="<p>First</p>")
        path = f"drafts/{draft['id']}/"
        self.assertFalse(draft["saved"])
        out = self.api(f"{path}versions/", "post").json()
        self.assertEqual((out["draft"]["version"], out["draft"]["saved"]), (1, True))
        self.api(f"{path}versions/", "post")
        self.assertEqual(Version.objects.count(), 1)
        self.api(path, "patch", {"html": "<p>Second</p>", "rev": draft["rev"]})
        out = self.api(f"{path}restore/", "post", {"version": "1"}).json()
        self.assertEqual(out["draft"]["html"], "<p>First</p>")
        self.assertEqual([(v["number"], v["words"]) for v in self.api(f"{path}versions/").json()["versions"]],
                         [(2, 1), (1, 1)])
        self.assertEqual(Version.objects.get(number=2).html, "<p>Second</p>")
        self.assertEqual(self.api(f"{path}restore/", "post", {"version": "9"}).status_code, 404)

    def test_compare_with_the_live_page(self):
        draft = self.new(title="Other")
        out = self.api(f"drafts/{draft['id']}/compare/").json()
        self.assertTrue(all(r["same"] for r in out["rows"]))
        self.assertFalse(out["title"]["same"])
        self.page("/sheds", status=404)
        self.live.snapshots.all().delete()
        self.assertEqual(self.api(f"drafts/{draft['id']}/compare/").status_code, 404)

    def test_downloads(self):
        draft = self.new(html="<h2>Head</h2><p>Text</p>", title="T", description="D")
        want = {"md": "## Head", "html": "<h2>Head</h2>", "doc": "<strong>Title:</strong> T"}
        for kind, part in want.items():
            self.assertIn(part, self.api(f"drafts/{draft['id']}/export/", data={"kind": kind}).json()["text"])
        self.assertEqual(self.api(f"drafts/{draft['id']}/export/", data={"kind": "exe"}).status_code, 400)

    def test_new_page_gets_its_address_later(self):
        draft = self.api("drafts/", "post", {"query": "metal shed", "html": "<p>Text</p>"}).json()["draft"]
        path = f"drafts/{draft['id']}/"
        self.assertEqual(self.api(path, "patch", {"page": f"{HOME}/not-read", "rev": 1}).status_code, 404)
        out = self.api(path, "patch", {"page": f"{HOME}/roofs", "rev": 1}).json()["draft"]
        self.assertEqual((out["page"], out["query"]), (f"{HOME}/roofs", "metal shed"))

    def test_a_change_found_later_is_linked(self):
        draft = self.new()
        old = Change.objects.create(competitor=self.own, page=self.live, check_run=self.last, kind=Change.UPDATED,
                                    detected_at=timezone.now() - timedelta(days=1))
        self.assertIsNone(self.api(f"drafts/{draft['id']}/").json()["draft"]["change"])
        old.pk = None
        old.detected_at = timezone.now() + timedelta(hours=1)
        old.save()
        self.assertEqual(self.api(f"drafts/{draft['id']}/").json()["draft"]["change"]["id"], old.pk)

    def test_limits(self):
        for data in ({"title": "x" * 301}, {"description": "x" * 601}, {"html": "x" * (clean.MAX_CHARS + 1)}, {"html": 5}):
            self.assertEqual(self.api("drafts/", "post", {"query": "a", **data}).status_code, 400)
        self.assertEqual(self.api("drafts/", "post", {}).status_code, 400)

    def test_viewer_reads_and_cannot_write(self):
        draft = self.new()
        with mock.patch("dash.api.editor.can_edit", return_value=False):
            self.assertFalse(self.api().json()["can_edit"])
            self.assertEqual(self.api(f"drafts/{draft['id']}/").status_code, 200)
            for path, method in (
                    ("drafts/", "post"), (f"drafts/{draft['id']}/", "patch"), (f"drafts/{draft['id']}/", "delete"),
                    (f"drafts/{draft['id']}/versions/", "post"), (f"drafts/{draft['id']}/restore/", "post"),
                    ("tidy/", "post"), ("suggest/", "post")):
                res = self.api(path, method, {"query": "a", "rev": 1, "title": "Hacked"})
                self.assertEqual((res.status_code, res.json()["error"]["code"]), (403, "read_only"), path)
        self.assertEqual(Draft.objects.get().title, "Sheds in the rain")

    def test_draft_of_another_site_of_mine_is_not_found_here(self):
        draft = self.new()
        Site.objects.create(name="Two", domain="two.com", bing_conn=self.site.bing_conn)
        self.assertEqual(self.api(f"drafts/{draft['id']}/", site="two.com").status_code, 404)
        self.assertEqual(self.api(f"drafts/{draft['id']}/", "delete", site="two.com").status_code, 404)
        self.assertTrue(Draft.objects.exists())

    def test_someone_else(self):
        draft = self.new()
        self.client.force_login(User.objects.create_user("bob", password="not-used-123"))
        for path in ("", "open/?query=a", "data/?query=a", f"drafts/{draft['id']}/", f"drafts/{draft['id']}/export/?kind=md"):
            there, nowhere = self.api(path), self.api(path, site="nowhere.com")
            self.assertEqual((there.status_code, there.json()), (404, nowhere.json()), path)

    def test_download_of_my_data_has_the_drafts(self):
        draft = self.new(title="My own title")
        self.api(f"drafts/{draft['id']}/versions/", "post")
        with mock.patch("accounts.removal.own_sites", return_value=[self.site]), \
                tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            name, _ = exports.build(DataExport(user=self.ann))
            zf = zipfile.ZipFile(Path(folder) / name)
            for table in ("draft", "version"):
                self.assertIn("My own title", zf.read(f"sites/mine.com/{table}.csv").decode())

    def test_deleting_the_site_deletes_the_drafts(self):
        draft = self.new()
        self.api(f"drafts/{draft['id']}/versions/", "post")
        Site.all_objects.get(pk=self.site.pk).delete()
        self.assertFalse(Draft.objects.exists() or Version.objects.exists())
