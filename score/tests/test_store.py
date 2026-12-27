import csv
import io
import json
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from accounts import removal
from measure.tests.base import START, SiteMixin
from score import store
from score.models import SiteScore
from tracker.mcp import auth
from tracker.models import BingConnection, ContentGroup, GscPageDay, GscQueryPageDay, GscSiteDay, Site, SyncRun

HOST = "https://shop.example"


class Base(SiteMixin, TestCase):
    def star(self, rules=None, name="Shop pages"):
        rules = rules or [{"field": "page", "op": "contains", "value": "/shop/"}]
        return ContentGroup.objects.create(site=self.site, name=name, priority=True, rules=rules)

    def pages(self, days, last, path="/shop/a", clicks=20):
        self.page(path, days, last, clicks=clicks)

    def get(self, path):
        r = self.client.get(f"/api/{path}")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()


class CountTests(Base):
    def test_score_and_the_one_of_last_month(self):
        last = self.history(200, lambda n: 100 if n < 186 else 40)
        row = store.count(self.site)
        self.assertEqual((row.day, row.trend, row.starred_reason), (last, "falling", "Not set"))
        self.assertTrue(40 < row.now < 90, row.now)
        old = SiteScore.objects.get(day=last - timedelta(days=28))
        self.assertGreater(old.now, 95)
        self.assertEqual(store.for_sites([self.site])[self.site.pk], {
            "now": row.now, "starred": None, "trend": "falling", "reason": "", "before": old.now,
            "day": last.isoformat()})

    def test_same_day_is_one_row_and_old_rows_go(self):
        last = self.history(200)
        for ago in (89, 90, 91, 200):
            SiteScore.objects.create(site=self.site, day=last - timedelta(days=ago), now=5)
        SiteScore.objects.create(site=self.site, day=last + timedelta(days=3), now=5)
        store.count(self.site)
        store.count(self.site)
        self.assertEqual([(last - r.day).days for r in SiteScore.objects.all()], [0, 28, 89, 90])

    def test_no_made_up_numbers(self):
        def reason():
            return store.for_sites([self.site])[self.site.pk]["reason"]
        self.assertEqual(reason(), "No Google data yet.")
        self.assertIsNone(store.count(self.site))
        self.history(30)
        self.assertEqual(reason(), "Counted after the next sync.")
        store.count(self.site)
        self.assertEqual(reason(), "Needs 8 weeks of Google data, has 4 weeks.")
        Site.objects.filter(pk=self.site.pk).update(gsc_property="")
        SiteScore.objects.all().delete()
        self.site.refresh_from_db()
        self.assertEqual(reason(), "Google Search Console is not connected.")
        self.assertIsNone(store.count(self.site))

    def test_a_site_removed_during_its_sync(self):
        self.history(100)
        found = store.measure(self.site)
        Site.objects.filter(pk=self.site.pk).delete()
        with mock.patch("score.store.measure", return_value=found):
            self.assertIsNone(store.count(self.site))
        self.assertFalse(SiteScore.objects.exists())

    def test_unfinished_day_is_left_out(self):
        last = self.history(150)
        at = datetime(last.year, last.month, last.day, 20, tzinfo=timezone.utc)
        SyncRun.objects.create(site=self.site, source="gsc", ok=True, started=at, finished=at)
        SyncRun.objects.filter(site=self.site).update(started=at)
        row = store.count(self.site)
        self.assertLess(row.day, last)

    def test_a_site_that_vanished_goes_to_zero(self):
        last = self.history(300)
        at = datetime(last.year, last.month, last.day, 20, tzinfo=timezone.utc) + timedelta(days=120)
        SyncRun.objects.create(site=self.site, source="gsc", ok=True, finished=at)
        SyncRun.objects.update(started=at)
        row = store.count(self.site)
        self.assertGreater(row.day, last + timedelta(days=100))
        self.assertLess(row.now, 15)
        # a broken connection says nothing
        SyncRun.objects.update(ok=False)
        self.assertEqual(store.count(self.site).day, last)

    def test_starred_pages_have_their_own_score(self):
        last = self.history(200)
        self.pages(200, last, "/blog/b", 50)
        self.pages(160, last - timedelta(days=40))
        self.star()
        row = store.count(self.site)
        self.assertGreater(row.now, 95)
        self.assertLess(row.starred, 40)
        got = self.get("s/shop.example/score/")
        self.assertEqual(got["starred"], {"now": row.starred, "trend": row.starred_trend, "reason": ""})

    def test_starred_group_with_a_query_rule(self):
        last = self.history(200)
        self.pages(200, last)
        self.pages(200, last, "/blog/b", 50)
        GscQueryPageDay.objects.bulk_create([GscQueryPageDay(
            site=self.site, date=last, query="red shoes", page=f"{HOST}/shop/a", clicks=1, impressions=9, position=2)])
        group = self.star([{"field": "query", "op": "contains", "value": "shoes"}])
        found = store.starred_days(self.site, [group], START, last)
        self.assertEqual((len(found), set(found.values())), (200, {20}))

    def test_other_rules_are_never_shown_as_old_numbers(self):
        last = self.history(200)
        self.pages(200, last)
        group = self.star()
        self.assertIsNotNone(store.count(self.site).starred)
        ContentGroup.objects.filter(pk=group.pk).update(rules=[{"field": "page", "op": "contains", "value": "/x/"}])
        self.assertIsNone(store.for_sites([self.site])[self.site.pk]["starred"])
        # the site's own page counts again
        got = self.get("s/shop.example/score/")["starred"]
        self.assertEqual((got["now"], got["reason"]), (None, "Too few clicks. Needs 50 in 28 days."))
        ContentGroup.objects.filter(pk=group.pk).update(priority=False)
        self.assertEqual(self.get("s/shop.example/score/")["starred"], {"now": None, "trend": None, "reason": "Not set"})


class ShownCase(Base):
    def setUp(self):
        super().setUp()
        self.last = self.history(200, lambda n: 100 if n < 186 else 40)
        self.site2 = Site.objects.create(name="Two", domain="two.example", gsc_property="sc-domain:two.example",
                                         bing_conn=self.conn)
        bob = User.objects.create_user("bob")
        self.other = Site.objects.create(name="Bob", domain="bob.example", gsc_property="sc-domain:bob.example",
                                         bing_conn=BingConnection.objects.create(owner=bob, secret="x"))
        SiteScore.objects.create(site=self.other, day=self.last, now=33, trend="falling")
        store.count(self.site)


class ShownTests(ShownCase):
    def test_the_four_lengths_in_plain_words(self):
        got = self.get("s/shop.example/score/")
        self.assertEqual([x["name"] for x in got["lengths"]],
                         ["Last 12 months", "Last 3 months", "Last 28 days", "Last 7 days"])
        year, week = got["lengths"][0], got["lengths"][3]
        self.assertEqual((year["percent"], year["note"]), (None, "After 15 months of data"))
        self.assertEqual((week["percent"], week["clicks"], week["best"]), (40, 280, 700))
        self.assertEqual((got["same_weeks_last_year"], got["days_evened_out"]), (False, 0))

    def test_shown_before_the_first_count(self):
        was = self.get("s/shop.example/score/")
        SiteScore.objects.filter(site=self.site).delete()
        self.assertEqual(self.get("s/shop.example/score/"), was)
        # reading saves nothing
        self.assertFalse(SiteScore.objects.filter(site=self.site).exists())
        got = self.get("s/two.example/score/")
        self.assertEqual((got["now"], got["reason"], got["lengths"]), (None, "No Google data yet.", []))

    def test_only_own_sites(self):
        self.assertEqual(self.client.get("/api/s/bob.example/score/").status_code, 404)
        cards = {c["domain"]: c["score"] for c in self.get("overview/cards/")["cards"]}
        self.assertEqual(set(cards), {"shop.example", "two.example"})
        self.assertEqual((cards["shop.example"]["trend"], cards["two.example"]["now"]), ("falling", None))
        self.assertEqual(Client().get("/api/s/shop.example/score/").status_code, 401)

    def test_the_list_counts_nothing(self):
        SiteScore.objects.filter(site=self.site).delete()
        with mock.patch("score.formula.judge", side_effect=AssertionError):
            cards = {c["domain"]: c["score"] for c in self.get("overview/cards/")["cards"]}
        self.assertEqual(cards["shop.example"]["reason"], "Counted after the next sync.")

    def test_only_google_cards_have_one(self):
        self.assertTrue(all(c["score"] is None for c in self.get("overview/cards/?source=bing")["cards"]))

    def test_more_sites_ask_nothing_more(self):
        def asked():
            with CaptureQueriesContext(connection) as seen:
                store.for_sites(list(Site.objects.filter(bing_conn=self.conn)))
            return len(seen)
        before = asked()
        for n in range(5):
            Site.objects.create(name=f"s{n}", domain=f"s{n}.example", gsc_property="x", bing_conn=self.conn)
        self.assertEqual(asked(), before)


class ToolTests(ShownCase):
    def tool(self, name="get_site_scores", **args):
        raw = auth.new_key(self.me, "k", level="read")[1]
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        r = Client().post("/mcp/", json.dumps(body), content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw}")
        return r.json()["result"]

    def test_lowest_first_and_nobody_elses(self):
        GscSiteDay.objects.bulk_create([GscSiteDay(site=self.site2, date=START + timedelta(days=n), clicks=90, impressions=99,
                                                   position=3) for n in range(200)])
        store.count(self.site2)
        got = self.tool()["structuredContent"]
        self.assertEqual([s["domain"] for s in got["sites"]], ["shop.example", "two.example"])
        self.assertLess(got["sites"][0]["now"], got["sites"][1]["now"])
        one = self.tool(domain="shop.example")["structuredContent"]["sites"][0]
        self.assertEqual((one["domain"], one["lengths"][3]["percent"]), ("shop.example", 40))
        cards = self.tool("get_sites_overview")["structuredContent"]["cards"]
        self.assertEqual({c["domain"]: c["score"]["now"] for c in cards}, {s["domain"]: s["now"] for s in got["sites"]})
        res = self.tool(domain="bob.example")
        self.assertTrue(res["isError"])
        self.assertIn("Site not found: bob.example", res["content"][0]["text"])


class SyncTests(Base):
    def run_sync(self, *args):
        with mock.patch("tracker.sync.sync_gsc", return_value=SyncRun(ok=True)), \
                mock.patch("tracker.sync.sync_gsc_extra", return_value=[]), \
                mock.patch("tracker.management.commands.sync.record_runs"), \
                mock.patch("tracker.management.commands.sync.prepare_site") as ready:
            out = io.StringIO()
            call_command("sync", "--site", "shop.example", "--source", "gsc", *args, stdout=out)
        return ready, out.getvalue()

    def test_counted_after_each_sync(self):
        self.history(100)
        self.run_sync("--no-reports")
        self.assertFalse(SiteScore.objects.exists())
        self.run_sync()
        self.assertEqual(SiteScore.objects.count(), 2)

    def test_a_fault_never_stops_the_sync(self):
        self.history(100)
        with mock.patch("score.store.count", side_effect=ValueError), self.assertLogs("score.store", "ERROR"):
            ready, out = self.run_sync()
        self.assertTrue(ready.called)
        self.assertIn("shop.example: score not counted, ValueError", out)

    def test_the_command(self):
        self.history(100)
        out = io.StringIO()
        call_command("score_sites", stdout=out)
        self.assertIn("1 counted, 0 without Google data, 0 failed", out.getvalue())
        self.assertRegex(out.getvalue(), r"shop\.example +\d+ steady")


class LeavingTests(Base):
    def setUp(self):
        super().setUp()
        self.history(100)
        store.count(self.site)
        bob = User.objects.create_user("bob")
        self.other = Site.objects.create(name="Bob", domain="bob.example",
                                         bing_conn=BingConnection.objects.create(owner=bob, secret="x"))
        SiteScore.objects.create(site=self.other, day=START, now=33)

    def test_in_the_download(self):
        with tempfile.TemporaryDirectory() as folder, override_settings(EXPORT_DIR=Path(folder) / "exports"), \
                mock.patch("tracker.connections.service.spawn"):
            self.client.post("/api/account/export/", "{}", content_type="application/json")
            call_command("account_export", "--user", str(self.me.pk))
            res = self.client.get("/api/account/export/file/")
            zf = zipfile.ZipFile(io.BytesIO(b"".join(res.streaming_content)))
        name = next(n for n in zf.namelist() if "score" in n)
        rows = list(csv.DictReader(io.StringIO(zf.read(name).decode())))
        self.assertEqual((name, len(rows)), ("sites/shop.example/site_score.csv", 2))
        self.assertNotIn("33", {r["now"] for r in rows})

    def test_gone_with_the_site(self):
        removal.remove_site(self.site)
        removal.purge_sites()
        self.assertEqual([s.site.domain for s in SiteScore.objects.all()], ["bob.example"])

    def test_gone_with_the_command(self):
        Site.objects.filter(pk=self.site.pk).update(active=False)
        call_command("delete_site", "--site", "shop.example", stdout=io.StringIO())
        self.assertEqual([s.site.domain for s in SiteScore.objects.all()], ["bob.example"])
