import json
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from competitors.addresses import stable_image, stable_link
from competitors.diff import changed_lines, compare
from competitors.extract import MAX_STORED, VERSION, TooComplex, extract
from competitors.hidden import read_robots
from competitors.fetch import MAX_URL
from competitors.structured import read_json_ld

URL = "https://example.com/shop/page"
FAQ = {
    "@context": "https://schema.org", "@type": "FAQPage", "name": "Questions", "dateModified": "2026-12-01",
    "mainEntity": [
        {"@type": "Question", "name": "B?", "acceptedAnswer": {"@type": "Answer", "text": "<p>Yes</p>"}},
        {"@type": "Question", "name": "A?", "acceptedAnswer": {"@type": "Answer", "text": "No"}},
    ],
}


def doc(head="", body="", main="<h1>Hi</h1><p>Some words here</p>"):
    return "<html><head><title>T</title>%s</head><body>%s<main>%s</main></body></html>" % (head, body, main)


def ld(*blocks):
    return "".join(
        '<script type="application/ld+json">%s</script>' % (b if isinstance(b, str) else json.dumps(b)) for b in blocks
    )


def read(html, header="", selectors=()):
    return extract(html, URL, selectors=selectors, robots_header=header)


def diff(a, b):
    stats, rows, _ = compare(a, b)
    return stats, changed_lines(rows)


class RobotsTests(SimpleTestCase):
    def test_forms(self):
        cases = [
            ([], "", ""),
            ([("robots", "INDEX, follow")], "", ""),
            ([("robots", "NoIndex,  nofollow")], "", "nofollow, noindex"),
            ([("robots", "none")], "", "nofollow, noindex"),
            ([("robots", "noindex nofollow")], "", "nofollow, noindex"),
            ([("robots", "index, max-snippet: -1")], "", "max-snippet:-1"),
            ([("robots", "index"), ("googlebot", "noindex")], "", "googlebot:noindex"),
            ([("robots", "noindex"), ("googlebot", "noindex")], "", "noindex"),
            ([], "noindex", "noindex"),
            ([], "googlebot: noindex, nofollow", "googlebot:nofollow, googlebot:noindex"),
            ([], "otherbot: noindex", "otherbot:noindex"),
            ([("robots", "nosnippet")], "noindex", "noindex, nosnippet"),
            ([], "unavailable_after: 25 Jun 2030 15:00:00 PST", "unavailable_after:25 jun 2030 15:00:00 pst"),
        ]
        for metas, header, expect in cases:
            self.assertEqual(read_robots(metas, header), expect, (metas, header))

    def test_long_value_fits_the_column(self):
        value = read_robots([], ", ".join("bot%s: noindex" % i for i in range(80)) + ", googlebot: noindex")
        self.assertLessEqual(len(value), 300)
        self.assertTrue(value.startswith("googlebot:noindex"))

    def test_page_and_header(self):
        ex = read(doc('<META NAME="Robots" CONTENT="noarchive">'), header="noindex")
        self.assertEqual(ex.robots, "noarchive, noindex")


class SchemaTests(SimpleTestCase):
    def test_lines_do_not_depend_on_order(self):
        other = {"@type": "Organization", "name": "Us", "logo": {"@type": "ImageObject", "url": "/logo.png?v=3"}}
        a = read(doc(ld(FAQ, other)))
        turned = dict(reversed(list(FAQ.items())), mainEntity=FAQ["mainEntity"][::-1], dateModified="2026-12-24")
        b = read(doc(ld({"@context": "https://schema.org", "@graph": [other, turned]})))
        self.assertEqual(a.schema, b.schema)
        self.assertEqual(a.schema, [
            "FAQPage.mainEntity.acceptedAnswer.text: No", "FAQPage.mainEntity.name: A?",
            "FAQPage.mainEntity.acceptedAnswer.text: Yes", "FAQPage.mainEntity.name: B?",
            "FAQPage.name: Questions", "Organization.logo.url: /logo.png", "Organization.name: Us",
        ])

    def test_moving_values_are_left_out(self):
        product = {
            "@type": "Product", "name": "Lamp", "offers": {"@type": "Offer", "price": 5, "priceValidUntil": "2027-01-01"},
            "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.8", "reviewCount": 120},
        }
        self.assertEqual(read_json_ld([json.dumps(product)]), [
            "Product.aggregateRating: AggregateRating", "Product.name: Lamp", "Product.offers.price: 5",
        ])

    def test_broken_blocks_never_raise(self):
        good = json.dumps({"@type": "Thing", "name": "x"})
        deep = "[" * 100000 + "]" * 100000
        nested = json.dumps({"@type": "Thing", "a": 1})
        for _ in range(60):
            nested = '{"@type": "Thing", "a": %s}' % nested
        for bad in ["{", '{"a": 1,}', "[1, 2", "null", "3", '"text"', "[]", "{}", "", None, deep, nested,
                    '{"@type": 5, "name": ["\\ud800", null, {"@id": 7}]}', '{"@graph": 3}', '{"@type": [null, "A"]}',
                    '{"@type": "A", "n": 1e999}']:
            lines = read_json_ld([bad, good])
            self.assertIn("Thing.name: x", lines, bad and bad[:40])
            json.dumps(lines).encode("utf-8")
            "".join(lines).encode("utf-8")
        self.assertEqual(read_json_ld(["{"]), ["Not valid JSON"])
        self.assertEqual(read_json_ld(["<!-- %s -->" % good]), ["Thing.name: x"])
        self.assertEqual(read(doc(ld("{oops")))
                         .main_text, "Hi\nSome words here")

    def test_size_is_capped(self):
        big = {"@type": "ItemList", "itemListElement": [{"name": "n%s" % i, "text": "x" * 5000} for i in range(5000)]}
        lines = read_json_ld([json.dumps(big)])
        self.assertLessEqual(len(lines), 20_000)
        kept = read(doc(ld(json.dumps(big)))).hidden()
        self.assertEqual((len(kept["schema"]), len(kept["rest"]["schema"])), (2000, len(lines) - 2000))
        self.assertLess(max(map(len, lines)), 500)

    def test_long_names_do_not_repeat_on_every_line(self):
        big = {"@type": "T" * 50000, **{"k%s" % i: "v" for i in range(500)}}
        lines = read_json_ld([json.dumps(big)])
        self.assertEqual(len(lines), 500)
        self.assertLess(max(map(len, lines)), 300)
        deep = {"@type": "A", "k" * 80: [{"k" * 80: [{"k" * 80: "v" * 400}]} for _ in range(5)]}
        blocks = json.dumps([{**deep, "n%s" % i: 1} for i in range(200)])
        with mock.patch("competitors.structured.MAX_CHARS", 200_000):
            lines = read_json_ld([blocks])
        self.assertLessEqual(sum(map(len, lines)), 201_000)
        self.assertGreater(sum(map(len, lines)), 100_000)


class HeadTests(SimpleTestCase):
    def test_social_and_hreflang(self):
        head = (
            '<meta property="og:title" content="Hello"><meta name="twitter:card" content="summary">'
            '<meta property="og:updated_time" content="2026-12-24"><meta property="og:image" content="/i.png?1a2b3c4d5e6f">'
            '<link rel="alternate" hreflang="FR" href="/fr"><link rel="alternate" hreflang="de" href="/de">'
            '<link rel="alternate" type="application/rss+xml" href="/feed">'
        )
        ex = read(doc(head))
        self.assertEqual(ex.social, [
            ["og:image", "https://example.com/i.png"], ["og:title", "Hello"], ["twitter:card", "summary"]])
        self.assertEqual(ex.hreflang, [["de", "https://example.com/de"], ["fr", "https://example.com/fr"]])

    def test_word_count_and_version(self):
        ex = read(doc())
        self.assertEqual((ex.word_count, ex.version), (4, VERSION))


class ImageTests(SimpleTestCase):
    def test_same_image_after_a_new_build(self):
        pairs = [
            ("/logo.png?v=1", "/logo.png?v=2"),
            ("/logo.png?123", "/logo.png?456"),
            ("/i.jpg?w=100&id=3", "/i.jpg?w=200&id=3"),
            ("/_next/static/media/logo.83afe278.png", "/_next/static/media/logo.1b6980d2.png"),
            ("/_next/image?url=%2Fimages%2Flogo.png&w=64&q=75", "/_next/image?url=%2Fimages%2Flogo.png&w=128&q=90&dpl=x"),
            ("/_next/image?url=%2F_next%2Fstatic%2Fmedia%2Fa.83afe278.png&w=64",
             "/_next/image?url=%2F_next%2Fstatic%2Fmedia%2Fa.11afe2ff.png&w=64"),
            ("/assets/logo-BxK3a9_d.png", "/assets/logo-Zx81aQpp.png"),
            ("/_astro/hero.BxK3a9_d_Z1x2y3.webp", "/_astro/hero.Dq9xLm2A_1aBcD2.webp"),
            ("/static/logo-3f2a1b9c.png", "/static/logo-99ffab01.png"),
            ("/image/upload/v1712345678/logo.png", "/image/upload/v1799999999/logo.png"),
            ("/cdn-cgi/image/width=80,quality=75/images/a.jpg", "/cdn-cgi/image/width=90/images/a.jpg"),
            ("https://b.s3.amazonaws.com/a.jpg?X-Amz-Date=1&X-Amz-Signature=q", "https://b.s3.amazonaws.com/a.jpg?X-Amz-Date=2"),
        ]
        for a, b in pairs:
            self.assertEqual(stable_image(a, URL), stable_image(b, URL), a)
        self.assertEqual(stable_image("/_next/image?url=%2Fimages%2Flogo.png&w=64", URL),
                         "https://example.com/images/logo.png")

    def test_other_images_stay_apart(self):
        pairs = [
            ("/a.png", "/b.png"), ("/photo-2025.png", "/photo-2026.png"), ("/img?id=1", "/img?id=2"),
            ("/assets/plan-for-2026.png", "/assets/plan-for-2027.png"), ("/trail-business.png", "/trail-personal.png"),
            ("/og?title=A&w=1", "/og?title=B&w=1"),
        ]
        for a, b in pairs:
            self.assertNotEqual(stable_image(a, URL), stable_image(b, URL), a)

    def test_lazy_images_pixels_and_bad_addresses(self):
        body = (
            '<img src="data:image/gif;base64,AA" data-src="/real.jpg" alt=" A  photo ">'
            '<img src="data:image/gif;base64,AA"><noscript><img src="/quiet.jpg"></noscript>'
            '<img src="https://t.example/p.gif?x=1" width="1" height="1"><img srcset="/s.png 1x, /b.png 2x">'
            '<img src="http://[bad"><img>'
        )
        self.assertEqual(read(doc(main=body)).images, [
            ["https://example.com/quiet.jpg", "", "main"], ["https://example.com/real.jpg", "A photo", "main"],
            ["https://example.com/s.png", "", "main"],
        ])


class LinkTests(SimpleTestCase):
    def test_place_text_and_kinds(self):
        body = (
            '<header><a href="/">Home</a></header><div><a href="/side">Side</a></div>'
            '<main><nav><a href="/crumb">Crumb</a></nav><p>See <a href="guide#top">the <b>guide</b></a>, '
            '<a href="https://other.com/x" rel="nofollow ugc">Other</a> <a href="#x">Jump</a> <a href="mailto:a@b.c">M</a> '
            '<a href="http://[bad">Bad</a> <a href="/img"><img src="/i.png" alt="Picture"></a>'
            '<a href="/cdn-cgi/l/email-protection#aa">[email protected]</a><a href="/when">24 Dec 2026</a></p></main>'
            '<footer><a href="/terms">Terms (1,204)</a></footer>'
        )
        ex = extract("<html><body>%s</body></html>" % body, URL)
        self.assertEqual(ex.links, [
            ["https://example.com/", "Home", "nav"], ["https://example.com/crumb", "Crumb", "nav"],
            ["https://example.com/img", "Picture", "main"], ["https://example.com/shop/guide", "the guide", "main"],
            ["https://example.com/side", "Side", "nav"], ["https://example.com/terms", "Terms", "nav"],
            ["https://example.com/when", "", "main"], ["https://other.com/x", "Other", "main"],
        ])
        self.assertIn({"url": "https://other.com/x", "anchor": "Other", "place": "main", "nofollow": True}, ex.anchors)
        self.assertEqual(len(ex.anchors), 8)

    def test_place_without_main(self):
        html = (
            '<body><div class="site-header"><ul class="nav menu"><li><a href="/a">A</a></li></ul></div>'
            '<div><a href="/b">B</a></div><div id="footer"><a href="/c">C</a></div><aside><a href="/d">D</a></aside></body>'
        )
        self.assertEqual([r[2] for r in extract(html, URL).links], ["nav", "main", "nav", "nav"])

    def test_base_address(self):
        ex = extract('<head><base href="/other/"></head><body><a href="x">X</a><img src="y.png"></body>', URL)
        self.assertEqual((ex.links[0][0], ex.images[0][0]), ("https://example.com/other/x", "https://example.com/other/y.png"))

    def test_very_long_addresses_are_dropped(self):
        def made(size):
            path = "/" + "a" * (size - len("https://example.com/"))
            return read(doc('<link rel="alternate" hreflang="de" href="%s">' % path,
                            main='<h1>Hi</h1><a href="%s">X</a><img src="%s">' % (path, path)))
        kept, gone = made(MAX_URL), made(MAX_URL + 1)
        self.assertEqual([len(x) for x in (kept.links, kept.images, kept.hreflang, kept.anchors)], [1, 1, 1, 1])
        self.assertEqual((gone.links, gone.images, gone.hreflang, gone.anchors), ([], [], [], []))

    def test_a_long_base_address_does_not_grow_the_page(self):
        ex = extract('<head><base href="/%s/"></head><body>%s%s</body>' % (
            "b" * 1500, "".join('<img src="%s">' % i for i in range(1000)),
            "".join('<a href="%s">%s</a>' % (i, i) for i in range(2000))), URL)
        self.assertEqual((len(ex.images), len(ex.links)), (1000, 2000))
        kept = ex.hidden()
        size = sum(len(value) for name in ("images", "links") for r in kept[name] for value in r)
        self.assertTrue(MAX_STORED * 0.9 < size <= MAX_STORED, size)
        for name, n in (("images", 1000), ("links", 2000)):
            self.assertEqual(len(kept[name]) + len(kept["rest"].get(name, ())), n)
        with mock.patch("competitors.extract.MAX_CHARS", 2_000_000), self.assertRaises(TooComplex):
            extract('<head><base href="/%s/"></head><body>%s</body>' % (
                "b" * 1500, "".join('<a href="%s">x</a>' % i for i in range(2000))), URL)

    # more than is stored, by count or by length
    def test_one_new_link_on_a_long_page(self):
        for base, n in (("/", 3000), ("/", 6000), ("/%s/" % ("b" * 1500), 1500)):
            def made(names):
                return extract('<head><base href="%s"></head><body><main><h1>Hi</h1>%s</main></body>' % (
                    base, "".join('<a href="p%s">Link %s</a> ' % (i, i) for i in names)), URL)
            old, new = made(range(1000, 1000 + n)), made(range(999, 1000 + n))
            stored = SimpleNamespace(**{**vars(old), **old.hidden()})
            again = compare(stored, made(range(1000, 1000 + n)))
            self.assertEqual(again[0], {}, n)
            stats, rows, _ = compare(stored, new)
            self.assertEqual(stats["links"], [0, 1], n)
            self.assertEqual([r[0] for r in rows["links"]], ["+", "~"], n)
            later = SimpleNamespace(**{**vars(new), **new.hidden()})
            self.assertEqual(compare(later, old)[0]["links"], [-1, 0], n)

    def test_only_moving_parts_are_dropped(self):
        same = [("https://e.com/a.pdf?v=1", "https://e.com/a.pdf?v=2"), ("https://e.com/x?sid=1", "https://e.com/x?sid=2"),
                ("https://e.com/f.83afe278.pdf", "https://e.com/f.93afe270.pdf")]
        for a, b in same:
            self.assertEqual(stable_link(a), stable_link(b))
        for url in ["https://www.youtube.com/watch?v=abc", "https://e.com/x?page=2", "https://e.com/a-83afe278"]:
            self.assertEqual(stable_link(url), url)

    def test_excluded_part_is_recorded_but_not_compared(self):
        body = '<div class="w"><a href="/w">W</a><img src="/w.png">%s</div><a href="/x">X</a>' % ld(FAQ)
        ex = read(doc(main=body), selectors=[".w"])
        self.assertEqual(([r[0] for r in ex.links], ex.images, ex.schema), (["https://example.com/x"], [], []))
        self.assertEqual({a["url"] for a in ex.anchors}, {"https://example.com/w", "https://example.com/x"})


class NewFieldDiffTests(SimpleTestCase):
    def test_shapes(self):
        a = read(doc('<meta name="robots" content="index">' + ld(FAQ), main='<a href="/a">A</a><img src="/1.png" alt="One">'))
        b = read(doc('<meta name="robots" content="noindex"><meta property="og:title" content="T">',
                     main='<a href="/b">A</a><img src="/1.png">'))
        stats, lines = diff(a, b)
        self.assertEqual(stats, {
            "robots": [0, 1], "schema": [-5, 0], "social": [0, 1], "images": [-1, 1], "links": [-1, 1]})
        self.assertEqual(lines["links"], {"-": ["A -> https://example.com/a"], "+": ["A -> https://example.com/b"]})
        self.assertEqual(lines["images"], {
            "-": ["One -> https://example.com/1.png"], "+": ["(no alt text) -> https://example.com/1.png"]})
        self.assertEqual(lines["robots"], {"-": [], "+": ["noindex"]})

    def test_unchanged_lines_are_counted(self):
        a = read(doc(main="".join('<a href="/%s">L%s</a>' % (i, i) for i in range(9))))
        b = read(doc(main="".join('<a href="/%s">L%s</a>' % (i, i) for i in reversed(range(1, 10)))))
        self.assertEqual(compare(a, b)[1]["links"], [
            ["-", 1, None, "L0 -> https://example.com/0"], ["+", None, 9, "L9 -> https://example.com/9"], ["~", 8]])

    def test_new_build_changes_nothing(self):
        page = (
            '<meta property="og:image" content="/og.png?{0}"><link rel="stylesheet" href="/_next/static/{0}.css">',
            '<img src="/_next/image?url=%2F_next%2Fstatic%2Fmedia%2Fhero.{0}.png&w=64&q=75" alt="Hero">'
            '<a href="/files/guide.{0}.pdf">Guide</a><a href="/files/terms.pdf?v={0}">Terms</a>'
            '<script src="/_next/static/chunks/{0}.js"></script>',
        )
        old, new = (read(doc(page[0].replace("{0}", h), main=page[1].replace("{0}", h))) for h in ("83afe278", "1b6980d2"))
        self.assertEqual(compare(old, new), ({}, {}, ""))
        self.assertEqual(len(old.images), 1)
        self.assertEqual(len(old.links), 2)

    def test_old_snapshots_compare_old_fields_only(self):
        new = read(doc(ld(FAQ), main='<p>Text</p><a href="/a">A</a>'))
        old = read(doc(main="<p>Text</p>"))
        old.version, old.main_text = 1, new.main_text
        self.assertEqual(compare(old, new), ({}, {}, ""))
        old.title = "Old"
        self.assertEqual(list(compare(old, new)[0]), ["title"])
