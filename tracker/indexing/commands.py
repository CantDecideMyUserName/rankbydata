import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from google.auth.exceptions import GoogleAuthError

from .. import parallel
from ..models import IndexSetting, Site
from ..sources import creds, limits
from . import discovery, rotation

# 2,000 pages, 7 seconds each
SITE_SECONDS = 5 * 3600
SITEMAP_SECONDS = 30 * 60
# the timer is daily
JOB_SECONDS = 19 * 3600
FAILED_WAIT = 24 * 3600


class InspectUrls(BaseCommand):
    help = "Refresh sitemap pages and inspect due URLs inside the daily quota."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="Only this domain")
        parser.add_argument("--limit", type=int, help="At most this many Google checks per site")
        parser.add_argument("--discover-only", action="store_true", help="Refresh sitemap pages, no Google checks")
        parser.add_argument("--no-discover", action="store_true", help="Skip the sitemap refresh")
        parser.add_argument("--workers", type=int, help="Sites at the same time. Default: INDEX_WORKERS.")
        parser.add_argument("--dry-run", action="store_true", help="Print due pages, call nothing")

    def _sites(self, domain):
        if domain:
            site = Site.websites.filter(domain=domain).first()
            if site is None:
                raise CommandError(f"No site {domain}.")
            return [site]
        rows = IndexSetting.objects.filter(enabled=True, site__active=True, site__platform="").exclude(site__gsc_property="")

        # longest ago first, failing later
        def key(r):
            last = r.last_run.timestamp() if r.last_run else 0
            return last + (FAILED_WAIT if r.last_error else 0), r.site.domain

        rows = rows.select_related("site__google_conn__owner", "site__bing_conn__owner")
        return [r.site for r in sorted(rows, key=key)]

    def handle(self, *args, **opts):
        if opts["limit"] is not None and opts["limit"] < 0:
            raise CommandError("--limit must be 0 or more.")
        sites = self._sites(opts["site"])
        if not sites:
            self.stdout.write("No site to check. Nothing to do.")
            return
        until = time.monotonic() + JOB_SECONDS
        done = parallel.run_sites(
            "index", sites, lambda site: self.one(site, opts, until),
            parallel.most_workers(opts["workers"], settings.INDEX_WORKERS),
            # Google counts checks per property
            slots="index", lock_name=lambda site: site.gsc_property or site.pk,
            seconds=JOB_SECONDS, say=self.stdout.write)
        failed = sum(not ok for _, ok, _ in done)
        if failed and failed == len(sites):
            raise CommandError("Every site failed.")

    def one(self, site, opts, until):
        # it may have waited long
        site = Site.websites.filter(pk=site.pk).first()
        if site is None:
            return True
        try:
            with limits.time_limit(min(SITE_SECONDS, max(1, until - time.monotonic()))):
                return self.run_site(site, opts)
        except Exception as e:  # one site must not stop the rest
            self.stdout.write(f"{site.domain}: failed ({type(e).__name__}: {str(e)[:200]})")
            IndexSetting.objects.filter(site=site).update(
                last_run=timezone.now(), last_error=creds.short_error(e, 400) if isinstance(e, GoogleAuthError)
                else f"{type(e).__name__}: {str(e)[:400]}")
            return False

    def run_site(self, site, opts):
        setting = IndexSetting.objects.filter(site=site).first()
        if not site.gsc_property:
            self.stdout.write(f"{site.domain}: no Search Console property. Skipped.")
            return True
        if not setting or not setting.enabled:
            self.stdout.write(f"{site.domain}: index checks are off. Turn them on in Indexing.")
            return True
        left = rotation.quota_left(setting)
        n = left if opts["limit"] is None else min(opts["limit"], left)
        if opts["dry_run"]:
            due = rotation.due_pages(site, n)
            self.stdout.write(f"{site.domain}: {len(due)} pages due, {left} checks left today.")
            for p in due:
                self.stdout.write(f"  {p.url}")
            return True
        parts = []
        due_discovery = not setting.discovered_at or timezone.localdate(setting.discovered_at) < timezone.localdate()
        if opts["discover_only"] or (due_discovery and not opts["no_discover"]):
            with limits.time_limit(SITEMAP_SECONDS):
                d = discovery.refresh(site, fetcher=discovery.Fetcher())
            parts.append(f"{d['pages']} pages from {d['sitemaps']} sitemaps ({d['new']} new, {d['dropped']} dropped"
                         f"{', ' + str(len(d['errors'])) + ' sitemap errors' if d['errors'] else ''})")
        if opts["discover_only"]:
            self.stdout.write(f"{site.domain}: " + "; ".join(parts))
            return True
        r = rotation.inspect_site(site, limit=n)
        stop = {"quota": ", stopped: quota used up", "errors": ", stopped after repeated errors",
                "time": ", stopped: this site took too long"}.get(r["stopped"], "")
        parts.append(f"{r['inspected']} checked, {r['changed']} changed, {r['failed']} failed, "
                     f"{r['quota_left']} left today{stop}")
        self.stdout.write(f"{site.domain}: " + "; ".join(parts))
        return not (r["failed"] and not r["inspected"])
