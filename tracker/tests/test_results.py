import json
from datetime import date, timedelta
from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from tracker.models import GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, Note, OppAction, Site

DOMAIN = "trail.example"
LAST = date(2026, 11, 28)
FIRST = LAST - timedelta(days=89)
PAGE = f"https://{DOMAIN}/calculator"
QUERY = "trail pass calculator"


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        cls.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        site, page, query, pair = [], [], [], []
        for k in range(90):
            d = LAST - timedelta(days=k)
            c = 5 + k % 9
            site.append(GscSiteDay(site=cls.site, date=d, clicks=50, impressions=900, position=5))
            page.append(GscPageDay(site=cls.site, date=d, page=PAGE, clicks=c + 10, impressions=300 + k, position=4.5))
            if k % 4:
                query.append(GscQueryDay(site=cls.site, date=d, query=QUERY, clicks=c, impressions=200 + k,
                                         position=7.2 + k % 3))
                pair.append(GscQueryPageDay(site=cls.site, date=d, query=QUERY, page=PAGE, clicks=c, impressions=200,
                                            position=7))
        for model, rows in ((GscSiteDay, site), (GscPageDay, page), (GscQueryDay, query), (GscQueryPageDay, pair)):
            model.objects.bulk_create(rows)

    def setUp(self):
        cache.clear()
        self.client.force_login(self.user)

    def url(self, name, *args):
        return reverse(f"rt:api:{name}", args=[DOMAIN, *args])

    def send(self, method, url, data=None):
        return getattr(self.client, method)(url, json.dumps(data or {}), content_type="application/json")

    def done(self, key=PAGE, kind="decay", on=LAST - timedelta(days=40)):
        return OppAction.objects.create(site=self.site, kind=kind, key=key, status="done", done_on=on)

    def results(self, **params):
        r = self.client.get(self.url("opps_results"), params)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()


class FinishDateTests(Base):
    def test_done_stores_today_and_undo_clears_it(self):
        today = timezone.localdate().isoformat()
        r = self.send("post", self.url("opps_action_items"), {"kind": "decay", "key": PAGE, "status": "done"})
        self.assertEqual((r.status_code, r.json()["item"]["done_on"]), (201, today))
        item = self.url("opps_action_item", r.json()["item"]["id"])
        r = self.send("patch", item, {"status": "dismissed"})
        self.assertIsNone(r.json()["item"]["done_on"])
        self.assertIsNone(OppAction.objects.get().done_on)
        r = self.send("post", self.url("opps_action_items"), {"kind": "decay", "key": PAGE, "status": "done"})
        self.assertEqual((r.status_code, OppAction.objects.get().done_on.isoformat()), (200, today))

    def test_date_can_be_picked_and_is_kept(self):
        r = self.send("post", self.url("opps_action_items"),
                      {"kind": "decay", "key": PAGE, "status": "done", "done_on": "2026-11-01"})
        self.assertEqual(r.json()["item"]["done_on"], "2026-11-01")
        item = self.url("opps_action_item", r.json()["item"]["id"])
        self.assertEqual(self.send("patch", item, {"done_on": "2026-10-20"}).json()["item"]["done_on"], "2026-10-20")
        self.assertEqual(self.send("patch", item, {"note": "New title"}).json()["item"]["done_on"], "2026-10-20")
        self.send("post", self.url("opps_action_items"), {"kind": "decay", "key": PAGE, "status": "done"})
        self.assertEqual(OppAction.objects.get().done_on, date(2026, 10, 20))

    def test_bad_dates(self):
        item = self.url("opps_action_item", self.done().id)
        future = (timezone.localdate() + timedelta(days=1)).isoformat()
        for value in ("soon", 5, None, future):
            r = self.send("patch", item, {"done_on": value})
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, "bad_input"), value)
        OppAction.objects.update(status="dismissed", done_on=None)
        self.assertEqual(self.send("patch", item, {"done_on": "2026-11-01"}).status_code, 400)

    def test_old_items_get_the_date_from_their_note(self):
        noted, plain = self.done(), self.done(QUERY, "striking")
        gone = OppAction.objects.create(site=self.site, kind="ctr", key=QUERY, status="dismissed")
        OppAction.objects.update(done_on=None)
        Note.objects.create(site=self.site, date=date(2026, 10, 5), title="x",
                            description=f"From Opportunities: decay: {PAGE}")
        import_module("tracker.migrations.0015_oppaction_done_on").fill(apps, SimpleNamespace(connection=connection))
        days = dict(OppAction.objects.values_list("id", "done_on"))
        self.assertEqual(days, {noted.id: date(2026, 10, 5), plain.id: timezone.localdate(), gone.id: None})


class ResultTests(Base):
    def one(self, **kw):
        self.done(**kw)
        return self.results()["items"][0]

    def test_states(self):
        for on, state, days in ((LAST - timedelta(days=6), "waiting", 0), (LAST - timedelta(days=7), "partial", 7),
                                (LAST - timedelta(days=27), "partial", 21), (LAST - timedelta(days=28), "complete", 28),
                                (LAST - timedelta(days=62), "complete", 28),
                                (LAST - timedelta(days=63), "no_before", 28)):
            OppAction.objects.all().delete()
            got = self.one(on=on)
            self.assertEqual((got["state"], got["days"]), (state, days), on)
            self.assertEqual(got["before"] is None, state in ("waiting", "no_before"))
            self.assertEqual(got["after"] is None, state == "waiting")
            self.assertEqual(got["ready"], (on + timedelta(days=10)).isoformat() if state == "waiting" else None)

    def test_nothing_before_the_fix(self):
        GscPageDay.objects.filter(date__lte=LAST - timedelta(days=30)).delete()
        got = self.one(on=LAST - timedelta(days=30))
        self.assertEqual((got["state"], got["before"], got["after"]["clicks"] > 0), ("no_before", None, True))

    def test_same_numbers_as_the_chart(self):
        for kind, key in (("decay", PAGE), ("striking", QUERY)):
            OppAction.objects.all().delete()
            got = self.one(kind=kind, key=key, on=LAST - timedelta(days=15))
            chart = self.client.get(self.url("chart"), {
                "f": got["filter"], "range": "custom", "start": got["range"]["start"], "end": got["range"]["end"],
                "cmp": "custom", "cstart": got["compare"]["start"], "cend": got["compare"]["end"], "g": "day"}).json()
            self.assertEqual((got["before"], got["after"]), (chart["totals"]["prev"], chart["totals"]["cur"]))
            self.assertEqual(got["change"], chart["totals"]["change"])
            self.assertEqual((got["series"]["before"], got["series"]["after"]),
                             (chart["series"]["prev"]["clicks"], chart["series"]["cur"]["clicks"]))
            self.assertEqual(got["page"]["label"], "/calculator")

    def test_a_page_and_its_query_count_once(self):
        on = LAST - timedelta(days=30)
        self.done(on=on)
        self.done(QUERY, "striking", on)
        self.done(QUERY, "ctr", on)
        out = self.results()
        page = next(i for i in out["items"] if i["kind"] == "decay")
        self.assertEqual((out["counts"]["total"], out["counts"]["complete"], out["clicks"]["tasks"]), (3, 3, 1))
        self.assertEqual((out["clicks"]["before"], out["clicks"]["after"]),
                         (page["before"]["clicks"], page["after"]["clicks"]))
        only = self.results(kind="ctr")
        self.assertEqual((only["counts"]["total"], only["counts"]["kinds"]["striking"], only["clicks"]["tasks"]), (1, 1, 1))

    def test_no_data_yet(self):
        Site.objects.create(name="New", domain="new.example")
        OppAction.objects.create(site=Site.objects.get(domain="new.example"), kind="decay", key="https://new.example/",
                                 status="done")
        r = self.client.get(reverse("rt:api:opps_results", args=["new.example"])).json()
        self.assertEqual((r["ok"], r["through"], r["items"][0]["state"]), (True, None, "waiting"))

    def test_new_finish_date_shows_at_once(self):
        row = self.done()
        self.assertEqual(self.results()["items"][0]["state"], "complete")
        self.send("patch", self.url("opps_action_item", row.id), {"done_on": (LAST - timedelta(days=3)).isoformat()})
        self.assertEqual(self.results()["items"][0]["state"], "waiting")

    def test_other_people_get_404(self):
        self.done()
        self.client.force_login(User.objects.create_user("other", password="pw-test-123"))
        self.assertEqual(self.client.get(self.url("opps_results")).status_code, 404)
