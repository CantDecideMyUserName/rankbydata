from datetime import timedelta

from django.contrib.auth.models import User

from tracker.models import OppAction, Portfolio, Site, UserSitePref
from tracker.tests.test_today import DOMAIN, LAST, Base, fill


class TaskTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.near = Site.objects.create(name="Near", domain="near.example", gsc_property="sc-domain:near.example")
        fill(cls.near, last=LAST - timedelta(days=2), clicks=lambda k: 200)
        cls.dead = Site.objects.create(name="Dead", domain="dead.example", gsc_property="sc-domain:dead.example")
        fill(cls.dead, last=LAST - timedelta(days=30))
        Site.objects.create(name="Bare", domain="bare.example")

    def get(self, code=200, **params):
        r = self.client.get("/api/today/tasks/", params)
        self.assertEqual(r.status_code, code, r.content)
        return r.json()

    def test_every_site_best_first(self):
        out = self.get()
        scores = [i["score"] for i in out["items"]]
        self.assertTrue(scores)
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual({s["domain"] for s in out["sites"]}, {"near.example", DOMAIN})
        self.assertEqual(sum(s["total"] for s in out["sites"]), out["total"])
        self.assertEqual(self.get(**{"from": 999})["items"], [])

    def test_one_site(self):
        whole = self.get()
        for s in whole["sites"]:
            out = self.get(site=s["domain"])
            self.assertEqual(out["total"], s["total"])
            self.assertLessEqual({i["domain"] for i in out["items"]}, {s["domain"]})
            self.assertEqual(out["sites"], whole["sites"])

    def test_one_type(self):
        jobs = self.get()["kinds"]
        self.assertEqual(jobs.pop("all")["total"], self.get()["total"])
        for kind, job in jobs.items():
            out = self.get(kind=kind)
            self.assertEqual(out["total"], job["total"])
            self.assertGreater(job["gain"], 0)
            self.assertTrue(all(kind in {s["kind"] for s in i["steps"]} for i in out["items"]))
        self.get(400, kind="nothing")

    def test_done_moves_out_of_to_do(self):
        first, n = self.get()["items"][0], self.get()["total"]
        r = self.client.post(f"/api/s/{first['domain']}/opps/action/items/", content_type="application/json",
                             data={"kind": first["kind"], "key": first["key"], "status": "done"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.get()["total"], n - 1)
        done = self.get(show="done")
        self.assertEqual([(i["domain"], i["key"]) for i in done["items"]], [(first["domain"], first["key"])])
        OppAction.objects.get().delete()
        self.assertEqual((self.get()["total"], self.get(show="done")["total"]), (n, 0))

    def test_one_portfolio(self):
        self.assertEqual((self.get()["portfolio"], self.get()["portfolios"]), (None, []))
        one = Portfolio.objects.create(owner=self.user, name="B one")
        one.sites.add(self.near, self.dead)
        both = Portfolio.objects.create(owner=self.user, name="A both")
        both.sites.set([self.near, Site.objects.get(domain=DOMAIN)])
        Portfolio.objects.create(owner=self.user, name="Old data").sites.add(self.dead)
        theirs = Portfolio.objects.create(owner=User.objects.create_user("else", password="pw-test-123"), name="C")
        theirs.sites.add(self.near)
        first = self.get()
        self.assertEqual([(p["id"], p["sites"]) for p in first["portfolios"]], [(both.pk, 2), (one.pk, 2)])
        self.assertEqual(first["portfolio"], both.pk)
        self.assertEqual({s["domain"] for s in self.get(portfolio=one.pk)["sites"]}, {"near.example"})
        self.assertEqual(self.get(portfolio="all")["portfolio"], None)
        self.assertEqual(self.get(portfolio=theirs.pk)["portfolio"], both.pk)

    def test_skipped(self):
        first, n = self.get()["items"][0], self.get()["total"]
        self.client.post(f"/api/s/{first['domain']}/opps/action/items/", content_type="application/json",
                         data={"kind": first["kind"], "key": first["key"], "status": "dismissed"})
        self.assertEqual((self.get()["total"], self.get(show="dismissed")["total"]), (n - 1, 1))

    def test_only_own_and_shown_sites(self):
        UserSitePref.objects.create(user=self.user, site=self.near, hidden=True)
        self.assertEqual([s["domain"] for s in self.get()["sites"]], [DOMAIN])
        self.assertEqual(self.get(site="near.example")["total"], 0)
        self.client.force_login(User.objects.create_user("other", password="pw-test-123"))
        for params in ({}, {"site": DOMAIN}, {"site": DOMAIN, "show": "done"}):
            out = self.get(**params)
            self.assertEqual((out["total"], out["items"], out["sites"]), (0, [], []))

    def test_login_needed(self):
        self.client.logout()
        self.get(401)
