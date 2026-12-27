import logging
from collections import Counter

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.db.models import Count, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from tracker import profiles
from tracker.access import is_admin
from tracker.api.common import BadInput

from . import conf, feed, fetch, jobs, running
from .db import write
from .forms import AddCompetitorForm, ExclusionForm, TrackingForm
from .models import Change, CheckRun, Competitor, ExclusionRule, MonitoredPage

log = logging.getLogger(__name__)

REASONS = {
    fetch.TIMEOUT: "Timed out",
    fetch.ROBOTS: "Blocked by robots.txt",
    fetch.NOT_FOUND: "Not found (404)",
    fetch.SERVER_ERROR: "Server error (5xx)",
    fetch.RATE_LIMITED: "Rate limited (429)",
    fetch.FORBIDDEN: "Access denied (401 or 403)",
    fetch.REDIRECT_LOOP: "Redirect loop",
    fetch.OFFSITE: "Redirects to another site",
    fetch.TOO_LARGE: "Page too large",
    fetch.NOT_HTML: "Not an HTML page",
    fetch.UNSAFE: "Unsafe address",
    fetch.CONNECTION: "Connection error",
    "bad sitemap": "Sitemap could not be read",
    "processing error": "Could not process page",
    "too complex": "Page too complex to read",
}


class FormInvalid(BadInput):
    def __init__(self, form):
        self.form = form
        errors = [f"{e}" for field in form.errors.values() for e in field]
        super().__init__(" ".join(errors) or "Check the details and try again.")


def not_found(what):
    return BadInput(f"{what} not found.", code="not_found", status=404)


def reason_label(code):
    code = str(code or "")
    if code in REASONS:
        return REASONS[code]
    if code.startswith("http "):
        return "HTTP " + code[5:]
    return code or "Unknown"


def duration(start, end):
    if not start or not end:
        return "Still running"
    seconds = int((end - start).total_seconds())
    if seconds < 60:
        return "%s second%s" % (seconds, "" if seconds == 1 else "s")
    minutes = seconds // 60
    if minutes < 60:
        return "%s minute%s" % (minutes, "" if minutes == 1 else "s")
    return "%s h %s min" % (minutes // 60, minutes % 60)


def run_state(run, running=False):
    if running:
        return {"state": "running", "run": run}
    if run is None:
        return {"state": "awaiting"}
    if run.finished is None:
        return {"state": "running", "run": run}
    return {
        "state": "partial" if run.partial else "complete",
        "run": run,
        "attention": max(run.pages_failed, len(run.failures or [])),
    }


def competitor_rows(site):
    last_run = CheckRun.objects.filter(competitor=OuterRef("pk")).order_by("-started").values("id")[:1]
    comps = list(Competitor.objects.filter(site=site).annotate(last_run_id=Subquery(last_run)))
    runs = CheckRun.objects.in_bulk([c.last_run_id for c in comps if c.last_run_id])
    pages = dict(
        MonitoredPage.objects.filter(competitor__site=site, removed_at__isnull=True, last_checked__isnull=False,
                                     is_file=False)
        .order_by().values("competitor_id").annotate(n=Count("id")).values_list("competitor_id", "n")
    )
    running = set(feed.running_runs(competitor__site=site).values_list("competitor_id", flat=True))
    badges = feed.badge_counts(site)
    for c in comps:
        c.last_run = runs.get(c.last_run_id)
        c.pages_n = pages.get(c.pk, 0)
        c.running = c.pk in running
        c.badge = badges.get(c.pk, 0)
    return comps


# isdigit takes ² too
def _number(pk):
    return str(pk).isdecimal() and len(str(pk)) < 19


def find_competitor(site, pk):
    obj = Competitor.objects.filter(site=site, pk=pk).first() if _number(pk) else None
    if obj is None:
        raise not_found("Competitor")
    return obj


def find_change(site, pk):
    qs = Change.objects.select_related("competitor", "page", "check_run")
    obj = qs.filter(pk=pk, competitor__site=site).first() if _number(pk) else None
    if obj is None:
        raise not_found("Change")
    return obj


def find_run(competitor, pk):
    obj = CheckRun.objects.filter(pk=pk, competitor=competitor).first() if _number(pk) else None
    if obj is None:
        raise not_found("Check")
    return obj


def _check_room(site):
    User, most = get_user_model(), conf.get("MAX_COMPETITORS")
    # two adds cannot both fit
    for user in User.objects.select_for_update().filter(pk__in=jobs.owners(site)).order_by("pk"):
        mine = Q(site__google_conn__owner=user) | Q(site__bing_conn__owner=user)
        if not is_admin(user) and Competitor.objects.filter(mine).count() >= most:
            raise BadInput("You can monitor up to %s sites. Remove one to add another." % most)


def _add(site, form):
    _check_room(site)
    return form.save()


def _add_own(site):
    if not Competitor.objects.filter(site=site, is_own_site=True).exists():
        _check_room(site)
    return Competitor.monitor_own_site(site)


def add_competitor(site, data):
    form = AddCompetitorForm(data, site=site)
    if not form.is_valid():
        raise FormInvalid(form)
    try:
        return write(_add, site, form)
    except BadInput as e:
        form.add_error(None, str(e))
        raise FormInvalid(form) from None
    except IntegrityError:
        form.add_error("domain", "This competitor is already added.")
        raise FormInvalid(form) from None


def update_competitor(competitor, data):
    form = TrackingForm(data, competitor=competitor)
    if not form.is_valid():
        raise FormInvalid(form)
    return form.save()


def delete_competitor(competitor):
    name = competitor.name
    competitor.delete()
    return name


def add_exclusion(site, data):
    form = ExclusionForm(data, site=site)
    if not form.is_valid():
        raise FormInvalid(form)
    return form.save()


def delete_exclusion(site, pk):
    rule = ExclusionRule.objects.filter(pk=pk, site=site).first() if _number(pk) else None
    if rule is None:
        raise not_found("Exclusion")
    rule.delete()


def monitor_own(site):
    try:
        return write(_add_own, site)
    except IntegrityError:
        raise BadInput("Your domain is already in the competitor list. Remove it first.") from None


def _scope(change, scope):
    if scope == "group" and change.sitewide_group:
        return Change.objects.filter(check_run_id=change.check_run_id, sitewide_group=change.sitewide_group)
    return Change.objects.filter(pk=change.pk)


def mark_reviewed(change, scope=""):
    return _scope(change, scope).filter(reviewed_at__isnull=True).update(reviewed_at=timezone.now())


def mark_unreviewed(change, scope=""):
    return _scope(change, scope).update(reviewed_at=None)


# a place may be free by now
def wait_turn(competitor):
    write(Competitor.objects.filter(pk=competitor.pk).update, waiting=timezone.now())
    try:
        jobs.start_waiting()
    except Exception:
        # the hourly job tries again
        log.exception("%s: the check did not start", competitor.domain)
    competitor.refresh_from_db()
    return competitor.waiting is None


def start_check(site, competitor=None):
    if site.platform:
        return False, profiles.WEBSITES_ONLY
    if competitor is None:
        if not Competitor.objects.filter(site=site, active=True).exists() or not site.active:
            return False, "Nothing to check yet. Add a competitor or monitor your site first."
        if feed.running_runs(competitor__site=site).exists() or jobs.is_pending(site):
            return False, "A check is already running."
        domains = list(Competitor.objects.filter(site=site, active=True).values_list("domain", flat=True))
        check, what = jobs.check_site, site
    else:
        if feed.running_runs(competitor=competitor).exists() or jobs.is_pending(site):
            return False, "A check is already running."
        domains = [competitor.domain]
        check, what = jobs.check_competitor, competitor
    # another account may watch the same domain
    busy = [domain for domain in domains if running.is_running(domain, 3)]
    text = "A check of %s is already running. Try again when it has finished." % ", ".join(busy[:3])
    if len(busy) == len(domains):
        return False, text
    try:
        check(what)
    except jobs.Busy as e:
        return False, str(e)
    return True, "Check started. This page updates when it finishes." + (" " + text if busy else "")


# one row, many pages
def _one_for_all(change):
    rows = change.competitor.live_pages().exclude(pk=change.page_id).order_by("url")
    if change.page_ids:
        rows = change.competitor.pages.filter(pk__in=change.page_ids).exclude(pk=change.page_id).order_by("url")
    urls = list(rows.values_list("url", flat=True)[:20])
    return {"count": change.pages, "unreviewed": int(change.reviewed_at is None), "urls": urls,
            "more": max(0, change.pages - 1 - len(urls))}


def sitewide_group(change):
    if not change.sitewide_group:
        return None
    if change.pages > 1:
        return _one_for_all(change)
    members = Change.objects.filter(check_run_id=change.check_run_id, sitewide_group=change.sitewide_group)
    others = members.exclude(pk=change.pk).order_by("page__url")
    group = {
        "count": members.count(),
        "unreviewed": members.filter(reviewed_at__isnull=True).count(),
        "urls": list(others.values_list("page__url", flat=True)[:20]),
    }
    group["more"] = max(0, group["count"] - 1 - len(group["urls"]))
    return group


def run_detail(competitor, run, pick=""):
    failures = [dict(f, label=reason_label(f.get("reason"))) for f in run.failures or []]
    reasons = Counter(f["label"] for f in failures).most_common()
    shown = [f for f in failures if f["label"] == pick] if pick else failures
    kinds = dict(run.changes.order_by().values_list("kind").annotate(Sum("pages")))
    return {
        "state": run_state(run),
        "took": duration(run.started, run.finished),
        "failures": shown,
        "reasons": reasons,
        "kinds": [(label, kinds.get(kind, 0)) for kind, label in Change.KIND_CHOICES],
        "recent": competitor.runs.order_by("-started").annotate(changes_n=Coalesce(Sum("changes__pages"), 0))[:10],
    }
