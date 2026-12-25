import re
from datetime import date
from unittest import mock

from django.contrib.auth.hashers import identify_hasher
from django.test import Client

from reports import portals
from reports.models import Portal
from tracker.analytics import sections
from tracker.models import ShareLink
from tracker.tests.test_share import seed

from .base import SHOP, TEA, Base, picture

SECRET = "blue-kettle-42"


class PortalTests(Base):
    def setUp(self):
        super().setUp()
        self.kiosk = self.site(self.pat, "kiosk.example")
        self.third = self.site(self.pat, "third.example")
        seed(self.kiosk, days=40)
        self.url = f"/api/s/{SHOP}/portals/"

    def make(self, client=None, **over):
        data = {"name": "Acme", "sites": [SHOP, "kiosk.example"], "params": "range=28d&cmp=prev",
                "options": {"show": ["queries", "pages"], "notes": False, "fixed": False}, **over}
        return self.send("post", self.url, data, client)

    def root(self, **over):
        r = self.make(**over)
        self.assertEqual(r.status_code, 201, r.content)
        return re.search(r"/share/.+/$", r.json()["url"])[0]

    def test_one_link_opens_the_chosen_sites(self):
        root = self.root()
        self.assertContains(self.anon.get(root), "Acme")
        data = self.anon.get(f"{root}api/sites/").json()
        self.assertEqual({s["domain"] for s in data["sites"]}, {SHOP, "kiosk.example"})
        rows = [s["totals"]["cur"]["clicks"] for s in data["sites"]]
        self.assertEqual(data["totals"]["cur"]["clicks"], sum(rows))
        self.assertTrue(all(rows))
        for domain in (SHOP, "kiosk.example"):
            self.assertContains(self.anon.get(f"{root}s/{domain}/"), domain)
            chart = self.anon.get(f"{root}api/s/{domain}/chart/?range=28d&cmp=prev").json()
            site = next(s for s in data["sites"] if s["domain"] == domain)
            self.assertEqual(chart["totals"]["cur"]["clicks"], site["totals"]["cur"]["clicks"])
        self.assertEqual(self.anon.get(f"{root}api/s/{SHOP}/queries/").status_code, 200)
        # cards that are off stay off
        self.assertEqual(self.anon.get(f"{root}api/s/{SHOP}/countries/").status_code, 404)

    def test_only_the_chosen_sites(self):
        root = self.root()
        for domain in ("third.example", TEA, "none.example"):
            for path in (f"{root}s/{domain}/", f"{root}s/{domain}/icon/", f"{root}api/s/{domain}/chart/",
                         f"{root}api/s/{domain}/export/queries.csv"):
                self.assertEqual(self.anon.get(path).status_code, 404, path)
        self.assertEqual(self.anon.get(f"{root}icon/").status_code, 404)
        text = self.anon.get(root).content.decode() + self.anon.get(f"{root}api/sites/").content.decode()
        for word in ("third.example", TEA, "pat", "rank by data"):
            self.assertNotIn(word, text.lower())

    def test_read_only(self):
        root = self.root()
        for path in (root, f"{root}s/{SHOP}/", f"{root}api/sites/", f"{root}api/s/{SHOP}/chart/"):
            for method in ("post", "put", "patch", "delete"):
                self.assertEqual(getattr(self.anon, method)(path).status_code, 405, (method, path))

    def test_password(self):
        root = self.root(password=SECRET)
        row = Portal.objects.get()
        self.assertNotIn(SECRET, row.password)
        identify_hasher(row.password)
        self.assertNotIn(SECRET.encode(), self.client.get(self.url).content)
        self.assertNotIn(row.password.encode(), self.client.get(self.url).content)
        page = self.anon.get(f"{root}?range=7d")
        self.assertContains(page, "Password")
        self.assertNotContains(page, "Acme")
        for path in (f"{root}api/sites/", f"{root}api/s/{SHOP}/chart/"):
            r = self.anon.get(path)
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (401, "locked"), path)
        self.assertContains(self.anon.get(f"{root}s/{SHOP}/"), "Password")
        self.assertEqual(self.anon.get(f"{root}s/{SHOP}/icon/").status_code, 404)
        self.assertEqual(self.anon.post(root, {"password": "wrong"}).status_code, 403)
        r = self.anon.post(root, {"password": SECRET, "next": f"{root}s/{SHOP}/"})
        self.assertRedirects(r, f"{root}s/{SHOP}/", 303)
        cookie = r.cookies[portals.COOKIE]
        self.assertEqual((cookie["path"], cookie["httponly"], cookie["samesite"]), (root, True, "Lax"))
        self.assertNotIn(SECRET, cookie.value)
        self.assertEqual(self.anon.get(f"{root}api/sites/").status_code, 200)
        self.assertContains(self.anon.get(root), "Acme")

    def test_never_sends_people_elsewhere(self):
        root = self.root(password=SECRET)
        for to in ("https://evil.example/", "//evil.example", "/account/", f"{root}../../account/x\\@evil", ""):
            r = Client().post(root, {"password": SECRET, "next": to})
            self.assertTrue(r["Location"].startswith(root), to)
        self.assertEqual(Client().post(root, {"password": SECRET, "next": "https://evil.example/"})["Location"], root)

    def test_a_new_password_closes_old_browsers(self):
        root = self.root(password=SECRET)
        self.anon.post(root, {"password": SECRET})
        self.assertEqual(self.anon.get(f"{root}api/sites/").status_code, 200)
        one = f"{self.url}{Portal.objects.get().pk}/"
        same = {"name": "Acme", "sites": [SHOP], "options": {"show": []}}
        self.assertEqual(self.send("patch", one, same).json()["portal"]["has_password"], True)
        self.assertEqual(self.anon.get(f"{root}api/sites/").status_code, 200)
        self.send("patch", one, {**same, "password": "green-kettle-43"})
        self.assertEqual(self.anon.get(f"{root}api/sites/").status_code, 401)
        self.send("patch", one, {**same, "password": ""})
        self.assertEqual(self.anon.get(f"{root}api/sites/").status_code, 200)

    def test_a_cookie_cannot_be_made_up(self):
        root, other = self.root(password=SECRET), self.root(name="Other", password=SECRET)
        self.anon.post(other, {"password": SECRET})
        good = self.anon.cookies[portals.COOKIE].value
        until, sign = good.split(".")
        for value in (good, f"{int(until) + 99}.{sign}", "9999999999.x", "x", "\u00b2.x", f"1.{sign}"):
            c = Client()
            c.cookies[portals.COOKIE] = value
            self.assertEqual(c.get(f"{root}api/sites/").status_code, 401, value)

    def test_guessing_is_slowed(self):
        root = self.root(password=SECRET)
        codes = [self.anon.post(root, {"password": f"guess-{n}"}).status_code for n in range(11)]
        self.assertEqual(codes, [403] * 10 + [429])
        self.assertEqual(self.anon.post(root, {"password": SECRET}).status_code, 429)
        # someone else is not held up
        self.assertEqual(Client(REMOTE_ADDR="10.9.8.7").post(root, {"password": SECRET}).status_code, 303)

    def test_framing(self):
        root = self.root()
        for path in (root, f"{root}?embed=1", f"{root}s/{SHOP}/?embed=1"):
            self.assertNotIn("X-Frame-Options", self.anon.get(path))
        self.assertNotContains(self.anon.get(f"{root}?embed=1"), "<header")
        shut = self.root(password=SECRET)
        self.assertEqual(self.anon.get(f"{shut}?embed=1")["X-Frame-Options"], "DENY")
        self.anon.post(shut, {"password": SECRET})
        for path in (shut, f"{shut}?embed=1", f"{shut}s/{SHOP}/"):
            r = self.anon.get(path)
            self.assertEqual(r["X-Frame-Options"], "DENY", path)
            self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"])
            self.assertIn("no-store", r["Cache-Control"])

    def test_ends_when_its_maker_loses_a_site(self):
        root = self.root()
        self.kiosk.google_conn = self.tea.google_conn
        self.kiosk.save()
        self.assertEqual([s["domain"] for s in self.anon.get(f"{root}api/sites/").json()["sites"]], [SHOP])
        self.assertEqual(self.anon.get(f"{root}s/kiosk.example/").status_code, 404)
        self.pat.is_active = False
        self.pat.save()
        self.assertEqual(self.anon.get(root).status_code, 404)

    def test_new_link_and_delete(self):
        root = self.root()
        one = f"{self.url}{Portal.objects.get().pk}/"
        url = self.send("post", f"{one}link/").json()["url"]
        self.assertEqual(self.anon.get(root).status_code, 404)
        fresh = re.search(r"/share/.+/$", url)[0]
        self.assertEqual(self.anon.get(fresh).status_code, 200)
        self.assertEqual(self.send("delete", one).status_code, 200)
        self.assertEqual(self.anon.get(fresh).status_code, 404)

    def test_token_is_only_kept_as_a_hash(self):
        root = self.root()
        token = root.split("/")[-2]
        row = Portal.objects.get()
        self.assertEqual((row.token_hash, row.prefix), (ShareLink.hash_token(token), token[:6]))
        self.assertNotIn(token.encode(), self.client.get(self.url).content)

    def test_wrong_values(self):
        for bad in ({"name": ""}, {"name": "x" * 81}, {"sites": []}, {"sites": "x"}, {"sites": [TEA, SHOP]},
                    {"sites": ["kiosk.example"]}, {"password": "short"}, {"password": 5}, {"options": {"show": ["x"]}},
                    {"params": 5}):
            self.assertEqual(self.make(**bad).status_code, 400, bad)
        self.assertFalse(Portal.objects.exists())

    def test_someone_elses_site_answers_like_none(self):
        asked = [self.make(sites=[SHOP, d]).json()["error"]["message"] for d in (TEA, "none.example")]
        self.assertEqual(asked[0], asked[1])

    def test_nobody_else_sees_or_changes_it(self):
        self.root()
        pk = Portal.objects.get().pk
        for method, path in (("get", self.url), ("patch", f"{self.url}{pk}/"), ("delete", f"{self.url}{pk}/"),
                             ("post", f"{self.url}{pk}/link/")):
            self.assertEqual(self.send(method, path, client=self.sams).status_code, 404, path)
        mine = f"/api/s/{TEA}/portals/"
        self.assertEqual(self.send("get", mine, client=self.sams).json()["portals"], [])
        for method, path in (("patch", f"{mine}{pk}/"), ("delete", f"{mine}{pk}/"), ("post", f"{mine}{pk}/link/")):
            self.assertEqual(self.send(method, path, client=self.sams).status_code, 404, path)
        self.assertEqual(self.sams.get(f"/share/portal-{pk}/").status_code, 404)
        self.assertEqual(self.anon.get(f"/share/portal-{pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"/share/portal-{pk}/").status_code, 200)

    def test_hidden_from_a_person_without_all_its_sites(self):
        # a team member with one of the sites
        self.root()
        with mock.patch("reports.portals.sites_for", side_effect=lambda user: type(self.shop).objects.filter(
                pk=self.shop.pk)):
            self.assertEqual(list(portals.visible(self.sam)), [])
        self.assertEqual(portals.visible(self.pat).count(), 1)

    def test_looking_is_not_changing(self):
        root = self.root()
        one = f"{self.url}{Portal.objects.get().pk}/"
        with mock.patch("reports.common.can_edit", return_value=False), mock.patch(
                "reports.portals.can_edit", return_value=False):
            self.assertEqual(self.make().status_code, 403)
            for method, path in (("patch", one), ("delete", one), ("post", f"{one}link/")):
                self.assertEqual(self.send(method, path).status_code, 403, path)
        self.assertEqual(self.anon.get(root).status_code, 200)

    def test_preview_is_for_its_maker(self):
        r = self.send("post", f"{self.url}preview/", {"name": "Draft", "sites": [SHOP], "options": {"show": []}})
        self.assertEqual(r.json()["url"], "/share/portal-draft/")
        self.assertContains(self.client.get("/share/portal-draft/"), "Draft")
        self.assertEqual(self.client.get("/share/portal-draft/api/sites/").status_code, 200)
        self.assertEqual(self.anon.get("/share/portal-draft/").status_code, 404)
        self.assertEqual(self.sams.get("/share/portal-draft/").status_code, 404)
        self.assertFalse(Portal.objects.exists())

    def test_fixed_dates_stay(self):
        root = self.root(options={"show": [], "fixed": True})
        got = self.anon.get(f"{root}api/sites/?range=7d&f=query:contains:a").json()
        self.assertEqual((got["state"]["range"], got["range"]["days"]), ("28d", 28))

    def test_only_dates_can_be_asked(self):
        root = self.root()
        plain = self.anon.get(f"{root}api/sites/").json()
        self.assertGreater(plain["totals"]["cur"]["clicks"], 0)
        for ask in ("source=bing", "source=ga4", "source=x", "m=position", "type=image", "type=ai", "view=clicks",
                    "sort=clicks", "hidden=1", "f=query:contains:trail", "f=saved:1", "chg=1&trend=1", "show=tracked"):
            self.assertEqual(self.anon.get(f"{root}api/sites/?{ask}").json(), plain, ask)
        self.assertEqual(self.anon.get(f"{root}api/sites/?range=7d").json()["range"]["days"], 7)

    def test_far_dates_cost_nothing(self):
        root = self.root()
        # one step for every day before
        self.assertEqual(self.anon.get(f"{root}api/sites/?cmp=custom&cstart=0001-01-01&cend=9999-12-31").status_code, 200)
        one = {date(2026, 9, 1): [1, 2, 3.0, 4], date(2026, 9, 5): [1, 1, 1.0, 1]}
        self.assertEqual(sections._sum_days(one, date.min, date.max), [2, 3, 4.0, 5])
        self.assertIsNone(sections._sum_days(one, date(2027, 1, 1), date.max))

    def test_wears_the_report_design(self):
        self.design(logo=self.as_logo(picture()))
        root = self.root(password=SECRET)
        page = self.anon.get(root)
        self.assertContains(page, "Northway")
        self.assertEqual(self.anon.get(f"{root}logo/").status_code, 200)

    def test_views_are_counted(self):
        root = self.root()
        for _ in range(2):
            self.anon.get(root)
        self.anon.get(f"{root}s/{SHOP}/")
        self.assertEqual(Portal.objects.get().views, 2)
