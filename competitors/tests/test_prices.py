import json
import re
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

from competitors.diff import compare
from competitors.extract import extract
from competitors.models import MonitoredPage, Snapshot
from competitors.review import build_fields
from competitors.severity import severity
from competitors.text import is_noise_line

from .helpers import html
from .test_trouble import Days

URL = "https://example.com/p"
OLDER = json.loads((Path(__file__).parent / "older_snapshots.json").read_text())
MARKUPS = {
    "shop": '<p class="price"><span class="amount"><bdi><span>&pound;</span>{}.00</bdi></span></p>',
    "shop, one tag": '<p class="price"><span class="amount"><bdi>&pound;{}.00</bdi></span></p>',
    "shop sale": '<p class="price"><del><bdi>&pound;400.00</bdi></del> <ins><bdi>&pound;{}.00</bdi></ins></p>',
    "own div": '<div class="price">${}</div>',
    "own span": "<div>Shoe</div><span>${}</span>",
    "definition": "<dl><dt>Price</dt><dd>${}</dd></dl>",
    "layout cell": "<table><tr><td><p>Shoe</p></td><td><p>${}</p></td></tr></table>",
    "row": "<table><tr><td>Shoe</td><td>${}</td></tr></table>",
    "rupee": "<p>\u20b9{}</p>",
    "list": "<ul><li>${}</li></ul>",
    "euro after": "<p>{} \u20ac</p>",
    "sign in its own block": '<div class="p"><div>$</div><div>{}</div><div>/mo</div></div>',
    "code in its own block": '<div class="p"><div>{}</div><div>USD</div></div>',
    "wrapped source": "<p>The pass costs\n${}\nfor a whole year of access.</p>",
    "wrapped number": "<p>The pass has\n{}\nseats.</p>",
    "strong": "<p>Now only\n<strong>${}</strong>\n</p>",
    "range": "<p>${} - $400</p>",
    "percent": "<p>{}%</p>",
    "years": "<p>{} years</p>",
    "hours": "<dl><dt>Answer in</dt><dd>{} hours</dd></dl>",
    "phone": "<p>020 7946 0{}</p>",
    "phone with code": "<p>+999 5550 123{}</p>",
    "phone in brackets": "<p>(555) 123-4{}</p>",
}
CONTENT = [
    "£99.99", "45%", "$29", "₹299", "29 €", "$10 - $20", "10 years", "30 days", "24 hours", "2 Stunden", "3 ore", "-5%",
    "+44 20 7946 0958", "(555) 123-4567", "555.123.4567", "5550123567", "01 23 45 67 89", "123 456 789", "0800 111 222",
]
NOISE = [
    "1,234", "(123)", "1 234 567", "1.234.567", "4.8", "7", "2020 - 2026", "2026 01 05", "1 2 3 4 5 6 7 8 9 10",
    "10 11 12 13 14", "5 min", "3h", "10 min ago", "2 days ago", "Updated: 2026-01-05T01:00:00Z", "2026-01-05T01:00:00Z",
    "Last updated 2026-01-05T01:00:00.123+05:30", "1,234 views", "Views: 1,234", "1.2K views", "Viewed 1,234 times",
    "Page views 1234", "1,234 visitors online now", "12 people are viewing this page right now", "1.234 Aufrufe", "987 vues",
]


def read(main):
    return extract(html(body="<main><h1>T</h1><p>Some words here.</p>%s</main>" % main), URL)


def older(version):
    row = dict(OLDER["2" if version < 3 else "3"], version=version, redirect_to="")
    if version == 1:
        row.update(robots="", hreflang=[], schema=[], social=[], images=[], links=[])
    return row


def boxes(*values, tag="div"):
    return "".join("<%s>%s</%s>" % (tag, v, tag) for v in values)


class CountdownTests(SimpleTestCase):
    def quiet(self, a, b):
        self.assertEqual(compare(read(a), read(b))[0], {}, a)

    def test_a_countdown_is_no_edit(self):
        for tag in ("div", "li", "h3"):
            for a, b in ((("11 Days", "5 Hours", "32 Minutes"), ("10 Days", "4 Hours", "1 Minute")),
                         (("5 Hours", "32 Minutes", "10 Seconds"), ("4 Hours", "1 Minute", "9 Seconds")),
                         (("Offer ends in", "11 Days", "5 Hours"), ("Offer ends in", "10 Days", "4 Hours")),
                         (("2 Weeks", "3 Days", "5 Hrs"), ("2 Weeks", "2 Days", "9 Hrs")), (("11 Tage", "5 Stunden", "3 Minuten"), ("10 Tage", "1 Stunde", "9 Minuten")),
                         (("11 Days", "5 Hrs", "32 Min", "10 Sec"), ("10 Days", "23 Hrs", "1 Min", "59 Sec")),
                         (("9 jours", "5 heures", "3 min"), ("8 jours", "4 heures", "9 min")), (("Offer ends in", "11 Days"), ("Offer ends in", "10 Days")),
                         (("11 Days 5 Hours 32 Minutes",), ("10 Days 1 Hour 3 Minutes",)), (("Ends in:", "5 Hours"), ("Ends in:", "3 Hours"))):
                self.quiet(boxes(*a, tag=tag), boxes(*b, tag=tag))
        self.quiet("<table><tr><td>11 Days</td><td>5 Hours</td><td>3 Min</td></tr></table>",
                   "<table><tr><td>10 Days</td><td>4 Hours</td><td>9 Min</td></tr></table>")

    def test_terms_are_edits(self):
        for a, b in ((("10 years",), ("12 years",)), (("30 days",), ("14 days",)), (("Delivery", "24 hours"), ("Delivery", "48 hours")),
                     (("1 year", "6 months"), ("1 year", "3 months")), (("30 days", "60 days"), ("30 days", "90 days")),
                     (("30 days", "24 hours"), ("30 days", "48 hours")), (("5 days", "4 hours"), ("6 days", "4 hours")),
                     (("1 hour", "20 minutes"), ("1 hour", "35 minutes")), (("2 days 5 hours",), ("3 days 5 hours",)),
                     (("Prep", "1 hour", "Cook", "10 minutes"), ("Prep", "2 hours", "Cook", "10 minutes")), (("5%",), ("6%",)),
                     (("City tour", "2 hours 30 minutes"), ("City tour", "3 hours 15 minutes")),
                     (("Rate", "5%", "10 years"), ("Rate", "4.5%", "10 years")), (("We answer in 3 hours",), ("We answer in 5 hours",)),
                     (("Pay $20 for 11 days and 5 hours",), ("Pay $25 for 11 days and 5 hours",))):
            self.assertEqual(compare(read(boxes(*a)), read(boxes(*b)))[0], {"main_text": [-1, 1]}, a)


class PriceTests(SimpleTestCase):
    def test_every_markup(self):
        for name, markup in MARKUPS.items():
            with self.subTest(name):
                a, b = (read(markup.replace("{}", n)) for n in ("299", "149"))
                stats, rows, _ = compare(a, b)
                self.assertEqual(stats, {"main_text": [-1, 1]})
                lines = {r[0]: r[3] for r in rows["main_text"] if r[0] in "-+"}
                self.assertTrue("299" in lines["-"] and "149" in lines["+"], lines)

    def test_content_and_noise(self):
        for line in CONTENT:
            self.assertFalse(is_noise_line(line), line)
        for line in NOISE:
            self.assertTrue(is_noise_line(line), line)

    def test_counters_and_stamps_inside_a_line(self):
        a = "<p>By Jane <span>{} views</span> on 5 June</p><table><tr><td>Views</td><td>{}</td></tr></table><p>Read {}</p>"
        one = read(a.format("1,234", "1,234", "2026-01-05T01:00:00Z"))
        self.assertEqual(compare(one, read(a.format("1,305", "1,305", "2026-01-06T01:00:02Z")))[0], {})
        self.assertNotEqual(compare(one, read(a.format("1,234", "1,234", "2026-01-05T01:00:00Z").replace("Jane", "Ann")))[0], {})
        self.assertNotEqual(compare(read("<p>4 views of the sea</p>"), read("<p>5 views of the sea</p>"))[0], {})

    def test_a_price_cut_is_said_whole(self):
        main = read("<p>The pass\ncosts\n$299 a\nyear.</p>").main_text.split("\n")
        self.assertEqual(main[-1], "The pass costs $299 a year.")
        self.assertEqual(read("<pre>one\n$5</pre>").main_text.split("\n")[-2:], ["one", "$5"])

    # one long line of cards
    def test_a_change_far_into_a_line(self):
        cards = " ".join("<a href='/%d'>Card %d</a>" % (i, i) for i in range(400))
        rows = compare(read(cards), read(cards.replace("Card 390<", "New 390<")))[1]["main_text"]
        shown = {r[0]: r[3] for r in rows if r[0] in "-+"}
        self.assertIn("Card 390", shown["-"])
        self.assertIn("New 390", shown["+"])
        self.assertLess(max(map(len, shown.values())), 1100)


class MinifiedTests(SimpleTestCase):
    def test_same_words(self):
        a = OLDER["html"].replace("<pre>one\ntwo</pre>", "")
        spaces = re.sub(r"\s+", " ", a)
        for name, b in (("spaces", spaces), ("between tags", re.sub(r"> <", "><", spaces)),
                        ("closing tags", re.sub(r"</(?:li|p|dd|dt)>", "", re.sub(r"> <", "><", spaces)))):
            with self.subTest(name):
                self.assertEqual(compare(extract(a, URL), extract(b, URL)), ({}, {}, ""))


class UpgradeTests(Days):
    def test_every_older_version_is_quiet(self):
        for version in (1, 2, 3):
            with self.subTest(version):
                before = SimpleNamespace(**older(version))
                self.assertEqual(compare(before, extract(OLDER["html"], URL)), ({}, {}, ""))
                edited = extract(OLDER["html"].replace("<li>First</li>", "<li>Second</li>"), URL)
                stats, rows, _ = compare(before, edited)
                self.assertEqual(stats, {"main_text": [-1, 1]})
                self.assertEqual([r[3] for r in rows["main_text"] if r[0] in "-+"], ["First", "Second"])
                self.assertEqual(severity("updated", stats, {}, before, edited, URL), "minor")

    def test_the_first_check_after_the_upgrade(self):
        self.fake.pages = {"/p%d" % v: OLDER["html"] for v in (1, 2, 3)}
        self.day()
        for version in (1, 2, 3):
            row = {k: v for k, v in older(version).items() if k != "redirect_to"}
            page = MonitoredPage.objects.get(url=self.fake.url("/p%d" % version))
            Snapshot.objects.filter(page=page).update(**{**row, "content_hash": "old"})
        for _ in range(2):
            self.assertEqual(self.kinds(self.day()), [])
        self.assertEqual(set(Snapshot.objects.filter(page__is_file=False).values_list("version", flat=True)), {4})
        for path in self.fake.pages:
            self.fake.pages[path] = OLDER["html"].replace("$299", "$199")
        run = self.day()
        self.assertEqual({(c.kind, c.field_stats["main_text"][1]) for c in run.changes.all()}, {("updated", 1)})

    def test_no_whole_page_across_two_rules(self):
        self.fake.pages = {"/a": OLDER["html"]}
        self.day()
        Snapshot.objects.filter(page__is_file=False).update(
            **{k: v for k, v in older(3).items() if k != "redirect_to"})
        self.fake.pages["/a"] = OLDER["html"].replace("<li>First</li>", "<li>Second</li>")
        change = self.only(self.day())
        self.assertFalse([f for f in build_fields(change) if f["name"] == "main_text"][0]["can_full"])
        self.fake.pages["/a"] = OLDER["html"]
        self.assertTrue([f for f in build_fields(self.only(self.day())) if f["name"] == "main_text"][0]["can_full"])
