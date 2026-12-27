from datetime import timedelta
from functools import partial
from unittest import mock

import requests
from django.test import override_settings
from django.utils import timezone

from competitors import inbound
from competitors.fetch import Fetcher
from competitors.models import Change, CheckRun, Competitor, ExclusionRule, MonitoredPage, PageLink
from competitors.review import build_fields
from dash.tests.test_links_daily import GONE, HOME, Daily, moved, page
from moved.models import Redirect
from tracker.models import GscPageDay, GscSiteDay

SILENT = requests.Timeout("no answer")


class Nights(Daily):
    def setUp(self):
        super().setUp()
        # no real waiting between tries
        quick = mock.patch("competitors.check.Fetcher", partial(Fetcher, sleep=self.clock.sleep, clock=self.clock.clock))
        quick.start()
        self.addCleanup(quick.stop)

    def site_of(self, n, *more, nav=()):
        # home links to every page
        names = [f"/p{i}" for i in range(n)]
        self.pages["/"] = page("Home", *names, *more, nav=nav)
        for name in names:
            self.pages[name] = page(f"Page {name}", "/", *more, nav=nav)
        return names

    def told(self):
        run = CheckRun.objects.filter(competitor=self.own).latest("pk")
        return {c.page.url.replace(HOME, ""): c for c in run.changes.filter(kind=Change.LINKS).select_related("page")}

    def lines(self):
        return {url: c.triage_summary for url, c in self.told().items()}

    def rows(self, change, name="inbound"):
        return [(r["t"], r["text"].replace(HOME, "")) for f in build_fields(change) if f["name"] == name for r in f["rows"]]


class LostAndGainedTests(Nights):
    def setUp(self):
        super().setUp()
        self.site_of(6, "/pricing")
        self.pages["/pricing"] = page("Pricing", "/")
        self.pages["/other"] = page("Other", "/")
        self.pages["/p5"] = page("Page /p5", "/", "/other")
        self.read()

    def test_first_check_tells_nothing(self):
        self.assertEqual(self.told(), {})
        self.assertIsNotNone(Competitor.objects.get().links_compared)
        self.next_day()
        self.assertEqual(self.told(), {})

    def test_lost_and_gained_with_pages_and_texts(self):
        for name in ("/p0", "/p1", "/p2"):
            self.pages[name] = page(f"Page {name}", "/")
        self.pages["/other"] = page("Other", "/", "/pricing")
        self.next_day()
        self.assertEqual(self.lines(), {"/pricing": "Lost 3 internal links, gained 1 (6 to 4)"})
        change = self.told()["/pricing"]
        self.assertEqual(self.rows(change), [
            ("del", "To /pricing -> /p0"), ("del", "To /pricing -> /p1"), ("del", "To /pricing -> /p2"),
            ("add", "To /pricing -> /other")])
        self.assertEqual((change.detail["links"], change.field_stats, change.pages, change.sitewide_group),
                         ({"lost": 3, "gained": 1, "before": 6, "after": 4}, {"inbound": [-3, 1]}, 1, None))
        self.assertEqual((change.severity, change.triage_label), (Change.MINOR, Change.MEANINGFUL))
        self.next_day()
        self.assertEqual(self.told(), {})
        self.assertFalse(PageLink.objects.exclude(pending=0).exists())

    def test_several_links_on_one_page_count_once(self):
        self.pages["/p0"] = page("Page /p0", "/", "/pricing", "/pricing#faq", "/pricing/", "/pricing?utm_source=foot", nav=["/pricing"])
        self.next_day()
        self.assertEqual(self.lines(), {})
        self.pages["/p0"] = page("Page /p0", "/", "/pricing/?gclid=x")
        self.next_day()
        self.assertEqual(self.lines(), {})
        self.pages["/p0"] = page("Page /p0", "/")
        self.next_day()
        self.assertEqual(self.lines(), {"/pricing": "Lost 1 internal link (6 to 5)"})

    def test_page_that_could_not_be_read_keeps_its_links(self):
        for answer in (SILENT, (503, {}, "down"), (403, {}, "no"), (429, {}, "")):
            with self.subTest(answer):
                self.pages["/p0"] = answer
                for _ in range(3):
                    self.next_day()
                    self.assertEqual(self.lines(), {})
                self.pages["/p0"] = page("Page /p0", "/", "/pricing")
                self.next_day()
                self.assertEqual(self.lines(), {})

    def test_removed_page_lost_its_links_and_gets_them_back(self):
        self.pages["/p5"] = GONE
        self.next_day()
        self.assertEqual(self.lines(), {
            "/": "Lost 1 internal link (8 to 7), the page with the link was removed",
            "/other": "Lost 1 internal link (1 to 0), the page with the link was removed. No other page links to it now"})
        change = self.told()["/other"]
        self.assertEqual(change.severity, Change.IMPORTANT)
        self.assertEqual(self.rows(change), [("del", "To /other, page removed -> /p5")])
        self.next_day()
        self.assertEqual(self.lines(), {})
        self.pages["/p5"] = page("Page /p5", "/", "/other")
        self.next_day()
        self.assertEqual(self.lines(), {"/": "Gained 1 internal link (7 to 8)", "/other": "Gained 1 internal link (0 to 1)"})

    def test_redirected_page_lost_its_links(self):
        self.pages["/p5"] = moved(f"{HOME}/p4")
        self.next_day()
        self.assertEqual(self.lines(), {
            "/": "Lost 1 internal link (8 to 7), the page with the link redirects now",
            "/other": "Lost 1 internal link (1 to 0), the page with the link redirects now. No other page links to it now"})
        self.next_day()
        self.assertEqual(self.lines(), {})

    def test_page_moved_with_a_redirect_keeps_its_links(self):
        self.pages["/new5"] = page("Page /p5", "/", "/other")
        self.pages["/p5"] = moved(f"{HOME}/new5")
        self.pages["/"] = page("Home", *(f"/p{i}" for i in range(5)), "/new5", "/pricing")
        for _ in range(3):
            self.next_day()
            self.assertEqual(self.lines(), {})

    def test_excluded_and_skipped_pages_keep_their_links(self):
        ExclusionRule.objects.create(site=self.site, kind="url", value="/p0")
        for name in ("/p0", "/p1"):
            self.pages[name] = page(f"Page {name}", "/")
        self.next_day()
        self.assertEqual(self.lines(), {"/pricing": "Lost 1 internal link (6 to 5)"})
        ExclusionRule.objects.create(site=self.site, kind="selector", value="main p")
        self.next_day()
        self.assertEqual(self.lines(), {})

    def test_check_that_reads_a_part(self):
        for name in ("/p0", "/p1", "/p2"):
            self.pages[name] = page(f"Page {name}", "/")
        Competitor.objects.update(max_pages=3)
        seen = 0
        for _ in range(8):
            self.next_day()
            for change in self.told().values():
                seen += change.detail["links"]["lost"]
                read = [u.replace(HOME, "") for u in self.web.urls()]
                self.assertTrue({r[1].split(" -> ")[1] for r in self.rows(change)} <= set(read))
        self.assertEqual(seen, 3)

    def test_stopped_check_is_told_by_the_next(self):
        self.pages["/p0"] = page("Page /p0", "/")
        with mock.patch("competitors.check.Checker._settle_asides", side_effect=SystemExit(1)):
            with self.assertRaises(SystemExit):
                self.next_day()
        self.assertEqual(self.lines(), {})
        self.next_day()
        self.assertEqual(self.lines(), {"/pricing": "Lost 1 internal link (6 to 5)"})

    def test_first_check_after_the_update_only_takes_stock(self):
        # stored links, never compared
        Competitor.objects.update(links_compared=None)
        self.pages["/p0"] = page("Page /p0", "/")
        self.pages["/p5"] = GONE
        self.next_day()
        self.assertEqual(self.lines(), {})
        self.assertFalse(PageLink.objects.exclude(pending=0).exists())
        self.assertTrue(MonitoredPage.objects.get(url=HOME + "/p5").links_gone)
        self.pages["/p1"] = page("Page /p1", "/")
        self.next_day()
        self.assertEqual(self.lines(), {"/pricing": "Lost 1 internal link (5 to 4)"})

    def test_new_page_brings_links_and_is_told_as_new(self):
        self.pages["/post"] = page("Post", "/", "/pricing", "/other")
        self.pages["/"] = page("Home", *(f"/p{i}" for i in range(6)), "/pricing", "/post")
        self.next_day()
        (change,) = self.told().values()
        self.assertEqual((change.triage_summary, change.severity), ("Gained links on /post", Change.MINOR))
        self.assertEqual(self.rows(change, "linked"), [
            ("add", "8 to 9 links -> /"), ("add", "6 to 7 links -> /pricing"), ("add", "1 to 2 links -> /other")])

    def test_first_link_of_a_page_without_links(self):
        self.pages["/other"] = page("Other")
        self.next_day()
        self.next_day()
        self.pages["/other"] = page("Other", "/pricing")
        self.next_day()
        self.assertEqual(self.lines(), {"/pricing": "Gained 1 internal link (6 to 7)"})

    def test_clicks_make_a_loss_important(self):
        for name in ("/p0", "/p1"):
            self.pages[name] = page(f"Page {name}", "/")
        day = timezone.localdate() - timedelta(days=2)
        GscSiteDay.objects.create(site=self.site, date=day, clicks=40, impressions=400, position=3)
        for name, clicks in (("/pricing", 8), ("/pricing/", 4)):
            GscPageDay.objects.create(site=self.site, date=day, page=HOME + name, clicks=clicks, impressions=99, position=3)
        self.next_day()
        self.assertEqual(self.lines(), {"/pricing": "Lost 2 internal links (6 to 4)"})
        self.assertEqual(self.told()["/pricing"].severity, Change.IMPORTANT)

    def test_clicks_of_a_redirected_address_count(self):
        for name in ("/p0", "/p1"):
            self.pages[name] = page(f"Page {name}", "/")
        day = timezone.localdate() - timedelta(days=2)
        GscSiteDay.objects.create(site=self.site, date=day, clicks=40, impressions=400, position=3)
        GscPageDay.objects.create(site=self.site, date=day, page=HOME + "/prices", clicks=12, impressions=99, position=3)
        Redirect.objects.create(site=self.site, old=HOME + "/prices", new=HOME + "/pricing")
        self.next_day()
        self.assertEqual(self.told()["/pricing"].severity, Change.IMPORTANT)

    def test_never_for_a_competitor(self):
        Competitor.objects.update(is_own_site=False)
        self.pages["/p0"] = page("Page /p0", "/")
        self.next_day()
        self.assertFalse(Change.objects.filter(kind=Change.LINKS).exists())


class ManyPagesTests(Nights):
    def test_menu_is_one_line(self):
        self.site_of(24, nav=["/a", "/b"])
        for name in "abc":
            self.pages[f"/{name}"] = page(name, "/", "/c", nav=["/a", "/b"])
        self.read()
        self.site_of(24, nav=["/b", "/c"])
        for name in "abc":
            self.pages[f"/{name}"] = page(name, "/", "/c", nav=["/b", "/c"])
        self.next_day()
        self.assertEqual(self.lines(), {
            "/a": "Link removed from the menu or footer of 27 pages, such as /, /b and /c (27 to 0). No other page links to it now",
            "/c": "Link added to the menu or footer of 25 pages, such as /, /p0 and /p1 (2 to 27)"})
        self.assertEqual({c.severity for c in self.told().values()}, {Change.IMPORTANT, Change.MINOR})

    def test_pages_of_one_menu_edit_share_a_line(self):
        self.site_of(15, nav=["/a", "/b", "/c", "/d"])
        for name in "abcd":
            self.pages[f"/{name}"] = page(name, "/", nav=["/a", "/b", "/c", "/d"])
        self.read()
        self.site_of(15, nav=["/d"])
        for name in "abcd":
            self.pages[f"/{name}"] = page(name, "/", nav=["/d"])
        self.next_day()
        (change,) = self.told().values()
        self.assertEqual((change.pages, len(change.page_ids)), (3, 3))
        self.assertEqual(change.triage_summary, "Links removed from the menu or footer of 19 pages, such as /, /b and /c")
        self.assertEqual(self.rows(change, "linked"), [("del", f"19 to 0 links -> /{n}") for n in "abc"])

    def test_removed_hub_is_one_line(self):
        names = self.site_of(20)
        self.pages["/hub"] = page("Hub", "/", *names)
        self.pages["/p0"] = page("Page /p0", "/", "/hub")
        self.read()
        self.pages["/hub"] = GONE
        self.next_day()
        (change,) = self.told().values()
        self.assertEqual((change.pages, change.triage_summary),
                         (21, "Lost the links on /hub, the page with the link was removed"))

    def test_address_renamed_on_every_page(self):
        self.site_of(15, nav=["/old"])
        self.pages["/old"] = page("Old", "/", nav=["/old"])
        self.read()
        self.site_of(15, nav=["/new"])
        self.pages["/new"] = page("Old", "/", nav=["/new"])
        self.pages["/old"] = moved(f"{HOME}/new")
        self.next_day()
        self.assertEqual(self.lines(), {})
        self.next_day()
        self.assertEqual(self.lines(), {})

    def test_address_renamed_without_a_redirect(self):
        self.site_of(15, nav=["/old"])
        self.pages["/old"] = page("Old", "/", nav=["/old"])
        self.read()
        self.site_of(15, nav=["/new"])
        self.pages["/new"] = page("Old", "/", nav=["/new"])
        self.pages["/old"] = GONE
        self.next_day()
        # only that page changed for home
        self.assertEqual(self.lines(), {"/": "Lost 1 internal link, gained 1 (16 to 16), the page with the link was removed"})

    def test_whole_section_renamed(self):
        names = [f"/blog/{i}" for i in range(20)]
        self.pages["/"] = page("Home", *names)
        for i, name in enumerate(names):
            self.pages[name] = page(name, "/", names[i - 1], names[i - 2])
        self.read()
        new = [n.replace("blog", "articles") for n in names]
        self.pages["/"] = page("Home", *new)
        for i, name in enumerate(new):
            self.pages[name] = page(name, "/", new[i - 1], new[i - 2])
            self.pages[names[i]] = moved(HOME + name)
        for _ in range(2):
            self.next_day()
            self.assertEqual(self.lines(), {})

    def test_maintenance_page_everywhere(self):
        self.site_of(20, "/a")
        self.pages["/a"] = page("A", "/")
        self.read()
        whole = dict(self.pages)
        for name in whole:
            self.pages[name] = page("Back soon", "/status", text="We are working on it")
        for _ in range(3):
            self.next_day()
            self.assertEqual(self.lines(), {})
        self.pages.update(whole)
        self.next_day()
        self.assertEqual(self.lines(), {})

    def test_maintenance_page_that_links_to_a_page(self):
        self.site_of(20, "/a")
        self.pages["/a"] = page("A", "/")
        for i in range(10, 20):
            self.pages[f"/p{i}"] = page(f"Page /p{i}")
        self.read()
        whole = dict(self.pages)
        for nights in (1, 2, 4):
            for name in whole:
                self.pages[name] = page("Back soon", "/a", text="We are working on it")
            for _ in range(nights):
                self.next_day()
                self.assertEqual(self.lines(), {}, nights)
            self.pages.update(whole)
            for _ in range(3):
                self.next_day()
                self.assertEqual(self.lines(), {}, nights)

    def test_at_most_ten_lines_and_one_for_the_rest(self):
        names = self.site_of(30)
        for i, name in enumerate(names):
            self.pages[name] = page(name, "/", *(names[(i + k * k) % 30] for k in range(1, 5)))
        self.read()
        for i, name in enumerate(names):
            self.pages[name] = page(name, "/", names[(i + 1) % 30], *(names[(i + k * k + 3) % 30] for k in range(2, 3 + i % 3)))
        self.next_day()
        told = list(self.told().values())
        self.assertLessEqual(len(told), inbound.MOST + 1)
        self.assertTrue(any(c.triage_summary.startswith("More pages with a change in internal links") for c in told))
        ids = [i for c in told for i in (c.page_ids or [c.page_id])]
        self.assertEqual(len(ids), len(set(ids)))

    @override_settings(COMPETITORS_LINK_SECONDS=0)
    def test_turning_blocks_go_quiet(self):
        names = self.site_of(24)

        def turn(n):
            for i, name in enumerate(names):
                self.pages[name] = page(name, "/", "/kept", *(names[(i * 7 + n * 5 + k) % 24] for k in range(3)))
        self.pages["/kept"] = page("Kept", "/")
        turn(0)
        self.read()
        lines = []
        for n in range(1, 8):
            turn(n)
            self.next_day()
            lines.append(len(self.told()))
        self.assertLessEqual(max(lines), inbound.MOST + 1)
        self.assertEqual(lines[3:], [0, 0, 0, 0])
