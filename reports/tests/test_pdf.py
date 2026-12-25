import unicodedata
from datetime import timedelta
from io import BytesIO
from unittest import mock

from django.test import Client, SimpleTestCase
from django.utils import timezone
from reportlab.pdfgen.canvas import Canvas

from aisearch.tests import world
from reports import content, design, files, glyphs, pdf
from reports import words as W
from reports.pdf import BOTTOM, EDGE, ROOM, Card, _pack
from tracker.models import GoogleUpdate, GscPageDay, GscSiteDay, Note, ShareLink
from tracker.share import options
from tracker.sources import offline
from tracker.tests.test_share import END

from .base import SHOP, TEA, Base

NAMES = {
    "hindi": "स्टाम्प शुल्क क्यालकुलेटर", "arabic": "حاسبة رسوم الدمغة 2026 في لندن", "hebrew": "מחשבון מס 3% בלונדון",
    "japanese": "印紙税計算機 オンライン", "korean": "인지세 계산기", "thai": "เครื่องคำนวณ", "bengali": "ক্যালকুলেটর",
    "tamil": "முத்திரை வரி", "russian": "гербовый сбор", "greek": "χαρτόσημο", "polish": "Łódź żółć", "euro": "€ £ → ↑ −",
    "telugu": "స్టాంప్ డ్యూటీ కాలిక్యులేటర్ 2026", "gujarati": "સ્ટેમ્પ ડ્યુટી કેલ્ક્યુલેટર ૨૦૨૬",
    "punjabi": "ਸਟੈਂਪ ਡਿਊਟੀ ਕੈਲਕੁਲੇਟਰ ਪ੍ਰਾਪਰਟੀ", "malayalam": "സ്റ്റാമ്പ് ഡ്യൂട്ടി കാൽക്കുലേറ്റർ",
    "kannada": "ಸ್ಟ್ಯಾಂಪ್ ಡ್ಯೂಟಿ ಕ್ಯಾಲ್ಕುಲೇಟರ್", "sinhala": "මුද්දර ගාස්තු ගණකය ශ්‍රී ලංකා පොටෝ නැද්ද",
    "odia": "ଷ୍ଟାମ୍ପ ଡ୍ୟୁଟି କାଲକୁଲେଟର", "georgian": "საბეჭდო გადასახადის კალკულატორი",
    "armenian": "դրոշմանիշային տուրքի հաշվիչ և", "khmer": "ម៉ាស៊ីនគិតលេខពន្ធប្រថាប់ត្រា ខ្មែរ",
    "burmese": "တံဆိပ်ခေါင်းခွန် ဂဏန်းတွက်စက် မြန်မာ", "amharic": "የቴምብር ቀረጥ ማስያ 2026",
    "lao": "ເຄື່ອງຄິດໄລ່ອາກອນສະແຕມ", "dhivehi": "ސްޓޭންޕް ޑިއުޓީ 2026", "tibetan": "བོད་སྐད་ རྩིས་ཆས་ བརྒྱུད་",
}


class Words:
    # every word drawn, by page
    def __init__(self):
        self.pages, self.real = [[]], glyphs.Line.draw

    def __enter__(self):
        me = self

        def draw(line, canvas, x, y):
            number = canvas.getPageNumber()
            while len(me.pages) < number:
                me.pages.append([])
            me.pages[number - 1].append("".join(run[3] for run in line.runs))
            return me.real(line, canvas, x, y)

        self.patch = mock.patch.object(glyphs.Line, "draw", draw)
        self.patch.start()
        return self

    def __exit__(self, *args):
        self.patch.stop()

    @property
    def all(self):
        return [w for page in self.pages for w in page]


class PdfTests(Base):
    def get(self, root, path="report.pdf", client=None, status=200):
        with Words() as words:
            r = (client or self.anon).get(root + path)
        self.assertEqual(r.status_code, status, r.content[:300])
        self.words = words
        return r

    def test_the_page_as_a_file(self):
        root = self.share()
        r = self.get(root)
        self.assertEqual((r["Content-Type"], r.content[:5]), ("application/pdf", b"%PDF-"))
        self.assertRegex(r["Content-Disposition"], rf'^attachment; filename="{SHOP}-\d{{4}}-\d\d-\d\d-to-[\d-]+\.pdf"$')
        self.assertEqual(r["Referrer-Policy"], "no-referrer")
        page = self.anon.get(f"{root}api/s/{SHOP}/queries/?limit=10&sm=clicks").json()
        for row in page["rows"]:
            self.assertIn(row["label"], self.words.all)
        self.assertIn(f"Page 1 of {len(self.words.pages)}", self.words.pages[0])
        for word in ("Clicks", "Impressions", "CTR", "Position", "Queries", "Pages", "Rank by Data"):
            self.assertIn(word, self.words.all)

    def test_only_the_cards_and_dates_of_the_link(self):
        root = self.share(params=options.join("range=28d&cmp=off", options.Options(("queries",), False, True)))
        r = self.get(root, "report.pdf?range=7d&cmp=prev&f=page:contains:zzz")
        fixed = r["Content-Disposition"]
        self.assertIn("Queries", self.words.all)
        for word in ("Pages", "Countries", "Devices", "Topics"):
            self.assertNotIn(word, self.words.all)
        self.assertFalse([w for w in self.words.all if "compared" in w])
        self.assertEqual(self.get(root)["Content-Disposition"], fixed)
        free = self.share(params=options.join("range=28d&cmp=off", options.Options(("queries",), False, False)))
        self.assertNotEqual(self.get(free, "report.pdf?range=7d")["Content-Disposition"], fixed)

    def test_no_data_and_bad_dates_are_said(self):
        root = self.share()
        self.get(root, "report.pdf?range=custom&start=2019-01-01&end=2019-01-20")
        self.assertIn("No data in these dates", self.words.all)
        self.assertContains(self.get(root, "report.pdf?f=query:regex:(", status=400), "No report", status_code=400)
        far = "report.pdf?range=28d&cmp=custom&cstart=9999-12-31&cend=9999-12-31"
        self.assertContains(self.get(root, far, status=400), "No report", status_code=400)

    def test_five_files_a_minute(self):
        root = self.share()
        with mock.patch("accounts.ratelimit.timezone.now", return_value=timezone.now()):
            for kind in ("pdf", "xlsx", "pdf", "xlsx", "pdf"):
                self.assertEqual(self.anon.get(f"{root}report.{kind}").status_code, 200)
            r = self.anon.get(f"{root}report.pdf")
            self.assertContains(r, "5 files a minute", status_code=429)
            self.assertEqual(r["Retry-After"], "60")
            self.assertIn("private", r["Cache-Control"])
            self.assertEqual(self.anon.get(root).status_code, 200)
            other = Client(REMOTE_ADDR="203.0.113.9")
            self.assertEqual(other.get(f"{root}report.pdf").status_code, 200)

    def test_one_file_at_a_time(self):
        root = self.share()
        with files.making, mock.patch.object(files, "PATIENCE", 0):
            self.assertContains(self.anon.get(f"{root}report.xlsx"), "being made", status_code=503)
        with mock.patch("reports.files.make", side_effect=ValueError), self.assertLogs("reports.files"):
            self.assertEqual(self.anon.get(f"{root}report.xlsx").status_code, 500)
        self.assertEqual(self.anon.get(f"{root}report.xlsx").status_code, 200)

    def test_a_failure_says_so_and_hides_the_reason(self):
        root = self.share()
        with mock.patch("reports.pdf.make", side_effect=RuntimeError("secret path")), self.assertLogs("reports.files"):
            r = self.get(root, status=500)
        self.assertContains(r, "Try again in a minute", status_code=500)
        self.assertNotIn(b"secret path", r.content)

    def test_the_button_is_on_the_page(self):
        root = self.share()
        self.assertContains(self.anon.get(root), f'href="{root}report.pdf"')

    def test_filters_of_the_client_are_named(self):
        self.get(self.share(params="range=28d&f=page:contains:calculators"), "report.pdf?f=query:contains:trail")
        said = next(w for w in self.words.all if w.startswith("Showing "))
        self.assertTrue("calculators" in said and "trail" in said, said)
        self.assertTrue(all(any("filtered" in w for w in page) for page in self.words.pages[1:]))

    def test_why_numbers_are_missing(self):
        root = self.share()
        self.get(root, "report.pdf?f=country:equals:gbr&f=query:contains:trail")
        self.assertIn(offline.SHARED, " ".join(self.words.all))

    def test_lists_follow_the_chosen_number(self):
        root = self.share()
        for asked, first in (("impressions", "Impressions"), ("position", "Position"), ("ctr", "CTR")):
            self.get(root, f"report.pdf?m={asked}")
            page = self.anon.get(f"{root}api/s/{SHOP}/queries/?limit=10&sm={asked}").json()
            names = [row["label"] for row in page["rows"]]
            self.assertEqual([w for w in self.words.all if w in names][:len(names)], names)
            words = self.words.all
            self.assertEqual(words[words.index("Queries") + 1:][:4][-1], first)

    def test_notes_only_when_the_link_shows_them(self):
        Note.objects.create(site=self.shop, date=END - timedelta(days=5), title="Moved the menu")
        GoogleUpdate.objects.create(external_id="a", name="Big core update", start=END - timedelta(days=9))
        GoogleUpdate.objects.create(external_id="b", name="Over long ago", start=END - timedelta(days=90),
                                    end=END - timedelta(days=80))
        for notes in (True, False):
            self.get(self.share(params=options.join("range=28d", options.Options(("queries",), notes, False))))
            self.assertEqual("Moved the menu" in self.words.all, notes)
            self.assertIn("Big core update", self.words.all)
            self.assertNotIn("Over long ago", self.words.all)

    def test_parts_of_one_page_stay_apart(self):
        for n, part in enumerate(("#first", "#second", "?a=1")):
            GscPageDay.objects.create(site=self.shop, date=END, page=f"https://{SHOP}/guide{part}", clicks=900 + n,
                                      impressions=2000, position=3)
        self.get(self.share())
        for part in ("#first", "#second", "?a=1"):
            self.assertIn(f"/guide{part}", self.words.all)

    def test_missing_history_is_said(self):
        # 60 days are stored
        self.get(self.share(params="range=3m&cmp=prev"))
        self.assertIn("no earlier data", self.words.all)
        self.assertTrue(any(w.startswith("Data starts on") for w in self.words.all))
        self.assertFalse([w for w in self.words.all if "compared with" in w or w == "New queries"])

    def test_a_fall_to_nothing_is_shown(self):
        GscSiteDay.objects.filter(site=self.shop, date__gt=END - timedelta(days=7)).update(clicks=0, impressions=0)
        start, end = END - timedelta(days=6), END
        self.get(self.share(), f"report.pdf?range=custom&start={start}&end={end}&cmp=prev")
        self.assertNotIn("No data in these dates", self.words.all)
        self.assertIn(f"{W.MINUS}100%", self.words.all)

    def test_who_can_open_it(self):
        root = self.share()
        for path in (f"s/{SHOP}/report.pdf", f"s/{TEA}/report.pdf", "report.exe", "report.csv"):
            self.assertEqual(self.anon.get(root + path).status_code, 404, path)
        self.assertEqual(self.anon.get("/share/not-a-token-at-all-000000/report.pdf").status_code, 404)
        self.assertEqual(self.anon.post(f"{root}report.pdf").status_code, 405)
        self.assertEqual(self.anon.get(f"{root}report.pdf")["Cache-Control"], "private, no-store")
        self.send("post", f"/api/s/{SHOP}/share-link/preview/", {"params": "range=28d"})
        mine = f"/share/preview-{self.shop.pk}/report.pdf"
        for client in (self.anon, self.sams):
            self.assertEqual(client.get(mine).status_code, 404)
        self.pat.is_active = False
        self.pat.save()
        self.assertEqual(self.anon.get(f"{root}report.pdf").status_code, 404)

    def test_every_script_has_letters(self):
        link = ShareLink(site=self.shop, params="range=28d", created_by=self.pat, prefix="t")
        report = content.build(link)
        rows = [{"label": n, "cur": {"clicks": 5, "impressions": 9, "ctr": .5, "position": 2}, "prev": None}
                for n in NAMES.values()]
        report.parts = [content.Part("queries", "Queries", True, rows=rows, total=len(rows))]
        self.assertTrue(pdf.make(report, design.PLAIN).startswith(b"%PDF"))
        for kind, name in NAMES.items():
            runs = glyphs.Line(name, glyphs.TEXT, 9).runs
            self.assertNotIn(glyphs.GONE, "".join(r[3] for r in runs), kind)
            self.assertTrue(runs and all(r[2] > 0 for r in runs), kind)
        # right to left, numbers stay whole
        self.assertEqual([r[3] for r in glyphs.Line("מס 2026", glyphs.TEXT, 9).runs][0], "2026")

    def test_a_cut_never_leaves_a_joining_sign(self):
        for name in ("khmer", "burmese", "sinhala", "hindi", "malayalam"):
            for room in range(20, 90, 3):
                text = NAMES[name] * 3
                head = "".join(r[3] for r in glyphs.fit(text, glyphs.TEXT, 9, room).runs).split("\u2026")[0]
                self.assertTrue(text.startswith(head))
                if head and unicodedata.combining(head[-1]) == 9:
                    self.assertFalse(text[len(head)].isalpha(), (name, room))

    def test_long_words_are_cut_to_fit(self):
        for text in ("a" * 400, NAMES["hindi"] * 20, NAMES["arabic"] * 20, "/a-very-long-page/" * 9 + "the-end"):
            for middle in (True, False):
                self.assertLessEqual(glyphs.fit(text, glyphs.TEXT, 9, 150, middle).width, 150)
        self.assertTrue(glyphs.fit("/calculators/" + "x" * 80 + "/for-limited-edition", glyphs.TEXT, 9, 200, True)
                        .runs[0][3].endswith("limited-edition"))


class AiTests(Base):
    def setUp(self):
        super().setUp()
        world.ai(self.shop)

    def words_of(self, params):
        with Words() as words:
            r = self.anon.get(self.share(params=params) + "report.pdf")
        self.assertEqual(r.status_code, 200)
        return words.all, r

    def test_ai_answers_have_countries_and_no_position(self):
        words, r = self.words_of("type=ai&range=28d&cmp=off&m=position")
        for word in ("Clicks", "Impressions", "CTR", "Pages", "Countries", "Devices", "United Kingdom", "Mobile"):
            self.assertIn(word, words)
        for word in ("Position", "Queries", "Branded and other", "Tracked keywords"):
            self.assertNotIn(word, words)
        self.assertTrue(any(w.startswith("Google AI answers, ") for w in words))
        self.assertIn(f"{SHOP}-ai-answers-", r["Content-Disposition"])

    def test_discover_has_no_countries(self):
        words, _ = self.words_of("type=discover&range=28d")
        self.assertTrue(any(w.startswith("Google Discover, ") for w in words))
        self.assertIn("No data in these dates", words)
        for word in ("Position", "Countries", "Devices"):
            self.assertNotIn(word, words)


class Pen(pdf.Sheet):
    # keeps what was drawn
    def __init__(self):
        super().__init__(Canvas(BytesIO()), design.PLAIN)
        self.said, self.lines = [], []

    def text(self, x, y, text, *args, **extra):
        self.said.append((x, y, text))
        return super().text(x, y, text, *args, **extra)

    def path(self, points, color, *args, **extra):
        self.lines.append((color, points))
        super().path(points, color, *args, **extra)


def _chart(days=28, partial=False, **series):
    buckets = [{"start": f"2026-11-{n + 1:02d}", "end": f"2026-11-{n + 1:02d}"} for n in range(days)]
    buckets[-1]["partial"] = partial
    return {"buckets": buckets, "series": {"cur": series}}


class ChartTests(SimpleTestCase):
    def draw(self, chart, metrics, marks=()):
        pen = Pen()
        pdf.plot(pen, 0, 0, 500, 164, chart, metrics, False, marks)
        return pen

    def test_each_line_reads_right_on_its_own_axis(self):
        values = {"clicks": [n * 10 for n in range(28)], "position": [30 - n for n in range(28)]}
        for metrics in (("clicks", "position"), ("position", "clicks")):
            pen = self.draw(_chart(**values), metrics)
            for metric, side in zip(metrics, (28, 472)):
                axis = [(y - 2.6, float(text)) for x, y, text in pen.said if x == side]
                self.assertEqual(len(axis), 5)
                (y1, v1), (y2, v2) = min(axis), max(axis)
                self.assertEqual(v1 < v2, metric == "position")
                points = next(p for color, p in pen.lines if color == pen.color(metric))
                for (_, y), real in zip(points, values[metric]):
                    self.assertAlmostEqual(v1 + (y - y1) / (y2 - y1) * (v2 - v1), real, 3)

    def test_an_unfinished_end_is_a_line_of_its_own(self):
        values = list(range(10, 38))
        self.assertEqual([len(p) for _, p in self.draw(_chart(clicks=values), ("clicks",)).lines], [28])
        self.assertEqual([len(p) for _, p in self.draw(_chart(partial=True, clicks=values), ("clicks",)).lines], [27, 2])

    def test_close_marks_share_a_pin(self):
        self.assertEqual([said for _, said in pdf._pins([(1, 10), (2, 40), (3, 44), (4, 80), (5, 88), (6, 96)])],
                         ["1", "2, 3", "4 to 6"])

    def test_one_day_and_gaps_draw(self):
        for days, values in ((1, [5]), (2, [None, 5]), (28, [None] * 14 + [5] * 13 + [None])):
            self.draw(_chart(days, clicks=values, position=values), ("clicks", "position"), [("2026-11-01", "a")])


class WordTests(SimpleTestCase):
    def test_halves_go_up_as_on_the_page(self):
        self.assertEqual((W.num(.5), W.num(2.5), W.num(1234.5)), ("1", "3", "1,235"))
        self.assertEqual((W.pct(.6625), W.short(100500), W.short(1155000)), ("66.3%", "101K", "1.16M"))
        self.assertEqual(W.delta("clicks", 7, 8), (f"{W.MINUS}13%", -1))
        self.assertEqual(W.delta("clicks", 13, 8), ("+63%", 1))
        self.assertEqual(W.delta("clicks", 2, .5), ("was 1", 0))

    def test_the_home_page_has_its_name(self):
        self.assertEqual(content.label({"url": "https://shop.example/"}), "Home page")
        self.assertEqual(content.label({"url": "https://shop.example/tea/"}), "/tea/")

    def test_a_space_between_two_directions_stays(self):
        runs = [r[3] for r in glyphs.Line("trail \u05de\u05e1 london", glyphs.TEXT, 9).runs]
        self.assertEqual("".join(runs), "trail \u05e1\u05de london")


class PageTests(SimpleTestCase):
    def test_cards_are_never_cut(self):
        cards = [Card(h, None, half) for h, half in ((214, False), (248, False), (248, False), (110, True), (90, True),
                                                     (184, True), (184, True), (248, True), (248, False), (700, False))]
        pages = _pack(cards, 156)
        placed = [p for page in pages for p in page]
        self.assertEqual({id(p[0]) for p in placed}, {id(c) for c in cards})
        self.assertEqual(len(placed), len(cards))
        for page in pages:
            floor = 0
            for card, x, y, w, h in page:
                self.assertGreaterEqual(h, card.height)
                self.assertLessEqual(y + h, BOTTOM)
                self.assertTrue(EDGE <= x and x + w <= EDGE + ROOM + .1)
                if x == EDGE:
                    self.assertGreaterEqual(y, floor)
                    floor = y + h
        self.assertTrue(all(pages))

    def test_the_odd_card_leaves_even_pairs(self):
        halves = [(name, Card(h, None, True)) for name, h in (("sections", 86), ("countries", 237), ("devices", 103))]
        self.assertEqual(pdf._alone(halves), "countries")
        self.assertIsNone(pdf._alone(halves[:2]))
