import time
from datetime import timedelta
from unittest import mock

from audit import alike, checks, schema
from audit.models import Audit, Problem
from competitors.extract import extract
from competitors.models import LinkTarget, PageLink

from .base import DESCRIPTION, HOME, TEXT, TITLE, AuditCase


class CleanTests(AuditCase):
    def test_a_good_site_has_no_problem(self):
        self.page("/a")
        self.page("/b")
        self.robots("User-agent: *\nDisallow: /private")
        self.sitemap("/", "/a", "/b")
        self.clicks("/a")
        self.audit()
        self.assertEqual(self.open(), [])

    def test_nothing_to_read_makes_no_audit(self):
        self.own.runs.all().delete()
        self.assertIsNone(self.audit())
        self.assertFalse(Audit.objects.exists())


class TextTests(AuditCase):
    def test_titles(self):
        self.page("/none", title="")
        self.page("/x", title="Sheds and rain in all of our gardens")
        self.page("/y", title="Sheds and  rain in all of our GARDENS")
        self.page("/long", title="Garden sheds that keep the rain away " * 3)
        self.page("/short", title="Sheds")
        self.clicks("/short")
        self.page("/privacy-policy", title="Privacy Policy", description="Our privacy policy")
        self.clicks("/privacy-policy")
        self.audit()
        self.assertEqual(list(self.open("title_none")), ["/none"])
        self.assertEqual(set(self.open("title_same")), {"/x", "/y"})
        self.assertEqual(self.open("title_same")["/x"]["others"], [f"{HOME}/y"])
        self.assertEqual(list(self.open("title_long")), ["/long"])
        value = self.open("title_long")["/long"]
        self.assertLess(value["cut"], value["letters"])
        self.assertEqual(list(self.open("title_short")), ["/short"])

    def test_a_long_site_name_at_the_end_is_no_problem(self):
        name = " | The Whole Garden Shed Company of Great Britain"
        for i in range(8):
            self.page(f"/p{i}", title=f"How to paint shed number {i}{name}")
        self.page("/long", title=f"{'Everything about painting your shed ' * 3}{name}")
        self.audit()
        self.assertEqual(list(self.open("title_long")), ["/long"])

    def test_very_long_titles_cost_little(self):
        for n in range(30):
            self.page(f"/p{n}", title=f"{n} " + "W - " * 4900 + f"{n}", description="漢" * 19000 + str(n),
                      headings=[["h1", "x" * 90000]])
        start = time.process_time()
        self.audit()
        self.assertLess(time.process_time() - start, 20)
        value = self.open("title_long")["/p1"]
        self.assertEqual((len(value["text"]), value["letters"], checks.pixels(value["text"][:value["cut"]], 20) <= checks.TITLE_PX,
                          checks.pixels(value["text"][:value["cut"] + 1], 20) > checks.TITLE_PX), (1000, 1000, True, True))
        self.assertEqual(self.open("description_long")["/p1"]["letters"], 1000)

    def test_site_names_only_from_short_endings(self):
        made = checks._endings([f"{n} " + "W - " * 240 + "Shop" for n in range(50)])
        self.assertIn(" - Shop", made)
        self.assertLessEqual(sum(map(len, made)), checks.MOST_ENDING ** 2)

    def test_descriptions(self):
        self.page("/none", description="")
        self.page("/x", description=DESCRIPTION)
        self.page("/y", description=DESCRIPTION)
        self.page("/long", description="All about sheds in the rain. " * 9)
        self.page("/short", description="All about sheds")
        self.clicks("/short")
        self.page("/privacy-policy", title="Privacy Policy", description="Our privacy policy")
        self.clicks("/privacy-policy")
        self.audit()
        self.assertEqual(list(self.open("description_none")), ["/none"])
        self.assertEqual(set(self.open("description_same")), {"/x", "/y"})
        self.assertEqual(list(self.open("description_long")), ["/long"])
        self.assertEqual(list(self.open("description_short")), ["/short"])

    def test_headings(self):
        self.page("/none", headings=[["h2", "Rain"], ["h3", "Snow"]])
        self.page("/many", headings=[["h1", "Rain"], ["h1", "Snow"]])
        self.audit()
        self.assertEqual(list(self.open("h1_none")), ["/none"])
        self.assertEqual(self.open("h1_many")["/many"]["text"], "Rain / Snow")

    def test_little_text(self):
        self.page("/thin", text="Only a few words about sheds here. " * 4)
        self.page("/app", text="Loading", headings=[], title="", description="")
        self.audit()
        self.assertEqual(list(self.open("thin")), ["/thin"])
        # moved text, short by nature
        self.page("/moved", text="", headings=[["h1", "A long story"], ["h2", "More"]])
        self.page("/contact-us", text="Call us. " * 20)
        self.check()
        self.audit()
        self.assertEqual(list(self.open("thin")), ["/thin"])
        # one answer, not five
        self.assertEqual([k for k, u in self.open() if u == "/app"], ["description_none", "empty"])

    def test_nearly_the_same(self):
        words = " ".join(f"thing{i}" for i in range(400))
        self.page("/x", text=words)
        self.page("/y", text=words + " only the last words differ here")
        self.page("/z", text=" ".join(f"other{i}" for i in range(400)))
        self.audit()
        self.assertEqual(set(self.open("alike")), {"/x", "/y"})

    def test_language_versions_may_be_alike(self):
        words = " ".join(f"thing{i}" for i in range(400))
        both = [["en-gb", f"{HOME}/x"], ["en-us", f"{HOME}/y"]]
        self.page("/x", text=words, title="One and the same title", hreflang=both)
        self.page("/y", text=words, title="One and the same title", hreflang=both)
        self.audit()
        self.assertEqual(self.open("alike"), {})
        self.assertEqual(self.open("title_same"), {})

    def test_same_template_other_facts(self):
        a = alike.sketch(" ".join(f"w{i}" for i in range(300)))
        b = alike.sketch(" ".join(f"w{i}" for i in range(150)) + " " + " ".join(f"v{i}" for i in range(150)))
        self.assertLess(alike.share(a, b), 0.6)
        self.assertEqual(alike.groups([("a", a), ("b", b)]), [])


class AddressTests(AuditCase):
    def test_canonical(self):
        self.page("/gone", status=404)
        self.page("/moved", to=f"{HOME}/a")
        self.page("/a")
        self.page("/b", canonical=f"{HOME}/gone")
        self.page("/c", canonical=f"{HOME}/moved")
        self.page("/d", canonical=f"{HOME}/a")
        self.page("/e", canonical="")
        self.audit()
        self.assertEqual(self.open("canonical_broken")["/b"], {"address": f"{HOME}/gone", "text": "Not found (404)"})
        self.assertEqual(list(self.open("canonical_moved")), ["/c"])
        self.assertEqual(list(self.open("canonical_away")), ["/d"])
        self.assertEqual(list(self.open("canonical_none")), ["/e"])
        self.assertEqual(Problem.objects.get(kind="canonical_away").level, "minor")

    def test_a_copy_makes_no_other_noise(self):
        self.page("/a", title=TITLE)
        self.page("/print", canonical=f"{HOME}/a", title=TITLE, description="", headings=[])
        self.audit()
        self.assertEqual(self.open(), [("canonical_away", "/print")])

    def test_noindex(self):
        self.page("/seen", robots="noindex, follow", description="")
        self.page("/listed", robots="googlebot:noindex")
        self.page("/private", robots="noindex")
        self.page("/other", robots="bingbot:noindex, max-snippet:-1")
        self.clicks("/seen")
        self.sitemap("/", "/listed", "/seen", "/other")
        self.audit()
        self.assertEqual(self.open(), [("noindex_clicks", "/seen"), ("noindex_sitemap", "/listed")])
        self.assertEqual(Problem.objects.get(kind="noindex_clicks").level, "critical")

    def test_robots(self):
        self.page("/a")
        self.robots("User-agent: *\nDisallow: /secret\nDisallow: /b")
        self.sitemap("/", "/a", "/b")
        self.clicks("/secret/one", clicks=0, impressions=40)
        self.clicks("/a")
        self.audit()
        self.assertEqual(self.open(), [("blocked", "/secret/one"), ("sitemap_blocked", "/b")])

    def test_robots_for_another_robot(self):
        self.robots("User-agent: GPTBot\nDisallow: /")
        self.clicks("/")
        self.audit()
        self.assertEqual(self.open(), [])

    def test_sitemap(self):
        self.page("/a")
        self.page("/late")
        self.page("/gone", status=404)
        self.page("/moved", to=f"{HOME}/a")
        self.sitemap("/", "/a", "/gone", "/moved")
        self.clicks("/late")
        self.clicks("/late?ref=x")
        self.clicks("/nobody-knows")
        self.audit()
        self.assertEqual(self.open("sitemap_gone"), {"/gone": {"text": "Not found (404)"}})
        self.assertEqual(self.open("sitemap_moved")["/moved"]["address"], f"{HOME}/a")
        self.assertEqual(list(self.open("sitemap_missing")), ["/late"])

    def test_an_old_or_failed_sitemap_is_not_used(self):
        self.page("/gone", status=404)
        for fields, why in (({"last_error": "Timed out"}, "sitemap_failed"),
                            ({"last_error": "", "last_fetched": self.at - timedelta(days=20)}, "sitemap")):
            self.sitemap("/", "/gone", **fields)
            audit = self.audit()
            self.assertEqual(audit.skipped["sitemap_gone"], why)
            self.assertEqual(self.open("sitemap_gone"), {})

    def test_server_error(self):
        self.page("/a", status=503)
        self.page("/b", status=404)
        self.audit()
        self.assertEqual(self.open("server_error"), {"/a": {"text": "Server error (503)"}})

    def test_redirects(self):
        for name, fields in {"loop": {"state": "broken", "reason": "redirect loop"},
                             "chain": {"state": "redirect", "hops": 3, "redirect_to": f"{HOME}/a"},
                             "once": {"state": "redirect", "hops": 1, "redirect_to": f"{HOME}/a"}}.items():
            t = LinkTarget.objects.create(competitor=self.own, url=f"{HOME}/{name}", internal=True, checked_at=self.at,
                                          **fields)
            PageLink.objects.create(page=self.front, target=t, first_seen=self.at)
        LinkTarget.objects.create(competitor=self.own, url=f"{HOME}/unused", internal=True, checked_at=self.at,
                                  state="redirect", hops=4)
        self.audit()
        self.assertEqual(self.open(), [("redirect_chain", "/chain"), ("redirect_loop", "/loop")])

    def test_no_link(self):
        self.page("/a")
        self.page("/alone", linked=False)
        self.page("/hidden", linked=False, robots="noindex")
        self.front.links_checked_at = self.at
        self.front.save()
        with mock.patch("competitors.links.pages_read", return_value=(4, 4)):
            self.audit()
        self.assertEqual(list(self.open("orphan")), ["/alone"])
        with mock.patch("competitors.links.pages_read", return_value=(1, 4)):
            self.assertEqual(self.audit().skipped["orphan"], "links")

    def test_page_two_of_a_list_may_link_to_it(self):
        for n in range(4):
            self.page(f"/shop/{n}")
        sheds = self.page("/list")
        self.page("/shop/hidden", linked=False)
        self.page("/other/alone", linked=False)
        for url, state in ((f"{HOME}/list?page=2", "ok"), (f"{HOME}/shop/0", None)):
            target, _ = LinkTarget.objects.get_or_create(competitor=self.own, url=url, defaults={
                "internal": True, "state": state, "checked_at": self.at})
            PageLink.objects.create(page=sheds, target=target, first_seen=self.at)
        with mock.patch("competitors.links.pages_read", return_value=(8, 8)):
            self.audit()
        self.assertEqual(list(self.open("orphan")), ["/other/alone"])
        # the list was never read
        LinkTarget.objects.create(competitor=self.own, url=f"{HOME}/unread/page/2", internal=True, state="ok",
                                  checked_at=self.at)
        with mock.patch("competitors.links.pages_read", return_value=(8, 8)):
            self.audit()
        self.assertEqual(self.open("orphan"), {})

    def test_http_links(self):
        LinkTarget.objects.create(competitor=self.own, url="http://new.example/x", internal=False, state="redirect",
                                  redirect_to="https://new.example/x", checked_at=self.at)
        LinkTarget.objects.create(competitor=self.own, url="http://old.example/x", internal=False, state="ok",
                                  checked_at=self.at)
        self.page("/a", links=[["http://mine.com/b", "B", "main"], ["http://new.example/x", "New", "main"],
                               ["http://old.example/x", "Old", "main"], [f"{HOME}/c", "C", "nav"]],
                  images=[["http://pics.example/1.png", "A shed"]])
        self.page("/b", links=[["http://old.example/x", "Old", "main"]])
        self.audit()
        found = self.open("http_links")
        self.assertEqual([r[0] for r in found["/a"]["links"]],
                         ["http://mine.com/b", "http://new.example/x", "http://pics.example/1.png"])
        self.assertNotIn("/b", found)


class MarkupTests(AuditCase):
    def test_pictures(self):
        self.page("/a", images=[["https://x/media/1.jpg", "A shed"], ["https://x/media/2.jpg", ""],
                                ["https://x/media/1.jpg", ""]])
        self.audit()
        self.assertEqual(self.open("alt_none")["/a"]["addresses"], ["https://x/media/2.jpg"])

    def test_lists_as_a_check_stores_them(self):
        read = extract(f"""<html><head><title>Sheds</title><link rel="alternate" hreflang="de" href="{HOME}/de">
            <script type="application/ld+json">{{"@type": "Product", "name": "Shed"}}</script></head><body><main>
            <h1>Sheds</h1><p>A shed. <a href="http://mine.com/b">See it</a></p>
            <img src="{HOME}/media/1.jpg" alt="A shed"><img src="{HOME}/uploads/2.jpg"></main></body></html>""", f"{HOME}/a")
        self.assertEqual({len(row) for row in read.images}, {3})
        self.page("/a", headings=read.headings, version=read.version, images=read.images, links=read.links,
                  hreflang=read.hreflang, schema=read.schema, social=read.social)
        self.audit()
        self.assertEqual(self.open("alt_none")["/a"]["addresses"], [f"{HOME}/uploads/2.jpg"])
        self.assertEqual([row[0] for row in self.open("http_links")["/a"]["links"]], ["http://mine.com/b"])

    def test_pictures_left_empty_on_purpose(self):
        self.page("/a", images=[["https://x/media/wave-top.svg", ""], ["https://x/media/hero-bg.png", ""],
                                ["https://x/media/icon-3.webp", ""], ["https://x/img/figure.png", ""],
                                ["https://x/media/card.jpg", ""], ["https://x/media/named.jpg", ""]])
        self.page("/b", images=[["https://x/media/card.jpg", ""], ["https://x/media/named.jpg", "A shed"],
                                ["https://x/img/no-text-at-all.png", None]])
        self.audit()
        self.assertEqual({k: v["addresses"] for k, v in self.open("alt_none").items()},
                         {"/b": ["https://x/img/no-text-at-all.png"]})

    def test_hreflang(self):
        self.page("/en", hreflang=[["en", f"{HOME}/en"], ["de", f"{HOME}/de"], ["fr", f"{HOME}/fr"],
                                   ["it", "https://mine.it/"], ["x-default", f"{HOME}/en"]])
        self.page("/de", hreflang=[["de", f"{HOME}/de"], ["en", f"{HOME}/en"]])
        self.page("/fr", hreflang=[])
        self.audit()
        self.assertEqual(self.open("hreflang"), {"/en": {"text": "fr", "links": [["fr", f"{HOME}/fr", "No link back"]]}})

    def test_structured_data(self):
        self.page("/bad", schema=["Not valid JSON"])
        self.page("/job", schema=["JobPosting.title: Painter", "JobPosting.description: Paint",
                                  "JobPosting.hiringOrganization.name: Sheds", "JobPosting.jobLocation.address: Here"])
        self.page("/fine", schema=["Article.headline: Sheds", "Organization.name: Sheds"])
        self.audit()
        self.assertEqual(list(self.open("schema_broken")), ["/bad"])
        self.assertEqual(self.open("schema_fields"), {"/job": {"fields": [["JobPosting", "datePosted"]],
                                                               "text": "JobPosting: datePosted"}})

    def test_required_fields(self):
        crumb = [f"BreadcrumbList.itemListElement.{x}" for x in
                 ("position: 1", "name: Home", "item: https://a", "position: 2", "name: Page")]
        for lines, missing in (
                (crumb, []),
                (crumb[:3] + crumb[3:4], [["BreadcrumbList", "itemListElement.name"]]),
                (["BreadcrumbList.itemListElement.position: 1", "BreadcrumbList.itemListElement.item.name: Home",
                  "BreadcrumbList.itemListElement.item: https://a"], []),
                (["Product.name: Shed", "Product.offers.price: 5"], []),
                (["Product.name: Shed"], [["Product", "review or aggregateRating or offers"]]),
                (["Product.name: Shed", "Product.offers.availability: InStock"], [["Product", "offers.price"]]),
                (["Product.name: Shed", "Product.offers.lowPrice: 5"], []),
                # no rating, so no rich result
                (["WebApplication.url: https://a"], []),
                (["SoftwareApplication.name: A", "SoftwareApplication.aggregateRating.bestRating: 5"],
                 [["SoftwareApplication", "offers.price"]]),
                (["Dentist/Organization.name: Teeth"], [["Dentist", "address"]]),
                (["Thing.name: x: y"], [])):
            self.assertEqual(schema.read(lines), (False, missing), lines)

    def test_a_cut_list_is_not_judged(self):
        self.assertEqual(schema.read(["Product.name: x"] * 600)[1], [])

    def test_never_asks_for_a_rating(self):
        from audit.catalog import CHECKS
        for c in CHECKS:
            if "rating" in c.fix.lower():
                self.assertIn("Never make up", c.fix)

    def test_pages_read_the_old_way(self):
        self.page("/a", version=1, robots="", schema=[], images=[])
        self.page("/", version=1, text=TEXT * 9, title="Garden sheds for every garden", h1="Sheds")
        audit = self.audit()
        self.assertEqual(self.open(), [])
        for kind in ("noindex_clicks", "schema_broken", "schema_fields", "hreflang", "alt_none", "http_links"):
            self.assertEqual(audit.skipped[kind], "fields" if kind != "noindex_clicks" else "fields")


class LevelTests(AuditCase):
    def test_pages_nobody_sees_come_lower(self):
        self.page("/seen", headings=[["h2", "x"]])
        self.page("/quiet", headings=[["h2", "x"]])
        self.clicks("/seen", clicks=0, impressions=3)
        self.audit()
        self.assertEqual(dict(Problem.objects.values_list("url", "level")),
                         {f"{HOME}/seen": "important", f"{HOME}/quiet": "minor"})

    def test_without_google_nothing_is_lowered(self):
        self.site.gsc_property = ""
        self.site.save()
        self.page("/quiet", headings=[["h2", "x"]])
        self.audit()
        self.assertEqual(Problem.objects.get().level, "important")

    def test_old_clicks_do_not_count(self):
        self.page("/quiet", headings=[["h2", "x"]])
        self.day -= timedelta(days=40)
        self.clicks("/quiet")
        self.audit()
        self.assertEqual(Problem.objects.get().clicks, 0)


class WidthTests(AuditCase):
    def test_widths(self):
        self.assertGreater(checks.pixels("WWWW", 20), checks.pixels("iiii", 20) * 3)
        self.assertEqual(checks.pixels("漢字", 20), 40)
