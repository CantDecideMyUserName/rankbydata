import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.db import DatabaseError
from django.http import QueryDict
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from competitors.models import Competitor
from prepared import build, store
from prepared.models import Report
from tracker.api import common, engine
from tracker.api.computed import remember
from tracker.api.opps_action import _material
from tracker.models import (
    AlertSetting, ContentGroup, GoogleConnection, GscQueryDay, Keyword, OppAction, SavedFilter, Site, SyncRun,
    TopicCluster,
)
from tracker.sources import ga4, offline
from tracker.tests.test_today import DOMAIN, LAST, SECOND, fill

ROUTES = ("queries/", "pages/", "chart/", "clusters/", "counting/", "expand/queries/", "opps/action/", "opps/striking/",
          "opps/cannibal/", "opps/decay/", "opps/decay/heatmap/", "opps/ctr/", "opps/action/lowvalue/",
          "opps/noclicks/", "opps/gems/")
AGAIN = mock.patch("tracker.api.computed.compute", side_effect=AssertionError("worked out again"))


def synced(site, **values):
    run = SyncRun.objects.create(site=site, source="gsc", ok=True)
    SyncRun.objects.filter(pk=run.pk).update(**{"finished": timezone.now(), **values})
    return run


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("owner", password="pw-test-123")
        conn = GoogleConnection.objects.create(owner=cls.user, name="Mine", client_email="a@example.com", secret="x")
        cls.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                       google_conn=conn, brand_keywords="acme")
        fill(cls.site, clicks=lambda k: 70 if k < 7 else 100)
        TopicCluster.objects.create(site=cls.site, name="Calc", priority=True,
                                    rules=[{"field": "query", "op": "contains", "value": "calculator"}])

    def setUp(self):
        cache.clear()
        synced(self.site)
        self.enterContext(mock.patch.object(store, "MIN_MS", 0))
        self.client.force_login(self.user)

    def get(self, path, domain=DOMAIN):
        # another worker starts empty
        cache.clear()
        return self.client.get(f"/api/s/{domain}/{path}")

    def live(self, path):
        with mock.patch.object(store, "load", return_value=None):
            return self.get(path).json()


class SameAnswerTests(Base):
    def test_prepared_equals_live(self):
        build.prepare_site(self.site)
        with AGAIN:
            ready = {p: self.get(p).json() for p in (*ROUTES, "today/")}
        for path, body in ready.items():
            self.assertTrue(body["ok"], path)
            self.assertEqual(body, self.live(path), path)

    def test_first_visit_keeps_the_answer_for_the_next_worker(self):
        first = self.get("queries/").json()
        with AGAIN:
            self.assertEqual(self.get("queries/").json(), first)

    def test_other_parameters_are_another_answer(self):
        self.get("queries/")
        self.assertEqual(len(self.get("queries/?limit=1").json()["rows"]), 1)
        self.assertEqual(self.get("queries/?f=query:contains:guide").json()["total_rows"], 1)
        self.assertEqual(self.get("queries/").json()["total_rows"], 2)

    def test_every_default_opens(self):
        site = Site.objects.get(pk=self.site.pk)
        site.bing_site_url, site.ga4_property = "https://trail.example/", "properties/1"
        paths = build.default_paths(site)
        self.assertTrue([p for p in paths if p.startswith("ga4/")] and [p for p in paths if "cluster:" in p])
        with mock.patch("tracker.sources.ga4.live_report", side_effect=ga4.LiveError("off")):
            for path in paths:
                self.assertEqual(build._open(self.site, path).status_code, 200, path)


class NeverStaleTests(Base):
    def test_new_data(self):
        self.get("queries/")
        for n, ok in enumerate((True, False), 3):
            GscQueryDay.objects.create(site=self.site, date=LAST, query=f"fresh {n}", clicks=9, impressions=90,
                                       position=3)
            synced(self.site, ok=ok)
            self.assertEqual(self.get("queries/").json()["total_rows"], n)

    def test_changed_settings(self):
        rules = [{"field": "query", "op": "contains", "value": "guide"}]
        for path, change in (
            ("clusters/", lambda: TopicCluster.objects.update(rules=rules)),
            ("queries/", lambda: Keyword.objects.create(site=self.site, text="trail pass guide online")),
            ("opps/ctr/", lambda: Site.objects.filter(pk=self.site.pk).update(brand_keywords="trail")),
            ("pages/", lambda: ContentGroup.objects.create(site=self.site, name="G", priority=True, rules=[
                {"field": "page", "op": "contains", "value": "calculator"}])),
        ):
            before = self.get(path).json()
            change()
            after = self.get(path).json()
            self.assertNotEqual(after, before, path)
            self.assertEqual(after, self.live(path), path)

    def test_competitors_and_the_day_count(self):
        before = store.site_version(self.site)
        Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        self.assertNotEqual(store.site_version(self.site), before)
        today = _material(self.site)
        with mock.patch("tracker.api.opps_action.timezone.localdate", return_value=LAST):
            self.assertNotEqual(_material(self.site), today)

    def test_done_and_dismissed_tasks(self):
        plan = self.get("opps/action/").json()
        for n, status in enumerate(("done", "dismissed"), 1):
            item = plan["items"][n - 1]
            OppAction.objects.create(site=self.site, kind=item["kind"], key=item["key"], status=status)
            counts = self.get("opps/action/").json()["counts"]
            self.assertEqual((counts["todo"], counts[status]), (plan["counts"]["todo"] - n, 1))
        OppAction.objects.all().delete()
        self.assertEqual(self.get("opps/action/").json()["counts"], plan["counts"])

    def test_new_rules_in_the_code(self):
        self.get("opps/action/")
        with mock.patch.object(store, "code_version", return_value="next"), \
                mock.patch("tracker.api.computed.compute", return_value={"ok": True, "new": 1}):
            self.assertEqual(self.get("opps/action/").json(), {"ok": True, "new": 1})

    def test_nothing_is_kept_during_a_sync(self):
        run = SyncRun.objects.create(site=self.site, source="gsc")
        self.get("queries/")
        self.assertEqual(build.prepare_site(self.site), 0)
        self.assertFalse(Report.objects.exists())
        # a run that died
        SyncRun.objects.filter(pk=run.pk).update(started=timezone.now() - timedelta(hours=7))
        self.get("queries/")
        self.assertTrue(Report.objects.exists())

    def test_sync_that_ends_while_working_it_out(self):
        from tracker.api import computed

        real = computed.compute

        def slow(*args):
            body = real(*args)
            synced(self.site)
            return body

        with mock.patch.object(computed, "compute", slow):
            self.get("queries/")
        self.assertFalse(Report.objects.exists())

    def test_never_synced(self):
        SyncRun.objects.all().delete()
        self.assertTrue(self.get("queries/").json()["ok"])
        self.assertFalse(Report.objects.exists())

    def test_live_and_failed_answers_are_not_kept(self):
        for body in ({"live": True}, {"partial": True}, {"unavailable": {"code": "live_error", "message": "x"}}):
            with mock.patch("tracker.api.computed.compute", return_value={"ok": True, **body}):
                self.get("queries/")
            self.assertFalse(Report.objects.exists(), body)

    def test_report_that_hides_a_google_error_is_not_kept(self):
        def quiet(*args):
            offline.note("google")
            return {"ok": True, "warnings": ["Pages are not available."]}

        with mock.patch("tracker.api.computed.compute", quiet):
            self.get("opps/striking/")
        self.assertFalse(Report.objects.exists())


class OtherPersonTests(Base):
    def setUp(self):
        super().setUp()
        self.other = User.objects.create_user("other", password="pw-test-123")
        conn = GoogleConnection.objects.create(owner=self.other, name="His", client_email="b@example.com", secret="x")
        self.his = Site.objects.create(name="Tents", domain=SECOND, gsc_property=f"sc-domain:{SECOND}", google_conn=conn)
        fill(self.his, days=70, clicks=lambda k: 30)
        synced(self.his)

    def test_each_person_sees_only_his_own(self):
        for site in (self.site, self.his):
            build.prepare_site(site)
        paths = (*ROUTES, "today/")
        for user, domain, foreign in ((self.user, DOMAIN, SECOND), (self.other, SECOND, DOMAIN)):
            self.client.force_login(user)
            with AGAIN:
                mine = {p: self.get(p, domain).json() for p in paths}
            self.assertNotIn(foreign, json.dumps(mine))
            for path in paths:
                self.assertEqual(self.get(path, foreign).status_code, 404, path)

    # fails without the site check
    def test_stored_answer_belongs_to_one_site(self):
        self.get("queries/")
        row = Report.objects.get(ask__name="queries")
        self.assertIsNotNone(store.load(self.site, row.ask, row.version))
        self.assertIsNone(store.load(self.his, row.ask, row.version))
        with mock.patch.object(store, "site_version", return_value="same"):
            self.get("queries/")
            self.client.force_login(self.other)
            clicks = [r["cur"]["clicks"] for r in self.get("queries/", SECOND).json()["rows"]]
            self.assertEqual(clicks, [28 * 18, 28 * 12])

    def test_personal_choices_stay_personal(self):
        mine = SavedFilter.objects.create(user=self.user, name="Guide", params="f=query:contains:guide")
        self.assertEqual(self.get(f"queries/?f=saved:{mine.pk}").json()["total_rows"], 1)
        self.assertFalse(Report.objects.exists())
        build.prepare_site(self.site)
        AlertSetting.objects.create(user=self.user, site=self.site, drop_pct=30, min_clicks=300)
        self.assertEqual(self.get("today/").json()["drops"]["pages"]["big"], 1)


class PartTests(Base):
    def ctx(self, query="", site=None, user=None):
        eng = engine.load("google")
        return eng.context.build_context(site or self.site, eng.state.parse_state(QueryDict(query)),
                                         user=user or self.user)

    def part(self, value, query="", **kw):
        cache.clear()
        return remember(self.ctx(query, **kw), "plan", lambda: value)

    def test_worked_out_once_until_something_changes(self):
        self.assertEqual(self.part({"rows": (1, 2)}), {"rows": [1, 2]})
        self.assertEqual(self.part("other"), {"rows": [1, 2]})
        self.assertEqual(self.part("other", "range=3m"), "other")
        # a finished task changes nothing
        OppAction.objects.create(site=self.site, kind="striking", key="x", status="done")
        self.assertEqual(self.part("other"), {"rows": [1, 2]})
        synced(self.site)
        self.assertEqual(self.part("newer"), "newer")

    def test_not_shared_between_sites_or_through_saved_filters(self):
        his = Site.objects.create(name="Tents", domain=SECOND, gsc_property=f"sc-domain:{SECOND}")
        fill(his, days=70, clicks=lambda k: 30)
        synced(his)
        self.part("mine")
        with mock.patch.object(store, "site_state", return_value=(1, "same")):
            self.part("mine")
            self.assertEqual(self.part("his", site=his), "his")
        saved = SavedFilter.objects.create(user=self.user, name="Guide", params="f=query:contains:guide")
        count = Report.objects.count()
        self.part("personal", f"f=saved:{saved.pk}")
        self.assertEqual(Report.objects.count(), count)

    def test_google_call_inside_a_part_is_seen_outside(self):
        with offline.watch() as asked:
            remember(self.ctx(), "plan", lambda: offline.note("google"))
        self.assertEqual(asked, ["google"])
        self.assertFalse(Report.objects.exists())

    def test_failed_part_is_not_kept(self):
        for n in (1, 2):
            self.assertEqual(remember(self.ctx(), "plan", lambda n=n: n, keep=lambda out: False), n)
        self.assertFalse(Report.objects.exists())


class TogetherTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def run_four(self, compute):
        with ThreadPoolExecutor(4) as pool:
            return [f.exception() or f.result() for f in [pool.submit(common.cached, "k", compute) for _ in range(4)]]

    def test_same_question_is_worked_out_once(self):
        done = []

        def slow():
            time.sleep(0.05)
            done.append(1)
            return {"n": len(done)}

        self.assertEqual(self.run_four(slow), [{"n": 1}] * 4)
        self.assertEqual(common._busy, {})

    def test_an_error_does_not_block_the_next(self):
        def broken():
            raise ValueError("no")

        self.assertTrue(all(isinstance(e, ValueError) for e in self.run_four(broken)))
        self.assertEqual(common.cached("k", lambda: common.cached("k", lambda: 5)), 5)
        self.assertEqual(common._busy, {})


class UpkeepTests(Base):
    def test_what_people_open_is_made_again(self):
        path = "queries/?limit=1&range=3m"
        self.get(path)
        self.get("queries/?range=custom&start=2026-10-01&end=2026-10-20")
        old = next(r for r in Report.objects.all() if "custom" not in r.ask["query"])
        synced(self.site)
        build.prepare_site(self.site, defaults=False)
        row = Report.objects.get()
        self.assertEqual((row.pk, row.ask), (old.pk, old.ask))
        self.assertNotEqual(row.version, old.version)
        with AGAIN:
            self.assertEqual(len(self.get(path).json()["rows"]), 1)

    def test_unused_reports_go(self):
        self.get("queries/?limit=3")
        Report.objects.update(used=timezone.localdate() - timedelta(days=15))
        build.prepare_site(self.site, defaults=False)
        self.assertFalse(Report.objects.exists())

    def test_reading_marks_it_as_used(self):
        self.get("queries/")
        Report.objects.update(used=timezone.localdate() - timedelta(days=3))
        self.get("queries/")
        self.assertEqual(Report.objects.get().used, timezone.localdate())

    def test_one_failing_report_does_not_stop_the_rest(self):
        real = build._open

        def some(site, path):
            if path.startswith("queries"):
                raise RuntimeError("broken")
            return real(site, path)

        with mock.patch.object(build, "_open", some), self.assertLogs("prepared.build", "ERROR"):
            self.assertGreater(build.prepare_site(self.site), 10)

    def test_page_works_when_the_store_does_not(self):
        with mock.patch("prepared.store.Report.objects.update_or_create", side_effect=DatabaseError("locked")), \
                self.assertLogs("prepared.store", "WARNING"):
            self.assertTrue(self.get("queries/").json()["ok"])

    def test_command_and_sync(self):
        out = StringIO()
        call_command("prepare_reports", site=[DOMAIN], stdout=out)
        self.assertIn("reports ready", out.getvalue())
        self.assertTrue(Report.objects.filter(site=self.site).exists())
        with mock.patch("tracker.management.commands.sync.prepare_site") as ready, \
                mock.patch("tracker.management.commands.sync.Command.run_source", return_value=[]):
            call_command("sync", site=[DOMAIN], source=["gsc"], stdout=out)
            call_command("sync", site=[DOMAIN], source=["gsc"], no_reports=True, stdout=out)
        self.assertEqual([c.args[0] for c in ready.call_args_list], [self.site])
