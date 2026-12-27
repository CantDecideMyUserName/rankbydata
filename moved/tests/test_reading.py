import json
from unittest import mock

from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from moved.models import Redirect
from prepared.build import default_paths
from tracker.models import AlertSetting, ContentGroup, GscCountryDay, GscPageDay, Portfolio, TopicCluster
from tracker.notify import alerts
from tracker.share import links

from . import base
from .base import DAY, DOMAIN, HOME, LAST, Base, url

WHOLE = ("chart/", "expand/countries/", "expand/devices/", "expand/queries/", "counting/", "branded/", "new/?kind=queries",
         "countries/", "devices/", "queries/")
TWIN = "whole.example"


def without_old(value):
    if isinstance(value, dict):
        return {k: without_old(v) for k, v in value.items() if k not in ("old", "id", "pk")}
    return [without_old(v) for v in value] if isinstance(value, list) else value


class WholeSiteTests(Base):
    def ask(self):
        return {(p, q): self.get(p, **({"f": q} if q else {})) for p in WHOLE for q in ("", "query:contains:shoe")
                if not (q and p[:-1] in ("expand/countries", "expand/devices", "countries", "devices"))}

    def test_the_site_stays_the_same(self):
        before = self.ask()
        self.move("/old /new", "/shop/first /shop/b", "/guide/a /new")
        self.assertEqual(self.ask(), before)

    def test_pages_add_up(self):
        def sums(when):
            rows = self.pages().values()
            return [sum(r[when][m] for r in rows) for m in ("clicks", "impressions")]

        totals = {k: [t["clicks"], t["impressions"]] for k, t in self.get("chart/")["totals"].items() if k in ("cur", "prev")}
        self.assertEqual(sums("cur"), totals["cur"])
        self.move("/old /new", "/shop/first /shop/b")
        self.assertEqual({k: sums(k) for k in totals}, totals)
        self.assertEqual(sum(r["cur"]["clicks"] for r in self.get("expand/pages/", per=500, f="query:contains:shoes")["rows"]),
                         self.clicks(f="query:contains:shoes")[0])

    def test_removal_brings_the_old_view_back(self):
        asks = ("pages/", "expand/pages/", "groups/", "new/?kind=pages", "opps/decay/", "opps/cannibal/", "chart/")
        before = {p: self.get(p) for p in asks}
        stored = list(GscPageDay.objects.order_by("date", "page").values_list("date", "page", "clicks", "impressions", "position"))
        self.move("/old /new")
        self.assertNotEqual(self.get("expand/pages/"), before["expand/pages/"])
        ids = [r["id"] for r in self.client.get(f"/api/s/{DOMAIN}/redirects/").json()["rows"]]
        self.assertEqual(self.send("delete", ids=ids).json()["removed"], 1)
        self.assertEqual({p: self.get(p) for p in asks}, before)
        self.assertEqual(stored, list(GscPageDay.objects.order_by("date", "page").values_list(
            "date", "page", "clicks", "impressions", "position")))


# moved in the stored rows
class TwinTests(Base):
    def twin(self, names):
        weeks = [(names.get(w[0], w[0]), *w[1:]) for w in base.WEEKS]
        with mock.patch.object(base, "WEEKS", weeks):
            return self.fill(TWIN, self.ann)

    def every(self, site):
        for made in (ContentGroup(name="New", rules=[{"field": "page", "op": "contains", "value": "/new"}], priority=True),
                     TopicCluster(name="Shoes", rules=[{"field": "query", "op": "contains", "value": "shoes"}])):
            made.site = site
            made.save()
        out = {}
        for path in [*default_paths(site), "expand/pages/?range=3m&per=500", "expand/groups/?range=28d",
                     "expand/pages/?range=28d&tab=decaying", "expand/pages/?range=28d&tab=growing", "opps/results/",
                     "opps/decay/queries/?url=https://SITE/new&range=28d", "tracking/timeline/?range=3m",
                     "pages/?range=28d&f=query:contains:blue", "chart/?range=28d&f=page:contains:new"]:
            res = self.client.get(f"/api/s/{site.domain}/{path.replace('SITE', site.domain)}")
            self.assertEqual(res.status_code, 200, path)
            ids = {str(c.pk): c.name for c in TopicCluster.objects.filter(site=site)}
            for pk, name in ids.items():
                path = path.replace(f"cluster:{pk}", name)
            text = res.content.decode().replace(site.domain, "SITE")
            for pk, name in ids.items():
                text = text.replace(f"cluster:{pk}", name)
            for pk in ContentGroup.objects.filter(site=site).values_list("pk", flat=True):
                text = text.replace(f"group:{pk}", "group")
            out[path] = without_old(json.loads(text))
        return out

    def same(self, moves, names):
        twin = self.twin(names)
        self.move(*moves)
        mine, whole = self.every(self.site), self.every(twin)
        self.assertGreater(len(mine), 60)
        for path in whole:
            self.assertEqual(mine[path], whole[path], path)

    def test_every_report(self):
        self.same(["/old /new", "/shop/first /shop/b"], {"/old": "/new", "/shop/first": "/shop/b"})

    def test_every_report_with_a_chain(self):
        self.same(["/old /shop/first", "/shop/first /new"], {"/old": "/new", "/shop/first": "/new"})


class PageRowTests(Base):
    def test_old_pages_of_a_row(self):
        self.assertEqual([self.pages()[p]["cur"]["clicks"] for p in ("/new", "/old")], [170, 8])
        self.move("/old /new", "/gone /new")
        rows = self.pages()
        self.assertNotIn("/old", rows)
        new = rows["/new"]
        # position goes by impressions
        shown = 26 * 90 + 20 * 50 + 4 * 50
        self.assertEqual(new["cur"], {"clicks": 178, "impressions": shown, "ctr": round(178 / shown, 4),
                                      "position": round((26 * 90 * 5 + 20 * 50 * 7 + 4 * 50 * 6) / shown, 1)})
        self.assertEqual(new["prev"]["clicks"], 28 * 8)
        today = timezone.localdate(Redirect.objects.get(old=url("/old")).added).isoformat()
        self.assertEqual([(o["url"], o["cur"]["clicks"], o["prev"]["clicks"], o["added"]) for o in new["old"]],
                         [(url("/old"), 8, 224, today)])
        self.assertNotIn("old", rows["/guide/a"])
        # no data in either range
        self.assertNotIn("old", self.pages(start="2026-11-20", end="2026-11-22")["/new"])

    def test_chains(self):
        self.move("/shop/first /old", "/old /new")
        row = self.pages()["/new"]
        self.assertEqual((row["cur"]["clicks"], row["prev"]["clicks"]), (178, 224 + 16 * 4))
        self.assertEqual({o["label"] for o in row["old"]}, {"/old", "/shop/first"})
        Redirect.objects.get(old=url("/old")).delete()
        rows = self.pages()
        self.assertEqual({p: r["cur"]["clicks"] for p, r in rows.items() if p in ("/new", "/old")}, {"/new": 170, "/old": 8})
        self.assertEqual([o["label"] for o in rows["/old"]["old"]], ["/shop/first"])

    def test_growing_and_falling(self):
        def tab(name):
            return {r["label"] for r in self.get("expand/pages/", tab=name, per=500)["rows"]}

        self.assertEqual((tab("growing") & {"/new"}, tab("decaying") & {"/old"}), ({"/new"}, {"/old"}))
        self.move("/old /new")
        self.assertEqual((tab("growing") & {"/new"}, tab("decaying") & {"/new", "/old"}), (set(), {"/new"}))

    def test_new_rankings(self):
        def new():
            return {r["label"] for r in self.get("new/", kind="pages")["rows"]}

        self.assertIn("/new", new())
        self.move("/old /new")
        self.assertNotIn("/new", new())

    def test_sections_and_folders(self):
        group = ContentGroup.objects.create(site=self.site, name="Shop", rules=[{"field": "page", "op": "contains", "value": "/shop/"}])
        row = lambda: self.get("groups/")["rows"][0]["cur"]["clicks"]  # noqa: E731
        self.assertEqual(row(), 112)
        self.move("/old /shop/b")
        self.assertEqual(row(), 120)
        self.assertEqual(self.clicks(f=f"group:{group.pk}")[0], 120)
        group.delete()
        folders = {r["label"]: r["cur"]["clicks"] for r in self.get("groups/")["rows"]}
        self.assertEqual(folders["/shop/"], 120)

    def test_export(self):
        self.move("/old /new")
        res = self.client.get(f"/api/s/{DOMAIN}/export/pages.csv", base.SPAN)
        text = b"".join(res.streaming_content).decode() if res.streaming else res.content.decode()
        self.assertIn("/new", text)
        self.assertNotIn("/old", text)


class FilterTests(Base):
    def setUp(self):
        super().setUp()
        self.move("/old /new")

    def seen(self, *f):
        cur = {p: r["cur"]["clicks"] for p, r in self.pages(f=list(f)).items()}
        self.assertEqual(sum(cur.values()), self.clicks(f=list(f))[0], f)
        return cur

    def test_the_new_page_brings_its_old_ones(self):
        both = {"/new": 178}
        for f in (f"page:equals:{HOME}/new", "page:contains:/new", "page:regex:/ne.$", f"page:any:{HOME}/new\n{HOME}/none"):
            self.assertEqual(self.seen(f), both, f)
        self.assertEqual(self.clicks(f=f"page:equals:{HOME}/new"), (178, 224))
        queries = {r["label"]: r["cur"]["clicks"] for r in self.get("expand/queries/", f=f"page:equals:{HOME}/new")["rows"]}
        self.assertEqual(queries, {"blue shoes": 26 * 5 + 4 * 2, "red shoes": 40})

    def test_the_old_page_alone(self):
        for f in (f"page:equals:{HOME}/old", "page:contains:/old", "page:regex:/ol.$", f"page:any:{HOME}/old\n{HOME}/none"):
            self.assertEqual(self.seen(f), {"/old": 8}, f)
        self.assertEqual(self.clicks(f=f"page:equals:{HOME}/old"), (8, 224))

    def test_both_named(self):
        self.assertEqual(self.seen("page:regex:/(old|new)$"), {"/new": 178})
        self.assertEqual(self.seen(f"page:any:{HOME}/old\n{HOME}/new"), {"/new": 178})

    def test_not_is_the_exact_rest(self):
        whole = self.clicks()[0]
        for yes, no in (("page:contains:/new", "page:not_contains:/new"), ("page:contains:/old", "page:not_contains:/old"),
                        (f"page:equals:{HOME}/new", f"page:not_equals:{HOME}/new"),
                        (f"page:equals:{HOME}/old", f"page:not_equals:{HOME}/old"),
                        ("page:regex:/ol.$", "page:not_regex:/ol.$"),
                        (f"page:any:{HOME}/new", f"page:not_any:{HOME}/new")):
            self.assertEqual(sum(self.seen(yes).values()) + sum(self.seen(no).values()), whole, no)

    def test_two_filters(self):
        self.assertEqual(self.seen("page:contains:moved", "page:not_contains:/new"), {"/shop/b": 112, "/guide/a": 84})
        self.assertEqual(self.seen("page:contains:/old", "query:contains:blue"), {"/old": 8})

    def test_middle_of_a_chain(self):
        self.move("/shop/first /old")
        self.assertEqual(self.clicks(f=f"page:equals:{HOME}/old"), (8, 224))
        self.assertEqual(self.clicks(f=f"page:equals:{HOME}/new"), (178, 224 + 64))


# country with page: Google is asked
class LiveTests(Base):
    class LiveError(Exception):
        pass

    class LiveRangeError(Exception):
        pass

    def live_earliest(self, today=None):
        return LAST - 400 * DAY

    def live_query(self, site, start, end, dimensions, filters=(), search_type="web", row_limit=50000):
        self.asked.append((list(dimensions), [(f["dimension"], f["operator"], f["expression"]) for f in filters]))
        keys = {"date": start.isoformat(), "country": "gbr", "device": "MOBILE", "query": "blue shoes"}
        return [{"keys": [page if d == "page" else keys[d] for d in dimensions], "clicks": n, "impressions": n * 10,
                 "ctr": 0.1, "position": 3.0} for page, n in ((url("/old"), 3), (url("/new"), 4), (url("/guide/a"), 9))
                ][:None if "page" in dimensions else 1]

    def ask(self, path, *f):
        self.asked = []
        with mock.patch("tracker.analytics.data.live_client", return_value=self):
            return self.get(path, f=list(f))

    def test_pages_are_joined(self):
        self.move("/old /new")
        rows = self.ask("expand/pages/", "country:include:gbr")["rows"]
        self.assertEqual({r["label"]: r["cur"]["clicks"] for r in rows}, {"/guide/a": 9, "/new": 7})
        self.assertEqual([o["label"] for r in rows for o in r.get("old", [])], ["/old"])

    def test_google_gets_the_old_pages_too(self):
        self.ask("countries/", f"page:equals:{HOME}/new")
        self.assertEqual(self.asked[0][1], [("page", "equals", url("/new"))])
        self.move("/old /new")
        self.ask("countries/", f"page:equals:{HOME}/new")
        ((dimension, operator, pattern),) = self.asked[0][1]
        self.assertEqual((dimension, operator), ("page", "includingRegex"))
        self.assertIn("/old", pattern)
        self.assertIn("/new", pattern)
        self.ask("countries/", f"page:equals:{HOME}/old")
        self.assertEqual(self.asked[0][1], [("page", "equals", url("/old"))])


class OpportunityTests(Base):
    def test_losing_clicks(self):
        def losing():
            return {r["label"] for r in self.get("opps/decay/")["rows"]}

        self.assertIn("/old", losing())
        self.move("/old /new")
        self.assertEqual(losing() & {"/old", "/new"}, set())

    def test_not_competing(self):
        spread = [("/a", "one query", (0, 56), 2, 100, 5), ("/b", "one query", (0, 56), 2, 100, 6)]
        with mock.patch.object(base, "WEEKS", spread):
            site = self.fill("two.example", self.ann)
        rows = self.get("opps/cannibal/", domain="two.example")["rows"]
        self.assertEqual(len(rows), 1, rows)
        self.move("/a /b", site=site)
        self.assertEqual(self.get("opps/cannibal/", domain="two.example")["rows"], [])


class ElsewhereTests(Base):
    def test_page_alerts(self):
        ContentGroup.objects.create(site=self.site, name="New", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/new"}])
        ContentGroup.objects.create(site=self.site, name="Old", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/old"}])
        setting = AlertSetting.objects.create(user=self.ann, site=self.site, enabled=True, min_clicks=5, drop_pct=20)
        day = LAST - 23 * DAY
        self.assertIn("Old", [e.label for e in alerts.evaluate(setting, day)])
        self.move("/old /new")
        self.assertNotIn("Old", [e.label for e in alerts.evaluate(setting, day)])

    def test_share_link(self):
        self.move("/old /new")
        _, token = links.create(self.site, self.ann, "range=custom&start=2026-11-01&end=2026-11-28")
        cache.clear()
        rows = Client().get(f"/share/{token}/api/s/{DOMAIN}/pages/").json()["rows"]
        self.assertEqual({r["label"]: r["cur"]["clicks"] for r in rows if r["label"] in ("/new", "/old")}, {"/new": 178})
        self.assertNotIn("old", rows[0])

    def test_portfolio(self):
        folder = Portfolio.objects.create(owner=self.ann, name="p")
        folder.sites.set([self.site])

        def pages():
            res = self.client.get(f"/api/portfolios/{folder.pk}/view/", {**base.SPAN, "section": "pages"})
            self.assertEqual(res.status_code, 200, res.content[:200])
            text = res.content.decode()
            return "/old" in text, "/new" in text

        self.assertEqual(pages(), (True, True))
        self.move("/old /new")
        self.assertEqual(pages(), (False, True))

    def test_country_rows_are_not_touched(self):
        rows = GscCountryDay.objects.count()
        self.move("/old /new")
        self.assertEqual(GscCountryDay.objects.count(), rows)
