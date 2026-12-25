import json
from datetime import timedelta
from unittest import mock

import requests
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from competitors import triage
from competitors.check import group_sitewide
from competitors.diff import compare
from competitors.models import Change, CheckRun, Competitor, MonitoredPage, TriageCache
from tracker.models import Site

from .test_extract_diff import snap


def api_reply(labels):
    resp = mock.Mock()
    resp.raise_for_status = mock.Mock()
    results = [{"id": i, "label": label, "summary": "Summary %s" % i} for i, label in enumerate(labels, 1)]
    resp.json.return_value = {"choices": [{"message": {"content": json.dumps({"results": results})}}]}
    return resp


def fake_post(label="automated"):
    def post(url, **kwargs):
        items = json.loads(kwargs["json"]["messages"][1]["content"])["items"]
        return api_reply([label] * len(items))
    return post


@override_settings(DEEPSEEK_API_KEY="test-key", COMPETITORS_TRIAGE_MODEL="deepseek-chat")
class TriageTests(TestCase):
    def setUp(self):
        site = Site.objects.create(name="Mine", domain="mine.com", gsc_property="sc-domain:mine.com")
        self.comp = Competitor.objects.create(site=site, name="Example", domain="example.com")
        self.n = 0

    def new_run(self, pages_checked=100):
        return CheckRun.objects.create(competitor=self.comp, started=timezone.now(), pages_checked=pages_checked)

    def add_change(self, run, old_text, new_text, unchanged=""):
        self.n += 1
        page = MonitoredPage.objects.create(
            competitor=self.comp, url="https://example.com/p%s" % self.n, first_seen=timezone.now()
        )
        stats, rows, dh = compare(snap(main_text=unchanged + old_text), snap(main_text=unchanged + new_text))
        return Change.objects.create(
            competitor=self.comp, page=page, check_run=run, kind=Change.UPDATED, detected_at=timezone.now(),
            field_stats=stats, diff=rows, diff_hash=dh,
        )

    @override_settings(DEEPSEEK_API_KEY="")
    def test_missing_key_skips(self):
        run = self.new_run()
        self.add_change(run, "a", "b")
        with mock.patch("competitors.triage.requests.post") as post:
            stats = triage.triage_run(run)
        post.assert_not_called()
        self.assertEqual(stats["requests"], 0)
        self.assertEqual(run.changes.get().triage_label, Change.UNKNOWN)
        self.assertFalse(TriageCache.objects.exists())

    def test_batches_and_caches(self):
        run = self.new_run()
        for i in range(12):
            self.add_change(run, "old %s" % i, "new %s" % i)
        with mock.patch("competitors.triage.requests.post", side_effect=fake_post("meaningful")) as post:
            stats = triage.triage_run(run)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(stats["sent"], 12)
        self.assertEqual(TriageCache.objects.count(), 12)
        self.assertEqual(run.changes.filter(triage_label=Change.MEANINGFUL).count(), 12)
        sent = post.call_args_list[0].kwargs
        self.assertEqual(sent["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(sent["json"]["model"], "deepseek-chat")

        run2 = self.new_run()
        for i in range(12):
            self.add_change(run2, "old %s" % i, "new %s" % i)
        with mock.patch("competitors.triage.requests.post") as post:
            stats = triage.triage_run(run2)
        post.assert_not_called()
        self.assertEqual(stats["cached"], 12)
        self.assertEqual(run2.changes.filter(triage_label=Change.MEANINGFUL).count(), 12)

    def test_sitewide_group_sent_once_with_changed_lines_only(self):
        run = self.new_run(pages_checked=20)
        secret = "Unchanged body that must not be sent\n"
        for i in range(15):
            self.add_change(run, "Footer 2025", "Footer 2026 " + "x" * 500, unchanged="Page %s\n%s" % (i, secret))
        self.assertEqual(group_sitewide(run), 1)
        with mock.patch("competitors.triage.requests.post", side_effect=fake_post()) as post:
            triage.triage_run(run)
        self.assertEqual(post.call_count, 1)
        body = post.call_args.kwargs["json"]["messages"][1]["content"]
        items = json.loads(body)["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["pages"], 15)
        self.assertNotIn("Unchanged body", body)
        added = items[0]["fields"]["Page content"]["added"][0]
        self.assertTrue(added.endswith("...") and len(added) < 260)
        self.assertEqual(run.changes.filter(triage_label=Change.AUTOMATED).count(), 15)

    @override_settings(COMPETITORS_TRIAGE_MAX_ITEMS=3)
    def test_items_capped_biggest_first(self):
        run = self.new_run()
        for i in range(5):
            self.add_change(run, "old %s" % i, "new %s" % i + "\nextra" * i)
        with mock.patch("competitors.triage.requests.post", side_effect=fake_post("meaningful")) as post:
            stats = triage.triage_run(run)
        self.assertEqual((stats["sent"], stats["skipped"], post.call_count), (3, 2, 1))
        labelled = run.changes.filter(triage_label=Change.MEANINGFUL)
        self.assertEqual(sorted(c.field_stats["main_text"][1] for c in labelled), [3, 4, 5])
        self.assertEqual(run.changes.filter(triage_label=Change.UNKNOWN).count(), 2)

    @override_settings(COMPETITORS_TRIAGE_MAX_CHARS=500)
    def test_requests_split_by_size(self):
        run = self.new_run()
        for i in range(4):
            self.add_change(run, "old %s" % i, ("new %s " % i) + "y" * 600)
        with mock.patch("competitors.triage.requests.post", side_effect=fake_post()) as post:
            stats = triage.triage_run(run)
        self.assertEqual(stats["sent"], 4)
        self.assertGreater(post.call_count, 1)
        for call in post.call_args_list:
            body = call.kwargs["json"]["messages"][1]["content"]
            items = json.loads(body)["items"]
            self.assertEqual([it["id"] for it in items], list(range(1, len(items) + 1)))

    def test_api_error_leaves_unknown(self):
        run = self.new_run()
        self.add_change(run, "a", "b")
        with mock.patch("competitors.triage.requests.post", side_effect=requests.ConnectionError()):
            with self.assertLogs("competitors.triage", "ERROR"):
                triage.triage_run(run)
        self.assertEqual(run.changes.get().triage_label, Change.UNKNOWN)
        self.assertFalse(TriageCache.objects.exists())

    def test_bad_labels_ignored(self):
        run = self.new_run()
        self.add_change(run, "a", "b")
        with mock.patch("competitors.triage.requests.post", return_value=api_reply(["maybe"])):
            triage.triage_run(run)
        self.assertEqual(run.changes.get().triage_label, Change.UNKNOWN)

    def test_the_daily_job_forgets_old_answers(self):
        for n, days in enumerate((1, 89, 91)):
            hit = TriageCache.objects.create(diff_hash=str(n), label="automated", model="m")
            TriageCache.objects.filter(pk=hit.pk).update(created=timezone.now() - timedelta(days=days))
        self.comp.delete()
        call_command("check_competitors", stdout=mock.Mock())
        self.assertEqual(set(TriageCache.objects.values_list("diff_hash", flat=True)), {"0", "1"})
