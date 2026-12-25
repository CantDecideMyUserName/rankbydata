import csv
import io
import json
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse

from tracker.analytics.context import build_context
from tracker.analytics.opps import action as A
from tracker.analytics.opps import cannibal, common, plan
from tracker.analytics.state import parse_state
from tracker.models import ContentGroup, GscPageDay, GscSiteDay, OppAction, Site, TopicCluster

DOMAIN = "mypassdesk.example"
HOST = f"https://{DOMAIN}"
THROUGH = date(2026, 11, 13)


def row(query, gain, path="/a", kind="striking", **kw):
    return {"query": query, "clicks": 3, "impressions": 999, "position": 6.2, "page": f"{HOST}{path}", "kind": kind,
            "target": 3, "usual": 0.04, "likely": 0.06, "gain": gain, "rivals": [], "named": False, **kw}


def fell(path, gain, **kw):
    return {"page": f"{HOST}{path}", "clicks": 40, "before": 100, "lost": 60, "d2": -60.0, "yoy": None,
            "impressions": 999, "before_impressions": 1200, "position": 7.0, "searches": None, "recoverable": 50,
            "top": [{"query": "old rates", "before": 60, "clicks": 20, "change": -66.7}], "gain": gain, "days": 61, **kw}


def conflict(query, impact, *pages):
    return {"query": query, "impact": impact,
            "pages": [(f"{HOST}{path}", [c, i, 5.0 * i, i]) for path, c, i in pages]}


def item(kind, key, score, new_page=False, status="todo"):
    return {"kind": kind, "key": key, "score": score, "new_page": new_page, "status": status, "bucket": None}


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        for n in range(200):
            GscSiteDay.objects.create(site=self.site, date=THROUGH - timedelta(days=n), clicks=5, impressions=50,
                                      position=8)

    def ctx(self, qs=""):
        return build_context(self.site, parse_state(QueryDict(qs)), user=self.user)


class Mocked(Base):
    def setUp(self):
        super().setUp()
        self.found, self.gaps, self.left, self.lost = [], [], [], []
        for name, fn in (("find", self._find), ("losing", self._losing)):
            p = mock.patch.object(plan, name, side_effect=fn)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(cannibal, "_conflicts", return_value=(None, [], {}))
        self.cannibal = p.start()
        self.addCleanup(p.stop)

    def _find(self, ctx):
        if isinstance(self.found, Exception):
            raise self.found
        return {"rate": 0.9, "least": 2, "found": self.found, "gaps": self.gaps, "left": self.left}

    def _losing(self, ctx):
        if isinstance(self.lost, Exception):
            raise self.lost
        return self.lost

    def report(self, qs="", **kw):
        cache.clear()
        return A.action_report(self.ctx(qs), **kw)


class ScoreTests(TestCase):
    def test_score(self):
        self.assertEqual(A.score(100, 0.8, "low"), 80.0)
        self.assertEqual(A.score(100, 0.8, "medium"), 40.0)
        self.assertEqual(A.score(100, 0.8, "high"), 26.7)
        self.assertEqual(A.score(100, 0.8, "low", priority=True), 120.0)
        self.assertEqual(A.score(0, 0.9, "low"), 0.0)

    def test_buckets(self):
        self.assertEqual(A.bucket_of(item("striking", "a", 1)), "quick")
        self.assertEqual(A.bucket_of(item("striking", "a", 1, new_page=True)), "project")
        self.assertEqual(A.bucket_of(item("ctr", "a", 1)), "quick")
        self.assertEqual(A.bucket_of(item("decay", "a", 1)), "decay")
        self.assertEqual(A.bucket_of(item("cannibal", "a", 1)), "cannibal")
        self.assertIsNone(A.bucket_of(item("lowvalue", "a", 1)))


class WeeklyTests(TestCase):
    def test_full_mix(self):
        items = ([item("striking", f"s{n}", 100 - n) for n in range(6)] + [item("ctr", "c0", 99.5)]
                 + [item("decay", f"d{n}", 50 - n) for n in range(3)]
                 + [item("cannibal", f"k{n}", 40 - n) for n in range(7)]
                 + [item("striking", "big", 30, new_page=True), item("striking", "big2", 90, new_page=True)])
        items.sort(key=lambda i: -i["score"])
        week = A.weekly(items)
        self.assertEqual([i["key"] for i in week],
                         ["s0", "c0", "s1", "s2", "s3", "d0", "d1", "k0", "k1", "big2"])
        self.assertEqual([i["bucket"] for i in week], ["quick"] * 5 + ["decay"] * 2 + ["cannibal"] * 2 + ["project"])
        self.assertIsNone(next(i for i in items if i["key"] == "s4")["bucket"])
        self.assertEqual(sum(1 for i in week if i["bucket"] == "project"), 1)

    def test_short_lists_and_status(self):
        items = [item("cannibal", "k", 9), item("striking", "s", 8, status="done"), item("ctr", "c", 7)]
        week = A.weekly(items)
        self.assertEqual([(i["key"], i["bucket"]) for i in week], [("c", "quick"), ("k", "cannibal")])

    def test_one_slot_per_query(self):
        items = [dict(item("striking", "q", 10), query="q"), dict(item("ctr", "q", 9), query="q"),
                 dict(item("ctr", "r", 8), query="r"), dict(item("striking", "r", 7, new_page=True), query="r"),
                 dict(item("cannibal", "q", 6), query="q")]
        week = A.weekly(items)
        self.assertEqual([(i["kind"], i["key"]) for i in week], [("striking", "q"), ("ctr", "r"), ("cannibal", "q")])

    def test_custom_mix(self):
        items = [item("ctr", f"c{n}", 10 - n) for n in range(5)]
        self.assertEqual(len(A.weekly(items, {"quick": 2})), 2)
        self.assertEqual(A.WEEKLY_MIX, {"quick": 5, "decay": 2, "cannibal": 2, "project": 1})


class PlanTests(Mocked):
    def test_one_task_per_page(self):
        self.found = [row("cheap trail pass", 40), row("trail pass help", 60), row("rates", 100, "/b", "ctr")]
        self.lost = [fell("/a", 30), fell("/old", 90)]
        self.gaps = [[{**row("learn to ski lesson", 80, None), "page": None, "closest": f"{HOST}/b", "kind": "new"}]]
        out = self.report()
        self.assertIsNone(out["unavailable"])
        self.assertEqual(out["report"], "action")
        by = {i["key"]: i for i in out["items"]}
        self.assertEqual(set(by), {f"{HOST}/a", f"{HOST}/b", f"{HOST}/old", "learn to ski lesson"})
        a = by[f"{HOST}/a"]
        self.assertEqual((a["kind"], a["impact"], a["query_count"], a["status"], a["id"]),
                         ("striking", 100, 2, "todo", None))
        self.assertEqual([q["query"] for q in a["queries"]], ["trail pass help", "cheap trail pass"])
        self.assertEqual([s["kind"] for s in a["steps"]], ["striking", "decay"])
        self.assertEqual((a["page"], a["filter"]), ({"key": f"{HOST}/a", "label": "/a"}, f"page:equals:{HOST}/a"))
        self.assertEqual(a["title"], 'Improve /a for "trail pass help" and 1 more')
        self.assertEqual((by[f"{HOST}/old"]["title"], by[f"{HOST}/old"]["query"]),
                         ("Update /old, clicks down 60%", "old rates"))
        new = by["learn to ski lesson"]
        self.assertEqual((new["new_page"], new["page"], new["effort"], new["title"], new["closest"]["label"]),
                         (True, None, "high", 'Write a page about "learn to ski lesson"', "/b"))
        self.assertEqual(out["counts"]["kinds"], {"striking": 2, "cannibal": 0, "decay": 1, "ctr": 1})
        self.assertEqual(out["counts"]["steps"], {"striking": 1, "cannibal": 0, "decay": 2, "ctr": 1, "new": 1})
        self.assertEqual(out["extra"], 370)
        self.assertEqual([i["bucket"] for i in out["week"]], ["quick", "quick", "decay", "project"])
        self.assertEqual(out["rate"], 0.9)

    def test_small_tasks_are_left_out(self):
        self.found = [row("tiny", 1), row("good one", 9, "/b")]
        self.left = [("yes", 0, 90, 4.0, "word", f"{HOST}/a"), ("rates 2019", 0, 95, 4.0, "year", None)]
        out = self.report()
        self.assertEqual([i["key"] for i in out["items"]], [f"{HOST}/b"])
        self.assertEqual(out["left_out"]["total"], 3)
        self.assertEqual({r["key"]: r["count"] for r in out["left_out"]["reasons"]}, {"year": 1, "word": 1, "small": 1})
        rows = A.left_out(self.ctx())["rows"]
        self.assertEqual([(r["query"], r["reason"]) for r in rows],
                         [("tiny", "small"), ("rates 2019", "year"), ("yes", "word")])
        self.assertEqual([r["query"] for r in A.left_out(self.ctx(), "word")["rows"]], ["yes"])
        self.assertEqual([r["query"] for r in A.left_out(self.ctx(), search="RATES")["rows"]], ["rates 2019"])

    def test_done_page_rests_then_comes_back(self):
        self.found = [row("trail pass", 50), row("trail pass rates", 40, "/b", "ctr")]
        self.lost = [fell("/a", 30)]
        done = A.set_status(self.site, self.user, "striking", f"{HOST}/a", "done", done_on="2026-10-20")
        out = self.report()
        self.assertEqual([i["key"] for i in out["items"]], [f"{HOST}/b"])
        self.assertEqual({r["key"] for r in out["left_out"]["reasons"]}, {"acted"})
        tab = self.report(tab="done")
        self.assertEqual([(i["id"], i["title"], i["page"]["label"], i["done_on"]) for i in tab["items"]],
                         [(done.id, "Improve /a", "/a", "2026-10-20")])
        # over 8 weeks ago
        A.set_status(self.site, self.user, "striking", f"{HOST}/a", "done", done_on="2026-09-10")
        out = self.report()
        self.assertEqual({i["key"] for i in out["items"]}, {f"{HOST}/a#2", f"{HOST}/b"})
        again = next(i for i in out["items"] if i["key"].endswith("#2"))
        self.assertEqual((again["page"]["key"], again["filter"]), (f"{HOST}/a", f"page:equals:{HOST}/a"))
        A.set_status(self.site, self.user, "striking", again["key"], "done", done_on="2026-11-10")
        out = self.report(tab="done")
        self.assertEqual({(i["key"], i["page"]["label"], i["filter"]) for i in out["items"]},
                         {(f"{HOST}/a", "/a", f"page:equals:{HOST}/a"), (f"{HOST}/a#2", "/a", f"page:equals:{HOST}/a")})
        self.assertEqual(out["counts"]["todo"], 1)

    def test_old_query_tasks_keep_their_place(self):
        self.found = [row("trail pass rates", 50), row("rates of trail pass", 45), row("other query", 40)]
        A.set_status(self.site, self.user, "striking", "trail pass rate", "done", done_on="2026-11-01")
        A.set_status(self.site, self.user, "cannibal", "gone query", "done", done_on="2026-01-01")
        A.set_status(self.site, self.user, "lowvalue", f"{HOST}/thin", "dismissed", note="301 to home")
        out = self.report()
        self.assertEqual([q["query"] for q in out["items"][0]["queries"]], ["other query"])
        self.assertEqual((out["counts"]["todo"], out["counts"]["done"], out["counts"]["dismissed"]), (1, 2, 1))
        out = self.report(tab="done")
        self.assertEqual({(i["title"], i["query"], i["score"]) for i in out["items"]},
                         {('Rank higher for "trail pass rate"', "trail pass rate", None),
                          ('Pick one page for "gone query"', "gone query", None)})
        self.assertEqual(out["counts"]["kinds"]["cannibal"], 1)
        low = self.report(tab="dismissed")["items"][0]
        self.assertEqual((low["kind"], low["title"], low["note"], low["page"]["key"]),
                         ("lowvalue", "Low value page /thin", "301 to home", f"{HOST}/thin"))

    def test_skipped_decay_hides_only_the_loss(self):
        self.found = [row("trail pass", 50)]
        self.lost = [fell("/a", 60), fell("/c", 60)]
        A.set_status(self.site, self.user, "decay", f"{HOST}/a", "dismissed")
        A.set_status(self.site, self.user, "ctr", f"{HOST}/c", "dismissed")
        items = self.report()["items"]
        self.assertEqual([(i["key"], i["kind"], [s["kind"] for s in i["steps"]]) for i in items],
                         [(f"{HOST}/a", "striking", ["striking"])])

    def test_finished_gap_stays_away(self):
        self.gaps = [[{**row("learn to ski lesson", 80, None), "page": None, "closest": None, "kind": "new"}]]
        self.assertEqual(self.report()["counts"]["todo"], 1)
        A.set_status(self.site, self.user, "striking", "learn to ski lesson", "done", done_on="2026-01-01")
        self.assertEqual(self.report()["counts"]["todo"], 0)

    def test_kind_filter_and_paging(self):
        self.found = [row(f"query {n}", 100 - n, f"/s{n}") for n in range(5)] + [row("c", 10, "/c", "ctr")]
        out = self.report(kind="striking", per=2, page=2)
        self.assertEqual([i["page"]["label"] for i in out["items"]], ["/s2", "/s3"])
        self.assertEqual(out["pagination"], {"page": 2, "per": 2, "pages": 3, "total": 5})
        self.assertEqual(out["counts"]["kinds"]["ctr"], 1)
        self.assertEqual(out["params"], {"tab": "todo", "kind": "striking"})
        self.assertEqual(len(out["week"]), 5)

    def test_long_query_list_is_paged(self):
        self.found = [row(f"trail pass question {n}", 50 - n) for n in range(30)]
        item = self.report()["items"][0]
        self.assertEqual((len(item["queries"]), item["query_count"]), (A.SHOWN, 30))
        rest = A.task_queries(self.ctx(), "striking", f"{HOST}/a", 2, 20)
        self.assertEqual((len(rest["rows"]), rest["pagination"]["total"]), (10, 30))
        self.assertEqual(A.task_queries(self.ctx(), "striking", "nope")["rows"], [])

    def test_priority_boost(self):
        TopicCluster.objects.create(site=self.site, name="Ltd", priority=True,
                                    rules=[{"field": "query", "op": "contains", "value": "limited"}])
        ContentGroup.objects.create(site=self.site, name="Calcs", priority=True,
                                    rules=[{"field": "page", "op": "contains", "value": "/calculators/"}])
        self.found = [row("limited edition trail pass", 100), row("other", 100, "/b"),
                      row("third", 100, "/calculators/x")]
        by = {i["page"]["label"]: (i["score"], i["priority"]) for i in self.report()["items"]}
        self.assertEqual(by, {"/a": (60.0, True), "/b": (40.0, False), "/calculators/x": (60.0, True)})

    def test_one_source_missing(self):
        self.found = [row("a", 100)]
        self.lost = common.Unavailable("no_history", "This report needs at least 2 months of data.")
        out = self.report()
        self.assertIsNone(out["unavailable"])
        self.assertEqual(out["counts"]["todo"], 1)
        self.assertIn("Content Decay Map: This report needs at least 2 months of data.", out["warnings"])
        self.assertFalse(out["partial"])

    def test_query_source_missing(self):
        self.found = common.Unavailable("not_synced")
        out = self.report()
        self.assertEqual(out["unavailable"]["code"], "not_synced")
        self.assertNotIn("items", out)

    def test_non_web(self):
        self.assertEqual(self.report("type=image")["unavailable"]["code"], "non_web")

    def test_heavy_part_is_cached(self):
        self.found = [row("a", 100)]
        cache.clear()
        self.assertEqual(A.action_report(self.ctx())["counts"]["todo"], 1)
        self.found = [row("b", 100, "/b")]
        A.set_status(self.site, self.user, "striking", f"{HOST}/a", "done", done_on="2026-11-12")
        out = A.action_report(self.ctx())
        self.assertEqual((out["counts"]["done"], out["items"]), (1, []))


class SetStatusTests(Base):
    def test_update_or_create(self):
        a = A.set_status(self.site, self.user, "striking", "q", "done", note="title rewritten")
        b = A.set_status(self.site, self.user, "striking", "q", "dismissed", note=None)
        self.assertEqual(a.pk, b.pk)
        b.refresh_from_db()
        self.assertEqual((b.status, b.note, b.user), ("dismissed", "title rewritten", self.user))
        self.assertEqual(OppAction.objects.count(), 1)
        for args in (("nope", "q", "done"), ("striking", "q", "later"), ("striking", "", "done"),
                     ("striking", None, "done"), ("striking", "x" * 3000, "done")):
            with self.subTest(args), self.assertRaises(ValueError):
                A.set_status(self.site, self.user, *args)


class LowValueTests(Mocked):
    def setUp(self):
        super().setUp()
        start = date(2026, 5, 14)
        rows = [
            ("/questions/a", start, 2, 600, 12.0), ("/questions/a", THROUGH, 1, 200, 10.0),
            ("/questions/b", start + timedelta(days=30), 0, 40, 30.0),
            ("/about", start, 5, 300, 8.0),
            ("/big", start, 6, 900, 3.0),
            ("/old", start - timedelta(days=1), 0, 500, 9.0),
            ("/zero", start, 0, 0, 0.0),
        ]
        for path, d, c, i, p in rows:
            GscPageDay.objects.create(site=self.site, date=d, page=f"{HOST}{path}", clicks=c, impressions=i,
                                      position=p)

    def low(self, qs="", **kw):
        return A.low_value(self.ctx(qs), **kw)

    def test_window_and_folders(self):
        out = self.low()
        self.assertEqual(out["window"], {"start": "2026-05-14", "end": "2026-11-13"})
        self.assertEqual(out["params"], {"max_clicks": 5, "months": 6})
        self.assertEqual(out["total"], 3)
        self.assertEqual([(g["name"], g["auto"], g["count"]) for g in out["groups"]],
                         [("/questions/", True, 2), ("/", True, 1)])
        a = out["groups"][0]["pages"][0]
        self.assertEqual((a["label"], a["clicks"], a["impressions"], a["position"]), ("/questions/a", 3, 800, 11.5))
        sug = {p["label"]: p["suggest"] for g in out["groups"] for p in g["pages"]}
        self.assertEqual(sug, {"/questions/a": "improve", "/about": "improve", "/questions/b": "remove"})

    def test_redirect_and_groups(self):
        ContentGroup.objects.create(site=self.site, name="Questions",
                                    rules=[{"field": "page", "op": "contains", "value": "/questions/"}])
        self.cannibal.return_value = (None, [conflict("q", 5, ("/questions/b", 0, 40), ("/big", 6, 30))], {})
        out = self.low()
        self.assertEqual([(g["name"], g["id"] is None) for g in out["groups"]],
                         [("Questions", False), ("/", True)])
        b = next(p for p in out["groups"][0]["pages"] if p["label"] == "/questions/b")
        self.assertEqual((b["suggest"], b["target"]), ("redirect", {"key": f"{HOST}/big", "label": "/big"}))

    def test_redirect_rules(self):
        self.site.brand_keywords = "trailco"
        self.site.save()
        found = [
            conflict("flat", 0, ("/questions/a", 0, 300), ("/big", 6, 30)),
            conflict("trailco", 9, ("/questions/a", 0, 300), ("/big", 6, 30)),
            conflict("no clicks", 9, ("/questions/b", 0, 40), ("/about", 0, 30)),
            conflict("small", 9, ("/about", 0, 20), ("/big", 6, 30)),
            conflict("main", 3, ("/about", 1, 200), ("/questions/a", 2, 50)),
            # 5 of 145 impressions: too small
            conflict("thin", 3, ("/questions/b", 0, 5), ("/big", 6, 30)),
        ]
        store = {(c["query"], p): a for c in found for p, a in c["pages"]}
        store[("other", f"{HOST}/questions/b")] = [0, 100, 500.0, 100]
        self.cannibal.return_value = (None, found, store)
        pages = {p["label"]: p for g in self.low()["groups"] for p in g["pages"]}
        self.assertEqual({k: p["suggest"] for k, p in pages.items()},
                         {"/questions/a": "improve", "/about": "redirect", "/questions/b": "remove"})
        self.assertEqual(pages["/about"]["target"]["label"], "/questions/a")

    def test_redirect_source_error(self):
        self.cannibal.side_effect = common.Unavailable("live_error")
        out = self.low()
        self.assertTrue(out["partial"])
        self.assertEqual(out["total"], 3)
        self.assertIn("Redirect suggestions are missing: Google did not return the data. Try again later.",
                      out["warnings"])

    def test_done_and_page_filter(self):
        A.set_status(self.site, self.user, "lowvalue", f"{HOST}/about", "done")
        out = self.low()
        self.assertEqual(out["total"], 2)
        out = self.low("f=page:contains:questions&f=query:contains:x")
        self.assertEqual(out["total"], 2)
        self.assertIn("Only page filters change the low-value pages.", out["warnings"])
        out = self.low(max_clicks=0)
        self.assertEqual([p["label"] for g in out["groups"] for p in g["pages"]], ["/questions/b"])

    def test_paging(self):
        out = self.low(page=2, per=2)
        self.assertEqual(out["pagination"], {"page": 2, "per": 2, "pages": 2, "total": 3})
        self.assertEqual([(g["name"], g["count"], len(g["pages"])) for g in out["groups"]], [("/", 1, 1)])

    def test_not_synced(self):
        GscPageDay.objects.all().delete()
        self.assertEqual(self.low()["unavailable"]["code"], "not_synced")


class ApiTests(Mocked):
    def url(self, name, *args):
        return reverse(f"rt:api:{name}", args=[DOMAIN, *args])

    def post(self, data, name="opps_action_items", *args, method="post"):
        return getattr(self.client, method)(self.url(name, *args), json.dumps(data), content_type="application/json")

    def test_logged_out(self):
        self.client.logout()
        self.assertEqual(self.post({"kind": "striking", "key": "a", "status": "done"}).status_code, 401)
        self.assertEqual(self.client.get(self.url("opps_action_export")).status_code, 401)

    def test_report(self):
        self.found = [row("a", 100)]
        resp = self.client.get(self.url("opps_action"))
        self.assertEqual(resp.status_code, 200)
        d = resp.json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["week"][0]["key"], f"{HOST}/a")
        self.assertEqual(d["items"][0]["score"], 40.0)
        for qs in ("tab=later", "kind=lowvalue", "page=x"):
            with self.subTest(qs):
                resp = self.client.get(self.url("opps_action") + "?" + qs)
                self.assertEqual((resp.status_code, resp.json()["error"]["code"]), (400, "bad_input"))

    def test_partial_not_cached(self):
        self.found = [row("a", 100)]
        self.lost = common.Unavailable("live_error")
        self.assertTrue(self.client.get(self.url("opps_action")).json()["partial"])
        self.lost = [fell("/old", 40)]
        d = self.client.get(self.url("opps_action")).json()
        self.assertFalse(d["partial"])
        self.assertEqual(d["counts"]["todo"], 2)

    def test_items_flow(self):
        self.found = [row("a", 100)]
        key = f"{HOST}/a"
        self.assertEqual(self.client.get(self.url("opps_action")).json()["counts"]["todo"], 1)
        resp = self.post({"kind": "striking", "key": key, "status": "done"})
        self.assertEqual(resp.status_code, 201)
        it = resp.json()["item"]
        self.assertEqual((it["kind"], it["key"], it["status"], it["note"]), ("striking", key, "done", ""))
        self.assertTrue(it["updated"].endswith("Z"))
        d = self.client.get(self.url("opps_action")).json()
        self.assertEqual((d["counts"]["todo"], d["counts"]["done"]), (0, 1))
        resp = self.post({"kind": "striking", "key": key, "status": "dismissed"})
        self.assertEqual((resp.status_code, resp.json()["item"]["id"]), (200, it["id"]))
        for bad in ({"kind": "x", "key": key, "status": "done"}, {"kind": "ctr", "key": key, "status": "x"},
                    {"kind": "ctr", "status": "done"}, {"kind": "ctr", "key": key, "status": "done", "note": 4}):
            with self.subTest(bad):
                self.assertEqual(self.post(bad).status_code, 400)
        resp = self.post({"note": "new title live"}, "opps_action_item", it["id"], method="patch")
        self.assertEqual(resp.json()["item"]["note"], "new title live")
        resp = self.post({"status": "done"}, "opps_action_item", it["id"], method="patch")
        self.assertEqual(resp.json()["item"]["status"], "done")
        self.assertEqual(self.post({}, "opps_action_item", it["id"], method="patch").status_code, 400)
        self.assertEqual(self.post({"status": "x"}, "opps_action_item", it["id"], method="patch").status_code, 400)
        other = Site.objects.create(name="Other", domain="other.example")
        theirs = OppAction.objects.create(site=other, kind="ctr", key="z", status="done")
        self.assertEqual(self.client.delete(self.url("opps_action_item", theirs.id)).status_code, 404)
        self.assertEqual(self.client.delete(self.url("opps_action_item", it["id"])).json(), {"ok": True})
        self.assertFalse(OppAction.objects.filter(pk=it["id"]).exists())
        self.assertEqual(self.client.get(self.url("opps_action")).json()["counts"]["todo"], 1)

    def test_csv(self):
        self.found = [row("=sum trail", 100, "/x")]
        resp = self.client.get(self.url("opps_action_export"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn(f'{DOMAIN}-action-', resp["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(resp.content.decode())))
        self.assertEqual(rows[0], A.PLAN_HEADER)
        self.assertEqual(rows[1][:10], ["To do", "Close to the top", 'Improve /x for "=sum trail"', "'=sum trail",
                                        f"{HOST}/x", "100", "Medium", "0.80", "40", "no"])
        self.assertIn("Answer more queries on the page: Add a heading", rows[1][11])
        self.assertEqual(rows[1][12], "'=sum trail")
        resp = self.client.get(self.url("opps_action_export") + "?tab=done")
        self.assertEqual(len(list(csv.reader(io.StringIO(resp.content.decode())))), 1)

    def test_lowvalue(self):
        GscPageDay.objects.create(site=self.site, date=THROUGH, page=f"{HOST}/thin", clicks=1, impressions=30,
                                  position=14)
        d = self.client.get(self.url("opps_action_lowvalue")).json()
        self.assertEqual(d["groups"][0]["pages"][0]["label"], "/thin")
        self.assertEqual(self.client.get(self.url("opps_action_lowvalue") + "?lp=x").status_code, 400)
        resp = self.client.get(self.url("opps_action_export") + "?part=lowvalue")
        rows = list(csv.reader(io.StringIO(resp.content.decode())))
        self.assertEqual(rows, [A.LOW_HEADER, ["/", f"{HOST}/thin", "1", "30", "14.0", "Improve", ""]])
        self.assertIn("low-value-pages-2026-05-14-2026-11-13.csv", resp["Content-Disposition"])
        self.post({"kind": "lowvalue", "key": f"{HOST}/thin", "status": "done"})
        self.assertEqual(self.client.get(self.url("opps_action_lowvalue")).json()["total"], 0)
