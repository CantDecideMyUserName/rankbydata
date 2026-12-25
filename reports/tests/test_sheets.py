import base64
import csv
import io
import json
import re
import shutil
import subprocess
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree

from django.conf import settings

from reports import sheets
from tracker.api import views
from tracker.models import GscQueryDay
from tracker.share import options
from tracker.tests.test_share import END

from .base import SHOP, TEA, Base, picture
from .test_portals import SECRET

TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
RUNS = ("=1+1", '=HYPERLINK("https://bad.example","x")', "+44 20", "-2+3", "@SUM(A1)", "\t=1", "\r=1",
        "＝1+1", "＋a", "－1+1", "＠a")
BUILT_IN = {"3": "#,##0", "4": "#,##0.00", "10": "0.00%"}
N = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


class Read:
    def __init__(self, data):
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        assert self.zip.testzip() is None
        self.names = [s.get("name") for s in self.xml("xl/workbook.xml").iterfind(".//m:sheet", N)]
        styles = self.xml("xl/styles.xml")
        codes = {**BUILT_IN, **{f.get("numFmtId"): f.get("formatCode").replace("\\", "")
                                for f in styles.iterfind(".//m:numFmt", N)}}
        self.styles = [(codes.get(x.get("numFmtId"), x.get("numFmtId")), x.get("quotePrefix") == "1")
                       for x in styles.find("m:cellXfs", N)]

    def xml(self, name):
        return ElementTree.fromstring(self.zip.read(name))

    def sheet(self, name):
        return self.xml(f"xl/worksheets/sheet{self.names.index(name) + 1}.xml")

    def rows(self, name):
        # (value, format, always text)
        out = []
        for row in self.sheet(name).iterfind(".//m:row", N):
            line = {}
            for c in row:
                text = c.get("t") == "inlineStr"
                value = "".join(c.itertext()) if text else float(c.find("m:v", N).text)
                code, quoted = self.styles[int(c.get("s", 0))]
                line[re.sub(r"\d", "", c.get("r"))] = (value, "text" if text else code, quoted)
            out.append(line)
        return out

    @property
    def everything(self):
        return b"".join(self.zip.read(n) for n in self.zip.namelist())


def day_of(serial):
    return date(1899, 12, 30) + timedelta(days=serial)


class WorkbookTests(Base):
    def get(self, root, query="", status=200):
        r = self.anon.get(f"{root}report.xlsx{query}")
        self.assertEqual(r.status_code, status, r.content[:300])
        return r

    def test_real_numbers_and_dates(self):
        root = self.share()
        r = self.get(root)
        self.assertEqual(r["Content-Type"], TYPE)
        self.assertRegex(r["Content-Disposition"], rf'^attachment; filename="{SHOP}-[\d-]+-to-[\d-]+\.xlsx"$')
        book = Read(r.content)
        self.assertEqual(book.names[:4], ["Summary", "By day", "Queries", "Pages"])
        for name in book.names[1:]:
            pane = book.sheet(name).find(".//m:pane", N)
            self.assertEqual((pane.get("ySplit"), pane.get("state")), ("1", "frozen"), name)
        rows = book.rows("Queries")
        self.assertEqual([c[0] for c in rows[0].values()][:5], ["Query", "Clicks", "Impressions", "CTR", "Position"])
        table = list(csv.reader(io.StringIO(self.anon.get(
            f"{root}api/s/{SHOP}/export/queries.csv").content.decode())))
        self.assertEqual(len(rows), len(table))
        for got, said in zip(rows[1:], table[1:]):
            self.assertEqual(got["A"][:2], (said[0], "text"))
            self.assertEqual(got["B"][:2], (float(said[1]), "#,##0"))
            self.assertAlmostEqual(got["D"][0], float(said[3].rstrip("%")) / 100)
            self.assertEqual((got["D"][1], got["E"][1]), ("0.00%", "#,##0.0"))
        days = book.rows("By day")[1:]
        self.assertEqual([day_of(d["A"][0]) for d in days], [END - timedelta(days=n) for n in reversed(range(28))])
        self.assertTrue(all(d["A"][1] == "d mmm yyyy" and d["F"][1] == "d mmm yyyy" for d in days))
        chart = self.anon.get(f"{root}api/s/{SHOP}/chart/").json()["totals"]
        clicks = book.rows("Summary")[-4]
        self.assertEqual((clicks["A"][0], clicks["B"][0], clicks["C"][0]),
                         ("Clicks", chart["cur"]["clicks"], chart["prev"]["clicks"]))

    def test_text_never_runs(self):
        GscQueryDay.objects.bulk_create([GscQueryDay(site=self.shop, date=END, query=q, clicks=99 - n, impressions=300,
                                                     position=2.0) for n, q in enumerate(RUNS)]
                                        + [GscQueryDay(site=self.shop, date=END, query="2026", clicks=80,
                                                       impressions=90, position=2.0)])
        root = self.share()
        book = Read(self.get(root).content)
        self.assertNotIn(b"<f>", book.everything)
        self.assertNotIn(b"<hyperlink", book.everything)
        found = {r["A"][0].strip(): r["A"] for r in book.rows("Queries")[1:]}
        for q in RUNS:
            self.assertEqual(found[q.strip()][1:], ("text", True), q)
        self.assertEqual(found["2026"][1:], ("text", False))
        text = self.anon.get(f"{root}api/s/{SHOP}/export/queries.csv").content.decode()
        cells = [r[0] for r in csv.reader(io.StringIO(text, newline=""))]
        for q in RUNS:
            self.assertIn(f"'{q}", cells)
            self.assertNotIn(q, cells)

    def test_own_design_and_chosen_cards_only(self):
        self.design(logo=self.as_logo(picture()))
        root = self.share(params=options.join("range=28d&cmp=off", options.Options(("queries",), False, True)))
        r = self.get(root, "?range=7d&cmp=prev")
        book = Read(r.content)
        self.assertEqual(book.names, ["Summary", "By day", "Queries"])
        self.assertEqual(len(book.rows("By day")), 29)
        self.assertNotIn(b"rank by data", book.everything.lower())
        self.assertIn(b"Northway", book.zip.read("docProps/core.xml"))
        self.assertIn(b"0F766E", book.zip.read("xl/styles.xml"))

    def test_no_data_and_bad_filters(self):
        root = self.share()
        book = Read(self.get(root, "?range=custom&start=2019-01-01&end=2019-01-20").content)
        self.assertEqual(book.names, ["Summary"])
        self.assertIn(b"No data in these dates", book.everything)
        self.get(root, "?f=query:regex:(", status=400)

    def test_who_can_open_it(self):
        root = self.share()
        for path in (f"s/{SHOP}/report.xlsx", f"s/{TEA}/report.xlsx", "report.xls"):
            self.assertEqual(self.anon.get(root + path).status_code, 404, path)
        data = {"name": "Acme", "sites": [SHOP], "params": "range=28d", "password": SECRET, "options": {}}
        url = self.send("post", f"/api/s/{SHOP}/portals/", data).json()["url"]
        root = re.search(r"/share/.+/$", url)[0]
        self.assertEqual(self.anon.get(f"{root}s/{SHOP}/report.xlsx").status_code, 401)
        self.anon.post(root, {"password": SECRET})
        self.assertEqual(self.anon.get(f"{root}s/{SHOP}/report.xlsx")["Content-Type"], TYPE)
        self.assertEqual(self.anon.get(f"{root}s/{TEA}/report.xlsx").status_code, 404)

    def test_names_and_long_text(self):
        book = sheets.Book("A", "#112233", "#FFFFFF")
        for _ in range(3):
            book.table("Pages: a/b [c] " + "x" * 40, ["Name", "N"], [["\x00a\x0b" + "b" * 40000, 1]])
        read = Read(book.bytes())
        self.assertEqual(len({n.lower() for n in read.names}), 3)
        self.assertTrue(all(len(n) <= 31 and not set(n) & set("[]:*?/\\") for n in read.names))
        self.assertEqual(len(read.rows(read.names[0])[1]["A"][0]), 32000)


@unittest.skipUnless(shutil.which("node"), "needs node")
class BrowserSheetTests(unittest.TestCase):
    def make(self, **data):
        here = Path(__file__).with_name("sheet.cjs")
        script = settings.BASE_DIR / "dash/static/dash/pages/sheet.js"
        run = subprocess.run(["node", str(here), str(script), json.dumps(data)], capture_output=True, text=True,
                             timeout=60)
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        return Read(base64.b64decode(run.stdout))

    def test_types(self):
        book = self.make(rows=[["search", "clicks", "ctr", "position", "date", "cost"],
                               ["2026", 1234567, 0.125, 8, "2026-12-24", 1.25], ["b", -3, 1, 7.4, "2024-02-29", 2],
                               ["c"] + [None] * 5])
        rows = book.rows("Data")
        self.assertEqual(rows[1]["A"][:2], ("2026", "text"))
        self.assertEqual([rows[1][c][:2] for c in "BC"], [(1234567, "#,##0"), (.125, "0.00%")])
        self.assertEqual((rows[2]["D"][:2], rows[1]["F"][:2]), ((7.4, "#,##0.0"), (1.25, "#,##0.00")))
        self.assertEqual([day_of(r["E"][0]) for r in rows[1:3]], [date(2026, 12, 24), date(2024, 2, 29)])
        self.assertEqual(list(rows[3]), ["A"])
        self.assertEqual(book.sheet("Data").find(".//m:pane", N).get("state"), "frozen")

    def test_text_never_runs(self):
        # the same signs as the server
        texts = [f"{sign}A1+x" for sign in views.FORMULA] + [*RUNS, 'a <b> & "c"', "plain"]
        book = self.make(rows=[["=head"]] + [[t] for t in texts])
        self.assertNotIn(b"<f>", book.everything)
        for text, row in zip(texts, book.rows("Data")[1:]):
            self.assertEqual(row["A"][1:], ("text", text not in ('a <b> & "c"', "plain")), repr(text))

    def test_from_a_csv_file(self):
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["Page", "CTR", "Position", "Last crawl", "Why"])
        w.writerow([views._cell("Page", "=1+1"), "49.62%", "2.0", "2026-06-21T12:00:00Z", 'two\nlines, "quoted"'])
        rows = self.make(csv=out.getvalue()).rows("Data")
        self.assertEqual([v[0] for v in rows[0].values()], ["Page", "CTR", "Position", "Last crawl (UTC)", "Why"])
        self.assertEqual(rows[1]["A"], ("=1+1", "text", True))
        self.assertEqual((rows[1]["B"][0], rows[1]["C"][:2]), (.4962, (2, "#,##0.0")))
        self.assertEqual((day_of(int(rows[1]["D"][0])), rows[1]["D"][0] % 1), (date(2026, 6, 21), .5))
        self.assertEqual(rows[1]["E"][0], 'two\nlines, "quoted"')


class GuardTests(unittest.TestCase):
    def test_csv_text_never_runs(self):
        for text in RUNS:
            self.assertEqual(views._cell("Query", text), f"'{text}")
        for number in ("-45.3", "-12%", "+5"):
            self.assertEqual(views._cell("Change", number), number)
