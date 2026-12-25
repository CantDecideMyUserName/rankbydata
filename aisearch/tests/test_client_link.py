import json

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from tracker.models import GscTypePageDay, GscTypeSiteDay
from tracker.share import links, options

from . import world as w


class ClientLinkTests(TestCase):
    def setUp(self):
        cache.clear()
        self.site = w.make_site()
        w.web(self.site, w.FIRST_DAY - 40 * w.DAY)
        w.ai(self.site)
        for d in w.every(w.LAST - 9 * w.DAY, w.LAST):
            GscTypeSiteDay.objects.create(site=self.site, date=d, search_type="discover", clicks=8, impressions=80)
            GscTypePageDay.objects.create(site=self.site, date=d, search_type="discover", page=w.A, clicks=8,
                                          impressions=80)
        self.user = User.objects.create_user("owner", password="x", is_staff=True)
        self.anon = Client()

    def link(self, params, show=None):
        _, self.token = links.create(self.site, self.user,
                                     options.join(params, options.Options(tuple(show))) if show else params)
        return self

    def get(self, section, query="", domain="x.test"):
        root = reverse("rt:share", args=[self.token])
        return self.anon.get(f"{root}api/s/{domain}/{section}/?{query}")

    def clicks(self, section, query=""):
        body = self.get(section, query).json()
        return {r["label"]: r["cur"]["clicks"] for r in body["rows"]}

    def test_the_client_sees_ai_answers_and_no_position(self):
        self.link("type=ai&range=28d")
        meta = self.get("meta").json()
        self.assertEqual([t["id"] for t in meta["search_types"]], ["ai"])
        totals = self.get("chart").json()["totals"]
        self.assertEqual((totals["cur"]["clicks"], totals["cur"]["position"]), (84, None))
        self.assertEqual(self.clicks("pages"), {"/shop/a": 56, "/blog/b": 28})
        self.assertEqual(sorted(self.clicks("countries").values()), [28, 56])
        self.assertEqual(sorted(self.clicks("devices").values()), [28, 56])

    def test_the_client_cannot_change_the_type(self):
        for mine, other, clicks in (("type=ai&range=28d", "web", 84), ("range=28d", "ai", 280),
                                    ("type=discover&range=28d", "ai", 80)):
            self.link(mine)
            got = self.get("chart", f"type={other}").json()["totals"]["cur"]["clicks"]
            self.assertEqual(got, clicks, mine)
        self.assertEqual([t["id"] for t in self.link("range=28d").get("meta").json()["search_types"]], ["web"])

    def test_same_refusals_as_discover(self):
        for section in ("queries", "branded", "counting", "clusters"):
            for kind in ("ai", "discover"):
                got = self.link(f"type={kind}&range=28d").get(section).json()
                self.assertTrue(got["unavailable"]["message"], (kind, section))
                self.assertFalse(got.get("rows"), (kind, section))

    def test_filters_use_stored_days_only(self):
        self.link("type=ai&range=28d")
        self.assertEqual(self.get("chart", "f=country:include:gbr").json()["totals"]["cur"]["clicks"], 56)
        self.assertEqual(self.get("chart", "f=device:include:DESKTOP").json()["totals"]["cur"]["clicks"], 28)
        got = self.get("chart", "f=country:include:gbr&f=device:include:MOBILE").json()
        self.assertIn("stored data only", json.dumps(got))

    def test_only_the_chosen_cards(self):
        self.link("type=ai&range=28d", show=["pages"])
        self.assertEqual(self.get("pages").status_code, 200)
        self.assertEqual(self.get("countries").status_code, 404)
        self.assertEqual(self.get("devices").status_code, 404)
        # the filter needs its card
        self.assertEqual(self.get("chart", "f=country:include:gbr").json()["totals"]["cur"]["clicks"], 84)

    def test_only_this_site(self):
        w.ai(w.make_site("y.test"), times=9)
        self.assertEqual(self.link("type=ai&range=28d").get("chart", domain="y.test").status_code, 404)
