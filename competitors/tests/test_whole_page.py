import json
import time
import tracemalloc
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import SimpleTestCase
from django.utils import timezone

from competitors import check
from competitors.diff import compare
from competitors.extract import TooComplex, extract
from competitors.models import Change, CheckRun, LinkTarget, MonitoredPage, PageLink, Snapshot
from competitors.review import build_fields
from competitors.severity import is_noindex, severity
from competitors.text import _is_bare

from .helpers import HTML, html
from .test_capture import page
from .test_trouble import Days

URL = "https://example.com/p"


def read(head="", main="<h1>H</h1><p>Text</p>", beside="", url=URL, **kw):
    return extract("<html><head><title>T</title>%s</head><body><main>%s</main><footer>%s</footer></body></html>"
                   % (head, main, beside), url, **kw)


def level(a, b, url=URL):
    stats = compare(a, b)[0]
    return severity(Change.UPDATED, stats, {}, a, b, url) if stats else ""


class ClockTests(Days):
    def at(self, day, ago, story="Neue Regeln"):
        return html(head='<meta property="og:title" content="%s">' % day, body=(
            '<main><h1>Nachrichten</h1><h2>%s</h2><h3>Politik %s</h3><p>%s</p><p>%s %s</p><p>%s</p>'
            '<a href="/x">%s</a><a href="/y">%s %s</a><img src="/i.png" alt="%s"></main>'
        ) % (day, ago, day, story, ago, ago, ago, story, ago, day))

    def test_only_the_clock_moved(self):
        self.fake.pages = {"/a": self.at("Donnerstag, 24. Dezember 2026", "vor 49 Min.")}
        self.day()
        for day, ago in (("Freitag, 25. Dezember 2026", "vor 2 Std."), ("26 décembre 2026", "il y a 3 heures"),
                         ("2026年12月27日", "4時間前"), ("२०८३ पुस १३ गते", "५ घण्टा अघि")):
            self.fake.pages["/a"] = self.at(day, ago)
            self.assertEqual(self.kinds(self.day()), [], ago)
        self.fake.pages["/a"] = self.at("28 grudnia 2026", "5 godzin temu", "Andere Regeln")
        change = self.only(self.day())
        self.assertEqual(set(change.field_stats), {"main_text", "links"})
        self.assertEqual(change.field_stats["links"], [-1, 1])

    def test_lines_stored_before_the_filter(self):
        with mock.patch("competitors.extract.is_noise_line", _is_bare):
            old = extract(self.at("24. Dezember 2026", "vor 49 Min."), URL)
        self.assertIn("vor 49 Min.", old.main_text.split("\n"))
        for old.version in (1, 2):
            new = extract(self.at("25. Dezember 2026", "vor 1 Std."), URL)
            self.assertEqual(compare(old, new), ({}, {}, ""))


    # seen on real news sites
    def test_same_picture_in_another_size_or_folder(self):
        def shot(size, folder, picture="cover"):
            logo = {"@type": "Organization", "name": "News", "logo": {"@type": "ImageObject", "url": "/l.png", "width": size}}
            return read('<meta property="og:image:width" content="%d"><script type="application/ld+json">%s</script>'
                        % (size, json.dumps(logo)), '<img src="/best/%s/%s.jpg" alt="Book">' % (folder, picture))
        a, b = shot(300, "2026-12-24_12-15-02_977"), shot(400, "2026-12-24_18-15-02_806")
        self.assertEqual(compare(a, b), ({}, {}, ""))
        self.assertEqual(compare(a, shot(400, "2026-12-24_18-15-02_806", "other"))[0], {"images": [-1, 1]})


class CanonicalTests(SimpleTestCase):
    def link(self, address, url="https://example.com/%D8%A7", **kw):
        return read('<link rel="canonical" href="%s">' % address, url=url, **kw)

    def test_same_address_in_other_letters(self):
        a = self.link("https://example.com/%D8%A7")
        for address in ("https://example.com/%d8%a7", "https://example.com/\u0627", "https://EXAMPLE.com/%D8%A7",
                        "https://example.com:443/%D8%A7", "/%d8%a7"):
            with self.subTest(address=address):
                self.assertEqual(compare(a, self.link(address))[0], {})
        self.assertEqual(level(a, self.link("https://example.com/%D8%A8"), "https://example.com/%d8%a7"), Change.CRITICAL)
        self.assertNotEqual(compare(self.link("/a%2Fb"), self.link("/a/b"))[0], {})

    def test_plain_sitemap_address(self):
        url = "https://example.com/\u0627"
        a = self.link("https://example.com/%D8%A7", url=url)
        self.assertEqual(level(a, self.link("https://example.com/other", url=url), url), Change.CRITICAL)

    def test_http_header(self):
        header = {"link_header": '<https://example.com/feed>; rel="alternate", <https://example.com/q>; rel="canonical"'}
        with_header = read(**header)
        self.assertEqual(with_header.canonical, "https://example.com/q")
        self.assertEqual(level(read(), with_header), Change.CRITICAL)
        self.assertEqual(self.link("/own", **header).canonical, "https://example.com/own")
        old = read()
        old.version = 2
        self.assertEqual(compare(old, with_header)[0], {})

    def test_base_address(self):
        head = '<base href="https://example.com/deep/"><link rel="canonical" href="page">'
        ex, old = (read(head, '<a href="next">N</a>', want_links=True) for _ in range(2))
        self.assertEqual((ex.canonical, ex.crawl), ("https://example.com/deep/page", ["https://example.com/deep/next"]))
        old.version, old.canonical = 2, "https://example.com/page"
        self.assertEqual(compare(old, ex)[0], {})


class LimitTests(Days):
    def links(self, ids):
        return html(body="<main><h1>L</h1>%s</main>" % "".join('<a href="/n%05d">Name %05d</a> ' % (i, i) for i in ids))

    def after(self, one, two):
        self.fake.pages = {"/a": one}
        self.day()
        self.fake.pages["/a"] = two
        return self.day()

    def test_links_past_the_old_limit(self):
        change = self.only(self.after(self.links(range(100, 2600)), self.links(range(95, 2600))))
        self.assertEqual(change.field_stats["links"], [0, 5])

    def test_last_link_removed(self):
        for n in (2500, 6000):
            with self.subTest(n=n):
                MonitoredPage.objects.all().delete()
                change = self.only(self.after(self.links(range(n)), self.links(range(n - 1))))
                self.assertEqual(change.field_stats["links"], [-1, 0])
        field = next(f for f in build_fields(change) if f["name"] == "links")
        self.assertEqual((field["minus"], field["truncated"]), (1, 1))
        self.assertEqual(self.day().changes.count(), 0)

    def test_links_past_the_store(self):
        change = self.only(self.after(self.links(range(6000)), self.links(range(5, 6003))))
        self.assertEqual(change.field_stats["links"], [-5, 3])
        snap = change.after
        self.assertEqual((len(snap.links), len(snap.rest["links"])), (5000, 998))

    def test_many_images(self):
        def images(n):
            return html(body="<main><h1>I</h1>%s</main>" % "".join('<img src="/i%05d.png">' % i for i in range(n)))
        self.assertEqual(self.only(self.after(images(1500), images(1501))).field_stats, {"images": [0, 1]})

    def test_schema_beside_a_long_faq(self):
        def data(*more):
            faq = {"@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": "Question %03d" % i, "acceptedAnswer": {"@type": "Answer", "text": "Text %d" % i}}
                for i in range(301)]}
            return page("A", head='<script type="application/ld+json">%s</script>' % json.dumps([faq, *more]))
        change = self.only(self.after(data({"@type": "Product", "name": "Lamp", "sku": "7"}), data()))
        self.assertEqual(change.severity, Change.IMPORTANT)
        self.assertEqual(change.triage_summary, "Structured data removed: Product")

    def test_hidden_rows_are_counted(self):
        change = self.only(self.after(self.links(range(700)), self.links(range(700, 1300))))
        field = next(f for f in build_fields(change) if f["name"] == "links")
        shown = [r["t"] for r in field["rows"]]
        self.assertEqual((field["minus"], field["plus"]), (700, 600))
        self.assertEqual((shown.count("del"), shown.count("add"), field["truncated"]), (250, 250, 800))


class FooterTests(Days):
    def pages_with(self, first, menu="", edited=()):
        latest = "".join('<a href="/blog/%d">Post %d</a>' % (n, n) for n in range(first, first + 5))
        return {"/p%02d" % i: html(title="P%d" % i, body=(
            '<header><a href="/">Home</a>%s</header><main><h1>P%d</h1><p>Text %d%s</p>%s</main><footer>%s</footer>'
        ) % (menu, i, i, " new" if i in edited else "", '<a href="/blog/3">Post 3</a>' if i == 7 else "", latest))
            for i in range(30)}

    def setUp(self):
        super().setUp()
        self.fake.pages = self.pages_with(0)
        self.day()

    def test_latest_posts_are_one_change(self):
        self.assertEqual(LinkTarget.objects.count(), 6)
        for first in (1, 2, 3):
            self.fake.pages = self.pages_with(first)
            run = self.day()
            change = self.only(run)
            self.assertEqual((change.pages, change.field_stats, change.severity), (30, {"links": [-1, 1]}, Change.MINOR))
            self.assertEqual(change.triage_summary, "1 link added, 1 removed")
        self.assertEqual(Snapshot.objects.filter(page__is_file=False).count(), 30)
        live = PageLink.objects.filter(removed_at=None)
        self.assertEqual(live.count(), 30 * 6)
        added = live.filter(target__url=self.url("/blog/7"))
        self.assertEqual((added.count(), set(added.values_list("added_by", flat=True))), (30, {change.pk}))
        self.assertEqual(self.day().changes.count(), 0)

    def test_menu_change_is_seen_once(self):
        self.fake.pages = self.pages_with(0, '<a href="/new">New</a><img src="/logo2.png">')
        change = self.only(self.day())
        self.assertEqual((change.pages, change.field_stats), (30, {"links": [0, 1], "images": [0, 1]}))
        self.assertEqual(self.day().changes.count(), 0)

    def test_seen_once_when_the_site_is_read_in_parts(self):
        self.day(max_pages=30)
        self.fake.pages = self.pages_with(0, '<a href="/new">New</a>')
        found = []
        for _ in range(5):
            found += self.day(max_pages=12).changes.all()
        self.assertEqual(len(found), 1)
        found[0].refresh_from_db()
        self.assertEqual(found[0].pages, 30)

    def test_own_edits_stay_apart(self):
        self.fake.pages = self.pages_with(1, edited=(4,))
        run = self.day()
        self.assertEqual(sorted(run.changes.values_list("pages", flat=True)), [1, 29])
        self.assertEqual(run.changes.get(pages=1).page.url, self.url("/p04"))

    def test_few_pages_are_told_one_by_one(self):
        new = self.pages_with(0, '<a href="/new">New</a>')
        self.fake.pages.update({p: new[p] for p in ("/p01", "/p02")})
        run = self.day()
        self.assertEqual(list(run.changes.values_list("pages", "field_stats")), [(1, {"links": [0, 1]})] * 2)
        change = run.changes.first()
        self.assertEqual((len(change.before.links), len(change.after.links)), (6, 7))
        self.assertEqual(self.day().changes.count(), 0)

    def test_group_counts_pages(self):
        from competitors import actions, feed
        self.fake.pages = self.pages_with(1)
        change = self.only(self.day())
        (item,) = feed.items(self.site, feed.Filters({}))
        self.assertEqual(item.pages, 30)
        group = actions.sitewide_group(change)
        self.assertEqual((group["count"], len(group["urls"]), group["more"]), (30, 20, 9))

    def test_etag_is_kept_after_the_edit_is_stored(self):
        body = self.pages_with(1)["/p01"]
        self.fake.pages = {**self.pages_with(1), "/p01": (200, dict(HTML, ETag='"v2"'), body)}
        self.day()
        self.assertEqual(self.live("/p01").etag, '"v2"')

    # links.record hears of every page
    def test_first_links_of_a_page_are_credited(self):
        def bare(foot):
            return {"/p%02d" % i: html(title="P%d" % i, body="<main><h1>P%d</h1></main><footer>%s</footer>" % (i, foot))
                    for i in range(30)}
        self.fake.pages = bare("")
        self.day()
        self.assertEqual(PageLink.objects.filter(removed_at=None).count(), 0)
        PageLink.objects.all().delete()
        self.fake.pages = bare('<a href="/new">New</a>')
        change = self.only(self.day())
        self.assertEqual(change.pages, 30)
        self.assertEqual(list(PageLink.objects.values_list("added_by", flat=True)), [change.pk] * 30)
        self.assertEqual(MonitoredPage.objects.filter(is_file=False, links_read=True).count(), 30)

    def test_old_removed_links_are_dropped(self):
        self.fake.pages = self.pages_with(1)
        self.day()
        self.assertEqual(PageLink.objects.exclude(removed_at=None).count(), 30)
        self.now += timedelta(days=31)
        self.day()
        self.assertEqual(PageLink.objects.exclude(removed_at=None).count(), 0)


class PackedTests(Days):
    def test_long_lists_are_compressed(self):
        self.fake.pages = {"/a": html(body="<main><h1>A</h1>%s</main>" % "".join(
            '<a href="/n%d">Näme %d</a>' % (i, i) for i in range(300)))}
        self.day()
        with connection.cursor() as cursor:
            cursor.execute("SELECT links FROM competitors_snapshot WHERE page_id = %s", [self.live("/a").pk])
            raw = cursor.fetchone()[0]
        snap = self.live("/a").latest_snapshot()
        self.assertEqual((len(snap.links), snap.links[0]), (300, ["https://example.com/n0", "Näme 0", "main"]))
        self.assertLess(len(raw) * 3, len(json.dumps(snap.links)))
        self.assertEqual(Snapshot.objects.values_list("links", flat=True).get(pk=snap.pk), snap.links)


class SmallThingsTests(Days):
    def test_new_page_hidden_from_google(self):
        self.day()
        self.fake.pages["/new"] = page("New", head='<meta name="robots" content="noindex">')
        self.fake.pages["/open"] = page("Open")
        run = self.day()
        change = run.changes.get(page__url=self.url("/new"))
        self.assertEqual((change.kind, change.severity, change.triage_summary),
                         (Change.NEW_PAGE, Change.IMPORTANT, "New page, hidden from Google (noindex)"))
        self.assertEqual(run.changes.get(page__url=self.url("/open")).severity, Change.MINOR)

    def test_bing_and_nofollow(self):
        for name, content, robots, said in (
            ("bingbot", "noindex", "bingbot:noindex", "Now hidden from Bing (noindex for bingbot)"),
            ("robots", "nofollow", "nofollow", "Nofollow added, search engines may skip the links on this page"),
        ):
            with self.subTest(name=name):
                self.fake.pages = {"/a": page("A")}
                self.day()
                self.fake.pages["/a"] = page("A", head='<meta name="%s" content="%s">' % (name, content))
                change = self.only(self.day())
                self.assertEqual((change.after.robots, change.severity, change.triage_summary),
                                 (robots, Change.IMPORTANT, said))

    def test_end_date(self):
        for text, over in (("25 Jun 2010 15:00:00 PST", True), ("Wednesday, 03-Aug-22 13:00:00 UTC", True),
                           ("2020-01-01", True), ("2999-01-01", False), ("Thu, 01 Jan 2099 00:00:00 GMT", False),
                           ("soon", False)):
            with self.subTest(text=text):
                robots = read('<meta name="robots" content="unavailable_after: %s, nofollow">' % text).robots
                self.assertEqual(is_noindex(robots), over)
                self.assertIn("nofollow", robots.split(", "))

    def test_end_date_passes_behind_an_etag(self):
        end = (timezone.now() + timedelta(days=2)).date().isoformat()
        body = page("A", head='<meta name="robots" content="unavailable_after: %s">' % end)

        def serve(request):
            return (304, {}, "") if request.headers.get("If-None-Match") else (200, dict(HTML, ETag='"v1"'), body)

        self.fake.pages = {"/a": serve}
        self.day()
        self.assertEqual(self.day().changes.count(), 0)
        with mock.patch("competitors.hidden.datetime", wraps=__import__("datetime").datetime) as clock:
            clock.now.return_value = self.now + timedelta(days=9)
            change = self.only(self.day())
        self.assertEqual(change.severity, Change.CRITICAL)

    def test_robots_file_is_marked_again(self):
        self.day()
        MonitoredPage.objects.filter(is_file=True).update(is_file=False)
        self.day()
        self.assertEqual(MonitoredPage.objects.get(is_file=True).url, self.url("/robots.txt"))


class HostileTests(Days):
    CASES = {
        "nested": "<div>" * 100_000 + "x",
        "nested links": '<a href="/x">' * 100_000,
        "small tags": "<b>x</b>" * 600_000,
        "open tags": "<" * 1_000_000,
        "comments": "<!--" * 500_000,
        "one tag": "<p " + "a=1 " * 400_000 + ">",
        "entities": "&amp;" * 900_000,
        "table": "<table>" + "<tr><td>1" * 60_000,
    }

    def test_ends_in_time(self):
        for name, body in self.CASES.items():
            with self.subTest(name=name):
                at = time.thread_time()
                try:
                    extract(("<html><body><main>%s</main></body></html>" % body).encode(), URL)
                except TooComplex:
                    pass
                self.assertLess(time.thread_time() - at, 10)

    def test_memory(self):
        tracemalloc.start()
        try:
            extract(("<html><body>%s" % self.CASES["small tags"]).encode(), URL)
        except TooComplex:
            pass
        finally:
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
        self.assertLess(peak, 250e6)

    def test_long_address_is_left_out(self):
        long = "/" + "a" * 700_000
        ex = read('<link rel="canonical" href="%s">' % long, '<a href="%s">L</a><img src="%s"><a href="/b">B</a>' % (long, long))
        self.assertEqual((ex.canonical, ex.images, [a["url"] for a in ex.anchors]), ("", [], ["https://example.com/b"]))

    def test_check_goes_on(self):
        self.day()
        self.fake.pages["/b"] = "<html><body>" + "<div>" * 100_000
        run = self.day()
        self.assertEqual((run.pages_checked, run.failures, run.changes.count()),
                         (3, [{"url": self.url("/b"), "reason": check.TOO_COMPLEX}], 0))


class ReachTests(Days):
    # results and chart see every page
    def test_one_row_counts_for_its_pages(self):
        from tracker.analytics import tracking

        for n, menu_on in ((30, 30), (30, 10)):
            with self.subTest(menu_on=menu_on):
                MonitoredPage.objects.all().delete()
                CheckRun.objects.all().delete()
                foot = lambda i, extra: html(title="P%d" % i, body=(  # noqa: E731
                    "<main><h1>P%d</h1></main><footer><a href=\"/x\">X</a>%s</footer>" % (i, extra)))
                self.fake.pages = {"/p%02d" % i: foot(i, "") for i in range(n)}
                self.day()
                self.fake.pages.update({"/p%02d" % i: foot(i, '<a href="/y">Y</a>') for i in range(menu_on)})
                change = self.only(self.day())
                (item,) = tracking.change_items(self.site, Change.objects.filter(pk=change.pk))
                self.assertEqual((item["title"], item["change"]["pages"]), ("%d pages" % menu_on, menu_on))
                self.assertEqual((item["_scope"].kind, len(item["_scope"].pages)),
                                 ("site", 0) if menu_on == n else ("pages", menu_on))
