import csv
import io
import json
import zipfile
from pathlib import Path
from tempfile import mkdtemp

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, override_settings

from accounts import exports
from accounts.models import DataExport
from dash.pages import SITE
from moved.models import Redirect
from teams.models import Member, Team
from tracker.mcp import auth, tools
from tracker.models import GscPageDay

from .base import DOMAIN, Base, url


class ApiTests(Base):
    def rows(self):
        res = self.client.get(f"/api/s/{DOMAIN}/redirects/")
        self.assertEqual(res.status_code, 200)
        return res.json()

    def test_add_list_delete(self):
        empty = self.rows()
        self.assertEqual((empty["rows"], empty["total"], empty["limit"], empty["can_edit"]), ([], 0, 1000, True))
        one = self.send("post", old="/old", new="/new").json()
        self.assertEqual((one["added"], one["total"]), (1, 1))
        many = self.send("post", text="/a,/b\n\n/b\t/c\n/x /x\n").json()
        self.assertEqual((many["added"], many["problems"]),
                         (2, [{"line": 4, "text": "/x /x", "message": "/x points to itself."}]))
        rows = self.rows()["rows"]
        self.assertEqual([(r["old"], r["new"], r["counts_under"]) for r in rows], [
            (url("/b"), url("/c"), url("/c")), (url("/a"), url("/b"), url("/c")), (url("/old"), url("/new"), url("/new"))])
        gone = self.send("delete", ids=[r["id"] for r in rows[:2]]).json()
        self.assertEqual((gone["removed"], gone["total"]), (2, 1))

    def test_what_is_refused(self):
        for data in ({}, {"old": "/a"}, {"old": 1, "new": 2}, {"text": "  \n"}, {"text": 5}, {"old": "/a", "new": "/a"}):
            res = self.send("post", **data)
            self.assertEqual(res.status_code, 400, data)
        self.assertEqual(self.send("post", text="/a /b\n" * 1001).json()["error"]["message"],
                         "Add up to 1,000 redirects at a time.")
        for data in ({}, {"ids": []}, {"ids": "1"}, {"ids": ["1"]}, {"ids": [True]}):
            self.assertEqual(self.send("delete", **data).status_code, 400, data)
        self.assertEqual(self.client.put(f"/api/s/{DOMAIN}/redirects/").status_code, 405)

    def test_only_my_redirects(self):
        bob = User.objects.create_user("bob", password="not-used-123")
        theirs = self.fill("bobs.example", bob)
        self.move("/x /y", site=theirs)
        pk = Redirect.objects.get().pk
        self.assertEqual(self.send("delete", ids=[pk]).json()["removed"], 0)
        for method in ("get", "post", "delete"):
            theirs, nothing = (self.send(method, domain=d, old="/a", new="/b", ids=[pk]) if method != "get"
                               else self.client.get(f"/api/s/{d}/redirects/") for d in ("bobs.example", "nowhere.example"))
            self.assertEqual((theirs.status_code, theirs.content), (404, nothing.content))
        self.assertTrue(Redirect.objects.filter(pk=pk).exists())

    def test_a_viewer_can_look(self):
        self.move("/old /new")
        eve = User.objects.create_user("eve", password="not-used-123")
        Member.objects.create(team=Team.objects.create(owner=self.ann), user=eve, role="viewer", all_sites=True)
        client = Client()
        client.force_login(eve)
        seen = client.get(f"/api/s/{DOMAIN}/redirects/").json()
        self.assertEqual((seen["total"], seen["can_edit"]), (1, False))
        for method, data in (("post", {"old": "/a", "new": "/b"}), ("delete", {"ids": [seen["rows"][0]["id"]]})):
            res = self.send(method, client=client, **data)
            self.assertEqual((res.status_code, res.json()["error"]["code"]), (403, "forbidden"))
        self.assertEqual(Redirect.objects.count(), 1)
        self.assertNotContains(client.get(f"/{DOMAIN}/settings/redirects/"), "Add redirects")

    def test_the_section(self):
        self.assertIn("redirects", SITE["settings"].sections)
        res = self.client.get(f"/{DOMAIN}/settings/redirects/")
        self.assertContains(res, "the Google numbers of the old page count under the new one.")
        self.assertContains(res, "Add redirects")


class DataTests(Base):
    def test_download(self):
        self.move("/old /new")
        self.assertIn(Redirect, [model for model, _ in exports.tables()])
        folder = Path(mkdtemp())
        with override_settings(EXPORT_DIR=folder):
            DataExport.objects.create(user=self.ann)
            call_command("account_export", "--user", str(self.ann.pk), stdout=io.StringIO())
            files = [zipfile.ZipFile(p) for p in folder.rglob("*.zip")]
            self.assertEqual(len(files), 1, list(folder.rglob("*")))
            rows = list(csv.DictReader(io.StringIO(files[0].read(f"sites/{DOMAIN}/redirect.csv").decode())))
        self.assertEqual([(r["old"], r["new"]) for r in rows], [(url("/old"), url("/new"))])

    def test_gone_with_the_site(self):
        self.move("/old /new")
        self.site.delete()
        self.assertFalse(Redirect.objects.exists())


class ToolTests(Base):
    def setUp(self):
        super().setUp()
        self.key = {"change": auth.new_key(self.ann, "c", level="change")[1], "read": auth.new_key(self.ann, "r")[1]}

    def call(self, tool, level="change", **args):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        res = Client().post("/mcp/", json.dumps(body), content_type="application/json",
                            HTTP_AUTHORIZATION=f"Bearer {self.key[level]}")
        out = res.json()["result"]
        return out["content"][0]["text"] if out["isError"] else out["structuredContent"]

    def test_the_three_tools(self):
        self.assertEqual(self.call("list_redirects", domain=DOMAIN), {"redirects": [], "total": 0, "limit": 1000})
        out = self.call("add_redirects", domain=DOMAIN, redirects=[{"old": "/old", "new": "/new"}, {"old": "/new", "new": "/last"},
                                                                   {"old": "/z", "new": "/z"}])
        self.assertEqual((out["added"], out["already_there"], out["total"]), (2, 0, 2))
        self.assertEqual(out["problems"], [{"line": 3, "text": "/z\t/z", "message": "/z points to itself."}])
        rows = self.call("list_redirects", "read", domain=DOMAIN)["redirects"]
        self.assertEqual([(r["old"], r["new"], r.get("counts_under")) for r in rows],
                         [(url("/new"), url("/last"), None), (url("/old"), url("/new"), url("/last"))])
        self.assertEqual(self.call("delete_redirects", domain=DOMAIN, ids=[rows[0]["id"]]), {"removed": 1, "total": 1})

    def test_what_is_refused(self):
        self.assertEqual(self.call("add_redirects", "read", domain=DOMAIN, redirects=[{"old": "/a", "new": "/b"}]), tools.READ_ONLY)
        self.assertEqual(self.call("add_redirects", domain=DOMAIN, redirects=[{"old": "/a", "new": "/a"}]), "/a points to itself.")
        for bad in ([{"old": "/a"}], [{"old": 1, "new": "/b"}], [{"old": "/a", "new": "/b", "code": 301}]):
            self.assertEqual(self.call("add_redirects", domain=DOMAIN, redirects=bad),
                             "Each redirect needs old and new, two addresses as text.")
        self.assertIn("Site not found", self.call("list_redirects", domain="nowhere.example"))

    def test_page_rows_have_their_old_pages(self):
        self.move("/old /new")
        rows = self.call("list_pages", "read", domain=DOMAIN, start="2026-11-01", end="2026-11-28")["rows"]
        row = next(r for r in rows if r["url"] == url("/new"))
        self.assertEqual((row["clicks"], [(o["url"], o["clicks"], o["clicks_prev"]) for o in row["old_pages"]]),
                         (178, [(url("/old"), 8, 224)]))


class StoredTests(Base):
    def test_nothing_is_written(self):
        before = list(GscPageDay.objects.order_by("date", "page").values_list("date", "page", "clicks", "impressions"))
        self.move("/old /new")
        self.pages()
        self.assertEqual(before, list(GscPageDay.objects.order_by("date", "page").values_list("date", "page", "clicks", "impressions")))
