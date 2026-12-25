import re
from datetime import timedelta

from reports.letters import Letter
from tracker.models import GscTypeSiteDay
from tracker.share import links
from tracker.tests.test_share import END

from . import test_pdf
from .base import SHOP, TEA, Base, picture
from .test_portals import SECRET
from .test_sheets import Read


class OwnPdfTests(Base):
    get = test_pdf.PdfTests.get

    def test_own_design_and_not_our_name(self):
        self.design(logo=self.as_logo(picture()))
        r = self.get(self.share())
        self.assertNotIn("Rank by Data", " ".join(self.words.all))
        for word in (b"Rank by Data", b"rankbydata"):
            self.assertNotIn(word.lower(), re.sub(rb"stream.*?endstream", b"", r.content, flags=re.S).lower())
        self.assertIn(b"/Author (Northway)", r.content)
        self.assertIn(b"/Subtype /Image", r.content)
        for page in self.words.pages:
            self.assertTrue({"Northway", "hello@northway.example"} <= set(page))

    def test_portal_files_need_the_password(self):
        data = {"name": "Acme", "sites": [SHOP], "params": "range=28d", "password": SECRET,
                "options": {"show": ["queries"], "notes": False, "fixed": False}}
        url = self.send("post", f"/api/s/{SHOP}/portals/", data).json()["url"]
        root = re.search(r"/share/.+/$", url)[0]
        closed = self.anon.get(f"{root}s/{SHOP}/report.pdf")
        self.assertEqual(closed.status_code, 401)
        self.assertNotIn(b"%PDF", closed.content)
        self.assertContains(closed, f'value="{root}s/{SHOP}/"', status_code=401)
        # a site outside answers the same
        for domain in (TEA, "none.example"):
            other = self.anon.get(f"{root}s/{domain}/report.pdf")
            self.assertEqual(other.status_code, 401)
            self.assertEqual(other.content.decode().replace(domain, SHOP), closed.content.decode())
        self.anon.post(root, {"password": SECRET})
        self.assertEqual(self.anon.get(f"{root}s/{SHOP}/report.pdf")["Cache-Control"], "private, no-store")
        self.assertEqual(self.anon.get(f"{root}report.pdf").status_code, 404)
        self.assertEqual(self.anon.get(f"{root}s/{TEA}/report.pdf").status_code, 404)


class OtherSearchTests(Base):
    def setUp(self):
        super().setUp()
        GscTypeSiteDay.objects.bulk_create(
            GscTypeSiteDay(site=self.shop, date=END - timedelta(days=n), search_type="discover", clicks=5, impressions=90)
            for n in range(60))

    def test_excel_has_no_position(self):
        r = self.anon.get(self.share(params="type=discover&range=28d&cmp=prev") + "report.xlsx")
        self.assertEqual(r.status_code, 200)
        said = [row["A"][0] for row in Read(r.content).rows("Summary") if "A" in row]
        self.assertIn("Impressions", said)
        self.assertNotIn("Position", said)

    def test_excel_for_ai_answers(self):
        GscTypeSiteDay.objects.bulk_create(
            GscTypeSiteDay(site=self.shop, date=END - timedelta(days=n), search_type="ai", clicks=3, impressions=40)
            for n in range(60))
        r = self.anon.get(self.share(params="type=ai&range=28d&cmp=prev") + "report.xlsx")
        self.assertEqual(r.status_code, 200)
        book = Read(r.content)
        said = [row["A"][0] for row in book.rows("Summary") if "A" in row]
        self.assertIn("Impressions", said)
        self.assertNotIn("Position", said)
        for name in ("Countries", "Devices"):
            self.assertNotIn(name, book.names)

    def test_the_email_has_no_position(self):
        link = links.create(self.shop, self.pat, "type=discover&range=28d")[0]
        self.assertEqual([n["label"] for n in Letter(link)._numbers()], ["Clicks", "Impressions", "CTR"])

    def test_web_search_keeps_it(self):
        link = links.create(self.shop, self.pat, "range=28d")[0]
        self.assertIn("Position", [n["label"] for n in Letter(link)._numbers()])
