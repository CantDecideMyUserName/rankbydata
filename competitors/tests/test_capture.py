import json
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from competitors import triage
from competitors.check import SITE_DOWN, STOPPED, Checker
from competitors.diff import compare
from competitors.extract import VERSION, content_hash
from competitors.models import Change, CheckRun, Competitor, MonitoredPage, Snapshot
from competitors.review import build_fields, status_rows
from competitors.robots import effect, meaning
from competitors.severity import severity
from tracker.models import Site
from tracker.tests.test_page_alerts import own_lock

from .helpers import HTML, FakeSite, html, public_dns
from .test_triage import fake_post

RICH = (
    '<meta name="robots" content="index, follow, max-image-preview:large"><meta property="og:title" content="A">'
    '<script type="application/ld+json">{"@type": "FAQPage", "name": "Questions"}</script>'
)


def page(title, text="Some text", head="", extra=""):
    return html(title=title, head=head, body="<main><h1>%s</h1><p>%s</p>%s</main>" % (title, text, extra))


@override_settings(DEEPSEEK_API_KEY="")
class Base(TestCase):
    own = True

    def setUp(self):
        # links would be asked for real
        for patcher in (public_dns(), own_lock(), mock.patch("competitors.links.Asker.run", return_value=0)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.site = Site.objects.create(name="Mine", domain="mine.com", gsc_property="sc-domain:mine.com")
        self.comp = Competitor.objects.create(site=self.site, name="Example", domain="example.com", is_own_site=self.own)
        self.fake = FakeSite("example.com")
        self.fake.pages = {"/%s" % n: page(n.upper(), head=RICH, extra='<a href="/x">X</a><img src="/i.png">') for n in "abcd"}

    def check(self, **kw):
        fetcher, self.adapter, _ = self.fake.fetcher(delay=0)
        return Checker(self.comp, fetcher=fetcher, **kw).execute()

    def url(self, path):
        return "https://example.com" + path

    def only(self, run):
        return run.changes.get()

    def kinds(self, run):
        return list(run.changes.values_list("page__url", "kind"))


class UpgradeTests(Base):
    # rows from before this
    def make_old(self):
        Snapshot.objects.all().update(
            version=1, robots="", hreflang=[], schema=[], social=[], images=[], links=[], word_count=None
        )
        MonitoredPage.objects.filter(is_file=True).delete()

    def test_first_check_after_the_upgrade_is_quiet(self):
        self.check()
        self.make_old()
        run = self.check()
        self.assertEqual(self.kinds(run), [])
        self.assertEqual(Snapshot.objects.filter(page__is_file=False).count(), 4)
        snap = MonitoredPage.objects.get(url=self.url("/a")).latest_snapshot()
        self.assertEqual((snap.version, snap.robots), (VERSION, "max-image-preview:large"))
        self.assertEqual(snap.schema, ["FAQPage.name: Questions"])
        self.assertEqual(snap.links, [["https://example.com/x", "X", "main"]])
        self.assertEqual(self.kinds(self.check()), [])
        self.fake.pages["/a"] = page("A", head="", extra='<a href="/x">X</a><img src="/i.png">')
        self.assertEqual(set(self.only(self.check()).field_stats), {"robots", "schema", "social"})

    def test_real_edit_in_that_check_is_reported(self):
        self.check()
        self.make_old()
        self.fake.pages["/a"] = page("New title", head=RICH, extra='<a href="/y">Y</a>')
        change = self.only(self.check())
        self.assertEqual(change.page.url, self.url("/a"))
        self.assertEqual(set(change.field_stats), {"title", "headings", "main_text"})
        self.assertEqual((change.before.version, change.after.version), (1, VERSION))
        self.assertEqual(change.severity, Change.IMPORTANT)

    def test_old_pages_are_read_in_full_once(self):
        def serve(request):
            if request.headers.get("If-None-Match") == '"v1"':
                return 304, {}, ""
            return 200, dict(HTML, ETag='"v1"'), page("A", head=RICH)

        self.fake.pages = {"/a": serve}
        self.check()
        self.make_old()
        self.check()
        self.assertNotIn("If-None-Match", self.sent("/a"))
        self.assertEqual(MonitoredPage.objects.get(url=self.url("/a")).latest_snapshot().version, VERSION)
        self.check()
        self.assertEqual(self.sent("/a")["If-None-Match"], '"v1"')

    def sent(self, path):
        return [h for u, h, _ in self.adapter.calls if u == self.url(path)][-1]

    def test_content_hash_covers_the_old_fields_only(self):
        self.check()
        snap = MonitoredPage.objects.get(url=self.url("/a")).latest_snapshot()
        self.assertEqual(
            snap.content_hash,
            content_hash(snap.title, snap.meta_description, snap.canonical, snap.headings, snap.main_text),
        )
        self.assertEqual(snap.content_hash, "%s" % snap.page.last_hash)
        self.assertEqual(content_hash("T", "D", "", [["h1", "H"]], "x"),
                         "cffa0a1db6e99e8b7a2b9737f22dc78f2ec3a157df167eea81a288dd37f69e89")


class HiddenChangeTests(Base):
    def test_noindex_from_the_page(self):
        self.check()
        self.fake.pages["/a"] = self.fake.pages["/a"].replace("index, follow", "noindex")
        change = self.only(self.check())
        self.assertEqual(change.field_stats, {"robots": [0, 1]})
        self.assertEqual((change.severity, change.triage_label), (Change.CRITICAL, Change.MEANINGFUL))
        self.assertEqual(change.triage_summary, "Now hidden from Google (noindex added)")
        field = build_fields(change)[0]
        self.assertEqual((field["label"], field["rows"][0]["text"]), ("Robots rules", "noindex"))
        self.fake.pages["/a"] = self.fake.pages["/a"].replace("noindex", "index")
        change = self.only(self.check())
        self.assertEqual((change.severity, change.triage_label), (Change.IMPORTANT, Change.MEANINGFUL))
        self.assertEqual(change.triage_summary, "Noindex removed, Google can list this page again")

    def test_noindex_header_on_an_unchanged_page(self):
        state = {}

        def serve(request):
            if request.headers.get("If-None-Match"):
                return 304, dict(state), ""
            return 200, dict(HTML, ETag='"v1"', **state), page("A")

        self.fake.pages["/a"] = serve
        self.check()
        state["X-Robots-Tag"] = "noindex"
        self.assertEqual(self.only(self.check()).triage_summary, "Now hidden from Google (noindex added)")
        state.clear()
        self.assertEqual(self.only(self.check()).severity, Change.IMPORTANT)

    def test_plain_summary_without_ai(self):
        self.check()
        self.fake.pages["/a"] = page(
            "A", head=RICH.replace("FAQPage", "Article"), extra='<a href="/y">Y</a><a href="/z">Z</a><img src="/i.png">')
        self.fake.pages["/b"] = page("B", "Other text", head=RICH, extra='<a href="/x">X</a><img src="/i.png">')
        run = self.check()
        a, b = run.changes.get(page__url=self.url("/a")), run.changes.get(page__url=self.url("/b"))
        self.assertEqual(a.triage_summary, "Structured data removed: FAQPage, text changed, 2 links added, 1 removed")
        self.assertEqual((a.severity, a.triage_label), (Change.IMPORTANT, Change.UNKNOWN))
        self.assertEqual((b.severity, b.triage_summary), (Change.MINOR, ""))

    def test_removed_and_redirected(self):
        self.check()
        self.fake.pages["/a"] = (404, HTML, "")
        self.fake.pages["/b"] = (301, {"Location": "https://other.com/b"}, "")
        self.fake.pages["/c"] = (301, {"Location": "/d"}, "")
        run = self.check()
        rows = {c.page.url[-1]: (c.severity, c.triage_label, c.triage_summary) for c in run.changes.all()}
        self.assertEqual(rows, {
            "a": (Change.CRITICAL, Change.MEANINGFUL, "Page removed (404)"),
            "b": (Change.IMPORTANT, Change.UNKNOWN, "Now redirects to https://other.com/b"),
            "c": (Change.IMPORTANT, Change.UNKNOWN, "Now redirects to https://example.com/d"),
        })


class RobotsFileTests(Base):
    def file(self):
        return MonitoredPage.objects.get(is_file=True)

    def test_stored_quietly_and_never_a_page(self):
        run = self.check()
        self.assertEqual((run.pages_found, run.pages_checked), (4, 4))
        self.assertEqual((self.file().url, self.file().last_status), (self.url("/robots.txt"), 200))
        self.assertEqual(self.file().latest_snapshot().main_text, "User-agent: *\nDisallow:")
        run = self.check()
        self.assertEqual((run.pages_found, run.pages_checked, self.kinds(run)), (4, 4, []))
        self.assertEqual(self.adapter.urls().count(self.url("/robots.txt")), 1)
        self.assertIsNone(self.file().removed_at)
        self.assertEqual(self.comp.live_pages().count(), 4)

    def test_first_reading_after_the_upgrade_is_quiet(self):
        self.check()
        self.file().delete()
        self.fake.robots = "User-agent: *\nDisallow: /a\n"
        self.assertEqual(self.kinds(self.check()), [])

    def test_comments_and_blank_lines_are_not_a_change(self):
        self.check()
        self.fake.robots = "# hello\r\n\r\nUSER-AGENT:  *\r\nDisallow:   # nothing\r\n\r\n"
        self.assertEqual(self.kinds(self.check()), [])
        self.assertEqual(self.file().snapshots.count(), 1)

    def test_blocking_our_pages_is_critical(self):
        self.check()
        self.fake.robots = "User-agent: Googlebot\nDisallow: /a\n\nUser-agent: Bingbot\nDisallow: /b\nDisallow: /a\n"
        change = self.only(self.check())
        self.assertEqual((change.kind, change.page.is_file), (Change.UPDATED, True))
        self.assertEqual((change.severity, change.triage_label), (Change.CRITICAL, Change.MEANINGFUL))
        self.assertEqual(change.triage_summary, "robots.txt now blocks 2 pages for Google and Bing")
        self.assertEqual(change.detail, {"robots": {
            "blocked": 2, "blocked_pages": [self.url("/a"), self.url("/b")], "allowed": 0, "allowed_pages": [],
            "bots": ["Google", "Bing"]}})
        self.assertEqual(build_fields(change)[0]["label"], "robots.txt")
        self.fake.robots = "User-agent: *\nDisallow:\n"
        change = self.only(self.check())
        self.assertEqual((change.severity, change.triage_summary), (
            Change.IMPORTANT, "robots.txt changed, 2 pages no longer blocked"))

    def test_any_new_rule_is_important(self):
        self.check()
        self.fake.robots = "User-agent: *\nDisallow: /cart\n"
        change = self.only(self.check())
        self.assertEqual((change.severity, change.triage_summary), (Change.IMPORTANT, "robots.txt changed"))

    def test_missing_file_is_not_a_removed_page(self):
        self.fake.robots = "User-agent: *\nDisallow: /a\n"
        self.check()
        self.fake.extra[self.url("/robots.txt")] = (404, HTML, "<h1>Not found</h1>")
        change = self.only(self.check())
        self.assertEqual((change.kind, change.detail["status"]), (Change.UPDATED, [200, 404]))
        self.assertIsNone(self.file().removed_at)
        self.assertEqual(self.kinds(self.check()), [])
        self.fake.extra[self.url("/robots.txt")] = (200, HTML, "<!doctype html><title>%s</title>" % "App")
        self.assertEqual(self.kinds(self.check()), [])

    def test_refused_file_is_left_alone(self):
        self.check()
        self.fake.extra[self.url("/robots.txt")] = (403, HTML, "no")
        self.assertEqual(self.kinds(self.check()), [])
        self.assertEqual(self.file().last_status, 200)

    def test_unreadable_file_stops_the_check(self):
        self.check()
        self.fake.extra[self.url("/robots.txt")] = (503, {}, "")
        run = self.check()
        self.assertEqual((run.pages_checked, run.note, self.kinds(run)), (0, "robots.txt could not be read", []))

    def test_page_limit_does_not_count_the_file(self):
        with override_settings(COMPETITORS_MAX_TRACKED_PAGES=4):
            self.check(max_pages=2)
        self.assertEqual(MonitoredPage.objects.filter(is_file=False).count(), 4)

    def test_history_is_short(self):
        for i in range(8):
            self.fake.robots = "User-agent: *\nDisallow: /q%s\n" % i
            self.check()
        self.assertEqual(self.file().snapshots.count(), 5)
        self.assertEqual(self.file().changes.count(), 7)

    def test_meaning_and_effect(self):
        self.assertEqual(meaning("# a\nAllow : /x # y\nnonsense\n\nSitemap: https://e.com/s.xml"),
                         "allow:/x\nsitemap:https://e.com/s.xml")
        out = effect("", "User-agent: *\nDisallow: /p\n", ["https://e.com/p%s" % i for i in range(30)])
        self.assertEqual((out["blocked"], len(out["blocked_pages"])), (30, 20))


class ServerErrorTests(Base):
    def down(self, *paths, status=500):
        for p in paths:
            self.fake.pages[p] = (status, HTML, "")

    def test_reported_after_a_second_request(self):
        self.check()
        ok = self.fake.pages["/a"]
        self.down("/a")
        run = self.check()
        change = self.only(run)
        self.assertEqual((change.kind, change.severity), (Change.STATUS_CHANGE, Change.CRITICAL))
        self.assertEqual(change.detail, {"status": [200, 500], "redirect_to": ["", ""]})
        self.assertEqual((change.triage_label, change.triage_summary), (Change.MEANINGFUL, "Server error (500)"))
        self.assertEqual(status_rows(change), [{"label": "HTTP status", "before": 200, "after": 500}])
        self.assertEqual((run.pages_checked, run.pages_failed), (3, 1))
        self.assertEqual(run.failures, [{"url": self.url("/a"), "reason": "5xx"}])
        calls = [u for u in self.adapter.urls() if u.endswith(("/a", "/d"))]
        self.assertEqual(calls[-1], self.url("/a"))
        self.assertLess(calls.index(self.url("/d")), len(calls) - 1)

        self.down("/a", status=503)
        run = self.check()
        self.assertEqual(self.kinds(run), [])
        self.fake.pages["/a"] = ok
        change = self.only(self.check())
        self.assertEqual((change.detail["status"], change.severity), ([500, 200], Change.MINOR))
        self.assertEqual(change.triage_summary, "Works again after a server error (500)")

    def test_short_outage_is_not_reported(self):
        self.check()
        ok = (200, HTML, self.fake.pages["/a"])
        self.fake.pages["/a"] = [(502, {}, "")] * 3 + [ok]
        run = self.check()
        self.assertEqual((self.kinds(run), run.pages_checked, run.pages_failed, run.failures), ([], 4, 0, []))
        self.assertFalse(run.partial)

    def test_edit_seen_on_the_second_request(self):
        self.check()
        self.fake.pages["/a"] = [(502, {}, "")] * 3 + [(200, HTML, page("New", head=RICH))]
        self.assertEqual(self.only(self.check()).kind, Change.UPDATED)

    @override_settings(COMPETITORS_MAX_CONSECUTIVE_ERRORS=3)
    def test_whole_site_down_is_not_one_change_per_page(self):
        self.check()
        self.down("/a", "/b", "/c", "/d")
        run = self.check()
        self.assertEqual((run.note, self.kinds(run)), (STOPPED, []))
        self.assertFalse(MonitoredPage.objects.filter(last_status__gte=500).exists())

    def test_small_site_down(self):
        self.check()
        self.down("/a", "/b", "/c", "/d")
        run = self.check()
        self.assertEqual((run.note, run.partial, self.kinds(run)), (SITE_DOWN, True, []))
        self.assertFalse(MonitoredPage.objects.filter(last_status__gte=500).exists())

    def test_site_dies_near_the_end(self):
        self.check()
        self.down("/c", "/d")
        ok = {p: (200, HTML, self.fake.pages[p]) for p in ("/a", "/b")}
        self.fake.pages.update({p: [answer, (500, HTML, "")] for p, answer in ok.items()})
        run = self.check()
        self.assertEqual((run.note, self.kinds(run)), (SITE_DOWN, []))
        self.fake.pages.update(ok)
        run = self.check()
        self.assertEqual((run.note, run.changes.count()), ("", 2))

    def test_removed_page_and_first_check_stay_quiet(self):
        self.down("/a")
        self.assertEqual(self.kinds(self.check()), [])
        self.assertEqual(self.kinds(self.check()), [])
        self.fake.pages["/b"] = (404, HTML, "")
        self.assertEqual(self.kinds(self.check()), [(self.url("/b"), Change.REMOVED)])
        self.down("/b")
        self.assertEqual(self.kinds(self.check()), [])


class HookTests(Base):
    def hooks(self, **kw):
        links = mock.patch.multiple("competitors.links", record=mock.DEFAULT, after_run=mock.DEFAULT)
        return links, mock.patch("tracker.notify.page_alerts.after_run", **kw)

    def test_called_for_our_own_site(self):
        order = []
        links, alerts = self.hooks(side_effect=lambda run: order.append(("alerts", run.finished is not None)))
        with links as made, alerts:
            made["after_run"].side_effect = lambda run: order.append(
                ("links", CheckRun.objects.get(pk=run.pk).finished is not None))
            self.check()
            self.assertEqual(made["record"].call_count, 4)
            made["record"].reset_mock()
            self.check()
            made["record"].assert_not_called()
            self.fake.pages["/a"] = page("A", head=RICH, extra='<a href="/n" rel="nofollow">N</a>')
            run = self.check()
            made["record"].assert_called_once_with(
                MonitoredPage.objects.get(url=self.url("/a")),
                [{"url": self.url("/n"), "anchor": "N", "place": "main", "nofollow": True}], change=self.only(run))
            Snapshot.objects.update(version=1)
            made["record"].reset_mock()
            self.check()
            self.assertEqual(made["record"].call_count, 4)
        self.assertEqual(order, [("links", True), ("alerts", True)] * 4)

    def test_an_error_in_a_hook_never_fails_a_check(self):
        links, alerts = self.hooks(side_effect=ValueError("x"))

        def bad(page, *args, **kwargs):
            MonitoredPage.objects.create(competitor=page.competitor, url=page.url, first_seen=page.first_seen)

        with links as made, alerts, self.assertLogs("competitors.check", "ERROR"):
            made["record"].side_effect = bad
            made["after_run"].side_effect = ValueError("y")
            run = self.check()
        self.assertEqual((run.pages_checked, run.pages_failed), (4, 0))
        self.assertEqual(Snapshot.objects.filter(page__is_file=False).count(), 4)


class RivalHookTests(HookTests):
    own = False

    def test_called_for_our_own_site(self):
        links, alerts = self.hooks()
        with links as made, alerts as after:
            self.check()
        for call in (made["record"], made["after_run"], after):
            call.assert_not_called()

    test_an_error_in_a_hook_never_fails_a_check = None


@override_settings(DEEPSEEK_API_KEY="k")
class NeverAutomatedTests(Base):
    def test_ai_is_not_asked_about_certain_changes(self):
        with mock.patch("competitors.triage.requests.post", side_effect=fake_post("automated")) as post:
            self.check()
            self.fake.pages["/a"] = self.fake.pages["/a"].replace("index, follow", "noindex")
            self.fake.pages["/b"] = (404, HTML, "")
            self.fake.pages["/c"] = (500, HTML, "")
            self.fake.robots = "User-agent: *\nDisallow: /cart\n"
            run = self.check()
            post.assert_not_called()
            self.assertEqual(run.changes.count(), 4)
            self.assertFalse(run.changes.exclude(triage_label=Change.MEANINGFUL).exists())
            self.assertFalse(run.changes.filter(triage_summary="").exists())
            self.fake.pages["/a"] = self.fake.pages["/a"].replace("noindex", "index")
            self.fake.pages["/d"] = page("D", "Changed text", head=RICH)
            run = self.check()
            self.assertEqual(post.call_count, 1)
            self.assertEqual(len(json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])["items"]), 1)
        labels = {c.page.url[-1]: c.triage_label for c in run.changes.all()}
        self.assertEqual(labels, {"a": Change.MEANINGFUL, "d": Change.AUTOMATED})

    def test_guard_holds_without_a_label(self):
        self.check()
        self.fake.pages["/a"] = self.fake.pages["/a"].replace("index, follow", "noindex")
        self.fake.robots = "User-agent: *\nDisallow: /cart\n"
        with mock.patch("competitors.triage.requests.post", side_effect=fake_post("automated")) as post:
            run = self.check(triage=False)
            run.changes.update(triage_label=Change.UNKNOWN)
            triage.triage_run(run)
            post.assert_not_called()
            for change in run.changes.all():
                triage._apply(change.diff_hash, Change.AUTOMATED, "x")
        self.assertFalse(run.changes.filter(triage_label=Change.AUTOMATED).exists())


def snap(**kw):
    base = dict(title="", meta_description="", canonical="", headings=[], main_text="", robots="", hreflang=[], schema=[],
                social=[], images=[], links=[], redirect_to="", version=2)
    base.update(kw)
    return SimpleNamespace(**base)


def words(n, start=0):
    return " ".join("w%s" % i for i in range(start, start + n))


class SeverityTests(SimpleTestCase):
    URL = "https://example.com/a"

    def rate(self, kind, old, new, detail=None):
        a, b = snap(**old), snap(**new)
        return severity(kind, compare(a, b)[0], detail or {}, a, b, self.URL)

    def test_table(self):
        up, status = Change.UPDATED, Change.STATUS_CHANGE
        critical, important, minor = Change.CRITICAL, Change.IMPORTANT, Change.MINOR
        me, www, other = self.URL, "https://www.example.com/a/", "https://example.com/b"
        rows = [
            ("noindex added", critical, up, {}, {"robots": "nofollow, noindex"}, None),
            ("googlebot noindex added", critical, up, {}, {"robots": "googlebot:noindex"}, None),
            ("other bot noindex", minor, up, {}, {"robots": "otherbot:noindex"}, None),
            ("noindex kept", minor, up, {"robots": "noindex"}, {"robots": "googlebot:noindex"}, None),
            ("noindex removed", important, up, {"robots": "noindex"}, {}, None),
            ("snippet rule", minor, up, {}, {"robots": "nosnippet"}, None),
            ("removed", critical, Change.REMOVED, {}, {}, {"status": [200, 404]}),
            ("server error", critical, status, {}, {}, {"status": [200, 503], "redirect_to": ["", ""]}),
            ("working again", minor, status, {}, {}, {"status": [500, 200], "redirect_to": ["", ""]}),
            ("canonical to another page", critical, up, {"canonical": me}, {"canonical": other}, None),
            ("canonical set to another page", critical, up, {}, {"canonical": other}, None),
            ("canonical to itself", important, up, {"canonical": me}, {"canonical": www}, None),
            ("canonical back home", important, up, {"canonical": other}, {"canonical": me}, None),
            ("canonical gone", important, up, {"canonical": me}, {}, None),
            ("title", important, up, {"title": "a"}, {"title": "b"}, None),
            ("meta description", important, up, {}, {"meta_description": "b"}, None),
            ("h1", important, up, {"headings": [["h1", "a"]]}, {"headings": [["h1", "b"]]}, None),
            ("h2", minor, up, {"headings": [["h1", "a"]]}, {"headings": [["h1", "a"], ["h2", "b"]]}, None),
            ("redirect off site", important, status, {}, {}, {"status": [200, 301], "redirect_to": ["", other]}),
            ("redirect on site", important, status, {}, {}, {"status": [200, 200], "redirect_to": ["", other]}),
            ("redirected, own canonical", important, status, {"canonical": me},
             {"canonical": other, "redirect_to": other}, {"status": [200, 200], "redirect_to": ["", other]}),
            ("redirect gone", minor, status, {}, {}, {"status": [301, 200], "redirect_to": [other, ""]}),
            ("schema type removed", important, up, {"schema": ["FAQPage.name: x"]}, {}, None),
            ("schema part removed", important, up, {"schema": ["P.name: x", "P.offers.price: 1"]}, {"schema": ["P.name: x"]}, None),
            ("schema edited", minor, up, {"schema": ["P.name: x"]}, {"schema": ["P.name: y"]}, None),
            ("schema added", minor, up, {}, {"schema": ["P.name: y"]}, None),
            ("hreflang", important, up, {"hreflang": [["fr", other]]}, {}, None),
            ("large rewrite", important, up, {"main_text": words(900)}, {"main_text": words(900, 100)}, None),
            ("quarter of a short page", important, up, {"main_text": words(120)}, {"main_text": words(120, 30)}, None),
            ("small edit", minor, up, {"main_text": words(900)}, {"main_text": words(900, 40)}, None),
            ("typo in a long line", minor, up, {"main_text": words(400)}, {"main_text": words(400).replace("w7 ", "x ")}, None),
            ("moved text", minor, up, {"main_text": words(300) + "\n" + words(300, 300)},
             {"main_text": words(300, 300) + "\n" + words(300)}, None),
            ("images, links, social", minor, up, {}, {
                "images": [["/a", ""]], "links": [["/a", "A", "main"]], "social": [["og:title", "x"]]}, None),
            ("robots.txt blocks", critical, up, {}, {"main_text": words(500)}, {"robots": {"blocked": 1}}),
            ("robots.txt edit", important, up, {}, {"main_text": words(500)}, {"robots": {"blocked": 0}}),
            ("new page", minor, Change.NEW_PAGE, {}, {}, None),
        ]
        for name, expect, kind, old, new, detail in rows:
            with self.subTest(name):
                self.assertEqual(self.rate(kind, old, new, detail), expect)
