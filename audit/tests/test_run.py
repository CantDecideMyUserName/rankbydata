from datetime import timedelta
from io import StringIO
from subprocess import CompletedProcess, TimeoutExpired
from unittest import mock

from django.core.management import CommandError, call_command
from django.utils import timezone

from audit import report, run
from audit.models import Audit, Ignored, Problem
from competitors.models import CheckRun, Competitor
from competitors.tests.helpers import hold_check
from tracker.connections import service
from tracker.models import Site

from .base import HOME, AuditCase

COMMAND = "audit.management.commands.audit_sites"


class RunTests(AuditCase):
    def bad(self, path):
        return self.page(path, headings=[["h2", "x"]])

    def test_new_fixed_and_still_open(self):
        self.bad("/a")
        self.bad("/b")
        first = self.audit()
        self.assertEqual(report.summary(self.site, first)["new"], 0)
        self.check()
        self.page("/a")
        self.bad("/c")
        audit = self.audit()
        out = report.summary(self.site, audit)
        self.assertEqual((out["new"], out["fixed"]), (1, 1))
        self.assertEqual(self.open("h1_none").keys(), {"/b", "/c"})
        self.assertEqual([p.url for p in report.problems(self.site, "new", audit)], [f"{HOME}/c"])
        self.assertEqual([p.url for p in report.problems(self.site, "fixed", audit)], [f"{HOME}/a"])
        self.check()
        self.bad("/a")
        audit = self.audit()
        # back again counts as new
        self.assertEqual([p.url for p in report.problems(self.site, "new", audit)], [f"{HOME}/a"])
        self.assertEqual(report.summary(self.site, audit)["fixed"], 0)

    def test_the_same_check_twice_changes_nothing(self):
        self.bad("/a")
        self.audit()
        self.audit()
        self.assertEqual((Audit.objects.count(), Problem.objects.count()), (1, 1))
        self.page("/a")
        self.audit()
        self.assertEqual(Problem.objects.count(), 0)

    def test_a_check_that_could_not_run_fixes_nothing(self):
        self.page("/a")
        self.page("/gone", status=404)
        self.sitemap("/", "/a", "/gone")
        self.audit()
        self.check()
        self.sitemap("/", "/a", last_error="Timed out")
        self.audit()
        self.assertEqual(list(self.open("sitemap_gone")), ["/gone"])

    def test_the_first_look_at_a_kind_is_not_new(self):
        self.page("/gone", status=404)
        self.audit()
        self.check()
        self.sitemap("/", "/gone")
        audit = self.audit()
        self.assertEqual(list(self.open("sitemap_gone")), ["/gone"])
        self.assertEqual(report.summary(self.site, audit)["new"], 0)

    def test_the_number_moves_when_it_is_fixed(self):
        self.bad("/a")
        self.clicks("/a")
        self.assertEqual(report.summary(self.site, self.audit())["clean"], 1)
        self.check()
        self.page("/a")
        self.assertEqual(report.summary(self.site, self.audit())["clean"], 2)

    def test_worst_first_then_most_seen(self):
        self.page("/x", headings=[["h2", "x"]], robots="")
        self.page("/y", description="")
        self.page("/z", canonical="")
        self.page("/n", robots="noindex")
        for path, n in (("/x", 1), ("/y", 5), ("/z", 90), ("/n", 1)):
            self.clicks(path, clicks=n)
        out = report.summary(self.site, self.audit())
        self.assertEqual([c["kind"] for c in out["checks"] if c["state"] == "open"],
                         ["noindex_clicks", "h1_none", "canonical_none", "description_none"])

    def test_ignored(self):
        self.bad("/a")
        self.bad("/b")
        audit = self.audit()
        Ignored.objects.create(site=self.site, kind="h1_none", url=f"{HOME}/a",
                               url_hash=Problem.objects.get(url=f"{HOME}/a").url_hash)
        self.assertEqual(report.summary(self.site, audit)["ignored"], 1)
        self.assertEqual(report.problems(self.site).count(), 1)
        Ignored.objects.create(site=self.site, kind="h1_none")
        out = report.summary(self.site, audit)
        self.assertEqual(report.problems(self.site).count(), 0)
        self.assertEqual({c["kind"]: c["state"] for c in out["checks"]}["h1_none"], "ignored")

    def test_task(self):
        self.assertEqual(report.task("h1_none", pages=3)["title"], "Pages without a main heading")
        self.assertIn("/a", report.task("h1_none", f"{HOME}/a")["title"])

    def test_due(self):
        self.assertTrue(run.due(self.own))
        self.audit()
        self.assertFalse(run.due(self.own))
        self.check()
        self.assertTrue(run.due(self.own))
        end = hold_check(self, self.own)
        CheckRun.objects.create(competitor=self.own, started=timezone.now())
        self.assertFalse(run.due(self.own))
        end()
        self.assertTrue(run.due(self.own))

    def test_command(self):
        self.bad("/a")
        out = StringIO()

        def child(cmd, **kw):
            call_command(*cmd[2:], stdout=out)
            return CompletedProcess(cmd, 0)

        with mock.patch(f"{COMMAND}.subprocess.run", side_effect=child), mock.patch(f"{COMMAND}.jobs.limit_self"):
            call_command("audit_sites", stdout=out)
            self.assertEqual(out.getvalue(), "mine.com: 2 pages, 1 problems\n")
            out = StringIO()
            call_command("audit_sites", stdout=out)
            self.assertEqual(out.getvalue(), "")

    def test_one_bad_site_ends_alone(self):
        for name in ("a", "b", "c"):
            site = Site.objects.create(name=name, domain=f"{name}.com")
            own = Competitor.objects.create(site=site, name=name, domain=f"{name}.com", is_own_site=True)
            CheckRun.objects.create(competitor=own, started=self.at, finished=self.at, pages_checked=1)
        err, codes = StringIO(), {"a.com": -14, "b.com": None, "c.com": 1, "mine.com": 0}

        def child(cmd, **kw):
            code = codes.pop(Competitor.objects.get(pk=cmd[-1]).domain)
            if code is None:
                raise TimeoutExpired(cmd, kw["timeout"])
            return CompletedProcess(cmd, code)

        with mock.patch(f"{COMMAND}.subprocess.run", side_effect=child):
            with self.assertRaisesMessage(CommandError, "3 audits failed."):
                call_command("audit_sites", stderr=err)
        self.assertEqual(codes, {})
        self.assertEqual(sorted(err.getvalue().splitlines()), [
            "a.com: ended with code -14", "b.com: ended with code none, stopped", "c.com: ended with code 1"])

    def test_the_button_has_the_same_limits(self):
        run.start(self.site)
        args = self.spawn.call_args.args[0]
        with mock.patch(f"{COMMAND}.jobs.limit_self") as limit:
            call_command(*args, stdout=StringIO())
        limit.assert_called_once_with(600)
        self.assertEqual(Audit.objects.count(), 1)
        with mock.patch(f"{COMMAND}.jobs.limit_self"), mock.patch(f"{COMMAND}.audit_site", side_effect=MemoryError):
            with self.assertRaisesMessage(CommandError, "1 audits failed."):
                call_command(*args, stderr=StringIO())

    def test_one_at_a_time(self):
        import os
        fd = service.lock(service.site_lock("audit", self.site.pk))
        try:
            self.assertTrue(run.running(self.site))
            self.assertIsNone(self.audit())
        finally:
            os.close(fd)
        self.assertFalse(run.running(self.site))

    def test_old_rows_go(self):
        self.bad("/a")
        self.audit()
        self.check()
        self.page("/a")
        self.audit()
        Problem.objects.update(fixed=timezone.now() - timedelta(days=100))
        self.check()
        self.audit()
        self.assertFalse(Problem.objects.exists())
