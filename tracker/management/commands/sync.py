import signal
import threading
from contextlib import contextmanager

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from django.db.models import Max, Q

from prepared.build import prepare_site
from tracker import parallel, sync, sync_bing, sync_clarity, sync_ga4
from tracker.management.commands import fetch_google_updates
from tracker.models import Site, SyncRun
from tracker.connections.service import record_runs
from tracker.sources import creds, gsc_live, limits

SITE_SECONDS = 30 * 60
BACKFILL_SECONDS = 3 * 3600
# the timer: every 6 hours
JOB_SECONDS = 5 * 3600
FAILED_WAIT = 12 * 3600
PREPARING = threading.BoundedSemaphore(2)
ALIASES = {"querypage": "query_page", "query-page": "query_page"}


def parse_datasets(value):
    names = []
    for raw in value.split(","):
        name = ALIASES.get(raw.strip().lower(), raw.strip().lower())
        if not name:
            continue
        if name != "core" and name not in sync.DATASETS:
            raise CommandError(f"Unknown dataset {raw!r}. Use core or {', '.join(sync.DATASETS)}.")
        if name not in names:
            names.append(name)
    return names


def _stop(sig, frame):
    raise SystemExit(128 + sig)


# a stopped sync closes its runs
@contextmanager
def stoppable():
    old = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGHUP):
            # nohup ignores one
            if signal.getsignal(sig) is signal.SIG_DFL:
                old[sig] = signal.signal(sig, _stop)
    try:
        yield
    finally:
        sync.close_own()
        for sig, was in old.items():
            signal.signal(sig, was)


# longest ago first, failing later
def in_order(sites):
    rows = SyncRun.objects.filter(site__in=sites).order_by().values_list("site")
    last = {pk: (good, bad) for pk, good, bad in rows.annotate(
        good=Max("started", filter=Q(ok=True)), bad=Max("started", filter=Q(ok=False) & ~Q(dataset="ai")))}

    def key(site):
        good, bad = (t.timestamp() if t else 0 for t in last.get(site.pk, (None, None)))
        return bad + FAILED_WAIT if bad > good else good

    return sorted(sites, key=key)


class Command(BaseCommand):
    help = "Pull GSC, Bing, GA4 and Clarity data into the database. Daily mode re-pulls the last few days."

    def add_arguments(self, parser):
        parser.add_argument("--site", action="append", help="Domain, repeatable. Default: all active sites.")
        parser.add_argument("--source", choices=["gsc", "bing", "ga4", "clarity"], action="append")
        parser.add_argument("--backfill", action="store_true", help="Pull everything the APIs still keep.")
        parser.add_argument("--datasets", "--only", dest="datasets", type=parse_datasets,
                            help="GSC datasets to run, comma list of core, " + ", ".join(sync.DATASETS)
                            + ". Default: all. Example: --datasets query_page,country")
        parser.add_argument("--pending", action="store_true",
                            help="Backfill sites waiting after Find my sites, then clear the flag.")
        parser.add_argument("--workers", type=int, help="Sites at the same time. Default: SYNC_WORKERS.")
        parser.add_argument("--no-reports", action="store_true", help="Do not prepare the slow reports afterwards.")
        parser.add_argument("--no-extra", action="store_true", help="GSC core tables only.")

    def handle(self, *args, **opts):
        with stoppable():
            self.run(opts)

    def run(self, opts):
        sites = Site.objects.filter(active=True)
        if opts["pending"]:
            sites = sites.filter(backfill_pending=True)
            opts["backfill"] = True
        if opts["site"]:
            sites = sites.filter(domain__in=opts["site"])
        sources = opts["source"] or ["gsc", "bing", "ga4", "clarity"]
        if opts["datasets"]:
            core = "core" in opts["datasets"]
            extras = [d for d in sync.DATASETS if d in opts["datasets"]]
        else:
            core, extras = True, list(sync.DATASETS)
        if opts["no_extra"]:
            extras = []
        own = bool(opts["site"] or opts["pending"])
        done = parallel.run_sites(
            "sync", in_order(sites),
            lambda site: self.run_site(site, sources, opts, core, extras),
            parallel.most_workers(opts["workers"], settings.SYNC_WORKERS),
            # people waiting go separately
            slots="sync-first" if opts["backfill"] else "sync-own" if own else "sync",
            lock_name=lambda site: site.pk, share=own, seconds=None if own else JOB_SECONDS, say=self.stdout.write)
        failed = sum(1 if error else out for _, out, error in done)
        pruned = gsc_live.prune()
        if pruned:
            self.stdout.write(f"live cache: pruned {pruned} rows")
        if not opts["site"]:
            fetch_google_updates.fetch_safely(self.stdout.write)
        if failed:
            raise SystemExit(f"{failed} sync runs failed")

    def run_site(self, site, sources, opts, core, extras):
        # it may have waited long
        site = Site.objects.filter(pk=site.pk, active=True).first()
        if site is None:
            return 0
        sync.close_left(site)
        failed = held = 0
        try:
            with limits.time_limit(BACKFILL_SECONDS if opts["backfill"] else SITE_SECONDS):
                for source in sources:
                    with creds.use_site(site):
                        runs = self.run_source(site, source, opts, core, extras)
                    record_runs(site, source, runs)
                    bad = sum(1 for run in sync.counted(runs) if not run.ok)
                    failed += bad
                    # Bing sends the same every time
                    held += 0 if source == "bing" and site.gsc_property else bad
        except DatabaseError as exc:
            # removed meanwhile; others go on
            failed, held = failed + 1, held + 1
            self.stdout.write(f"{site.domain}: stopped, {type(exc).__name__}")
        if not opts["no_reports"]:
            # heavy on the processor
            with PREPARING:
                prepare_site(site, log_line=self.stdout.write)
        if opts["pending"] and not held:
            Site.objects.filter(pk=site.pk).update(backfill_pending=False)
        return failed

    def run_source(self, site, source, opts, core, extras):
        log = self.stdout.write
        if source == "gsc":
            runs = []
            if core:
                runs.append(sync.sync_gsc(site, backfill=opts["backfill"], log=log))
            if extras:
                runs += sync.sync_gsc_extra(site, backfill=opts["backfill"], datasets=extras, log=log)
            return runs
        if source == "bing":
            return sync_bing.sync(site, backfill=opts["backfill"], log=log)
        if source == "clarity":
            if not sync_clarity.has_room(site):
                log(f"{site.domain}: Clarity's requests for today are used, next update tomorrow")
                return []
            return sync_clarity.sync(site, log=log)
        return sync_ga4.sync(site, backfill=opts["backfill"], log=log)
