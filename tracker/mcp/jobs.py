import os

from django.core.management.base import CommandError

from ..connections import service
from ..management.commands.sync import parse_datasets
from ..running import open_runs

SOURCES = ("gsc", "bing", "ga4", "clarity")
JOBS = {
    "discover_sites": "Looks for new sites in the server's Google and Bing access.",
    "inspect_urls": "Checks the index status of pages in Google.",
    "check_alerts": "Runs the alert checks and sends any alert emails.",
    "fetch_google_updates": "Fetches the list of Google algorithm updates.",
    "send_weekly_indexing": "Sends the weekly indexing emails.",
    "prune_live_cache": "Deletes old cached live Search Console answers.",
}


def busy(sites, sources):
    runs = open_runs().filter(source__in=sources)
    if sites is not None:
        runs = runs.filter(site__in=sites)
    return sorted({(r.site.domain, r.source) for r in runs.select_related("site")})


def parse_sets(names):
    try:
        return parse_datasets(",".join(names))
    except CommandError as e:
        raise ValueError(str(e)) from None


_lock = service.lock


def _spawn_locked(name, args):
    fd = _lock(name)
    if fd is None:
        return False
    try:
        # child keeps the lock until exit
        service.spawn(args, keep_fds=(fd,))
    finally:
        os.close(fd)
    return True


def start_sync(domains, sources, backfill, datasets):
    args = ["sync"]
    for d in domains or ():
        args += ["--site", d]
    for s in sources or ():
        args += ["--source", s]
    if backfill:
        args.append("--backfill")
    if datasets:
        args += ["--datasets", ",".join(datasets)]
    return _spawn_locked("sync", args)


def _site_sync(site, source):
    return f"sync-{service.db_tag()}-{site.pk}-{source}"


# also true while it waits its turn
def syncing(site, source):
    return service.locked(_site_sync(site, source)) or bool(busy([site], [source]))


def start_site_sync(site, source):
    return _spawn_locked(_site_sync(site, source), ["sync", "--site", site.domain, "--source", source])


def start_job(job):
    return _spawn_locked(f"job-{job}", [job])


def start_delete(site):
    site.active = False
    site.save(update_fields=["active"])
    return _spawn_locked(f"delete-site-{site.pk}", ["delete_site", "--site", site.domain])
