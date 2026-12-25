from datetime import UTC, date, datetime, timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from competitors.models import Change, CheckRun, Competitor, MonitoredPage
from tracker.api.today import _reason
from tracker.models import (
    AlertEvent, AlertSetting, GoogleConnection, GoogleUpdate, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay,
    IndexInspection, IndexPage, IndexSetting, OppAction, Site, SyncRun, UserSitePref,
)

LAST = date(2026, 11, 28)
DOMAIN, SECOND = "trail.example", "tents.example"


def fill(site, last=LAST, days=80, clicks=lambda k: 100, unfinished=False):
    rows = {GscSiteDay: [], GscPageDay: [], GscQueryDay: [], GscQueryPageDay: []}
    for k in range(-1 if unfinished else 0, days):
        d, c = last - timedelta(days=k), 1 if k < 0 else clicks(k)
        base = {"site": site, "date": d, "impressions": 40 * c + 100, "position": 6}
        rows[GscSiteDay].append(GscSiteDay(**base, clicks=c))
        for name, part in (("calculator", 6), ("guide", 4)):
            page, query = f"https://{site.domain}/{name}", f"trail pass {name} online"
            n = c * part // 10
            rows[GscPageDay].append(GscPageDay(**base, clicks=n, page=page))
            rows[GscQueryDay].append(GscQueryDay(**base, clicks=n, query=query))
            rows[GscQueryPageDay].append(GscQueryPageDay(**base, clicks=n, query=query, page=page))
    for model, items in rows.items():
        model.objects.bulk_create(items)


def later(row, **values):
    type(row).objects.filter(pk=row.pk).update(**values)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        cls.user = User.objects.create_user("owner", password="pw-test-123", is_staff=True)
        # last week lost 30%
        fill(cls.site, clicks=lambda k: 70 if k < 7 else 100, unfinished=True)
        run = SyncRun.objects.create(site=cls.site, source="gsc", ok=True)
        later(run, started=datetime(2026, 11, 30, 2, tzinfo=UTC))

    def setUp(self):
        cache.clear()
        self.client.force_login(self.user)

    def url(self, name, *args, domain=DOMAIN):
        return reverse(f"rt:api:{name}", args=[domain, *args])

    def one(self, domain=DOMAIN):
        r = self.client.get(self.url("today", domain=domain))
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def every(self):
        r = self.client.get(reverse("rt:api:today_all"))
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()


class OneSiteTests(Base):
    def test_week_is_the_last_seven_full_days(self):
        out = self.one()
        self.assertEqual((out["through"], out["unfinished"]), ("2026-11-28", "2026-11-29"))
        self.assertEqual(out["week"], {"start": "2026-11-22", "end": "2026-11-28"})
        self.assertEqual(out["before"], {"start": "2026-11-15", "end": "2026-11-21"})
        self.assertEqual((out["totals"]["cur"]["clicks"], out["totals"]["prev"]["clicks"]), (490, 700))
        self.assertEqual(out["totals"]["change"]["clicks"]["pct"], -30.0)
        self.assertEqual((len(out["chart"]["buckets"]), len(out["chart"]["series"]["prev"]["clicks"])), (28, 28))

    def test_same_as_the_separate_endpoints(self):
        out = self.one()
        week = {"range": "custom", **out["week"], "cmp": "prev"}
        chart = self.client.get(self.url("chart"), week).json()
        self.assertEqual(out["totals"], chart["totals"])
        for kind in ("pages", "queries"):
            full = self.client.get(self.url("expand", kind), {
                **week, "tab": "decaying", "sm": "clicks", "sort": "change", "dir": "asc", "chg": "abs", "per": 500}).json()
            got = out["drops"][kind]
            self.assertEqual(got["total"], full["total_rows"])
            self.assertEqual([{k: v for k, v in r.items() if k != "big"} for r in got["rows"]], full["rows"][:8])
        plan = self.client.get(self.url("opps_action")).json()
        self.assertTrue(plan["week"])
        self.assertEqual(out["fix"]["todo"], plan["counts"]["todo"])
        self.assertLessEqual({i["key"] for i in out["fix"]["items"]}, {i["key"] for i in plan["week"]})

    def test_big_drops_follow_the_alert_limits(self):
        self.assertEqual(self.one()["drops"]["pages"]["big"], 2)
        AlertSetting.objects.create(user=self.user, site=self.site, drop_pct=30, min_clicks=300)
        out = self.one()["drops"]
        self.assertEqual((out["pages"]["big"], out["limits"]), (1, {"drop_pct": 30, "min_clicks": 300}))
        self.assertEqual([r["big"] for r in out["pages"]["rows"]], [True, False])

    def test_finished_task_moves_to_results(self):
        first = self.one()["fix"]
        item = first["items"][0]
        OppAction.objects.create(site=self.site, kind=item["kind"], key=item["key"], status="done",
                                 done_on=LAST - timedelta(days=30))
        out = self.one()
        self.assertEqual(out["fix"]["todo"], first["todo"] - 1)
        self.assertNotIn((item["kind"], item["key"]), [(i["kind"], i["key"]) for i in out["fix"]["items"]])
        self.assertEqual([i["state"] for i in out["results"]["items"]], ["complete"])
        OppAction.objects.create(site=self.site, kind="ctr", key="x", status="done", done_on=LAST)
        self.assertEqual({k: self.one()["results"][k] for k in ("total", "waiting")}, {"total": 2, "waiting": 1})

    def test_new_and_lost_queries(self):
        for query, day in (("brand new words", LAST), ("words that went", LAST - timedelta(days=9))):
            GscQueryDay.objects.create(site=self.site, date=day, query=query, clicks=2, impressions=30, position=4)
        also = self.one()["also"]
        self.assertEqual([r["label"] for r in also["new_queries"]["rows"]], ["brand new words"])
        gone = also["lost_queries"]["rows"]
        self.assertEqual([(r["label"], r["cur"]["impressions"], r["prev"]["impressions"], r["change"]["abs"])
                          for r in gone], [("words that went", 0, 30, -30)])

    def test_pages_left_out_on_purpose_do_not_count(self):
        now = timezone.now()
        IndexSetting.objects.create(site=self.site, enabled=True)
        for n, status in enumerate(("indexed", "crawled", "error", "excluded")):
            page = IndexPage.objects.create(site=self.site, url=f"https://{DOMAIN}/{n}", first_seen=now)
            page.latest = IndexInspection.objects.create(page=page, inspected_at=now, checked_at=now, status=status)
            page.save()
        one = self.one()["also"]["not_in_google"]
        self.assertEqual((one["total"], one["checked"]), (2, 4))
        self.assertEqual(self.every()["also"]["not_in_google"], [{"domain": DOMAIN, "total": 2, "checked": 4}])

    def test_most_means_half(self):
        def spread(lost):
            row = {"label": "/a", "filter": "", "change": {"abs": -lost}}
            return _reason({"diff": -777, "pages": {"rows": [row], "total": 153},
                            "queries": {"rows": [], "total": 0}})["spread"]

        self.assertEqual([spread(n) for n in (79, 388, 389, 400)], [True, True, False, False])

    def test_what_else_happened(self):
        now = timezone.now()
        IndexSetting.objects.create(site=self.site, enabled=True)
        for n, (before, after) in enumerate((("indexed", "crawled"), ("crawled", "indexed"), ("indexed", "indexed"))):
            page = IndexPage.objects.create(site=self.site, url=f"https://{DOMAIN}/{n}", first_seen=now)
            IndexInspection.objects.create(page=page, inspected_at=now, checked_at=now, status=after, previous_status=before)
        rival = Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        page = MonitoredPage.objects.create(competitor=rival, url="https://rival.example/x", first_seen=now)
        run = CheckRun.objects.create(competitor=rival, started=now)
        Change.objects.create(competitor=rival, page=page, check_run=run, kind="new_page", detected_at=now)
        # own changes are page alerts
        mine = Competitor.objects.create(site=self.site, name=DOMAIN, domain=DOMAIN, is_own_site=True)
        page = MonitoredPage.objects.create(competitor=mine, url=f"https://{DOMAIN}/x", first_seen=now)
        run = CheckRun.objects.create(competitor=mine, started=now)
        Change.objects.create(competitor=mine, page=page, check_run=run, kind="updated", detected_at=now)
        AlertEvent.objects.create(user=self.user, site=self.site, kind="site", label="Whole site", metric="clicks",
                                  before=700, after=490, window_start=LAST - timedelta(days=6), window_end=LAST)
        GoogleUpdate.objects.create(external_id="a", name="Core", kind="core", start=LAST - timedelta(days=60))
        GoogleUpdate.objects.create(external_id="b", name="Old", kind="core", start=LAST - timedelta(days=60),
                                    end=LAST - timedelta(days=50))
        out = self.one()
        also = out["also"]
        self.assertEqual((also["left_google"]["total"], also["left_google"]["items"][0]["label"]), (1, "/0"))
        self.assertEqual((also["competitors"]["total"], also["competitors"]["items"][0]["competitor"]), (1, "Rival"))
        self.assertEqual((also["alerts"]["total"], also["alerts"]["items"][0]["after"]), (1, 490))
        self.assertEqual([u["name"] for u in out["updates"]], ["Core"])
        group = self.every()["also"]
        self.assertEqual(group["left_google"], [{"domain": DOMAIN, "total": 1}])
        self.assertEqual([(a["domain"], a["label"]) for a in group["alerts"]], [(DOMAIN, "Whole site")])

    def test_no_earlier_week(self):
        site = Site.objects.create(name="New", domain="new.example", gsc_property="sc-domain:new.example")
        fill(site, days=10)
        out = self.one("new.example")
        self.assertEqual((out["comparable"], out["before"], out["totals"]["prev"]), (False, None, None))
        self.assertEqual((out["drops"]["unavailable"]["code"], out["drops"]["pages"]), ("no_previous", None))
        self.assertEqual(out["totals"]["cur"]["clicks"], 700)

    def test_not_connected_and_no_data(self):
        Site.objects.create(name="Off", domain="off.example")
        Site.objects.create(name="Wait", domain="wait.example", gsc_property="sc-domain:wait.example")
        for domain, code in (("off.example", "not_connected"), ("wait.example", "not_synced")):
            out = self.one(domain)
            self.assertEqual((out["unavailable"]["code"], out["week"], out["fix"]), (code, None, None))
            self.assertEqual(out["also"]["alerts"], {"total": 0, "items": []})


class EverySiteTests(Base):
    def setUp(self):
        super().setUp()
        self.second = Site.objects.create(name="Tents", domain=SECOND, gsc_property=f"sc-domain:{SECOND}")
        # stopped nine days earlier, growing
        fill(self.second, last=LAST - timedelta(days=9), clicks=lambda k: 60 if k < 7 else 50)

    def test_each_site_over_its_own_week(self):
        out = self.every()
        self.assertEqual((out["counts"]["up"], out["counts"]["down"], out["counts"]["shown"]), (1, 1, 2))
        self.assertEqual((out["down"][0]["domain"], out["down"][0]["diff"], out["down"][0]["range"]["end"]),
                         (DOMAIN, -210, "2026-11-28"))
        self.assertEqual((out["up"][0]["domain"], out["up"][0]["diff"], out["up"][0]["range"]["end"]),
                         (SECOND, 70, "2026-11-19"))
        self.assertEqual(out["up"][0]["buckets"][-1]["end"], "2026-11-19")
        self.assertEqual(out["totals"]["clicks"], 490 + 420)
        self.assertEqual(out["like_for_like"]["change"]["clicks"]["abs"], -140)
        self.assertEqual([x["domain"] for x in out["also"]["no_new_data"]], [SECOND, DOMAIN])

    def test_same_numbers_as_the_page_of_the_site(self):
        card, page = self.every()["down"][0], self.one()
        self.assertEqual(card["totals"], page["totals"])
        self.assertEqual((card["pages"], card["queries"]), (page["drops"]["pages"], page["drops"]["queries"]))
        self.assertEqual((card["reason"]["label"], card["reason"]["lost"], card["reason"]["spread"]),
                         ("/calculator", 126, False))
        fix = next(f for f in self.every()["fix"] if f["domain"] == DOMAIN)
        self.assertEqual(fix["todo"], page["fix"]["todo"])
        self.assertLessEqual(len(fix["items"]), 2)

    def test_one_page_is_the_cause_from_half_of_the_loss(self):
        def card(lost):
            row = {"label": "/", "filter": "page:equals:/", "change": {"abs": -lost}}
            return {"diff": -200, "pages": {"rows": [row], "total": 9}, "queries": {"rows": [], "total": 0}}
        self.assertEqual([_reason(card(n))["spread"] for n in (20, 99, 100, 180)], [True, True, False, False])

    def test_site_without_an_earlier_week_adds_no_change(self):
        new = Site.objects.create(name="New", domain="new.example", gsc_property="sc-domain:new.example")
        fill(new, days=9)
        out = self.every()
        self.assertEqual((out["counts"]["shown"], out["counts"]["comparable"]), (3, 2))
        self.assertEqual((out["same"][0]["domain"], out["same"][0]["diff"]), ("new.example", None))
        self.assertEqual(out["like_for_like"]["cur"]["clicks"], 490 + 420)
        self.assertEqual(out["totals"]["clicks"], 490 + 420 + 700)

    def test_dead_hidden_and_empty_sites(self):
        dead = Site.objects.create(name="Dead", domain="dead.example", gsc_property="sc-domain:dead.example")
        fill(dead, last=LAST - timedelta(days=40), days=20)
        Site.objects.create(name="Off", domain="off.example")
        Site.objects.create(name="Wait", domain="wait.example", gsc_property="sc-domain:wait.example")
        UserSitePref.objects.create(user=self.user, site=self.second, hidden=True)
        out = self.every()
        self.assertEqual([c["domain"] for k in ("down", "up", "same") for c in out[k]], [DOMAIN])
        self.assertEqual((out["counts"]["sites"], out["counts"]["with_data"]), (4, 2))
        self.assertEqual((out["also"]["not_connected"], out["also"]["no_data"]), (["off.example"], ["wait.example"]))
        self.assertNotIn(SECOND, str(out))

    def test_nothing_at_all(self):
        self.client.force_login(User.objects.create_user("empty", password="pw-test-123"))
        out = self.every()
        self.assertEqual((out["counts"]["sites"], out["through"], out["like_for_like"], out["down"]), (0, None, None, []))


class AccessTests(Base):
    def test_only_own_sites(self):
        other = User.objects.create_user("other", password="pw-test-123")
        conn = GoogleConnection.objects.create(owner=other, name="Mine", client_email="a@example.com", secret="x")
        mine = Site.objects.create(name="Tents", domain=SECOND, gsc_property=f"sc-domain:{SECOND}", google_conn=conn)
        fill(mine, clicks=lambda k: 5 if k < 7 else 9)
        self.assertEqual({c["domain"] for c in self.every()["down"]}, {DOMAIN, SECOND})
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url("today")).status_code, 404)
        out = self.every()
        self.assertEqual([c["domain"] for c in out["down"]], [SECOND])
        self.assertNotIn(DOMAIN, str(out))

    def test_login_needed(self):
        self.client.logout()
        for url in (self.url("today"), reverse("rt:api:today_all")):
            self.assertEqual(self.client.get(url).status_code, 401)
