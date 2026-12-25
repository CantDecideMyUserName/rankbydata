import re
import time
from unittest import mock

from django.test import SimpleTestCase

from editor import clean, compare, formats

ATTACKS = """
<script>alert(1)</script>|<p onclick="alert(1)">a</p>|<img src=x onerror=alert(1)>|<a href="javascript:alert(1)">a</a>
<a href="JaVaScRiPt:alert(1)">a</a>|<a href="java&#10;script:alert(1)">a</a>|<a href="&#1;javascript:alert(1)">a</a>
<a href=" javascript&colon;alert(1)">a</a>|<a href="data:text/html,<script>alert(1)</script>">a</a>
<a href="vbscript:x">a</a>|<a href="//evil.example">a</a>|<a href="/\\evil.example">a</a>|<svg onload=alert(1)><a xlink:href="javascript:x">a</a></svg>
<iframe src="javascript:alert(1)"></iframe>|<math><mi xlink:href="data:x,<script>alert(1)</script>">a</mi></math>
<style>@import 'javascript:alert(1)'</style>|<p style="background:url(javascript:alert(1))">a</p>|<body onload=alert(1)>a</body>
<noscript><p title="</noscript><img src=x onerror=alert(1)>">a</p></noscript>|<template><img src=x onerror=alert(1)></template>
<b><script>alert(1)</script>a</b>|<<script>script>alert(1)<</script>/script>|<img """ + '"""' + """><script>alert(1)</script>">
<table><tr><td onmouseover=alert(1)><script>alert(1)</script>a</td></tr></table>|<ul><li><a href=javascript:alert(1)>a</a></li></ul>
<a href="https://ok.example" onmouseover="alert(1)" target=_blank style=x>a</a>|<!--><img src=x onerror=alert(1)>-->
<form action="javascript:alert(1)"><button formaction="javascript:alert(1)">a</button></form>|<a href='https://ok.example/"onmouseover="alert(1)'>a</a>
<h2><img src=x onerror=alert(1)>a</h2>|<xss onclick=alert(1)>a</xss>|<a href="jav	ascript:alert(1)">a</a>|<base href="javascript:/">|<a href="javascript://x.example/%0aalert(1)">a</a>
"""
TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "a", "strong", "em", "br", "table", "tbody", "tr", "td", "th",
        "blockquote"}
TAG = re.compile(r"<(/?)([a-zA-Z0-9]+)([^>]*)>")


def attacks():
    return [a.strip() for row in ATTACKS.strip().split("\n") for a in row.split("|") if a.strip()]


class CleanTests(SimpleTestCase):
    def assertSafe(self, html, name):
        for _, tag, rest in TAG.findall(html):
            self.assertIn(tag, TAGS, name)
            if rest:
                self.assertRegex(rest, r'^ href="(https?://|mailto:|/(?!/)|#|\?)[^"<>]*"$', name)
        # nothing starts a tag
        self.assertNotIn("<", TAG.sub("", html), name)

    def test_no_code_survives(self):
        self.assertGreater(len(attacks()), 25)
        for a in attacks():
            for whole in (a, f"<div>{a}</div>", f"<p>x {a} y</p>", f"<h2>{a}</h2>", f"<ul><li>{a}</li></ul>",
                          f"<table><tr><td>{a}</td></tr></table>", f"<blockquote>{a}</blockquote>"):
                html = clean.clean(whole)
                self.assertSafe(html, whole)
                self.assertSafe(clean.clean(html), whole)

    def test_text_that_looks_like_code_stays_text(self):
        html = clean.clean("<p>&lt;script&gt;alert(1)&lt;/script&gt; and 1 &lt; 2 &amp;&amp; 3</p>")
        self.assertEqual(html, "<p>&lt;script&gt;alert(1)&lt;/script&gt; and 1 &lt; 2 &amp;&amp; 3</p>")
        self.assertEqual(clean.text(html), "<script>alert(1)</script> and 1 < 2 && 3")
        self.assertEqual(clean.clean(html), html)

    def test_what_belongs_in_a_text_stays(self):
        good = ('<h2>Head</h2>\n<p>One <strong>two</strong> <em>three</em> <a href="https://a.example/x?a=1&amp;b=2">four</a></p>\n'
                "<ul><li>One<ul><li>Two</li></ul></li></ul>\n<ol><li>First</li></ol>\n"
                "<table><tbody><tr><th>A</th><td>B</td></tr></tbody></table>\n<blockquote><p>Said</p></blockquote>")
        self.assertEqual(clean.clean(good), good)

    def test_strange_markup_becomes_plain_blocks(self):
        self.assertEqual(clean.clean('<div class=x>One<br><br><span style="x">two</span><div>three</div>four</div>'),
                         "<p>One<br><br>two</p>\n<p>three</p>\n<p>four</p>")
        self.assertEqual(clean.clean("<b>One</b> two<p></p><h2> </h2><p>&nbsp;</p>"), "<p><strong>One</strong> two</p>")
        self.assertEqual(clean.clean("one<span>two</span>"), "<p>onetwo</p>")

    def test_very_deep_markup_ends(self):
        for tag in ("div", "b", "ul", "blockquote", "table"):
            self.assertSafe(clean.clean(f"<{tag}>" * 3000 + "x"), tag)

    def test_deep_markup_is_read_once(self):
        for piece in ("<i>x", "<ul><li>x"):
            start = time.process_time()
            html = clean.clean(piece * 30000)
            self.assertLess(time.process_time() - start, 10, piece)
            self.assertGreater(html.count("x"), 40)

    def test_text_below_the_depth_stays(self):
        deep = "<b>" * 50 + "one<script>two</script><!-- three --><i>four</i>"
        self.assertEqual(clean.text(clean.clean(f"<p>{deep}</p>")), "one four")

    def test_lists_in_lists_keep_their_place(self):
        html = clean.clean("<ul><li>a<div><ol><li>b<ul><li>c</li></ul></li></ol></div><ul><li>d</li></ul></li><li>e</li></ul>")
        self.assertEqual(html, "<ul><li>a<ol><li>b<ul><li>c</li></ul></li></ol><ul><li>d</li></ul></li><li>e</li></ul>")

    def test_words(self):
        self.assertEqual(clean.words("<p>One, two | three - 4%</p><table><tr><td>a</td><td>b</td></tr></table>"), 6)


class FormatTests(SimpleTestCase):
    HTML = ('<h2>Head *one*</h2>\n<p>One <strong>two</strong> and <em>three</em> at <a href="https://a.example/x_(y)">a [link]</a></p>\n'
            "<ul><li>One<ul><li>Two</li></ul></li></ul>\n<ol><li>First</li></ol>\n"
            "<table><tbody><tr><th>A|B</th><th>C</th></tr><tr><td>1</td><td>2</td></tr></tbody></table>\n"
            "<blockquote><p>Said</p></blockquote>\n<p>1. not a list</p>")

    def test_markdown(self):
        self.assertEqual(formats.markdown(self.HTML), """## Head \\*one\\*

One **two** and *three* at [a \\[link\\]](https://a.example/x_%28y%29)

- One
   - Two

1. First

| A\\|B | C |
| --- | --- |
| 1 | 2 |

> Said

\\1. not a list
""")

    def test_files_escape_the_title(self):
        for kind, (make, _) in formats.KINDS.items():
            out = make('"><script>alert(1)</script>', 'x"onload="y', "<p>Text</p>")
            if kind != "md":
                self.assertNotIn("<script", out)
                self.assertNotIn('"onload="', out)
            self.assertIn("Text", out)

    def test_ai_markdown_is_cleaned(self):
        made = formats.from_markdown(
            "## Head\n\nOne **two** [ok](https://a.example/x) [bad](javascript:alert(1)) [made up](https://b.example)\n"
            "<script>alert(1)</script> <img src=x onerror=alert(1)>\n\n- one\n- two\n\n1. first\n\n| A | B |\n|---|---|\n| 1 | 2 |",
            ["https://a.example/x/"])
        self.assertEqual(clean.hrefs(made), ["https://a.example/x"])
        self.assertEqual({t for _, t, _ in TAG.findall(made)},
                         {"h2", "p", "strong", "a", "ul", "ol", "li", "table", "tbody", "tr", "th", "td"})
        self.assertIn("&lt;script&gt;", made)
        self.assertIn("One <strong>two</strong>", made)

    def test_link_text_cannot_break_out(self):
        made = formats.from_markdown('[a](https://a.example/"onmouseover="alert(1)) [b"><img src=x>](https://a.example/)')
        for _, tag, rest in TAG.findall(made):
            self.assertIn(tag, ("p", "a"))
            self.assertRegex(rest, r'^( href="[^"]*")?$')


class CompareTests(SimpleTestCase):
    def test_rows_side_by_side(self):
        a = "<h2>Same</h2><p>The rate is five percent of the price</p><p>This goes away now, all of it</p>"
        b = "<h2>Same</h2><p>The rate is six percent of the price</p><ul><li>Brand new</li></ul>"
        rows = compare.rows(a, b)
        self.assertEqual([r["same"] for r in rows], [True, False, False, False])
        self.assertEqual(rows[1]["a"]["parts"], [["=", "The rate is "], ["-", "five"], ["=", " percent of the price"]])
        self.assertEqual(rows[1]["b"]["parts"], [["=", "The rate is "], ["+", "six"], ["=", " percent of the price"]])
        self.assertEqual((rows[2]["b"], rows[3]["a"], rows[3]["b"]["tag"]), (None, None, "li"))

    def test_the_parts_are_the_text(self):
        a, b = "<p>One two three, four five six seven</p>", "<p>One 2 3 four five and seven eight</p>"
        row = compare.rows(a, b)[0]
        self.assertEqual("".join(t for _, t in row["a"]["parts"]), clean.text(a))
        self.assertEqual("".join(t for _, t in row["b"]["parts"]), clean.text(b))

    def test_same_text(self):
        self.assertTrue(all(r["same"] for r in compare.rows(FormatTests.HTML, FormatTests.HTML)))
        self.assertTrue(compare.pair("a", "a")["same"])

    def said(self, rows, side):
        return " ".join("".join(t for _, t in r[side]["parts"]) for r in rows if r[side])

    def test_repeated_blocks_and_words_end(self):
        cases = [("<p>a</p>" * 4000, "<p>a</p><p>b</p>" * 2000), (f"<p>{'a ' * 4000}</p>", f"<p>{'a b ' * 2000}</p>"),
                 ("".join(f"<p>x{n} {'a ' * 140}</p>" for n in range(200)),
                  "".join(f"<p>z{n} {'a b ' * 70}</p>" for n in range(200)))]
        for a, b in cases:
            start = time.process_time()
            rows = compare.rows(a, b)
            self.assertLess(time.process_time() - start, 20)
            self.assertEqual(self.said(rows, "a").split(), clean.text(a).split())
            self.assertEqual(self.said(rows, "b").split(), clean.text(b).split())

    def test_out_of_time_shows_plain_rows(self):
        a, b = "<p>One two three four</p>", "<p>One two three five</p>"
        self.assertEqual(len(compare.rows(a, b)), 1)
        with mock.patch.object(compare, "SECONDS", -1):
            rows = compare.rows(a, b)
        self.assertEqual([(r["a"] and r["a"]["parts"], r["b"] and r["b"]["parts"]) for r in rows],
                         [([["-", "One two three four"]], None), (None, [["+", "One two three five"]])])

    def test_one_new_word_in_a_long_text(self):
        words = [f"w{n}" for n in range(3000)]
        a = "".join(f"<p>{' '.join(words)} {n}</p>" for n in range(300))
        rows = compare.rows(a, a.replace("w1500 ", "new ", 1))
        self.assertEqual((len(rows), sum(not r["same"] for r in rows)), (300, 1))
        self.assertEqual([t for mark, t in rows[0]["b"]["parts"] if mark == "+"], ["new"])

    def test_first_and_last_of_many_blocks(self):
        a = "".join(f"<p>block {n}</p>" for n in range(500))
        rows = compare.rows(a, a.replace("block 0<", "first 0<").replace("block 499<", "last 499<"))
        self.assertEqual([n for n, r in enumerate(rows) if not r["same"]], [0, 499])
