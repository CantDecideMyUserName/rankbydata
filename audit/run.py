import logging
import os
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from competitors import feed, links
from competitors.models import Competitor, LinkTarget, url_hash
from tracker.connections import service
from tracker.models import IndexSetting, SyncRun

from . import bots
from .catalog import BY_KIND, LOWER
from .checks import look
from .facts import Facts
from .models import Audit, Problem

log = logging.getLogger(__name__)
BATCH = 500
KEEP_FIXED = timedelta(days=90)
KEEP_AUDITS = 90
# a failed start is tried later
ASKED = 300


def own_site(site):
    return Competitor.objects.filter(site=site, is_own_site=True).first()


def last_run(own):
    return own.runs.filter(finished__isnull=False, pages_checked__gt=0).order_by("-started").first()


def last_audit(site):
    return Audit.objects.filter(site=site).order_by("-check_run").first()


def _news(own, run):
    # anything the audit reads
    return max(filter(None, (
        run.finished, LinkTarget.objects.filter(competitor=own).aggregate(m=Max("checked_at"))["m"],
        IndexSetting.objects.filter(site=own.site_id).values_list("discovered_at", flat=True).first(),
        SyncRun.objects.filter(site=own.site_id, source="gsc", ok=True).aggregate(m=Max("finished"))["m"])))


def due(own):
    run = last_run(own) if own else None
    if run is None or feed.running_runs(competitor=own).exists() or links.progress(own):
        return False
    last = last_audit(own.site_id)
    return last is None or last.check_run != run.pk or _news(own, run) > last.finished


def _lock_name(site):
    return service.site_lock("audit", site.pk)


def running(site):
    fd = service.lock(_lock_name(site))
    if fd is None:
        return True
    os.close(fd)
    return False


def start(site):
    key = f"audit:asked:{site.pk}"
    if not cache.add(key, 1, ASKED):
        return bool(cache.get(key))
    try:
        service.spawn(["audit_sites", "--site", site.domain])
    except OSError:
        log.exception("could not start audit_sites")
        cache.set(key, 0, ASKED)
        return False
    return True


def _level(facts, check, url, level):
    level = level or check.level
    if check.seen and "clicks" not in facts.why and not facts.traffic(url)[1]:
        return LOWER[level]
    return level


def _rows(facts, found):
    out = {}
    for kind, url, value, *level in found:
        clicks, impressions = facts.traffic(url)
        page = facts.pages.get(url)
        out[(kind, url_hash(url))] = {
            "url": url, "value": value, "clicks": clicks, "impressions": impressions,
            "level": _level(facts, BY_KIND[kind], url, level[0] if level else None),
            "live": bool(page and page.read)}
    return out


CHANGES = ["value", "level", "live", "clicks", "impressions", "found", "found_in", "fixed", "fixed_in"]


@transaction.atomic
def _save(site, run, facts, rows, skipped, ran):
    now = timezone.now()
    old = Audit.objects.filter(site=site, check_run=run.pk).first()
    known = {k for ran in Audit.objects.filter(site=site, check_run__lt=run.pk).values_list("ran", flat=True)
             for k in ran}
    audit, _ = Audit.objects.update_or_create(site=site, check_run=run.pk, defaults={
        "pages_read": run.finished, "finished": now, "pages": len(facts.read), "skipped": skipped,
        "ran": sorted(set(ran) | set(old.ran if old else ())), "first": sorted(set(ran) - known),
        "start": facts.start, "end": facts.end,
        "notes": {"scripts": sum(1 for p in facts.read if p.words < 20), "found": run.pages_found,
                  "sections": facts.own.scope == Competitor.SCOPE_PREFIXES, "partial": run.partial,
                  "bots": bots.notes(facts)}})
    new, edited, gone, have = [], [], [], set()
    for p in Problem.objects.filter(site=site, kind__in=ran):
        key = (p.kind, p.url_hash)
        have.add(key)
        row = rows.get(key)
        if row is None:
            # same pages, seen better now
            if p.found_in_id == audit.pk:
                gone.append(p.pk)
            elif p.fixed is None:
                p.fixed, p.fixed_in = now, audit
                edited.append(p)
            continue
        if p.fixed is not None:
            # fixed by a slip, same check
            if p.fixed_in_id != audit.pk:
                p.found, p.found_in = now, audit
            p.fixed = p.fixed_in = None
        for name, value in row.items():
            setattr(p, name, value)
        edited.append(p)
    for (kind, digest), row in rows.items():
        if (kind, digest) not in have:
            new.append(Problem(site=site, kind=kind, url_hash=digest, found=now, found_in=audit, **row))
    Problem.objects.bulk_create(new, batch_size=BATCH)
    # one call holds every batch
    for i in range(0, len(edited), BATCH):
        Problem.objects.bulk_update(edited[i:i + BATCH], CHANGES)
    for i in range(0, len(gone), BATCH):
        Problem.objects.filter(pk__in=gone[i:i + BATCH]).delete()
    Problem.objects.filter(site=site, fixed__lt=now - KEEP_FIXED).delete()
    drop = list(Audit.objects.filter(site=site).values_list("pk", flat=True)[KEEP_AUDITS:])
    Audit.objects.filter(pk__in=drop).delete()
    return audit


def audit_site(site, own=None):
    own = own or own_site(site)
    run = last_run(own) if own else None
    if run is None:
        return None
    fd = service.lock(_lock_name(site))
    if fd is None:
        return None
    try:
        facts = Facts(site, own, run)
        found, skipped, ran = look(facts)
        return _save(site, run, facts, _rows(facts, found), skipped, ran)
    finally:
        os.close(fd)
