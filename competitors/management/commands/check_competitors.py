import os
import time
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.db.models import Max
from django.utils import timezone

from competitors import conf, jobs, triage
from competitors.db import write
from competitors.models import CheckRun, Competitor, normalize_domain
from competitors.running import INTERRUPTED
from tracker.management.commands.sync import stoppable

POLL = 1
# too short to start
SHORTEST = 600


# longest since a finished check first
def in_order(competitors):
    runs = CheckRun.objects.filter(competitor__in=competitors).order_by()
    done = dict(runs.exclude(note=INTERRUPTED).values_list("competitor").annotate(Max("finished")))
    cut = {}
    for pk, started in runs.filter(note=INTERRUPTED).values_list("competitor", "started"):
        cut.setdefault(pk, []).append(started)

    def key(competitor):
        last = done.get(competitor.pk) or jobs.NEVER
        since = [t for t in cut.get(competitor.pk, ()) if t > last]
        # cut off twice, others first
        return max(since) if len(since) > 1 else last

    return sorted(competitors, key=key)


class Command(BaseCommand):
    help = "Check monitored competitor sites for page changes."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--site", help="tracker site domain")
        parser.add_argument("--competitor", type=int, help="competitor id")
        parser.add_argument("--max-pages", type=int)
        parser.add_argument("--no-triage", action="store_true")
        parser.add_argument("--here", action="store_true", help="check in this process, the job starts these itself")
        parser.add_argument("--seconds", type=int, help="time limit of one check, with --here")
        parser.add_argument("--places", help="locks kept by a check started from the app")

    def handle(self, *args, **opts):
        with stoppable():
            try:
                self.check_all(opts)
            except CommandError:
                self.next_one(opts)
                raise
            self.next_one(opts)

    # give the places back first
    def next_one(self, opts):
        if opts["places"]:
            for fd in opts["places"].split(","):
                os.close(int(fd))
            jobs.start_waiting()

    def check_all(self, opts):
        if not (opts["site"] or opts["competitor"]):
            write(triage.tidy)
        qs = Competitor.objects.filter(site__platform="").select_related("site__google_conn__owner", "site__bing_conn__owner")
        if opts["competitor"]:
            qs = qs.filter(pk=opts["competitor"])
        else:
            qs = qs.filter(active=True, site__active=True)
            if opts["site"]:
                qs = qs.filter(site__domain=normalize_domain(opts["site"]))
        if not qs.exists():
            if not (opts["site"] or opts["competitor"]):
                # daily timer, nothing set up
                self.stdout.write("Nothing to check.")
                return
            raise CommandError("No matching competitors.")
        failed = self.check_here(qs, opts) if opts["here"] else self.check_apart(qs, opts)
        if failed:
            raise CommandError("%s competitor checks failed." % failed)

    def check_apart(self, qs, opts):
        daily = not (opts["site"] or opts["competitor"])
        limit, margin = conf.get("MAX_RUN_SECONDS"), conf.get("KILL_MARGIN")
        places = jobs.at_once() if daily else 1
        end = time.monotonic() + (conf.get("JOB_SECONDS") if daily else limit + margin)
        extra = ["--max-pages", str(opts["max_pages"])] if opts["max_pages"] else []
        extra += ["--no-triage"] if opts["no_triage"] else []
        # stops with the daily sync
        waiting = jobs.in_turns(list(in_order(qs)))
        running, failed = {}, 0
        try:
            while waiting or running:
                close_old_connections()
                for proc, (c, since, kill_at) in list(running.items()):
                    if proc.poll() is None and time.monotonic() < kill_at:
                        continue
                    del running[proc]
                    failed += not self.finish(proc, c, since)
                seconds = int(min(limit, end - margin - time.monotonic()))
                if waiting and seconds < min(SHORTEST, limit - 1):
                    self.stdout.write("Out of time, %s checks left. They go first next time." % len(waiting))
                    waiting = []
                c = jobs.pick(waiting, [r[0] for r in running.values()]) if len(running) < places else None
                if c:
                    waiting.remove(c)
                    # removed or paused meanwhile
                    if qs.filter(pk=c.pk).exists():
                        since = timezone.now()
                        proc = jobs.child(["--here", "--competitor", str(c.pk), "--seconds", str(seconds), *extra])
                        running[proc] = (c, since, time.monotonic() + seconds + margin)
                elif running:
                    time.sleep(POLL)
                else:
                    for c in waiting:
                        self.stdout.write("%s: a check is already running" % c.domain)
                    waiting = []
        finally:
            for proc, (c, since, _) in running.items():
                self.finish(proc, c, since)
        return failed

    def finish(self, proc, competitor, since):
        code = proc.poll()
        if code is None:
            proc.kill()
            proc.wait()
        if code == 0:
            return True
        self.stderr.write("%s: %s" % (competitor.domain, "stopped" if code is None else "ended with code %s" % code))
        # killed checks cannot do this
        left = CheckRun.objects.filter(competitor=competitor, finished__isnull=True, started__gte=since)
        write(left.update, finished=timezone.now(), partial=True, note=INTERRUPTED)
        return False

    def check_here(self, qs, opts):
        # brings the AI libraries
        from competitors.check import Checker

        jobs.limit_self((opts["seconds"] or conf.get("MAX_RUN_SECONDS")) + conf.get("KILL_MARGIN") + 60)
        failed = 0
        # stops with the daily sync
        for competitor in in_order(qs):
            checker = Checker(
                competitor, max_pages=opts["max_pages"], triage=not opts["no_triage"], echo=self.stdout.write,
                seconds=opts["seconds"],
            )
            try:
                run = checker.execute()
            except Exception as exc:
                failed += 1
                self.stderr.write("%s: failed: %s" % (competitor.domain, exc))
                continue
            if run is None:
                continue
            kinds = Counter(run.changes.values_list("kind", flat=True))
            reasons = Counter(f["reason"] for f in run.failures)
            self.stdout.write(
                "%s: %s, found %s, checked %s, failed %s%s%s, changes %s %s, requests %s"
                % (
                    competitor.domain,
                    "baseline" if run.baseline else ("partial" if run.partial else "complete"),
                    run.pages_found,
                    run.pages_checked,
                    run.pages_failed,
                    " (%s)" % ", ".join("%s %s" % (r, n) for r, n in reasons.items()) if reasons else "",
                    ", capped" if run.capped else "",
                    sum(kinds.values()),
                    dict(kinds),
                    checker.fetcher.requests_made,
                )
            )
            if run.note:
                self.stdout.write("  note: %s" % run.note)
        return failed
