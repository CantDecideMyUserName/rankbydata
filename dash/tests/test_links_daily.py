import io
import socket
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.tests.fake import LoginMixin
from competitors import fetch, links
from competitors.models import Change, Competitor, LinkTarget, PageLink, url_hash
from competitors.tests.helpers import HTML, PUBLIC_IP, TEXT, XML, FakeAdapter, FakeClock, FakeSite, html, urlset
from tracker.models import Site
from tracker.tests.test_page_alerts import own_lock

HOME = "https://mine.com"
OUT = "https://out.com"
GONE = (404, HTML, "gone")
real_now = timezone.now


def page(title, *hrefs, text="Some words", nav=()):
    rows = "".join(f'<p><a href="{h}">To {h}</a></p>' for h in hrefs)
    menu = "".join(f'<a href="{h}">Menu {h}</a>' for h in nav)
    return html(title=title, body=f"<nav>{menu}</nav><main><h1>{title}</h1><p>{text}</p>{rows}</main>")


def moved(to, code=301):
    return code, {"Location": to}, ""


# days on a fake site
@override_settings(DEEPSEEK_API_KEY="", COMPETITORS_DELAY=0)
class Daily(LoginMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        lock = own_lock()
        lock.start()
        self.addCleanup(lock.stop)
        self.clock, self.skip, self.begin = FakeClock(), timedelta(), real_now() - timedelta(days=60)
        self.fake, self.ips, self.sitemap = FakeSite("mine.com"), {}, None
        self.web = FakeAdapter({}, self.clock)

        def session():
            s = fetch.Session()
            s.trust_env = False
            s.mount("http://", self.web)
            s.mount("https://", self.web)
            return s

        def resolve(host, port):
            ip = self.ips.get(host, PUBLIC_IP)
            if isinstance(ip, Exception):
                raise ip
            return [ip]

        for name, value in (
                ("django.utils.timezone.now", lambda: self.begin + self.skip + timedelta(seconds=self.clock.now)),
                ("competitors.fetch.make_session", session), ("competitors.links.make_session", session),
                ("competitors.fetch.resolve_host", resolve),
                ("competitors.links.Asker.sleep", staticmethod(self.clock.sleep)),
                ("competitors.links.Asker.clock", staticmethod(self.clock.clock)),
                ("competitors.links.WORKERS", 1), ("competitors.jobs.limit_self", mock.Mock())):
            patcher = mock.patch(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.site = Site.objects.create(name="Mine", domain="mine.com", gsc_property="sc-domain:mine.com")
        self.own = Competitor.objects.create(site=self.site, name="Mine", domain="mine.com", is_own_site=True)
        self.client.force_login(User.objects.create_user("owner", password="not-used-123", is_staff=True))

    @property
    def pages(self):
        return self.fake.pages

    def routes(self):
        routes = self.fake.routes()
        if self.sitemap is not None:
            routes[HOME + "/sitemap.xml"] = (200, XML, urlset([HOME + p for p in self.sitemap]))
        return routes

    def read(self):
        self.web.routes = self.routes()
        del self.web.calls[:]
        call_command("check_competitors", "--here", "--site", "mine.com", stdout=io.StringIO())
        self.clock.now += 60

    def next_day(self, days=1):
        self.skip += timedelta(days=days)
        self.read()

    def check_now(self):
        self.clock.now += 600
        self.web.routes = self.routes()
        del self.web.calls[:]
        call_command("check_links", "--site", "mine.com", "--again", stdout=io.StringIO())

    def api(self, path="", **data):
        r = self.client.get(f"/api/s/mine.com/links/{path}", data)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    def counts(self):
        c = self.api()["counts"]
        return c["broken"], c["redirect"], c["unsure"]

    def rows(self, name="broken", **data):
        return {r["url"].replace(HOME, ""): r for r in self.api("rows/", list=name, **data)["rows"]}

    def panel(self, url):
        r = self.api(f"{self.target(url).pk}/")
        return r, {x["url"].replace(HOME, ""): x for x in r["on"]}

    def target(self, url):
        return LinkTarget.objects.get(url=url if "://" in url else HOME + url)

    def last(self, path, kind=None):
        qs = Change.objects.filter(page__url=HOME + path)
        return (qs.filter(kind=kind) if kind else qs).latest("detected_at")

    def broke(self, change):
        change.refresh_from_db()
        return change.broken_links

    def asked(self, word=""):
        return [u for u in self.web.urls() if word in u and not u.endswith("/robots.txt")]


class ChainTests(Daily):
    def test_dead_link_removed_page_and_repair(self):
        self.pages.update({"/": page("Home", "/a", "/b", "/guide"), "/a": page("A", "/", "/guide", f"{OUT}/ok"),
                           "/b": page("B", "/guide"), "/guide": page("Guide", "/")})
        self.fake.extra[f"{OUT}/ok"] = (200, HTML, "")
        self.read()
        self.assertEqual((self.counts(), self.own.changes.count()), ((0, 0, 0), 0))

        self.pages["/a"] = page("A", "/", "/guide", f"{OUT}/ok", f"{OUT}/dead")
        self.next_day()
        edit = self.last("/a")
        self.assertEqual((edit.kind, edit.broken_links, self.counts()), ("updated", 1, (1, 0, 0)))
        row = self.rows()[f"{OUT}/dead"]
        self.assertEqual((row["pages"], row["by"]["id"], row["by"]["what"], row["why"]),
                         (1, edit.pk, "edited", "Not found (404)"))

        self.pages["/guide"] = GONE
        self.next_day()
        removal = self.last("/guide")
        self.assertEqual((removal.kind, removal.broken_links, self.broke(edit)), ("removed", 3, 1))
        self.assertEqual({u: (r["pages"], r["by"]["id"]) for u, r in self.rows().items()},
                         {"/guide": (3, removal.pk), f"{OUT}/dead": (1, edit.pk)})
        band = self.api(change=removal.pk)["change"]
        self.assertEqual((band["links"]["broken"], band["pages"]["broken"]), (3, 3))
        self.assertEqual(set(self.rows(change=removal.pk)), {"/guide"})
        _, on = self.panel("/guide")
        self.assertEqual({u: x["by"]["id"] for u, x in on.items()}, dict.fromkeys(("/", "/a", "/b"), removal.pk))

        self.pages["/b"] = page("B", "/a")
        self.pages["/a"] = page("A", "/", "/guide", f"{OUT}/ok")
        self.next_day()
        self.assertEqual((self.broke(removal), self.broke(edit), self.counts()), (2, 0, (1, 0, 0)))
        self.assertEqual(set(self.panel("/guide")[1]), {"/", "/a"})

        self.pages["/guide"] = page("Guide", "/")
        self.next_day()
        self.assertEqual((self.broke(removal), self.counts(), self.rows()), (0, (0, 0, 0), {}))
        self.assertEqual(self.client.get("/mine.com/links/").status_code, 200)

    def test_same_edit_on_every_page(self):
        names = [f"/p{n}" for n in range(12)]
        self.pages.update({n: page(n, "/", text=f"About {n}") for n in names})
        self.pages["/"] = page("Home", *names)
        self.read()
        for n in names:
            self.pages[n] = page(n, "/", text=f"About {n}", nav=("/dead",))
        self.next_day()
        r = self.rows()["/dead"]
        self.assertEqual((r["pages"], r["by"]["what"], r["mixed"]), (12, "edited", False))
        self.assertEqual(sum(self.own.changes.values_list("broken_links", flat=True)), 12)


class MovedTests(Daily):
    def setUp(self):
        super().setUp()
        self.pages.update({"/": page("Home", "/a", "/c"), "/a": page("A", "/", "/c"), "/c": page("C", "/")})
        self.read()

    def test_page_sent_to_a_dead_address(self):
        self.pages["/c"] = moved("https://new.com/typo")
        self.next_day()
        move = self.last("/c")
        t = self.target("/c")
        self.assertEqual((t.state, t.status, t.broken_by, t.state_since, move.broken_links),
                         ("broken", 404, move, move.detected_at, 2))
        self.assertEqual((self.counts(), self.rows()["/c"]["by"]["what"]), ((1, 0, 0), "moved"))
        self.next_day()
        self.assertEqual((self.counts(), self.broke(move)), ((1, 0, 0), 2))
        self.fake.extra["https://new.com/typo"] = (200, HTML, "")
        self.next_day()
        self.next_day()
        self.assertEqual((self.counts(), self.broke(move)), ((0, 1, 0), 0))
        self.assertEqual(self.rows("redirect")["/c"]["by"]["id"], move.pk)

    def test_the_other_website_drops_the_page_later(self):
        self.pages["/c"] = moved("https://new.com/c")
        self.fake.extra["https://new.com/c"] = (200, HTML, "")
        self.next_day()
        move = self.last("/c")
        self.assertEqual((self.counts(), move.broken_links, self.rows("redirect")["/c"]["why"]),
                         ((0, 1, 0), 0, "Redirects"))
        del self.fake.extra["https://new.com/c"]
        for _ in range(4):
            self.next_day()
        self.assertEqual((self.counts(), self.broke(move)), ((1, 0, 0), 0))
        self.assertIsNone(self.rows()["/c"]["by"])
        self.pages["/c"] = moved("https://new.com/other")
        self.fake.extra["https://new.com/other"] = (200, HTML, "")
        self.next_day()
        self.assertEqual((self.counts(), self.rows("redirect")["/c"]["to"]), ((0, 1, 0), "https://new.com/other"))

    def test_page_sent_to_a_website_that_does_not_exist(self):
        self.ips["lost.com"] = socket.gaierror(socket.EAI_NONAME, "unknown")
        self.pages["/c"] = moved("https://lost.com/c")
        self.next_day()
        move = self.last("/c")
        self.assertEqual((self.counts(), move.broken_links), ((0, 0, 1), 0))
        self.check_now()
        self.assertEqual(self.counts(), (0, 0, 1))
        self.next_day()
        t = self.target("/c")
        self.assertEqual((self.counts(), self.broke(move)), ((1, 0, 0), 2))
        self.assertEqual((t.broken_by, t.state_since, self.rows()["/c"]["why"]), (move, move.detected_at, "No such website"))
        self.next_day()
        self.assertEqual((self.counts(), self.broke(move)), ((1, 0, 0), 2))

    def test_the_other_website_disappears_later(self):
        self.pages["/c"] = moved("https://new.com/c")
        self.fake.extra["https://new.com/c"] = (200, HTML, "")
        self.next_day()
        move = self.last("/c")
        self.assertEqual(self.counts(), (0, 1, 0))
        self.ips["new.com"] = socket.gaierror(socket.EAI_NONAME, "unknown")
        self.next_day(3)
        self.assertEqual(self.counts(), (0, 0, 1))
        self.next_day()
        self.assertEqual((self.counts(), self.broke(move), self.rows()["/c"]["by"]), ((1, 0, 0), 0, None))
        self.assertGreater(self.target("/c").state_since, move.detected_at)

    def test_the_other_website_refuses_us(self):
        self.pages["/c"] = moved("https://new.com/c")
        self.fake.extra["https://new.com/c"] = (403, HTML, "")
        self.next_day()
        self.assertEqual((self.counts(), self.rows("unsure")["/c"]["why"]), ((0, 0, 1), "Access refused (403)"))


class SpellingTests(Daily):
    def test_removed_page_linked_by_other_spellings(self):
        self.pages.update({"/": page("Home", "/a", "/b", "/c/"), "/a": page("A", "/c/"),
                           "/b": page("B", "http://mine.com/c"), "/c": page("C", "/")})
        self.fake.extra.update({HOME + "/c/": moved(HOME + "/c"), "http://mine.com/c": moved(HOME + "/c"),
                                "http://mine.com/robots.txt": moved(HOME + "/robots.txt")})
        self.read()
        self.assertEqual(self.counts(), (0, 2, 0))
        self.pages["/c"] = GONE
        self.next_day()
        removal = self.last("/c")
        self.assertEqual((self.counts(), removal.broken_links), ((2, 0, 0), 3))
        self.assertEqual({r["by"]["id"] for r in self.rows().values()}, {removal.pk})
        self.next_day()
        self.next_day()
        self.assertEqual((self.counts(), self.broke(removal), self.target("/c/").state_since),
                         ((2, 0, 0), 3, removal.detected_at))
        self.pages["/c"] = page("C", "/")
        self.next_day()
        self.assertEqual((self.counts(), self.broke(removal)), ((0, 2, 0), 0))

    def test_new_link_to_another_spelling_of_a_removed_page(self):
        self.pages.update({"/": page("Home", "/a", "/c"), "/a": page("A", "/"), "/c": page("C", "/")})
        self.fake.extra[HOME + "/c/"] = moved(HOME + "/c")
        self.read()
        self.pages["/c"] = GONE
        self.next_day()
        self.pages["/a"] = page("A", "/", "/c/")
        self.next_day()
        edit, removal = self.last("/a"), self.last("/c", Change.REMOVED)
        self.assertEqual((self.counts(), edit.broken_links, self.broke(removal)), ((2, 0, 0), 1, 1))

    def test_removed_page_on_the_www_address(self):
        www = "https://www.mine.com"
        self.sitemap = ["/", "/a", "/c"]
        self.pages.update({"/": page("Home", "/a", www + "/c"), "/a": page("A", "/", www + "/c"),
                           "/c": moved(www + "/c")})
        self.fake.extra[www + "/c"] = (200, HTML, page("C", HOME + "/"))
        self.fake.extra[www + "/robots.txt"] = (404, TEXT, "")
        self.read()
        self.assertEqual(self.counts(), (0, 0, 0))
        del self.fake.extra[www + "/c"]
        self.next_day()
        removal = self.last("/c")
        self.assertEqual((removal.kind, self.counts(), removal.broken_links), ("removed", (1, 0, 0), 2))
        # only the new one stays
        self.fake.extra[www + "/c"] = (200, HTML, page("C", HOME + "/"))
        self.pages["/c"] = GONE
        self.next_day()
        self.assertEqual((self.counts(), self.broke(removal)), ((0, 0, 0), 0))


class HowOftenTests(Daily):
    def test_working_links_every_third_day_oldest_first(self):
        self.pages.update({"/": page("Home", "/a"), "/a": page("A", "/", f"{OUT}/x")})
        self.fake.extra[f"{OUT}/x"] = (200, HTML, "")
        self.read()
        seen = []
        for day in range(1, 7):
            self.next_day()
            if self.asked("out.com"):
                seen.append(day)
        self.assertEqual(seen, [3, 6])
        self.assertEqual(self.api()["late"], 0)
        self.skip += timedelta(days=5)
        self.assertEqual(self.api()["late"], 1)
        del self.fake.extra[f"{OUT}/x"]
        self.read()
        self.assertEqual(self.counts(), (1, 0, 0))

    def test_order_when_time_is_short(self):
        self.pages["/"] = page("Home")
        self.read()
        home, now = self.own.pages.get(is_file=False), timezone.now()
        for name, state, days in (("fine1", "ok", 4), ("fine9", "ok", 9), ("fine9b", "ok", 9), ("dead", "broken", 1),
                                  ("fresh", "ok", 1), ("new", "unchecked", None)):
            url = f"https://{name}.com/"
            t = LinkTarget.objects.create(competitor=self.own, url=url, state=state, state_since=now,
                                          checked_at=now - timedelta(days=days) if days else None)
            PageLink.objects.create(page=home, target=t, first_seen=now)
        del self.web.calls[:]
        links.check(self.own)
        self.assertEqual([u.split("/")[2] for u in dict.fromkeys(self.asked())],
                         ["new.com", "dead.com", "fine9.com", "fine9b.com", "fine1.com"])


class CheckNowTests(Daily):
    def setUp(self):
        super().setUp()
        self.pages.update({"/": page("Home", "/a", "/c"), "/a": page("A", "/", "/c/"), "/c": page("C", "/")})
        self.fake.extra[HOME + "/c/"] = moved(HOME + "/c")
        self.read()
        self.pages["/c"] = GONE
        self.next_day()
        self.removal = self.last("/c")
        self.assertEqual((self.counts(), self.removal.broken_links), ((2, 0, 0), 2))

    def test_page_put_back(self):
        self.check_now()
        self.assertEqual((self.counts(), self.broke(self.removal)), ((2, 0, 0), 2))
        self.pages["/c"] = page("C", "/")
        self.check_now()
        self.assertIn(HOME + "/c", self.asked())
        self.assertEqual((self.counts(), self.broke(self.removal)), ((0, 1, 0), 0))
        self.next_day()
        self.assertEqual((self.counts(), self.broke(self.removal)), ((0, 1, 0), 0))
        self.pages["/c"] = GONE
        self.next_day()
        again = self.last("/c", Change.REMOVED)
        self.assertEqual((self.counts(), again.broken_links, self.broke(self.removal)), ((2, 0, 0), 2, 0))

    def test_page_redirected(self):
        self.pages["/c"] = moved("/a")
        self.check_now()
        self.assertEqual((self.counts(), self.broke(self.removal)), ((0, 2, 0), 0))
        self.assertEqual(self.rows("redirect")["/c"]["to"], HOME + "/a")
        self.next_day()
        self.assertEqual(self.counts(), (0, 2, 0))

    def test_removed_page_no_longer_in_the_sitemap(self):
        self.sitemap = ["/", "/a"]
        self.next_day()
        self.assertEqual(self.counts(), (2, 0, 0))
        self.pages["/c"] = page("C", "/")
        self.next_day()
        self.assertEqual((self.counts(), self.broke(self.removal)), ((0, 1, 0), 0))
        self.pages["/c"] = GONE
        for _ in range(4):
            self.next_day()
        self.assertEqual(self.counts(), (2, 0, 0))


class ErrorPageTests(Daily):
    def test_server_error_stays_broken_until_it_is_fixed(self):
        self.pages.update({"/": page("Home", "/c"), "/c": page("C", "/")})
        self.read()
        self.pages["/c"] = (500, HTML, "oops")
        self.next_day()
        self.assertEqual(self.counts(), (0, 0, 1))
        for _ in range(3):
            self.next_day()
            self.assertEqual((self.counts(), self.last("/c").broken_links), ((1, 0, 0), 1))
        self.check_now()
        self.assertEqual(self.counts(), (1, 0, 0))
        self.pages["/c"] = page("C", "/")
        self.check_now()
        self.assertEqual(self.counts(), (0, 0, 0))


class LonelyTests(Daily):
    def lonely(self):
        r = self.api()
        return r["lonely"], (r["pages"]["read"], r["pages"]["total"])

    def test_only_when_every_page_was_read(self):
        names = [f"/p{n}" for n in range(1, 20)]
        self.pages.update({n: page(n, "/") for n in names})
        self.pages["/"] = page("Home", *(n for n in names if n != "/p5"))
        self.pages["/p6"] = page("P6", "/", "/p5")
        good = self.pages["/p6"]
        self.pages["/p6"] = (403, HTML, "")
        self.read()
        self.assertEqual(self.lonely(), (None, (19, 20)))
        self.pages["/p6"] = good
        self.next_day()
        self.assertEqual(self.lonely(), (0, (20, 20)))

    def test_page_without_links_counts_as_read(self):
        self.pages.update({"/": page("Home", "/a"), "/a": page("A", "/"), "/b": page("B")})
        self.read()
        self.assertEqual(self.lonely(), (1, (3, 3)))

    def test_addresses_that_hold_no_page(self):
        self.pages.update({"/": page("Home", "/a"), "/a": page("A", "/"), "/never": GONE,
                           "/data": (200, {"Content-Type": "application/json"}, "{}")})
        self.read()
        self.assertEqual(self.lonely(), (0, (2, 2)))

    def test_sitemap_is_named_per_page(self):
        self.pages.update({"/": page("Home", "/a", "/b", "/c"), "/a": page("A", "/"), "/b": page("B", "/"),
                           "/c": page("C", "/")})
        self.read()
        self.sitemap = ["/", "/a", "/b"]
        self.pages["/"] = page("Home", "/a")
        self.next_day()
        self.assertEqual({u: r["listed"] for u, r in self.rows("lonely").items()}, {"/b": True, "/c": False})

    def test_site_without_a_sitemap(self):
        self.fake.sitemap = False
        self.pages.update({"/": page("Home", "/a", "/b"), "/a": page("A", "/"), "/b": page("B", "/")})
        self.read()
        self.pages["/"] = page("Home", "/a")
        self.next_day()
        self.assertEqual({u: r["listed"] for u, r in self.rows("lonely").items()}, {"/b": False})

    def test_spelling_that_was_not_asked_yet(self):
        self.pages.update({"/": page("Home", "/a/"), "/a": page("A", "/")})
        with mock.patch("competitors.links.SECONDS", 0):
            self.read()
        self.assertEqual((self.target("/a/").state, self.lonely()), ("unchecked", (0, (2, 2))))


class NoLinksTests(Daily):
    def test_menu_built_by_script(self):
        self.pages.update({"/": html(title="App", body="<div id=root></div>"),
                           "/about": html(title="About", body="<div id=root>x</div>")})
        self.assertEqual(self.api()["state"], "waiting")
        self.read()
        r = self.api()
        self.assertEqual((r["state"], r["pages"]), ("empty", {"read": 2, "total": 2}))
        with mock.patch("competitors.jobs.spawn") as pages, mock.patch("competitors.links.service.spawn") as check:
            r = self.client.post("/api/s/mine.com/links/check/", {}, content_type="application/json")
        self.assertEqual((r.status_code, pages.called, check.called), (200, False, True))


class CauseTests(Daily):
    def test_address_that_died_by_itself_and_a_later_edit(self):
        self.pages.update({"/": page("Home", "/a", "/b"), "/a": page("A", "/", f"{OUT}/x"), "/b": page("B", "/")})
        self.fake.extra[f"{OUT}/x"] = (200, HTML, "")
        self.read()
        del self.fake.extra[f"{OUT}/x"]
        self.next_day(8)
        died = self.target(f"{OUT}/x").state_since
        self.pages["/b"] = page("B", "/", f"{OUT}/x")
        self.next_day()
        edit = self.last("/b")
        row = self.rows()[f"{OUT}/x"]
        self.assertEqual((row["by"], row["mixed"], row["pages"], self.broke(edit)), (None, True, 2, 1))
        r, on = self.panel(f"{OUT}/x")
        link = PageLink.objects.get(page__url=HOME + "/b", target__url=f"{OUT}/x")

        def at(value):
            return timezone.localtime(value).isoformat()

        self.assertEqual((on["/a"]["by"], on["/a"]["since"]), (None, at(died)))
        self.assertEqual((on["/b"]["by"]["id"], on["/b"]["since"]), (edit.pk, at(link.first_seen)))
        out = {x["page"].replace(HOME, ""): (x["by"] and x["by"]["id"], x["since"]) for x in self.api("export/")["rows"]}
        self.assertEqual(out, {"/a": (None, at(died)), "/b": (edit.pk, at(link.first_seen))})
        mine = self.rows(change=edit.pk)[f"{OUT}/x"]
        self.assertEqual((mine["by"]["id"], mine["since"]), (edit.pk, at(link.first_seen)))
        self.assertEqual([x["page"] for x in self.api("export/", change=edit.pk)["rows"]], [HOME + "/b"])


class SmallTests(Daily):
    def look(self, url, routes=None):
        self.web.routes = routes or {}
        asker = links.Asker()
        return asker.look(url, asker._tools())

    def shown(self, found):
        from dash.api.links import _why
        return _why(LinkTarget(state=found.state, status=found.status, reason=found.reason))

    def test_robots_txt_that_redirects(self):
        rules = (200, TEXT, "User-agent: *\nDisallow: /private\n")
        found = self.look("http://out.com/private/x", {
            "http://out.com/robots.txt": moved(OUT + "/robots.txt"), OUT + "/robots.txt": rules,
            "http://out.com/private/x": moved(OUT + "/private/x"), OUT + "/private/x": (200, HTML, "")})
        self.assertEqual((found.state, found.reason, self.asked("private")), ("unsure", fetch.ROBOTS, []))
        found = self.look(OUT + "/private/x", {
            OUT + "/robots.txt": moved("https://www.out.com/robots.txt"), "https://www.out.com/robots.txt": rules,
            OUT + "/private/x": (200, HTML, "")})
        self.assertEqual((found.state, found.reason, self.asked("private")), ("unsure", fetch.ROBOTS, []))
        self.ips["127.0.0.1"] = "127.0.0.1"
        del self.web.calls[:]
        found = self.look(OUT + "/ok", {OUT + "/robots.txt": moved("http://127.0.0.1/robots.txt"),
                                        OUT + "/ok": (200, HTML, "")})
        self.assertEqual((found.state, [u for u in self.web.urls() if "127" in u]), ("ok", []))
        found = self.look(OUT + "/ok", {OUT + "/robots.txt": moved("/robots.txt"), OUT + "/ok": (200, HTML, "")})
        self.assertEqual(found.state, "ok")

    def test_redirects_are_named_right(self):
        chain = {f"{OUT}/{n}": moved(f"{OUT}/{n + 1}") for n in range(7)}
        self.assertEqual(self.shown(self.look(OUT + "/0", chain)), "More than 5 redirects")
        for to in ("/a", "/b"):
            found = self.look(OUT + "/a", {OUT + "/a": moved(to), OUT + "/b": moved("/a")})
            self.assertEqual(self.shown(found), "Redirects in a circle")
        for place in ({"Location": "http://[bad"}, {"Location": "mailto:a@b.c"}, {}):
            found = self.look(OUT + "/a", {OUT + "/a": (301, place, "")})
            self.assertEqual((found.state, self.shown(found)), ("unsure", "Redirects to an address that is not valid"))
        self.assertEqual(self.shown(self.look(OUT + "/a", {OUT + "/a": moved("/b"), OUT + "/b": (200, HTML, "")})),
                         "Redirects")

    def test_refusals_are_named_right(self):
        self.ips.update({"inside.com": "10.0.0.1", "lost.com": socket.gaierror(socket.EAI_AGAIN, "again"),
                         "no.com": socket.gaierror(socket.EAI_NONAME, "unknown")})
        self.assertEqual({u: self.shown(self.look(u)) for u in (
            "https://out.com:8443/", "https://inside.com/", "https://lost.com/", "https://no.com/")}, {
            "https://out.com:8443/": "Unusual port, not checked", "https://inside.com/": "Not a public address",
            "https://lost.com/": "The name server gave no answer",
            "https://no.com/": "No such website, looked up again tomorrow"})

    def test_malformed_redirect_does_not_stop_the_page_check(self):
        self.pages.update({"/": page("Home", "/a", "/c", f"{OUT}/x"), "/a": page("A", "/"), "/c": page("C", "/")})
        self.fake.extra[f"{OUT}/x"] = moved("http://[bad")
        self.read()
        self.pages["/a"] = moved("http://[bad")
        self.next_day()
        run = self.own.runs.latest("started")
        self.assertEqual((run.pages_checked, self.target(f"{OUT}/x").state, self.target("/a").state),
                         (3, "unsure", "unsure"))

    def test_both_link_texts(self):
        self.pages.update({"/": page("Home", "/a"), "/a": html(title="A", body=(
            '<nav><a href="/gone">Menu</a></nav><main><p><a href="/gone">First</a> <a href="/gone">Second</a> '
            '<a href="/gone">First</a> <a href="/gone"><img src="/x.png"></a> <a href="/">Home</a></p></main>'))})
        self.read()
        self.assertEqual(self.panel("/gone")[1]["/a"]["texts"], ["First", "Second", "Menu"])

    def test_all_rows_in_the_file(self):
        self.pages["/"] = page("Home")
        self.read()
        home, now = self.own.pages.get(is_file=False), timezone.now()
        urls = [f"{OUT}/{n}" for n in range(12)]
        LinkTarget.objects.bulk_create([LinkTarget(competitor=self.own, url=u, url_hash=url_hash(u), state="broken",
                                                   status=404, state_since=now, checked_at=now) for u in urls])
        PageLink.objects.bulk_create([PageLink(page=home, target=t, first_seen=now)
                                      for t in LinkTarget.objects.filter(url__in=urls)])
        links.tally(self.own)
        got, start, calls = [], 0, 0
        with mock.patch("dash.api.links.EXPORT", 5):
            while start is not None:
                r = self.api("export/", start=start)
                got, start, calls = got + r["rows"], r["next"], calls + 1
        self.assertEqual((sorted(x["url"] for x in got), calls), (sorted(urls), 3))
        self.assertEqual(self.client.get("/api/s/mine.com/links/export/", {"start": "x"}).status_code, 400)

    def test_progress_counts_every_link(self):
        told = []
        rows = [(n, f"https://h{n}.com/", None) for n in range(7)]
        links.Asker().run(rows, lambda batch: None, lambda done, total: told.append(done))
        self.assertEqual(told, list(range(8)))

    def test_no_connection_is_told(self):
        self.pages.update({"/": page("Home", "/a"), "/a": page("A", f"{OUT}/dead")})
        self.read()
        self.assertIsNone(self.api()["offline"])
        for host in ("mine.com", "www.mine.com", "out.com"):
            self.ips[host] = socket.gaierror(socket.EAI_NONAME, "offline")
        with self.assertLogs("competitors.links", "WARNING"):
            self.check_now()
        self.assertTrue(self.api()["offline"])
        self.ips.clear()
        self.check_now()
        self.assertIsNone(self.api()["offline"])

    def test_odd_values_in_the_address(self):
        self.pages.update({"/": page("Home", "/gone")})
        self.read()
        get = self.client.get
        for path in ("", "rows/", "export/"):
            for value in ("²", "%", "\x00", "1" * 30):
                self.assertEqual(get(f"/api/s/mine.com/links/{path}", {"change": value}).status_code, 404, value)
        self.assertEqual(self.api("rows/", q="\x00gone")["total"], 1)
        with mock.patch("dash.api.links._filtered", return_value=LinkTarget.objects.none()) as made:
            self.api("rows/", q="a\x00b\x01")
        self.assertEqual(made.call_args[0][3], "ab")
