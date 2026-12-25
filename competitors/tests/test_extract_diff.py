import random
import re
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, NavigableString
from django.test import SimpleTestCase, override_settings

from competitors import diff, review
from competitors.diff import MAX_DIFF_LINES, changed_lines, compare, opcodes
from competitors.extract import (
    BLOCK_TAGS, BREAK, CELL_BLOCKS, TooComplex, _page_text, clean_text, extract, is_noise_line,
)
from competitors.models import url_matches_pattern

PAGE = """<!doctype html><html><head>
<title>  Trail   Pass Calculator </title>
<meta name="Description" content="Work out trail pass.">
<link rel="canonical" href="/trail-pass/">
<style>.x{color:red}</style><script>var x = 1;</script>
</head><body>
<nav><a href="/a">Home</a></nav>
<main>
<h1>Trail pass</h1>
<p>Our tool works out <b>trail pass</b> for you.</p>
<noscript>Enable JS</noscript>
<iframe src="https://ads.example"></iframe>
<svg><text>chart</text></svg>
<div class="reviews"><p>4,812 reviews</p><p>Great tool, said Bob</p></div>
<p>Last updated 22 Nov 2026</p>
<p>12:45</p>
<p>£1,250.00</p>
<h2>How it works</h2>
<ul><li>Enter distance</li><li>Pick boat type</li></ul>
</main>
<footer>Footer text</footer>
</body></html>"""


def snap(**kw):
    base = dict(title="", meta_description="", canonical="", headings=[], main_text="")
    base.update(kw)
    return SimpleNamespace(**base)


class ExtractTests(SimpleTestCase):
    def test_fields(self):
        ex = extract(PAGE, "https://example.com/trail-pass", want_links=True)
        self.assertEqual(ex.title, "Trail Pass Calculator")
        self.assertEqual(ex.meta_description, "Work out trail pass.")
        self.assertEqual(ex.canonical, "https://example.com/trail-pass/")
        self.assertEqual(ex.headings, [["h1", "Trail pass"], ["h2", "How it works"]])
        self.assertIn("https://example.com/a", ex.crawl)

    def test_main_text_normalised(self):
        ex = extract(PAGE, "https://example.com/")
        lines = ex.main_text.split("\n")
        self.assertIn("Our tool works out trail pass for you.", lines)
        self.assertIn("Enter distance", lines)
        for gone in ["var x", "color:red", "Enable JS", "chart", "Footer text", "Home", "12:45",
                     "Last updated 22 Nov 2026"]:
            self.assertNotIn(gone, ex.main_text)
        self.assertIn("£1,250.00", lines)

    def test_selector_exclusion(self):
        ex = extract(PAGE, "https://example.com/", selectors=[".reviews", "!!bad selector"])
        self.assertNotIn("Great tool", ex.main_text)
        self.assertIn("Great tool", extract(PAGE, "https://example.com/").main_text)

    def test_body_fallback(self):
        ex = extract("<html><body><div>Hello <i>there</i></div><p>Two</p></body></html>", "https://example.com/")
        self.assertEqual(ex.main_text, "Hello there\nTwo")

    def test_inline_elements_spaced(self):
        ex = extract("<body><p><span>Boat Type</span><span>Small Kayak</span></p><p>Click <a>here</a>.</p></body>",
                     "https://example.com/")
        self.assertEqual(ex.main_text, "Boat Type Small Kayak\nClick here.")

    def test_hash_stable_and_sensitive(self):
        a = extract(PAGE, "https://example.com/").content_hash
        self.assertEqual(a, extract(PAGE.replace("22 Nov 2026", "23 Nov 2026"), "https://example.com/").content_hash)
        self.assertEqual(a, extract(PAGE.replace("var x = 1", "var x = 2"), "https://example.com/").content_hash)
        self.assertNotEqual(a, extract(PAGE.replace("Enter distance", "Enter the price"), "https://example.com/").content_hash)

    def test_noise_lines(self):
        for line in ["22 Nov 2026", "Monday 3rd March 2025 at 9:37 AM", "1,234", "2 days ago",
                     "Updated: 01/02/2026", "(123)", "-"]:
            self.assertTrue(is_noise_line(line), line)
        for line in ["Step 1", "Updated", "Monday", "Top 10 tips", "4.8 out of 5", "Price: £10", "£99.99", "45%"]:
            self.assertFalse(is_noise_line(line), line)


class DiffTests(SimpleTestCase):
    def test_field_stats(self):
        old = snap(title="Old title", main_text="a\nb\nc", headings=[["h1", "X"]])
        new = snap(title="New title", main_text="a\nb\nc\nd\ne", headings=[["h1", "X"]], meta_description="Hi")
        stats, rows, dh = compare(old, new)
        self.assertEqual(stats, {"title": [-1, 1], "meta_description": [0, 1], "main_text": [0, 2]})
        self.assertEqual(changed_lines(rows)["main_text"], {"-": [], "+": ["d", "e"]})
        self.assertEqual(len(dh), 64)

    def test_no_change(self):
        a = snap(title="T", main_text="x")
        self.assertEqual(compare(a, a), ({}, {}, ""))

    def test_hash_ignores_unchanged_lines(self):
        a1 = snap(main_text="page one\nfooter 2025")
        b1 = snap(main_text="page one\nfooter 2026 edition")
        a2 = snap(main_text="page two body\nmore\nfooter 2025")
        b2 = snap(main_text="page two body\nmore\nfooter 2026 edition")
        self.assertEqual(compare(a1, b1)[2], compare(a2, b2)[2])
        self.assertNotEqual(compare(a1, b1)[2], compare(a1, snap(main_text="page one\nfooter 2027"))[2])

    def test_unchanged_lines_collapsed(self):
        lines = ["line %s" % i for i in range(30)]
        new = lines[:15] + ["inserted"] + lines[15:]
        _, rows, _ = compare(snap(main_text="\n".join(lines)), snap(main_text="\n".join(new)))
        main = rows["main_text"]
        self.assertEqual(main[0], ["~", 12])
        self.assertIn(["+", None, 16, "inserted"], main)
        self.assertEqual(main[-1], ["~", 12])
        self.assertEqual(len(main), 1 + 3 + 1 + 3 + 1)


class ExtractEdgeTests(SimpleTestCase):
    def test_nul_and_controls_removed(self):
        ex = extract(
            b"<html><head><title>A\x00B</title><meta name=description content='x\x01y'>"
            b"<link rel=canonical href='/c\x00d'></head><body><main><h1>H\x00i</h1><p>Hi\x00there</p></main></body></html>",
            "https://example.com/", charset="utf-8",
        )
        for value in [ex.title, ex.meta_description, ex.canonical, ex.main_text, str(ex.headings)]:
            self.assertNotIn("\x00", value)
            self.assertNotIn("\x01", value)
        self.assertEqual(ex.title, "A B")
        self.assertEqual(ex.canonical, "https://example.com/c%00d")

    def test_table_rows_kept_as_lines(self):
        html = (
            "<main><p>Rates</p><table><tr><th>Band</th><th>Rate</th></tr>"
            "<tr><td>Up to £100</td><td>0%</td></tr>"
            "<tr><td>£101 to £250</td><td>2%</td></tr>"
            "<tr><td></td><td></td></tr></table><p>12:45</p></main>"
        )
        lines = extract(html, "https://example.com/").main_text.split("\n")
        self.assertEqual(lines, ["Rates", "Band | Rate", "Up to £100 | 0%", "£101 to £250 | 2%"])
        changed = extract(html.replace("2%", "3%"), "https://example.com/")
        self.assertNotEqual(changed.content_hash, extract(html, "https://example.com/").content_hash)

    def test_layout_table_cells_stay_blocks(self):
        html = "<main><table><tr><td><p>Intro text</p><p>22 Nov 2026</p></td><td><div>Side</div></td></tr></table></main>"
        self.assertEqual(extract(html, "https://example.com/").main_text, "Intro text\nSide")


# slow way, tag by tag
def marked_text(node):
    for row in node.find_all("tr"):
        cells = row.find_all(["td", "th"], recursive=False)
        if any(c.find(CELL_BLOCKS) for c in cells):
            for c in cells:
                c.insert_before(BREAK)
                c.insert_after(BREAK)
            continue
        text = " | ".join(t for t in (clean_text(c.get_text(" ")) for c in cells) if t)
        if text:
            row.replace_with("%s\ue000%s%s" % (BREAK, text, BREAK))
        else:
            row.decompose()
    for tag in node.find_all("pre"):
        for text in tag.find_all(string=lambda t: "\n" in t and type(t) is NavigableString):
            text.replace_with(text.replace("\n", BREAK))
    for tag in node.find_all(list(BLOCK_TAGS)):
        tag.insert_before(BREAK)
        tag.insert_after(BREAK)
    return node.get_text(" ")


def random_page(rnd):
    out, still_open = [], []
    for _ in range(rnd.randint(1, 50)):
        kind = rnd.random()
        if kind < .45:
            still_open.append(rnd.choice("div p table tr td th tr td br h2 span li a ruby rt pre pre".split()))
            out.append("<%s>" % still_open[-1])
        elif kind < .7 and still_open:
            out.append("</%s>" % still_open.pop(rnd.choice([-1, -1, -1, 0])))
        else:
            out.append(rnd.choice(["Hello", "12:45", " ", "\n", "a\nb", "|", "<!-- c -->", "&nbsp;", "\ue000", "&amp;"]))
    return "<body>" + "".join(out)


class LargePageTests(SimpleTestCase):
    def test_same_text_as_marking_every_tag(self):
        rnd = random.Random(5)
        pages = [PAGE] + [random_page(rnd) for _ in range(500)]
        for page in pages:
            new, old = (BeautifulSoup(page, "html.parser").body for _ in range(2))
            self.assertEqual(_page_text(new), marked_text(old), page)

    def test_large_pages_stay_fast(self):
        pages = {
            "breaks": ("<br>" * 12000, 0),
            "paragraphs": ("<p>word</p>" * 12000, 59999),
            "open rows": ("<tr><td>word" * 2000, 9999),
            "dropped": ("<b></b>" * 12000 + "<svg></svg>" * 12000, 0),
        }
        for name, (body, size) in pages.items():
            with self.subTest(name):
                start = time.process_time()
                ex = extract("<body>" + body, "https://example.com/")
                self.assertLess(time.process_time() - start, 2)
                self.assertEqual(len(ex.main_text), size)

    @override_settings(COMPETITORS_MAX_NODES=100, COMPETITORS_MAX_STEPS=1000)
    def test_too_many_tags(self):
        extract("<body>" + "<p>x</p>" * 40, "https://example.com/")
        for body in ("<p>x</p>" * 60, "<b>" * 60, "<div>" * 40 + "x<!-- c -->" * 20):
            with self.assertRaises(TooComplex):
                extract("<body>" + body, "https://example.com/")

    @override_settings(COMPETITORS_MAX_FIELD_CHARS=20, COMPETITORS_MAX_HEADING_CHARS=22, COMPETITORS_MAX_HEADINGS=3)
    def test_field_lengths(self):
        long = "word " * 50
        ex = extract(
            "<title>%s</title><meta name=description content='%s'><link rel=canonical href='/%s'>"
            "<body><h1>%s</h1><h2>after</h2>" % (long, long, "c" * 50, long), "https://example.com/")
        self.assertEqual([len(ex.title), len(ex.meta_description), len(ex.canonical)], [20, 20, 20])
        self.assertEqual(ex.headings, [["h1", long[:20]], ["h2", "af"]])
        ex = extract("<body>" + "<h2>x</h2>" * 9, "https://example.com/")
        self.assertEqual(ex.headings, [["h2", "x"]] * 3)

    def test_headings_inside_headings(self):
        ex = extract("<body><h1>One <b>two</b><h2>three</h2> four</h1><h3> </h3><h3>five", "https://example.com/")
        self.assertEqual(ex.headings, [["h1", "One two three four"], ["h2", "three"], ["h3", "five"]])


class OpcodeTests(SimpleTestCase):
    def test_matches_difflib_on_small_input(self):
        import difflib

        a = ["a", "b", "c", "d", "e", "f"]
        b = ["a", "x", "c", "d", "f", "g"]
        self.assertEqual(opcodes(a, b), difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes())
        self.assertEqual(opcodes(a, a), [("equal", 0, 6, 0, 6)])
        self.assertEqual(opcodes([], ["x"]), [("insert", 0, 0, 0, 1)])
        self.assertEqual(opcodes(["x", "y"], ["x"]), [("equal", 0, 1, 0, 1), ("delete", 1, 2, 1, 1)])

    def test_large_repetitive_pages_stay_fast(self):
        n = 11000
        a = ["Add to cart" if i % 2 else "Item %s" % i for i in range(n)]
        b = ["Item new"] + a[:-1]
        b = [x if i % 7 else "chg %s" % i for i, x in enumerate(b)]
        start = time.monotonic()
        stats, rows, _ = compare(snap(main_text="\n".join(a)), snap(main_text="\n".join(b)))
        self.assertLess(time.monotonic() - start, 10)
        self.assertTrue(rows["main_text"])

    def test_worst_order_of_repeated_lines_ends(self):
        for n, kinds in ((diff.EXACT_LINES, 1), (MAX_DIFF_LINES, 110)):
            a = [str(i * 7919 % kinds) for i in range(n)]
            b = [x for i in range(n // 2) for x in (a[i], "new %s" % i)]
            start = time.process_time()
            opcodes(a, b)
            self.assertLess(time.process_time() - start, 30)

    def test_stored_rows_have_a_top(self):
        text = "\n".join("%s%s" % (i, "x" * 900) for i in range(400))
        images = [["https://e.com/%s%s" % (i, "y" * 900), ""] for i in range(400)]
        old = snap(version=2, robots="", hreflang=[], schema=[], social=[], images=[], links=[])
        new = snap(**{**vars(old), "main_text": text, "images": images})
        stats, rows, _ = compare(old, new)
        self.assertEqual((stats["main_text"], stats["images"]), ([0, 400], [0, 400]))
        for name in ("main_text", "images"):
            size = sum(len(r[3]) for r in rows[name] if r[0] == "+")
            self.assertTrue(diff.MAX_CHARS * 0.9 < size <= diff.MAX_CHARS, name)
        change = SimpleNamespace(before_id=None, after_id=None, diff=rows, field_stats=stats, kind="updated",
                                 page=SimpleNamespace(is_file=False))
        self.assertEqual([(f["name"], f["plus"], f["truncated"] > 200) for f in review.build_fields(change)],
                         [("main_text", 400, True), ("images", 400, True)])

    def test_both_sides_keep_rows(self):
        a, b = ([["https://e.com/%s%s%s" % (side, i, "y" * 900), ""] for i in range(400)] for side in "ab")
        old = snap(version=2, robots="", hreflang=[], schema=[], social=[], images=a, links=[])
        stats, rows, _ = compare(old, snap(**{**vars(old), "images": b}))
        self.assertEqual(stats["images"], [-400, 400])
        signs = [r[0] for r in rows["images"]]
        self.assertGreater(min(signs.count("-"), signs.count("+")), 40)
        self.assertLessEqual(sum(len(r[3]) for r in rows["images"]), diff.MAX_CHARS)

    def test_huge_middle_is_one_block(self):
        a = ["a%s" % i for i in range(MAX_DIFF_LINES + 5)]
        b = ["b%s" % i for i in range(10)]
        self.assertEqual(opcodes(a, b), [("replace", 0, len(a), 0, 10)])

    def test_two_edits_on_a_long_page(self):
        for kinds in (5000, 90):
            a = ["row %s" % "".join(chr(97 + int(d)) for d in str(i % kinds)) for i in range(5000)]
            b = [*a[:20], "new words", *a[21:-20], "other words", *a[-19:]]
            with self.subTest(kinds=kinds):
                stats, rows, _ = compare(snap(main_text="\n".join(a)), snap(main_text="\n".join(b)))
                self.assertEqual(stats["main_text"], [-2, 2])
        a = ["line %s" % i for i in range(5000)]
        b = [*a[:20], "new words", *a[21:-20], "other words", *a[-19:]]
        self.assertEqual([op for op in opcodes(a, b) if op[0] != "equal"],
                         [("replace", 20, 21, 20, 21), ("replace", 4980, 4981, 4980, 4981)])

    def test_a_rewritten_long_page_leaves_the_other_fields(self):
        same = {"version": 2, "robots": "index", "hreflang": [["de", "https://e.com/de"]], "schema": ["Product.name: x"],
                "social": [["og:title", "x"]], "images": [["https://e.com/a.png", "x"]], "links": [["https://e.com/b", "x"]]}
        for words in ("new %s", "row"):
            old = snap(**same, main_text="\n".join("old %s" % i for i in range(5000)))
            text = "\n".join(words % i if "%" in words else words for i in range(5000))
            with self.subTest(words=words):
                self.assertEqual(list(compare(old, snap(**same, main_text=text))[0]), ["main_text"])
                stats = compare(old, snap(**{**same, "robots": "noindex"}, main_text=text))[0]
                self.assertEqual(sorted(stats), ["main_text", "robots"])

    def test_long_pages_add_up(self):
        import random

        pick = random.Random(7)
        for _ in range(500):
            a = [str(pick.randrange(12)) for _ in range(pick.randrange(30))]
            b = [x for x in a if pick.random() > 0.2] + [str(pick.randrange(15))]
            i = j = 0
            for tag, i1, i2, j1, j2 in opcodes(a, b, 5):
                self.assertEqual((i1, j1), (i, j))
                self.assertTrue(tag != "equal" or a[i1:i2] == b[j1:j2])
                i, j = i2, j2
            self.assertEqual((i, j), (len(a), len(b)))


class PatternTests(SimpleTestCase):
    def test_query_string_patterns(self):
        cases = [
            ("https://e.com/post/?replytocom=5", "?replytocom=", True),
            ("https://e.com/shop?sort=price", "?sort=", True),
            ("https://e.com/search?q=a", "/search?q=", True),
            ("https://e.com/shop?sort=price", "sort=", True),
            ("https://e.com/shop", "?sort=", False),
            ("https://e.com/blog/x/amp", "/blog/*/amp", True),
            ("https://e.com/blog/x/amp/more", "/blog/*/amp", False),
            ("https://e.com/a?b=[1]", "*[1]*", True),
            ("https://e.com/tag/x", "/tag/", True),
            ("https://e.com/x/tag/y", "/tag/", False),
        ]
        for url, pattern, expect in cases:
            self.assertEqual(url_matches_pattern(url, pattern), expect, (url, pattern))

    def test_same_answers_as_a_regex(self):
        rnd = random.Random(7)
        hits = 0
        for _ in range(20000):
            pattern = "".join(rnd.choice("/ab.*?**") for _ in range(rnd.randint(1, 7)))
            url = "https://e.com/" + "".join(rnd.choice("/ab.?") for _ in range(rnd.randint(0, 9)))
            if "*" not in pattern:
                continue
            parts = urlsplit(url)
            target = parts.path + ("?" + parts.query if parts.query else "")
            want = re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), target, re.DOTALL) is not None
            hits += want
            self.assertEqual(url_matches_pattern(url, pattern), want, (url, pattern))
        self.assertGreater(hits, 1000)

    def test_many_wildcards_stay_fast(self):
        start = time.monotonic()
        self.assertFalse(url_matches_pattern("https://e.com/" + "a" * 2000, "/" + "a*" * 200 + "b"))
        self.assertLess(time.monotonic() - start, 1)
