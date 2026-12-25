import time
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Count, F, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ..models import IndexDay, IndexInspection, IndexPage, IndexSetting
from ..sources import creds, inspection, limits
from .status import plain, status_of

QUOTA_CAP = 2000
PACE_SECONDS = 0.25
PACIFIC = ZoneInfo("America/Los_Angeles")
RECHECK_HOURS = 20
MAX_FAILS = 5
STATE = ("status", "verdict", "coverage_state", "indexing_state", "robots_state", "page_fetch_state",
         "google_canonical", "user_canonical")

SIZES = {"verdict": 24, "coverage_state": 200, "indexing_state": 40, "robots_state": 40, "page_fetch_state": 40,
         "google_canonical": 600, "user_canonical": 600}


class NoQuota(Exception):
    pass


def quota_day(now=None):
    return (now or timezone.now()).astimezone(PACIFIC).date()


def daily_cap(setting):
    return max(0, min(setting.daily_limit, QUOTA_CAP))


def quota_used(setting, now=None):
    return setting.quota_used if setting.quota_day == quota_day(now) else 0


def property_used(setting, now=None):
    # Google counts per property
    prop = setting.site.gsc_property
    if not prop:
        return 0
    rows = IndexSetting.objects.filter(site__gsc_property=prop, quota_day=quota_day(now))
    return rows.aggregate(n=Sum("quota_used"))["n"] or 0


def quota_left(setting, now=None):
    own = daily_cap(setting) - quota_used(setting, now)
    return max(0, min(own, QUOTA_CAP - property_used(setting, now)))


@transaction.atomic
def take_quota(setting, now=None):
    day = quota_day(now)
    # one at a time per property
    list(IndexSetting.objects.select_for_update(of=("self",)).filter(site__gsc_property=setting.site.gsc_property)
         .order_by("pk").values_list("pk"))
    rows = IndexSetting.objects.filter(pk=setting.pk)
    rows.exclude(quota_day=day).update(quota_day=day, quota_used=0)
    ok = 0
    if property_used(setting, now) < QUOTA_CAP:
        ok = rows.filter(quota_day=day, quota_used__lt=daily_cap(setting)).update(quota_used=F("quota_used") + 1)
    setting.refresh_from_db(fields=["quota_day", "quota_used"])
    return bool(ok)


def use_up(setting, now=None):
    IndexSetting.objects.filter(pk=setting.pk).update(quota_day=quota_day(now), quota_used=daily_cap(setting))
    setting.refresh_from_db(fields=["quota_day", "quota_used"])


def due_pages(site, n, now=None):
    if n <= 0:
        return []
    now = now or timezone.now()
    base = IndexPage.objects.filter(site=site, active=True)
    out = list(base.filter(latest__isnull=True, last_attempt__isnull=True).order_by("-first_seen", "id")[:n])
    if len(out) < n:
        cutoff = now - timedelta(hours=RECHECK_HOURS)
        # failed checks wait their turn
        touched = base.annotate(touched=Coalesce("last_attempt", "latest__checked_at"))
        out += list(touched.filter(touched__lt=cutoff).select_related("latest")
                    .order_by("touched", "id")[:n - len(out)])
    return out


def _values(result):
    out = {"status": status_of(result)}
    for k, size in SIZES.items():
        out[k] = plain(str(result.get(k) or ""))[:size]
    return out


def _rich_verdict(rich):
    return (rich or {}).get("verdict") or ""


def attempted(page, now):
    IndexPage.objects.filter(pk=page.pk).update(last_attempt=now)
    page.last_attempt = now


def record(page, result, now=None, notes=None):
    from ..analytics.impact import OpenNotes, remember_crawl

    now = now or timezone.now()
    attempted(page, now)
    values = _values(result)
    rich = result.get("rich_results") or {}
    crawl = result.get("last_crawl")
    latest = IndexInspection.objects.filter(pk=page.latest_id).first() if page.latest_id else None
    remember_crawl(page, crawl, latest, notes or OpenNotes(page.site, now))
    if latest and all(getattr(latest, k) == values[k] for k in STATE) and \
            _rich_verdict(latest.rich_results) == _rich_verdict(rich):
        latest.checked_at = now
        latest.checks += 1
        latest.last_crawl = crawl
        latest.rich_results = rich
        latest.save(update_fields=["checked_at", "checks", "last_crawl", "rich_results"])
        latest.is_new = False
        return latest
    row = IndexInspection.objects.create(page=page, inspected_at=now, checked_at=now, checks=1,
                                         previous_status=latest.status if latest else "", last_crawl=crawl,
                                         rich_results=rich, **values)
    page.latest = row
    page.save(update_fields=["latest"])
    row.is_new = True
    return row


def _pause():
    if PACE_SECONDS > 0:
        time.sleep(PACE_SECONDS)


def inspect_one(site, setting, page, now=None, notes=None):
    if not take_quota(setting, now):
        raise NoQuota()
    try:
        with creds.use_site(site):
            result = inspection.inspect(site.gsc_property, page.url)
    except inspection.QuotaError:
        use_up(setting, now)
        raise
    except RuntimeError:
        attempted(page, now or timezone.now())
        raise
    return record(page, result, now, notes)


def inspect_site(site, limit=None, now=None):
    from ..analytics.impact import OpenNotes

    setting, _ = IndexSetting.objects.get_or_create(site=site)
    out = {"inspected": 0, "changed": 0, "failed": 0, "quota_left": quota_left(setting, now), "stopped": ""}
    if not site.gsc_property:
        out["stopped"] = "not_connected"
        return out
    n = out["quota_left"] if limit is None else min(max(0, limit), out["quota_left"])
    fails, error, notes = 0, "", OpenNotes(site, now or timezone.now()) if n else None
    for i, page in enumerate(due_pages(site, n, now)):
        if i:
            _pause()
        try:
            limits.check_time()
            row = inspect_one(site, setting, page, now, notes)
        except limits.TimeUp:
            out["stopped"] = "time"
            break
        except NoQuota:
            out["stopped"] = "quota"
            break
        except inspection.QuotaError as e:
            out["failed"] += 1
            out["stopped"] = "quota"
            error = str(e)
            break
        except inspection.PageError as e:
            out["failed"] += 1
            error = str(e)
            if not out["inspected"] and out["failed"] >= MAX_FAILS:
                out["stopped"] = "errors"
                break
            continue
        except RuntimeError as e:
            out["failed"] += 1
            fails += 1
            error = str(e)
            if fails >= MAX_FAILS:
                out["stopped"] = "errors"
                break
            continue
        fails = 0
        out["inspected"] += 1
        out["changed"] += int(row.is_new)
    setting.last_run = now or timezone.now()
    setting.last_error = error[:500] if out["failed"] else ""
    setting.save(update_fields=["last_run", "last_error", "updated"])
    snapshot_day(site, timezone.localdate(now) if now else None)
    out["quota_left"] = quota_left(setting, now)
    return out


def snapshot_day(site, day=None):
    day = day or timezone.localdate()
    counts, total = {}, 0
    for r in IndexPage.objects.filter(site=site, active=True).values("latest__status").annotate(n=Count("id")):
        key = r["latest__status"] or "pending"
        counts[key] = counts.get(key, 0) + r["n"]
        total += r["n"]
    obj, _ = IndexDay.objects.update_or_create(site=site, date=day, defaults={"total": total, "counts": counts})
    return obj
