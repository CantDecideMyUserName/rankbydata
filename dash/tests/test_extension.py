import json
import re
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from competitors.models import Change, CheckRun, Competitor, MonitoredPage
from dash.api import extension
from tracker.mcp import auth
from tracker.models import (
    ContentGroup, GscPageDay, GscQueryPageDay, IndexInspection, IndexPage, IndexSetting, McpCall, Note, Site,
)
from tracker.tests.test_mcp import DOMAIN, END, OTHER, seed

HERE = Path(__file__).resolve().parents[2] / "extension"
ID = "chrome-extension://" + "a" * 32
PAGE = f"https://{DOMAIN}/calculators/a"
PATHS = {"sites": "GET", "summary": "GET", "notes": "POST"}


@override_settings(EXTENSION_ORIGINS={ID})
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.other = Site.objects.create(name="Tents", domain=OTHER, gsc_property=f"https://{OTHER}/")
        seed(self.site)
        self.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        self.key, self.raw = auth.new_key(self.user, "Read")
        self.wkey, self.wraw = auth.new_key(self.user, "Write", level="change")
        self.c = Client()

    def ask(self, name, raw=None, method=None, headers=None, **data):
        method = method or PATHS[name]
        head = dict(headers or {})
        if raw != "":
            head["Authorization"] = f"Bearer {raw or self.raw}"
        path = f"/api/extension/{name}/"
        if method == "GET":
            return self.c.get(path, data, headers=head)
        return self.c.generic(method, path, json.dumps(data), content_type="application/json", headers=head)

    def summary(self, **data):
        res = self.ask("summary", **{"site": DOMAIN, **data})
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()


class KeyTests(Base):
    def refused(self, raw):
        for name in PATHS:
            res = self.ask(name, raw, site=DOMAIN, title="x", date="2026-11-01")
            self.assertEqual(res.status_code, 401, name)
            self.assertIn("invalid_token", res["WWW-Authenticate"])
            self.assertNotIn(DOMAIN, res.content.decode())
        self.assertFalse(Note.objects.exists())

    def test_no_key_and_a_wrong_key(self):
        self.refused("")
        self.refused("rtk_" + "x" * 43)

    def test_a_login_is_not_a_key(self):
        self.c.force_login(self.user)
        self.refused("")

    def test_a_revoked_key_and_a_closed_account(self):
        self.key.revoked = timezone.now()
        self.key.save()
        self.refused(self.raw)
        User.objects.update(is_active=False)
        self.refused(self.wraw)

    def test_the_key_is_never_sent_back(self):
        for name in ("sites", "summary"):
            self.assertNotIn(self.raw, self.ask(name, site=DOMAIN).content.decode())

    def test_a_key_for_one_site_sees_one_site(self):
        _, raw = auth.new_key(self.user, "One", sites=[self.other])
        self.assertEqual([s["domain"] for s in self.ask("sites", raw).json()["sites"]], [OTHER])
        gone = self.ask("summary", raw, site="nowhere.example")
        res = self.ask("summary", raw, site=DOMAIN)
        self.assertEqual((res.status_code, res.content), (404, gone.content))

    def test_too_many_calls(self):
        with mock.patch.object(extension, "PER_MINUTE", 2):
            codes = [self.ask("sites").status_code for _ in range(3)]
            self.assertEqual(codes, [200, 200, 429])
            self.assertEqual(self.ask("sites")["Retry-After"], "60")
            # counted per key
            self.assertEqual(self.ask("sites", self.wraw).status_code, 200)

    def test_other_methods(self):
        for name, method in PATHS.items():
            res = self.ask(name, method="POST" if method == "GET" else "GET")
            self.assertEqual((res.status_code, res["Allow"]), (405, method))


class OriginTests(Base):
    def test_only_our_extension(self):
        for origin in ("https://evil.example", "chrome-extension://" + "b" * 32, "null", f"https://{DOMAIN}", ID + ".x"):
            for name, method in PATHS.items():
                for m in (method, "OPTIONS"):
                    res = self.ask(name, self.wraw, method=m, headers={"Origin": origin}, site=DOMAIN, title="x", date="2026-11-01")
                    self.assertEqual(res.status_code, 403, f"{m} {name} {origin}")
                    self.assertFalse(res.has_header("Access-Control-Allow-Origin"))
                    self.assertIn("Origin", res["Vary"])
        self.assertFalse(Note.objects.exists())

    def test_ours_is_named(self):
        res = self.ask("sites", headers={"Origin": ID})
        self.assertEqual((res.status_code, res["Access-Control-Allow-Origin"]), (200, ID))
        self.assertIn("Origin", res["Vary"])
        self.assertFalse(res.has_header("Access-Control-Allow-Credentials"))
        # errors must be readable too
        self.assertEqual(self.ask("sites", "", headers={"Origin": ID})["Access-Control-Allow-Origin"], ID)

    def test_the_question_before_the_call(self):
        res = self.ask("notes", "", method="OPTIONS", headers={"Origin": ID})
        self.assertEqual((res.status_code, res["Access-Control-Allow-Methods"], res["Access-Control-Allow-Headers"]),
                         (204, "POST", "authorization, content-type"))
        self.assertEqual(self.ask("notes", "", method="OPTIONS").status_code, 405)

    @override_settings(EXTENSION_ORIGINS=set())
    def test_nothing_set_allows_nothing(self):
        self.assertEqual(self.ask("sites", headers={"Origin": ID}).status_code, 403)
        self.assertEqual(self.ask("sites").status_code, 200)

    def test_answers_are_not_kept(self):
        self.assertIn("no-store", self.ask("sites")["Cache-Control"])


class SummaryTests(Base):
    def rows(self, query, clicks, before=0, page=PAGE):
        for n in range(56):
            GscQueryPageDay.objects.create(site=self.site, date=END - timedelta(days=n), query=query, page=page,
                                           clicks=clicks if n < 28 else before, impressions=10, position=2.0)

    def test_site_list(self):
        got = self.ask("sites").json()
        self.assertEqual(got["sites"], [{"domain": DOMAIN, "subdomains": True}, {"domain": OTHER, "subdomains": False}])
        self.assertFalse(got["can_write"])
        self.assertTrue(self.ask("sites", self.wraw).json()["can_write"])

    def test_the_whole_site(self):
        d = self.summary()
        self.assertIsNone(d["page"])
        self.assertEqual(d["numbers"]["totals"]["clicks"], {"now": 40 * 28, "before": 40 * 28})
        self.assertEqual(len(d["numbers"]["now"]["clicks"]), 28)
        self.assertEqual(d["queries"]["top"][0]["query"], "trail pass calculator")
        self.assertEqual(d["links"]["open"], f"/{DOMAIN}/google/?range=28d")

    def test_one_page(self):
        d = self.summary(page=PAGE)
        self.assertEqual((d["page"], d["numbers"]["totals"]["clicks"]["now"]), (PAGE, 15 * 28))
        self.assertIn("f=page%3Aequals%3Ahttps", d["links"]["open"])

    def test_the_same_page_written_differently(self):
        for page in (f"{PAGE}/", f"{PAGE}?utm_source=x&gclid=1#top", f"http://www.{DOMAIN}/calculators/a", f"{PAGE}?view=2"):
            self.assertEqual(self.summary(page=page)["page"], PAGE, page)
        GscPageDay.objects.create(site=self.site, date=END, page=f"{PAGE}?view=2", clicks=1, impressions=9, position=1)
        self.assertEqual(self.summary(page=f"{PAGE}?view=2")["page"], f"{PAGE}?view=2")

    def test_a_page_google_never_showed(self):
        d = self.summary(page=f"https://{DOMAIN}/new")
        self.assertEqual((d["page"], d["numbers"]["totals"]["impressions"]["now"], d["queries"]["top"]),
                         (f"https://{DOMAIN}/new", 0, []))

    def test_a_page_of_another_site(self):
        for page in ("https://evil.example/", f"https://{DOMAIN}.evil.example/", f"https://not{DOMAIN}/", "javascript:alert(1)",
                     f"ftp://{DOMAIN}/", "https://[bad", "x" * 3000):
            self.assertEqual(self.ask("summary", site=DOMAIN, page=page).status_code, 400, page)
        self.assertEqual(self.ask("summary", site=DOMAIN, page=f"https://blog.{DOMAIN}/").status_code, 200)
        self.assertEqual(self.ask("summary", site=OTHER, page=f"https://blog.{OTHER}/").status_code, 400)

    def test_a_site_without_numbers(self):
        bing = Site.objects.create(name="Bing only", domain="bing.example", bing_site_url="https://bing.example/")
        Note.objects.create(site=bing, author=self.user, title="Here", date=END)
        for site in (self.other, bing):
            for page in ("", f"https://{site.domain}/a"):
                d = self.summary(site=site.domain, page=page)
                self.assertTrue(d["numbers"]["empty"] or not d["numbers"]["totals"]["clicks"]["now"])
        self.assertEqual([n["title"] for n in d["notes"]], ["Here"])

    def test_ranges(self):
        self.assertEqual(self.ask("summary", site=DOMAIN, range="5y").status_code, 400)
        self.assertEqual(self.summary(range="7d")["numbers"]["totals"]["clicks"]["now"], 40 * 7)

    def test_growing_and_falling_by_clicks(self):
        self.rows("small but double", 2, 1)
        self.rows("big winner", 30, 20)
        self.rows("big loser", 5, 50)
        self.rows("gone", 0, 3)
        q = self.summary(page=PAGE)["queries"]
        self.assertEqual([r["query"] for r in q["top"]][:2], ["big winner", "big loser"])
        self.assertEqual([(r["query"], r["change"]) for r in q["growing"]], [("big winner", 280), ("small but double", 28)])
        self.assertEqual([(r["query"], r["change"]) for r in q["falling"]], [("big loser", -45 * 28), ("gone", -84)])

    def test_notes_that_touch_the_page(self):
        group = ContentGroup.objects.create(site=self.site, name="Calculators", rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        make = lambda title, **kw: Note.objects.create(site=self.site, author=self.user, title=title, date=END, **kw)
        make("Everywhere")
        make("Here", scope="pages", pages=PAGE)
        make("Elsewhere", scope="pages", pages=f"https://{DOMAIN}/")
        make("Section", scope="group", content_group=group)
        Note.objects.create(site=self.other, author=self.user, title="Other site", date=END)
        self.assertEqual({n["title"]: n["on"] for n in self.summary(page=PAGE)["notes"]},
                         {"Everywhere": "All pages", "Here": "This page", "Section": "Calculators"})
        self.assertEqual({n["title"] for n in self.summary()["notes"]}, {"Everywhere", "Here", "Elsewhere", "Section"})

    def test_last_page_change(self):
        self.assertEqual(self.summary()["changes"], {"watched": False, "last": None})
        at = datetime(2026, 11, 10, tzinfo=dt_timezone.utc)
        for own, domain in ((True, DOMAIN), (False, "rival.example")):
            comp = Competitor.objects.create(site=self.site, name=domain, domain=domain, is_own_site=own)
            run = CheckRun.objects.create(competitor=comp, started=at, finished=at)
            for n, path in enumerate(("/calculators/a", "/b")):
                page = MonitoredPage.objects.create(competitor=comp, url=f"https://{domain}{path}", first_seen=at)
                Change.objects.create(competitor=comp, page=page, check_run=run, kind=Change.UPDATED, severity=Change.IMPORTANT,
                                      detected_at=at + timedelta(days=n + 5 * (not own)), triage_label=Change.MEANINGFUL,
                                      triage_summary=f"Changed {domain}{path}")
                Change.objects.create(competitor=comp, page=page, check_run=run, kind=Change.UPDATED, severity=Change.MINOR,
                                      detected_at=at + timedelta(days=9), triage_label=Change.AUTOMATED, triage_summary="Noise")
        self.assertEqual(self.summary()["changes"]["last"]["text"], f"Changed {DOMAIN}/b")
        page = self.summary(page=f"{PAGE}/")["changes"]
        self.assertEqual((page["watched"], page["last"]["text"], page["last"]["url"]), (True, f"Changed {DOMAIN}/calculators/a", PAGE))

    def test_indexing(self):
        self.assertEqual(self.summary(page=PAGE)["index"], {"off": True})
        IndexSetting.objects.create(site=self.site, enabled=True)
        self.assertEqual(self.summary(page=PAGE)["index"], {"off": False, "status": None})
        now = timezone.now()
        page = IndexPage.objects.create(site=self.site, url=PAGE, first_seen=now)
        self.assertEqual(self.summary(page=PAGE)["index"]["status"], "pending")
        page.latest = IndexInspection.objects.create(page=page, inspected_at=now, checked_at=now, status="crawled",
                                                     coverage_state="Crawled - currently not indexed", last_crawl=now)
        page.save()
        got = self.summary(page=PAGE)["index"]
        self.assertEqual((got["status"], got["says"]), ("crawled", "Crawled - currently not indexed"))
        whole = self.summary()["index"]
        self.assertEqual((whole["indexed"], whole["checked"], whole["pages"]), (0, 1, 1))


class NoteTests(Base):
    def add(self, raw=None, **data):
        return self.ask("notes", raw or self.wraw, **{"site": DOMAIN, "title": "New title", "date": "2026-11-01", **data})

    def test_add_for_a_page_and_the_site(self):
        res = self.add(page=f"{PAGE}/?utm_source=x", text="Shorter")
        self.assertEqual(res.json()["note"], {"date": "2026-11-01", "title": "New title", "text": "Shorter", "on": "This page"})
        self.assertEqual(self.add().json()["note"]["on"], "All pages")
        self.assertEqual([(n.scope, n.pages, n.author) for n in Note.objects.order_by("id")],
                         [("pages", PAGE, self.user), ("site", "", self.user)])
        self.assertEqual(McpCall.objects.filter(tool="create_note", status="done").count(), McpCall.objects.count())

    def test_a_read_key_cannot_write(self):
        res = self.add(self.raw)
        self.assertEqual((res.status_code, res.json()["error"]["code"]), (403, "read_only"))
        self.assertFalse(Note.objects.exists())
        self.assertFalse(self.summary()["can_note"])

    def test_someone_who_may_only_look(self):
        with mock.patch.object(extension, "can_edit", return_value=False):
            self.assertEqual(self.add().status_code, 403)
            self.assertFalse(self.ask("summary", self.wraw, site=DOMAIN).json()["can_note"])
        self.assertFalse(Note.objects.exists())

    def test_wrong_input(self):
        for bad in ({"title": ""}, {"title": "x" * 201}, {"title": None}, {"date": "soon"}, {"date": "2099-01-01"}, {"date": None},
                    {"page": "https://evil.example/"}, {"page": ["x"]}):
            res = self.add(**bad)
            self.assertEqual(res.status_code, 400, bad)
            self.assertTrue(res.json()["error"]["message"])
        self.assertEqual(self.add(site="nowhere.example").status_code, 404)
        self.assertFalse(Note.objects.exists())


class PackageTests(SimpleTestCase):
    def test_smallest_permissions(self):
        m = json.loads((HERE / "manifest.json").read_text())
        self.assertEqual((m["manifest_version"], m["permissions"], m["host_permissions"]),
                         (3, ["activeTab", "storage"], ["http://127.0.0.1/*"]))
        self.assertFalse({"content_scripts", "background", "optional_permissions", "optional_host_permissions", "externally_connectable",
                          "web_accessible_resources"} & set(m))
        self.assertLessEqual(len(m["description"]), 132)
        for size, name in m["icons"].items():
            head = (HERE / name).read_bytes()[:24]
            self.assertEqual((int.from_bytes(head[16:20]), int.from_bytes(head[20:24])), (int(size), int(size)))

    def test_no_code_or_calls_from_elsewhere(self):
        for f in [*HERE.glob("*.js"), *HERE.glob("*.html"), *HERE.glob("*.css")]:
            text = f.read_text()
            hosts = set(re.findall(r"https?://(\w[\w.-]*)", text)) - {"www.w3.org"}
            self.assertLessEqual(hosts, {"127.0.0.1", "rank.example.com"}, f.name)
            self.assertIsNone(re.search(r"\beval\(|new Function|<script(?![^>]*src=\"\w+\.js\")", text), f.name)
            if f.name != "icons.js":
                self.assertNotIn("innerHTML", text, f.name)
            if f.name != "api.js":
                self.assertNotIn("fetch(", text, f.name)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_sites_are_compared_in_the_browser(self):
        code = f"""
import {{ pageOf, siteOf }} from {json.dumps((HERE / "sites.js").as_uri())};
const sites = [{{domain: "shop.com", subdomains: true}}, {{domain: "blog.shop.com", subdomains: false}}, {{domain: "www.one.org", subdomains: false}}];
const at = (u) => {{ const p = pageOf(u); return p && (siteOf(p, sites)?.domain ?? "none"); }};
console.log(JSON.stringify([
  "https://shop.com/a", "https://www.shop.com/", "https://eu.shop.com/", "https://blog.shop.com/x", "https://one.org/", "https://eu.one.org/",
  "https://notshop.com/", "https://shop.com.evil.net/", "https://bank.net/?u=https://shop.com/", "chrome://settings", "file:///shop.com",
  "about:blank", "", undefined].map(at).concat(pageOf("https://me:pw@shop.com/a?b=1#secret").href)));
"""
        out = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [
            "shop.com", "shop.com", "shop.com", "blog.shop.com", "www.one.org", "none", "none", "none", "none", None, None, None, None, None,
            "https://shop.com/a?b=1"])
