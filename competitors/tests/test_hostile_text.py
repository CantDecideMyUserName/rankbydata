import re
import time

from django.test import SimpleTestCase

from competitors import addresses, clocks, diff, extract, fetch, hidden, structured, text
from competitors.models import url_matches_pattern

BASE = "https://example.com/"
SEEDS = [
    "<", ">", "<a", "<!--", "<x>;", ";rel=", '; rel="', "1", "1 ", "1,", "111 ", "111,", "- ", "a", "a-b", "A-", " ", "(1", "(",
    "/", "/v1", "/static/", "%4", "2026-01-05_", "2026-01-05T01:01", "vor 1 ", "1 h", "il y a ", "un'", "1年", "12月", "(月",
    "・", "views ", "viewed 1 ", "viewed 111 ", "1 total ", "mon ", "tue, ", "noindex:", "a:", "_", "og:image:width",
    "x.image.", "1 views ", "1 view, ", "jan ", "1 days ", "$ ", "a.", "//", "\n", "१ ", "about ", "około ", "$1", "+1", "1.", "1-", "0123456789abcdef",
]
# used from the start of a line, or on short text
SPECIAL = {
    diff.SIZES: diff.SIZES.match,
    hidden.TRAILING_COUNT: lambda line: hidden.TRAILING_COUNT.sub("", line[: hidden.MAX_ANCHOR]),
}
READERS = {
    "Link header": lambda s: extract._header_canonical(s, BASE),
    "robots tag": lambda s: hidden.read_robots([("robots", s)], s),
    "noise": text.is_noise_line,
    "noise before": text.was_noise_line,
    "relative times": clocks.still,
    "clock": clocks.is_clock,
    "structured data": lambda s: structured.read_json_ld([s, '{"@type": "A", "b": "%s"}' % s.replace('"', "")]),
    "address": lambda s: addresses.plain_address(addresses.stable_link(BASE + s)),
    "picture": lambda s: addresses.stable_image(s, BASE),
    "own pattern": lambda s: url_matches_pattern(BASE + s, "*a*b*c*d*e*"),
    "robots.txt": lambda s: fetch.Robots.parse("User-agent: *\nDisallow: /%s$\n%s" % ("*a" * 20, s)).can_fetch(BASE + s, "Bot"),
}


def slowest(call, size):
    worst = (0, "")
    for seed in SEEDS:
        for end in ("", "!"):
            line = (seed * (size // len(seed) + 1))[:size] + end
            at = time.thread_time()
            call(line)
            worst = max(worst, (time.thread_time() - at, seed + end))
            if worst[0] > 1:
                return worst
    return worst


class HostileTextTests(SimpleTestCase):
    def test_every_pattern(self):
        for module in (addresses, clocks, diff, extract, fetch, hidden, structured, text):
            for name, pattern in vars(module).items():
                if isinstance(pattern, re.Pattern):
                    with self.subTest("%s.%s" % (module.__name__, name)):
                        call = SPECIAL.get(pattern) or (lambda line, p=pattern: p.sub("", line))
                        self.assertLess(slowest(call, 20_000), (0.3,))

    def test_every_reader(self):
        for name, call in READERS.items():
            with self.subTest(name):
                self.assertLess(slowest(call, 20_000), (0.5,))

    # a slow rule may hide in short text
    def test_long_lines(self):
        for name in ("noise", "noise before", "clock", "relative times"):
            with self.subTest(name):
                self.assertLess(slowest(READERS[name], 160_000), (1,))

    def test_a_page_of_counters(self):
        for seed in ("1 views ", "1 day ", "1 hour 1 minute "):
            line = seed * (800_000 // len(seed))
            at = time.thread_time()
            extract.extract("<main><p>%s</p><p>11 Days</p><p>%s</p></main>" % (line, line), BASE)
            self.assertLess(time.thread_time() - at, 3, seed)

    def test_a_page_of_hundred_such_headers(self):
        at = time.thread_time()
        extract.extract("<main><p>Text</p></main>", BASE, link_header=", ".join(["<" * 65_000] * 100))
        extract.extract("<main><p>Text</p></main>", BASE, link_header="<a>;" * 1_600_000)
        self.assertLess(time.thread_time() - at, 1)

    def test_link_header_still_read(self):
        many = ", ".join("</f%d.woff2>; rel=preload; as=font" % i for i in range(150))
        for header, canonical in (
            ('</p>; rel="canonical"', "p"), ("</p>;rel=canonical", "p"), ("<a<b>; rel=next, </q>; title=x; rel='x', </z>", None),
            (many + ', <https://example.com/q>; rel="shortlink canonical"', "q"), ("<", None), ("<>", None), (">", None),
            ("</a>, </p>; rel=canonical", "p"), ("", None),
        ):
            self.assertEqual(extract._header_canonical(header, BASE), BASE + canonical if canonical else "", header[-60:])

    def test_own_patterns_still_match(self):
        for path, pattern, hit in (
            ("/blog/a", "/blog/*", True), ("/blog", "/blog/*", False), ("/a/b/c", "/a/*/c", True), ("/a/b/cd", "/a/*/c", False),
            ("/x?page=2", "*page=*", True), ("/aba", "/ab*ba", False), ("/abba", "/ab*ba", True), ("/a/b/a/c", "*a*c*", True),
            ("/tag/x", "*tag*tag*", False), ("/a", "*", True),
        ):
            self.assertIs(url_matches_pattern(BASE.rstrip("/") + path, pattern), hit, (path, pattern))
