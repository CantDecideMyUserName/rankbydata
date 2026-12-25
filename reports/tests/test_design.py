import io
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from PIL import Image, PngImagePlugin

from reports import colors, design, logo
from reports.models import ReportDesign

from .base import SHOP, Base, picture

User = get_user_model()
ONE = f"/api/s/{SHOP}/report-design/"


class ColorTests(SimpleTestCase):
    def test_every_colour_stays_readable(self):
        for t in product(range(0, 256, 51), repeat=3):
            color = "#%02X%02X%02X" % t
            v = colors.shades(color)
            self.assertGreaterEqual(colors.contrast(v["--on"], color), 4.5, color)
            for name in ("--p", "--p700", "--p750", "--p800", "--p900"):
                self.assertGreaterEqual(colors.contrast(v[name], "#FFFFFF"), 4.5, (color, name))
            # words on the bars
            self.assertGreaterEqual(colors.contrast(colors.INK, v["--p2"]), 10, color)

    def test_a_readable_colour_is_kept(self):
        self.assertEqual(colors.shades("#0F766E")["--p"], "#0F766E")
        self.assertNotEqual(colors.shades("#FFD400")["--p"], "#FFD400")

    def test_what_counts_as_a_colour(self):
        self.assertEqual([colors.clean(v) for v in ("abc", " #1d4fd8 ", "1D4FD8")], ["#AABBCC", "#1D4FD8", "#1D4FD8"])
        for bad in ("", None, "red", "#12345", "#1D4FD8;}body{display:none", "url(x)", "#1D4FD80", "#1D4FD8 x"):
            with self.assertRaises(ValueError, msg=bad):
                colors.clean(bad)


class LogoTests(SimpleTestCase):
    def test_always_our_own_png(self):
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", "<script>alert(1)</script>")
        for raw in (picture(pnginfo=info) + b"<script>alert(2)</script>", picture(kind="JPEG", comment=b"<script>"),
                    picture(kind="WEBP")):
            out = logo.clean(raw)
            self.assertTrue(out["logo"].startswith(b"\x89PNG"))
            self.assertNotIn(b"script", out["logo"])
            self.assertEqual((out["logo_w"], out["logo_h"]), (400, 120))

    def test_only_pictures(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        for raw in (b"", svg, b"<html></html>", b"%PDF-1.4", picture(kind="GIF"), picture(kind="TIFF"), picture()[:60]):
            with self.assertRaises(ValueError, msg=raw[:20]):
                logo.clean(raw)

    def test_size(self):
        self.assertEqual([logo.clean(picture((2000, 1000)))[k] for k in ("logo_w", "logo_h")], [480, 240])
        with self.assertRaises(ValueError):
            logo.clean(picture() + b"0" * logo.MOST_BYTES)
        # small file, huge picture
        with self.assertRaises(ValueError):
            logo.clean(picture((9000, 9000)))
        for size in ((2001, 2000), (4001, 2), (2, 4001)):
            with self.assertRaisesRegex(ValueError, "too large"), mock.patch(
                    "PIL.ImageFile.ImageFile.load", side_effect=MemoryError):
                logo.clean(picture(size))
        self.assertEqual(logo.clean(picture((4000, 1000)))["logo_w"], 640)
        for bad in ("", "abc", "data:image/png;base64,***", "data:image/png,abc", 5):
            with self.assertRaises(ValueError, msg=bad):
                logo.read(bad)

    def test_one_picture_at_a_time(self):
        busy, seen = [], []

        def slow(raw):
            busy.append(raw)
            seen.append(len(busy))
            time.sleep(.02)
            busy.pop()

        with mock.patch.object(logo, "_clean", slow), ThreadPoolExecutor(4) as pool:
            list(pool.map(logo.clean, [b"x"] * 8))
        self.assertEqual(seen, [1] * 8)

    def test_edges_and_white_logos(self):
        im = Image.new("RGBA", (300, 200))
        im.paste("#FFFFFF", (100, 50, 200, 100))
        out = io.BytesIO()
        im.save(out, "PNG")
        self.assertEqual(logo.clean(out.getvalue()) | {"logo": 0},
                         {"logo": 0, "logo_w": 100, "logo_h": 50, "logo_light": True})
        self.assertFalse(logo.clean(picture())["logo_light"])
        out = io.BytesIO()
        Image.new("RGBA", (30, 20)).save(out, "PNG")
        with self.assertRaises(ValueError):
            logo.clean(out.getvalue())


class DesignTests(Base):
    def test_on_the_clients_page(self):
        path = self.share()
        self.assertNotContains(self.anon.get(path), "Northway")
        self.assertEqual(self.anon.get(f"{path}logo/").status_code, 404)
        r = self.design(logo=self.as_logo(picture()))
        self.assertEqual((r.status_code, r.json()["design"]["name"]), (200, "Northway"))
        page = self.anon.get(path)
        self.assertContains(page, "hello@northway.example")
        self.assertContains(page, f'src="{path}logo/?v=')
        self.assertContains(page, "--p:#0F766E;")
        self.assertNotIn("rank by data", page.content.decode().lower())
        img = self.anon.get(f"{path}logo/")
        self.assertEqual((img.status_code, img["Content-Type"], img["X-Content-Type-Options"]),
                         (200, "image/png", "nosniff"))
        self.assertIn("default-src 'none'", img["Content-Security-Policy"])
        self.assertIn("private", img["Cache-Control"])
        # off means our usual look
        self.design(on=False)
        page = self.anon.get(path)
        self.assertNotContains(page, "Northway")
        self.assertNotContains(page, "data-own")
        self.assertEqual(self.anon.get(f"{path}logo/").status_code, 404)

    def test_text_cannot_leave_its_place(self):
        self.assertEqual(self.design(name="</style><script>x</script>").status_code, 400)
        self.design(footer='"><img src=x>')
        ReportDesign.objects.update(name="</style><script>x</script>")
        page = self.anon.get(self.share()).content.decode()
        self.assertNotIn("<script>x", page)
        self.assertNotIn("<img src=x>", page)
        self.assertEqual(self.design(color="#000;}</style>").status_code, 400)

    def test_one_site_can_differ(self):
        kiosk = self.site(self.pat, "kiosk.example")
        self.design(logo=self.as_logo(picture()))
        r = self.design(ONE, name="Only shop", color="#B45309")
        self.assertEqual((r.json()["own"], r.json()["design"]["name"], r.json()["usual"]["name"]),
                         (True, "Only shop", "Northway"))
        self.assertEqual((design.look_for(self.shop).name, design.look_for(kiosk).name), ("Only shop", "Northway"))
        # it starts with the usual logo
        self.assertTrue(design.look_for(self.shop).logo())
        sites = {s["domain"]: s["own"] for s in self.client.get("/api/report-design/").json()["sites"]}
        self.assertEqual(sites, {SHOP: True, "kiosk.example": False})
        self.assertFalse(self.send("delete", ONE).json()["own"])
        self.assertEqual(design.look_for(self.shop).name, "Northway")

    def test_wrong_values(self):
        for bad in ({"name": ""}, {"name": 4}, {"name": "x" * 61}, {"footer": "x" * 161}, {"footer": None},
                    {"color": "blue"}, {"on": "yes"}, {"logo": "x"}, {"logo": 5}, {"name": "paypal.example"},
                    {"name": "PayPal <help@pay.example>"}, {"name": "www.pay"}, {"name": "https://evil"}):
            self.assertEqual(self.design(**bad).status_code, 400, bad)
        self.assertFalse(ReportDesign.objects.exists())
        self.assertEqual(self.client.get("/api/report-design/colors/?color=red").status_code, 400)

    def test_logos_are_slowed(self):
        small = self.as_logo(picture((20, 10)))
        self.assertEqual({self.design(logo=small).status_code for _ in range(20)}, {200})
        self.assertEqual(self.design(ONE, logo=small).status_code, 429)
        # the rest can still be changed
        self.assertEqual((self.design().status_code, self.design(logo=None).status_code), (200, 200))
        self.assertEqual(self.design(client=self.sams, logo=small).status_code, 200)

    def test_nobody_else_reads_or_changes_it(self):
        self.design(logo=self.as_logo(picture()))
        self.design(ONE, name="Only shop")
        for method in ("get", "put", "delete"):
            r = self.send(method, ONE, client=self.sams)
            self.assertEqual((r.status_code, r.json()),
                             (404, self.send(method, "/api/s/none.example/report-design/", client=self.sams).json()))
        self.design(client=self.sams, name="Sam", owner=self.pat.pk, site=SHOP, id=ReportDesign.objects.first().pk)
        self.assertEqual({(d.owner_id, d.name) for d in ReportDesign.objects.all()},
                         {(self.pat.pk, "Northway"), (self.pat.pk, "Only shop"), (self.sam.pk, "Sam")})
        self.assertNotIn(b"Northway", self.sams.get("/api/report-design/").content)
        self.assertEqual(design.look_for(self.tea).name, "Sam")

    def test_looking_is_not_changing(self):
        with mock.patch("reports.common.can_edit", return_value=False):
            for method in ("put", "delete"):
                self.assertEqual(self.send(method, ONE, {"name": "x", "color": "#000000"}).status_code, 403)
        self.assertFalse(ReportDesign.objects.exists())
        with mock.patch("tracker.share.api.can_edit", return_value=False):
            for method in ("post", "patch", "delete"):
                self.assertEqual(self.send(method, f"/api/s/{SHOP}/share/").status_code, 403, method)

    def test_a_site_that_changes_hands_drops_the_old_design(self):
        self.design(ONE, name="Pats studio")
        self.shop.google_conn = self.tea.google_conn
        self.shop.save()
        self.assertFalse(design.look_for(self.shop).on)
        self.assertNotIn(b"Pats", self.sams.get(ONE).content)

    def test_admins_share_the_servers_design(self):
        boss = User.objects.create_user("boss", is_staff=True)
        own = self.site(self.pat, "own.example")
        own.google_conn = None
        own.save()
        self.client.force_login(boss)
        self.design(name="House")
        self.assertEqual((design.look_for(own).name, design.look_for(self.shop).on), ("House", False))
        self.assertIsNone(ReportDesign.objects.get().owner)
