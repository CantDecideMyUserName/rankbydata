import csv
import io
import json
import os
import re
import tempfile
import threading
import zipfile
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

import requests
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts import exports
from accounts.models import DataExport
from accounts.tests.fake import LoginMixin
from competitors.check import Checker
from competitors.models import Change, CheckRun, Competitor, MonitoredPage, Snapshot
from competitors.tests.helpers import HTML, TEXT, FakeAdapter, FakeSite, html, public_dns
from indexnow import engine
from indexnow.models import IndexNow, IndexNowPage as Page
from tracker.indexing import discovery
from tracker.models import BingConnection, IndexInspection, IndexPage, IndexSitemap, Site
from tracker.tests.test_indexing import FakeFetcher, urlset

D = "mine.com"
HOME = f"https://{D}"
SERVICE = "https://engines.test/indexnow"
TEXT_EDIT = {"main_text": [-1, 1]}
REAL_POST = requests.post


def page(title, text, robots="", more=""):
    head = f'<meta name="robots" content="{robots}">' if robots else ""
    return html(title=title, head=head, body=f"<main><h1>{title}</h1><p>{text}</p>{more}</main>")


class Base(TestCase):
    def setUp(self):
        self.site = Site.objects.create(name="Mine", domain=D)
        self.key = engine.key_for(self.site)
        self.routes, self.posts, self.replies = {}, [], []
        self.web = FakeAdapter(self.routes)

        def session():
            s = requests.Session()
            s.mount("https://", self.web)
            s.mount("http://", self.web)
            return s

        def post(url, json=None, **kw):
            self.posts.append((url, json, kw))
            code, headers = self.replies.pop(0) if self.replies else (200, {})
            if code is None:
                raise requests.ConnectionError("no")
            r = requests.Response()
            r.status_code = code
            r.headers.update(headers)
            return r

        for patch in (mock.patch("competitors.fetch.make_session", session), public_dns(),
                      mock.patch("indexnow.engine.requests.post", post),
                      mock.patch.dict(os.environ, {"INDEXNOW_URL": SERVICE}),
                      mock.patch("competitors.fetch.Fetcher._wait"), mock.patch("indexnow.engine.service.spawn")):
            self.addCleanup(patch.stop)
            self.spawn = patch.start()

    def file(self, host=D, status=200, text=None, headers=TEXT):
        self.routes[f"https://{host}/{self.key}.txt"] = (status, headers, self.key if text is None else text)

    def turn_on(self, **kw):
        self.file()
        row = engine.switch(engine.setting(self.site, save=True), True)
        self.assertTrue(row.on, row.problem)
        IndexNow.objects.update(since=timezone.now() - timedelta(days=2), **kw)
        return IndexNow.objects.get()

    def own(self):
        self.mine = Competitor.objects.create(site=self.site, name="Mine", domain=D, is_own_site=True)
        now = timezone.now()
        self.checked = CheckRun.objects.create(competitor=self.mine, started=now, finished=now)

    def change(self, path, kind=Change.UPDATED, run=None, competitor=None, is_file=False, **kw):
        mine = competitor or self.mine
        page, _ = MonitoredPage.objects.get_or_create(competitor=mine, url=path if "://" in path else HOME + path,
                                                      defaults={"first_seen": timezone.now(), "is_file": is_file})
        kw.setdefault("detected_at", timezone.now())
        kw.setdefault("field_stats", TEXT_EDIT if kind == Change.UPDATED else {})
        return Change.objects.create(competitor=mine, page=page, check_run=run or self.checked, kind=kind, **kw)

    def run_all(self):
        out = io.StringIO()
        call_command("send_indexnow", stdout=out, stderr=out)
        return out.getvalue()

    def later(self, **ago):
        gone = timedelta(**ago)
        IndexNow.objects.update(next_at=None)
        for p in Page.objects.filter(sent_at__isnull=False):
            Page.objects.filter(pk=p.pk).update(sent_at=p.sent_at - gone, found_at=p.found_at - gone)


class KeyTests(Base):
    def test_key_fits_the_protocol(self):
        self.assertRegex(self.key, r"^[a-zA-Z0-9-]{8,128}$")
        self.assertEqual(self.key, engine.key_for(self.site), "the file stays good")
        self.assertNotEqual(self.key, engine.key_for(Site.objects.create(name="B", domain="b.com")))

    def test_off_until_the_file_is_there(self):
        gone, long = "<html>" + "x" * 5000, "<!doctype html>" + "x" * 200_000
        for route, said in (
            ((404, {}, ""), "no file"), ((404, HTML, gone), "no file"), ((410, HTML, long), "no file"),
            ((403, {}, ""), "firewall"), ((403, {"cf-mitigated": "challenge"}, gone), "Bot Fight Mode"),
            ((200, TEXT, "hello"), "another text"), ((200, TEXT, self.key + "x"), "another text"),
            ((200, TEXT, ""), "empty"), ((200, HTML, ""), "empty"),
            ((200, HTML, "Welcome"), "web page"), ((200, TEXT, gone), "web page"), ((200, HTML, long), "web page"),
            ((503, {}, ""), "error (503)"), ((429, {}, ""), "error (429)"),
            (requests.ConnectionError(), "did not answer"), (requests.Timeout(), "did not answer"),
            ((301, {"Location": "https://else.where/x"}, ""), "else.where"),
            ((302, {"Location": f"{HOME}/{self.key}.txt"}, ""), "circle"),
        ):
            with self.subTest(said=said, status=getattr(route, "__len__", None) and route[0]):
                self.routes[f"{HOME}/{self.key}.txt"] = route
                row = engine.switch(engine.setting(self.site, save=True), True)
                self.assertEqual((row.on, said in row.problem), (False, True), row.problem)
        for text, headers in ((self.key + "\r\n", TEXT), ("\ufeff" + self.key, TEXT), (self.key, HTML)):
            IndexNow.objects.all().delete()
            self.file(text=text, headers=headers)
            self.assertTrue(engine.switch(engine.setting(self.site, save=True), True).on)
        self.assertEqual(self.posts, [])

    def test_site_that_moved_to_www(self):
        self.routes[f"{HOME}/{self.key}.txt"] = (301, {"Location": f"https://www.{D}/{self.key}.txt"}, "")
        self.file(host=f"www.{D}")
        row = engine.switch(engine.setting(self.site, save=True), True)
        self.assertEqual((row.on, row.host), (True, f"www.{D}"))

    def test_file_gone_stops_sending(self):
        self.turn_on()
        engine.add(IndexNow.objects.get(), f"{HOME}/a")
        self.file(status=404)
        self.run_all()
        self.assertEqual((self.posts, Page.objects.get().state), ([], "waiting"))
        self.assertIn("no file", IndexNow.objects.get().problem)
        self.file()
        engine.switch(IndexNow.objects.get(), True)
        self.assertEqual(IndexNow.objects.get().problem, "")
        self.run_all()
        self.assertEqual(len(self.posts), 1)

    def test_turned_off_while_it_sends(self):
        old = self.turn_on()
        engine.switch(IndexNow.objects.get(), False)
        engine.check(old)
        self.assertFalse(IndexNow.objects.get().on)

    def test_nothing_leaves_without_an_address_to_send_to(self):
        self.turn_on()
        engine.add(IndexNow.objects.get(), f"{HOME}/a")
        with mock.patch.dict(os.environ, {"INDEXNOW_URL": ""}):
            self.run_all()
            os.environ["INDEXNOW_URL"] = " "
            self.run_all()
        self.assertEqual((self.posts, Page.objects.get().state), ([], "waiting"))
        with mock.patch.dict(os.environ), override_settings(DEBUG=True):
            del os.environ["INDEXNOW_URL"]
            self.assertEqual(engine.endpoint(), "")


class CollectTests(Base):
    def test_changes_of_the_own_site(self):
        self.turn_on()
        self.own()
        old = timezone.now() - timedelta(days=5)
        first = CheckRun.objects.create(competitor=self.mine, started=old, finished=old, baseline=True)
        running = CheckRun.objects.create(competitor=self.mine, started=old)
        rival = Competitor.objects.create(site=self.site, name="R", domain="rival.com")
        self.change("/new", Change.NEW_PAGE)
        self.change("/edit")
        self.change("/gone", Change.REMOVED)
        self.change("/moved", Change.STATUS_CHANGE, detail={"status": [200, 301], "redirect_to": ["", f"{HOME}/x"]})
        self.change("/robot", triage_label=Change.AUTOMATED)
        self.change("/footer", sitewide_group="g")
        self.change("/robots.txt", is_file=True)
        self.change("/before", detected_at=old)
        self.change("/baseline", run=first)
        self.change("/unfinished", run=running)
        self.change("https://rival.com/a", competitor=rival)
        self.run_all()
        self.assertEqual({p.url.removeprefix(HOME): p.why for p in Page.objects.all()},
                         {"/new": "new", "/edit": "changed", "/gone": "removed", "/moved": "moved"})
        [(url, data, kw)] = self.posts
        self.assertEqual((url, data["host"], data["key"], data["keyLocation"]),
                         (SERVICE, D, self.key, f"{HOME}/{self.key}.txt"))
        self.assertEqual(sorted(data["urlList"]), [HOME + p for p in ("/edit", "/gone", "/moved", "/new")])
        self.assertEqual(set(Page.objects.values_list("state", "code")), {("sent", 200)})

    def test_new_sitemap_pages_but_not_a_first_reading(self):
        row = self.turn_on()
        now = timezone.now()
        old, fresh = (IndexSitemap.objects.create(site=self.site, url=f"{HOME}/{n}.xml", origin="gsc") for n in "ab")
        IndexSitemap.objects.filter(pk=old.pk).update(created=now - timedelta(days=30))
        for path, sitemap, kw in (("/new", old, {}), ("/first", fresh, {}),
                                  ("/older", old, {"first_seen": row.since - timedelta(hours=1)}),
                                  ("/no-sitemap", None, {}),
                                  ("/written-long-ago", old, {"sitemap_lastmod": now - timedelta(days=90)}),
                                  ("/off", old, {"active": False})):
            IndexPage.objects.create(site=self.site, url=HOME + path, sitemap=sitemap, **{"first_seen": now, **kw})
        self.run_all()
        self.assertEqual(list(Page.objects.values_list("url", "why")), [(f"{HOME}/new", "new")])

    def test_same_news_once_and_a_page_once_a_day(self):
        self.turn_on()
        self.own()
        self.change("/a", Change.NEW_PAGE)
        self.run_all()
        IndexNow.objects.update(next_at=None)
        self.run_all()
        self.assertEqual((len(self.posts), Page.objects.count()), (1, 1))
        # changed again an hour later
        self.change("/a")
        self.run_all()
        self.assertEqual((len(self.posts), Page.objects.filter(state="waiting").count()), (1, 1))
        self.later(hours=25)
        self.run_all()
        self.assertEqual((len(self.posts), Page.objects.filter(state="sent").count()), (2, 2))

    def test_errors_and_coming_back_are_no_news(self):
        self.turn_on()
        self.own()
        def status(path, before, now, was="", to="", **kw):
            detail = {"status": [before, now], "redirect_to": [was, to], **kw.pop("detail", {})}
            self.change(path, Change.STATUS_CHANGE, detail=detail, **kw)
        status("/down", 200, 503)
        status("/up-again", 503, 200)
        status("/login", 200, 401)
        status("/refused", 200, 403)
        status("/let-in", 403, 200)
        status("/readable", 200, 200, detail={"was": "unread"})
        status("/no-loop", 302, 200, detail={"was": "loop"})
        for n in range(3):
            status(f"/closed-{n}", 200, 302, "", f"{HOME}/soon")
            status(f"/closed-here-{n}", 200, 200, "", f"{HOME}/soon")
        for n in range(3):
            status(f"/closed-{n}", 302, 200, f"{HOME}/soon", "")
        self.change("/loop", Change.STATUS_CHANGE, detail={"loop": True})
        self.change("/unread", Change.STATUS_CHANGE, detail={"unread": "timeout", "nights": 3})
        self.change("/pdf", Change.STATUS_CHANGE, detail={"type": ["", "application/pdf"]})
        self.change("/menu", field_stats={"links": [-1, 1]})
        self.change("/share-tags", field_stats={"social": [-1, 1], "links": [0, 2]})
        self.change("/one-page-everywhere", sitewide_group="g", detail={"same": "Back soon", "group": "1-a", "of": [9, 10]})
        self.assertEqual((self.run_all(), Page.objects.count(), self.posts), (f"{D}: 0 sent\n", 0, []))
        status("/up-with-news", 503, 200, field_stats=TEXT_EDIT)
        status("/back", 404, 200)
        status("/no-redirect", 301, 200, f"{HOME}/x", "")
        status("/moved", 200, 301, "", f"{HOME}/x")
        status("/moved-here", 200, 200, "", f"{HOME}/x")
        self.change("/new-links", field_stats={"links": [-1, 1]}, triage_label=Change.MEANINGFUL)
        self.change("/gone", Change.REMOVED, sitewide_group="g", detail={"status": [200, 404]})
        self.run_all()
        self.assertEqual({p.url.removeprefix(HOME): p.why for p in Page.objects.all()}, {
            "/up-with-news": "changed", "/back": "changed", "/no-redirect": "changed", "/moved": "moved",
            "/moved-here": "moved", "/new-links": "changed", "/gone": "removed"})

    def test_a_new_page_found_twice_is_told_once(self):
        self.turn_on()
        self.own()
        sitemap = IndexSitemap.objects.create(site=self.site, url=f"{HOME}/a.xml", origin="gsc")
        now = timezone.now()
        IndexSitemap.objects.update(created=now - timedelta(days=30))
        for path, ago in (("/old", 30), ("/new", 1)):
            IndexPage.objects.create(site=self.site, url=HOME + path, sitemap=sitemap, first_seen=now - timedelta(days=ago))
        self.run_all()
        self.change("/new", Change.NEW_PAGE)
        self.later(hours=25)
        self.run_all()
        self.assertEqual([p[1]["urlList"] for p in self.posts], [[f"{HOME}/new"]])

    def test_sitemap_that_is_read_late(self):
        self.turn_on()
        now = timezone.now()
        late = IndexSitemap.objects.create(site=self.site, url=f"{HOME}/late.xml", origin="gsc", selected=False)
        IndexSitemap.objects.update(created=now - timedelta(days=30))
        for n in range(3):
            IndexPage.objects.create(site=self.site, url=f"{HOME}/{n}", sitemap=late, first_seen=now - timedelta(hours=2))
        self.run_all()
        self.assertEqual(Page.objects.count(), 0)
        IndexPage.objects.create(site=self.site, url=f"{HOME}/3", sitemap=late, first_seen=now)
        self.run_all()
        self.assertEqual(list(Page.objects.values_list("url", flat=True)), [f"{HOME}/3"])

    def test_turning_off_drops_what_waits(self):
        row = self.turn_on()
        engine.add(row, f"{HOME}/a")
        engine.switch(row, False)
        self.run_all()
        self.assertEqual((self.posts, Page.objects.count()), ([], 0))


class HiddenTests(Base):
    def setUp(self):
        super().setUp()
        self.row = self.turn_on()
        self.own()

    def seen(self, path, robots="", is_file=False, text="Hello"):
        page, _ = MonitoredPage.objects.get_or_create(competitor=self.mine, url=HOME + path, defaults={
            "first_seen": timezone.now(), "is_file": is_file})
        Snapshot.objects.create(page=page, fetched_at=timezone.now(), http_status=200, robots=robots, main_text=text)

    def google(self, path, **kw):
        page = IndexPage.objects.create(site=self.site, url=HOME + path, first_seen=timezone.now())
        now = timezone.now()
        page.latest = IndexInspection.objects.create(page=page, inspected_at=now, checked_at=now, status="excluded", **kw)
        page.save()

    def world(self):
        self.seen("/robots.txt", is_file=True, text="User-agent: *\nDisallow: /admin\n\nUser-agent: Bingbot\nDisallow: /not-for-bing\n")
        self.seen("/open")
        self.seen("/shut", "noindex, nofollow")
        self.seen("/bing", "bingbot:noindex")
        self.seen("/google-only", "googlebot:noindex")
        self.seen("/opened-since", "noindex")
        self.seen("/opened-since")
        self.google("/g-tag", indexing_state="BLOCKED_BY_META_TAG")
        self.google("/g-header", indexing_state="BLOCKED_BY_HTTP_HEADER")
        self.google("/g-robots", robots_state="DISALLOWED")
        self.google("/g-fine", indexing_state="INDEXING_ALLOWED", robots_state="ALLOWED")
        self.google("/opened-since", indexing_state="BLOCKED_BY_META_TAG")

    def test_changes_of_hidden_pages(self):
        self.world()
        paths = ("/open", "/shut", "/bing", "/google-only", "/opened-since", "/g-tag", "/g-header", "/g-robots", "/g-fine",
                 "/not-for-bing/a")
        for path in paths:
            self.change(path)
        self.run_all()
        told = [f"{HOME}/{p}" for p in ("g-fine", "google-only", "open", "opened-since")]
        self.assertEqual(sorted(self.posts[0][1]["urlList"]), told)
        self.assertEqual(sorted(Page.objects.values_list("url", flat=True)), told, "no noise in the log")

    def test_typed_by_hand(self):
        self.world()
        r = engine.add(self.row, "/open /shut /g-robots /not-for-bing /unknown")
        self.assertEqual((r["added"], r["hidden"]), (2, [f"{HOME}/{p}" for p in ("g-robots", "not-for-bing", "shut")]))

    def test_hidden_or_foreign_while_it_waits(self):
        engine.add(self.row, "/a /b")
        self.seen("/a", "noindex")
        Page.objects.create(site=self.site, url="https://else.com/a", url_hash="x", why="hand", found_at=timezone.now())
        self.run_all()
        self.assertEqual([p[1]["urlList"] for p in self.posts], [[f"{HOME}/b"]])
        self.assertEqual(dict(Page.objects.filter(state="dropped").values_list("url", "note")),
                         {f"{HOME}/a": engine.SHUT, "https://else.com/a": engine.FOREIGN})


# real night check, real sitemap reader
@override_settings(DEEPSEEK_API_KEY="")
class JoinTests(Base):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch("competitors.links.after_run"), mock.patch("tracker.notify.page_alerts.after_run")):
            patch.start()
            self.addCleanup(patch.stop)
        self.mine = Competitor.objects.create(site=self.site, name="Mine", domain=D, is_own_site=True)
        self.now = timezone.now()
        self.fake = FakeSite(D)
        self.fake.pages = {"/": page("Home", "Welcome")} | {f"/p{n}": page(f"Page {n}", f"Words of page {n}") for n in range(12)}
        self.file()
        self.assertEqual(self.night(), [])
        with self.clock():
            self.assertTrue(engine.switch(engine.setting(self.site, save=True), True).on)

    def clock(self):
        return mock.patch("django.utils.timezone.now", side_effect=lambda: self.now)

    def send(self):
        before = len(self.posts)
        with self.clock():
            IndexNow.objects.update(next_at=None)
            engine.run(self.site)
        return sorted(url.removeprefix(HOME) for p in self.posts[before:] for url in p[1]["urlList"])

    def night(self):
        self.now += timedelta(days=1, minutes=5)
        with self.clock():
            self.last = Checker(self.mine, fetcher=self.fake.fetcher()[0]).execute()
        return self.send()

    def test_new_changed_moved_and_removed(self):
        self.assertEqual(self.night(), [], "first reading and a quiet night")
        self.fake.pages |= {
            "/new": page("New", "Fresh words"), "/hidden": page("Hidden", "Private words", "noindex"),
            "/p1": page("Page 1", "Other words of page 1"), "/p2": (404, HTML, ""),
            "/p3": (301, {"Location": f"{HOME}/p4"}, ""), "/p5": page("Page 5", "Now a secret", "noindex")}
        self.assertEqual(self.night(), ["/new", "/p1", "/p2", "/p3"])
        self.assertEqual(dict(Page.objects.values_list("url", "why")), {
            f"{HOME}/new": "new", f"{HOME}/p1": "changed", f"{HOME}/p2": "removed", f"{HOME}/p3": "moved"})
        self.assertEqual((self.night(), self.night()), ([], []))
        self.fake.pages |= {"/p2": page("Page 2", "Words of page 2"), "/p5": page("Page 5", "Words of page 5")}
        self.assertEqual(self.night(), ["/p2", "/p5"], "back, and open again")

    def test_a_folder_moves(self):
        good = dict(self.fake.pages)
        folder = [f"/p{n}" for n in range(1, 5)]
        self.fake.pages |= {p: (301, {"Location": f"{HOME}/p0"}, "") for p in folder}
        self.assertEqual(self.night(), [], "may be a closed site")
        self.assertEqual(self.night(), folder)
        self.assertEqual(self.night(), [])
        self.fake.pages = good
        self.assertEqual((self.night(), self.night()), (folder, []), "they know the redirect")

    def test_wobbles(self):
        good = dict(self.fake.pages)
        soon = {"/soon": page("Soon", "Closed")}
        down, refused, gone = (503, HTML, ""), (403, HTML, ""), (404, HTML, "")
        for what, answers in (
            ("server error", {"/p1": down}), ("refusal", {"/p1": refused}), ("loop", {"/p1": (302, {"Location": f"{HOME}/p1"}, "")}),
            ("one 404, asked again", {"/p1": [gone, (200, HTML, good["/p1"])]}),
            ("site down", dict.fromkeys(good, down)), ("a new footer", {p: t.replace("</body>", "<footer><a href='/p1'>Terms</a></footer></body>")
                                                                       for p, t in good.items()}),
            ("one page everywhere", {p: page("Back soon", "Closed for works") for p in good}),
            ("closed for now", {p: (302, {"Location": f"{HOME}/soon"}, "") for p in good if p != "/"} | soon),
        ):
            with self.subTest(what):
                self.fake.pages = good | answers
                told = self.night()
                if what != "closed for now":
                    told += self.night() + self.night()
                self.fake.pages = dict(good)
                told += self.night() + self.night()
                self.assertEqual([p for p in told if p != "/soon"], [])
        # closed again, one page is new inside
        self.fake.pages = good | answers
        self.night()
        self.fake.pages = good | {"/p1": page("Page 1", "Written while it was closed")}
        self.assertEqual([p for p in self.night() if p != "/soon"], ["/p1"])
        self.assertTrue(Change.objects.filter(kind=Change.STATUS_CHANGE).exists(), "the check did tell them")

    def test_sitemap(self):
        def read(*paths):
            self.now += timedelta(days=2)
            fetcher = FakeFetcher({f"{HOME}/sitemap.xml": urlset(*[HOME + p for p in paths])})
            with self.clock():
                discovery.refresh(self.site, now=self.now, fetcher=fetcher)
            return self.send()
        self.assertEqual(read("/a", "/b"), [], "first reading")
        IndexSitemap.objects.update(created=self.now)
        self.assertEqual(read("/a", "/b", "/c"), ["/c"])
        self.assertEqual(read("/a", "/c"), [])
        self.assertEqual(read("/a", "/b", "/c"), [], "back in the sitemap is not new")

    def test_by_hand(self):
        with self.clock():
            engine.add(IndexNow.objects.get(), f"{HOME}/p1 /p2")
        self.assertEqual(self.send(), ["/p1", "/p2"])


class Service(BaseHTTPRequestHandler):
    def do_POST(self):
        said = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.path, dict(self.headers), said))
        self.send_response(self.server.judge(json.loads(said)))
        self.end_headers()

    def log_message(self, *args):
        pass


# the rules of indexnow.org/documentation
class WireTests(Base):
    def judge(self, said):
        if set(said) != {"host", "key", "keyLocation", "urlList"} or not re.fullmatch(r"[a-zA-Z0-9-]{8,128}", said["key"]):
            return 400
        urls = said["urlList"]
        if len(urls) > 10000 or any(not url.isascii() or " " in url for url in urls):
            return 400
        folder = said["keyLocation"].rpartition("/")[0] + "/"
        if any(urlsplit(url).hostname != said["host"] or not url.startswith(folder) for url in urls):
            return 422
        file = self.routes.get(said["keyLocation"])
        if not file or file[2].strip() != said["key"]:
            return 403
        new, self.known = said["key"] not in self.known, self.known | {said["key"]}
        return 202 if new else 200

    def setUp(self):
        super().setUp()
        self.known = set()
        server = HTTPServer(("127.0.0.1", 0), Service)
        server.got, server.judge = [], self.judge
        self.server = server
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for patch in (mock.patch("indexnow.engine.requests.post", REAL_POST),
                      mock.patch.dict(os.environ, {"INDEXNOW_URL": f"http://127.0.0.1:{server.server_port}/indexnow"})):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_real_message(self):
        self.file(host=f"www.{D}")
        row = self.turn_on()
        engine.add(row, f"{HOME}/caf\u00e9?q=a%20b {HOME}/plain https://www.{D}/w")
        self.run_all()
        self.assertEqual(sorted(Page.objects.values_list("state", "code")), [("sent", 200), ("sent", 202), ("sent", 202)])
        (path, headers, said), (_, _, other) = self.server.got
        self.assertEqual((path, headers["Content-Type"]), ("/indexnow", "application/json; charset=utf-8"))
        self.assertIn("RankByData", headers["User-Agent"])
        self.assertEqual(json.loads(said), {
            "host": D, "key": self.key, "keyLocation": f"{HOME}/{self.key}.txt",
            "urlList": [f"{HOME}/caf%C3%A9?q=a%20b", f"{HOME}/plain"]})
        self.assertEqual(json.loads(other)["host"], f"www.{D}")

    def test_they_cannot_open_the_file(self):
        engine.add(self.turn_on(), "/a")
        self.server.judge = lambda said: 403
        self.run_all()
        row, p = IndexNow.objects.get(), Page.objects.get()
        self.assertEqual((p.state, p.code, "firewall" in row.problem), ("waiting", 403, True))
        engine.add(row, "/b")
        self.run_all()
        self.assertEqual(len(self.server.got), 1, "waits for a day")
        self.server.judge = self.judge
        engine.switch(IndexNow.objects.get(), True)
        self.run_all()
        self.assertEqual((len(self.server.got), IndexNow.objects.get().problem), (2, ""))
        self.assertEqual(set(Page.objects.values_list("state", "code")), {("sent", 202)})


class SendTests(Base):
    def test_only_this_site(self):
        row = self.turn_on()
        r = engine.add(row, f"{HOME}/a {HOME}/a#x /b mine.com/c https://www.{D}/d https://else.com/a "
                            f"https://shop.{D}/a https://{D}:8443/a ftp://{D}/a javascript:alert(1) https://{D}.evil.com/")
        self.assertEqual((r["added"], len(r["outside"])), (4, 6))
        self.assertEqual(set(Page.objects.values_list("url", flat=True)),
                         {f"{HOME}/a", f"{HOME}/b", f"{HOME}/c", f"https://www.{D}/d"})

    def test_each_host_needs_its_file(self):
        engine.add(self.turn_on(), f"{HOME}/a https://www.{D}/b")
        self.run_all()
        self.assertEqual([p[1]["urlList"] for p in self.posts], [[f"{HOME}/a"]])
        self.assertIn(f"www.{D}", Page.objects.get(state="waiting").note)
        self.file(host=f"www.{D}")
        IndexNow.objects.update(next_at=None)
        self.run_all()
        self.assertEqual(self.posts[1][1]["host"], f"www.{D}")

    def test_answers(self):
        for code, headers, state, minutes, tomorrow in (
            (202, {}, "sent", 5, False), (400, {}, "refused", 5, False), (422, {}, "refused", 5, False),
            (403, {}, "waiting", 1440, True), (503, {}, "waiting", 5, True), (None, {}, "waiting", 5, True),
            (429, {}, "waiting", 10, False), (429, {"Retry-After": "3600"}, "waiting", 60, False),
        ):
            Page.objects.all().delete()
            IndexNow.objects.all().delete()
            engine.add(self.turn_on(), f"{HOME}/a")
            self.replies.append((code, headers))
            self.run_all()
            row = IndexNow.objects.get()
            p, hold = Page.objects.get(), row.next_at - timezone.now()
            self.assertEqual(row.problem, engine.PROBLEMS.get(code, ""))
            self.assertEqual((p.state, p.code), (state, code), code)
            self.assertAlmostEqual(hold.total_seconds(), minutes * 60, delta=5)
            before = len(self.posts)
            self.run_all()
            self.assertEqual(len(self.posts), before, "still on hold")
            IndexNow.objects.update(next_at=None)
            self.run_all()
            self.assertEqual(len(self.posts), before + (code == 429), code)
            if tomorrow:
                self.later(hours=25)
                self.run_all()
                self.assertEqual((len(self.posts), Page.objects.get().state), (before + 1, "sent"), code)

    def test_ten_thousand_at_a_time(self):
        row = self.turn_on()
        with mock.patch.object(engine, "MOST", 3):
            engine.add(row, "\n".join(f"{HOME}/{i}" for i in range(5)))
            self.run_all()
            IndexNow.objects.update(next_at=None)
            self.run_all()
        self.assertEqual([len(p[1]["urlList"]) for p in self.posts], [3, 2])

    def test_old_news_is_dropped(self):
        engine.add(self.turn_on(), f"{HOME}/a")
        Page.objects.update(found_at=timezone.now() - timedelta(days=8))
        self.run_all()
        self.assertEqual((self.posts, Page.objects.get().state), ([], "dropped"))

    def test_one_at_a_time(self):
        engine.add(self.turn_on(), f"{HOME}/a")
        fd = engine.service.lock(engine.service.site_lock("indexnow", self.site.pk))
        try:
            self.assertIn("already running", self.run_all())
        finally:
            os.close(fd)
        self.assertEqual(self.posts, [])


class ApiTests(LoginMixin, Base):
    def setUp(self):
        super().setUp()
        self.log_in_as("me@example.com")
        self.me = User.objects.get(username="me@example.com")
        self.site.bing_conn = BingConnection.objects.create(owner=self.me, secret="x")
        self.site.save()

    def call(self, path="", method="get", data=None, site=D):
        r = getattr(self.client, method)(f"/api/s/{site}/indexnow/{path}", json.dumps(data or {}) if method != "get"
                                         else data, content_type="application/json")
        return r.status_code, r.json()

    def test_whole_way(self):
        code, r = self.call()
        self.assertEqual((code, r["on"], r["file"]["url"]), (200, False, f"{HOME}/{self.key}.txt"))
        self.assertEqual(IndexNow.objects.count(), 0, "looking changes nothing")
        code, r = self.call("send/", "post", {"urls": f"{HOME}/a"})
        self.assertEqual((code, r["error"]["code"]), (409, "off"))
        code, r = self.call("", "put", {"on": True})
        self.assertEqual((code, r["error"]["code"]), (409, "no_file"))
        r = self.call()[1]
        self.assertEqual((r["on"], "no file" in r["problem"], bool(r["checked"])), (False, True, True))
        self.file()
        self.assertEqual(self.call("", "put", {"on": True})[1]["on"], True)
        code, r = self.call("send/", "post", {"urls": f"{HOME}/a\nhttps://else.com/"})
        self.assertEqual((r["result"]["added"], r["result"]["outside"], r["waiting"]), (1, ["https://else.com/"], 1))
        self.spawn.assert_called_once_with(["send_indexnow", "--site", D])
        self.run_all()
        r = self.call()[1]
        self.assertEqual((r["sent"], r["log"]["rows"][0]["answer"], r["log"]["rows"][0]["code"]), (1, "Received", 200))
        r = self.call("send/", "post", {"urls": f"{HOME}/a"})[1]
        self.assertEqual((r["result"]["added"], r["result"]["today"]), (0, [f"{HOME}/a"]))
        self.assertEqual(self.call("", "put", {"on": False})[1]["on"], False)

    def test_check_again(self):
        engine.add(self.turn_on(), f"{HOME}/a")
        self.file(status=404)
        code, r = self.call("", "put", {"on": True})
        self.assertEqual((code, r["error"]["code"], self.call()[1]["on"]), (409, "no_file", True))
        self.spawn.assert_not_called()
        self.file()
        self.assertEqual(self.call("", "put", {"on": True})[1]["problem"], "")
        self.spawn.assert_called_once_with(["send_indexnow", "--site", D])
        with mock.patch("dash.api.indexnow.CHECKS", 2):
            self.assertEqual(self.call("", "put", {"on": True})[0], 429)

    def test_how_much_one_may_send(self):
        self.turn_on()
        with mock.patch.object(engine, "MOST", 3):
            self.assertEqual(self.call("send/", "post", {"urls": "/a /b"})[0], 200)
            code, r = self.call("send/", "post", {"urls": "/c /d"})
            self.assertEqual((code, r["error"]["code"], self.call()[1]["waiting"]), (409, "full", 2))
        with mock.patch("dash.api.indexnow.SENDS", 2):
            self.assertEqual(self.call("send/", "post", {"urls": "/c"})[0], 429)
        self.assertEqual((self.call()[1]["waiting"], self.spawn.call_count), (2, 1))

    def test_site_of_someone_else(self):
        Site.objects.create(name="Theirs", domain="theirs.com")
        for path, method, data in (("", "get", None), ("", "put", {"on": True}), ("send/", "post", {"urls": "/a"})):
            self.assertEqual(self.call(path, method, data, "theirs.com")[0], 404)
        self.assertEqual((IndexNow.objects.count(), self.web.calls), (0, []))

    def test_bad_input(self):
        self.turn_on()
        for path, method, data in (("", "put", {"on": "yes"}), ("send/", "post", {}), ("send/", "post", {"urls": " "}),
                                   ("send/", "post", {"urls": ["a"]}), ("send/", "post", {"urls": "a " * 2001})):
            self.assertEqual(self.call(path, method, data)[0], 400)

    def test_someone_who_may_only_look(self):
        with mock.patch("tracker.access.can_edit", return_value=False):
            r = self.call()
            self.assertEqual((r[1]["can_edit"], r[1]["file"], self.key in json.dumps(r[1])), (False, None, False))
            self.assertEqual(self.call("", "put", {"on": True})[0], 403)
            self.assertEqual(self.call("send/", "post", {"urls": "/a"})[0], 403)

    def test_in_the_download_and_gone_with_the_site(self):
        engine.add(self.turn_on(), f"{HOME}/a")
        with tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder)):
            name, _ = exports.build(DataExport(user=self.me))
            with zipfile.ZipFile(Path(folder) / name) as zf:
                rows = list(csv.DictReader(io.StringIO(zf.read(f"sites/{D}/index_now_page.csv").decode())))
                self.assertIn(f"sites/{D}/index_now.csv", zf.namelist())
        self.assertEqual([r["url"] for r in rows], [f"{HOME}/a"])
        self.site.delete()
        self.assertEqual((IndexNow.objects.count(), Page.objects.count()), (0, 0))
