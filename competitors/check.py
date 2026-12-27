import hashlib
import json
import logging
import math
import os
import zlib
from collections import Counter, deque
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone as dt_timezone
from urllib.parse import urlsplit

from django.db.models import OuterRef, Subquery
from django.utils import timezone

from tracker.notify import page_alerts

from . import conf, fetch, inbound, links, robots, triage
from .diff import beside, compare
from .db import write
from .discovery import Discovery, is_page_url
from .extract import VERSION, TooComplex, content_hash, extract
from .fetch import Fetcher, normalize_url, strip_controls
from .hidden import read_robots
from .models import Change, CheckRun, Competitor, MonitoredPage, PageLink, Snapshot, matches_scope, url_hash
from .running import INTERRUPTED, NoLock, close_left, held_elsewhere, is_running, lock_note, take
from .severity import is_noindex, points_elsewhere

log = logging.getLogger(__name__)

PROCESSING = "processing error"
STOPPED = "Stopped after repeated errors"
SITE_DOWN = "The site was down"
NO_ROBOTS = "robots.txt could not be read"
BLOCKED = "robots.txt does not allow reading this site"
REFUSED = "The site refuses the checks"
MISSING = "Most pages were not found"
MOSTLY_UNREAD = "Most pages could not be read"
MOVED = "robots.txt redirects to another domain"
NO_LOCK = "The check could not start"
TOO_COMPLEX = "too complex"
# MonitoredPage.trouble
DOWN, GONE, SHUT, LOOP, FILE, UNREAD = "down", "gone", "refused", "loop", "file", "unread"
REASON = {DOWN: fetch.SERVER_ERROR, GONE: fetch.NOT_FOUND, LOOP: fetch.REDIRECT_LOOP, FILE: fetch.NOT_HTML}
REMOVED_DAYS = timedelta(days=14)
LINK_DAYS = timedelta(days=30)
# shares of a run: second requests, bad pages
KEPT_TIME = 0.1
BAD_SHARE = 0.1
# silent pages took this share
SLOW_SHARE = 0.1
QUICK = 10
# seconds before asking again
PAUSES = (10, 30, 60)
FEW = 10
MANY = 3
# the third night, some hours early
UNREAD_FOR, FAILING_FOR = timedelta(hours=68), timedelta(hours=44)
# good that long is not in and out
OWN_FOR = UNREAD_FOR
# a new site, not an outage
SETTLED = timedelta(days=7)
# more is a new outbreak
STEADY = 1.5
# a shared page replaces the words
WORDS = {"title", "headings", "main_text"}
SIGNALS = {"meta_description", "canonical", "robots", "hreflang", "schema"}
# compressed pages kept until the end
HELD_BYTES = 50 * 1024 * 1024
MAX_FAILURES_STORED = 1000
# rows about shared pages, to find the group
MAX_ROWS = 300
# what is wrong, for the next alert
KINDS = {fetch.TIMEOUT: "silent", fetch.CONNECTION: "silent", fetch.SERVER_ERROR: "error", fetch.NOT_FOUND: "gone"}
TRANSIENT = {fetch.TIMEOUT, fetch.CONNECTION, fetch.SERVER_ERROR, fetch.RATE_LIMITED}
NEVER = datetime.min.replace(tzinfo=dt_timezone.utc)


def sitewide_threshold(pages_checked):
    by_ratio = math.ceil(conf.get("SITEWIDE_RATIO") * max(pages_checked, 1))
    return max(conf.get("SITEWIDE_FLOOR"), min(conf.get("SITEWIDE_PAGES"), by_ratio))


def group_sitewide(run):
    updated = run.changes.filter(kind=Change.UPDATED).exclude(diff_hash="")
    counts = Counter(updated.values_list("diff_hash", flat=True))
    threshold = sitewide_threshold(run.pages_checked)
    groups = 0
    for value, n in counts.items():
        if n >= threshold:
            updated.filter(diff_hash=value).update(sitewide_group=value)
            groups += 1
    return groups


def group_troubles(run):
    rows = run.changes.filter(kind__in=(Change.REMOVED, Change.STATUS_CHANGE), diff_hash="").exclude(triage_summary="")
    same = {}
    for pk, kind, summary in rows.values_list("pk", "kind", "triage_summary"):
        same.setdefault((kind, summary), []).append(pk)
    for key, pks in same.items():
        if len(pks) >= conf.get("SITEWIDE_PAGES"):
            mark = hashlib.sha256(": ".join(key).encode("utf-8")).hexdigest()
            run.changes.filter(pk__in=pks).update(sitewide_group=mark)


# [1 since last night or 2, group]
def _mark_of(rest):
    mark = (rest or {}).get("same")
    return mark[:2] if isinstance(mark, list) else [mark, ""] if mark else None


def shared_mark(snapshot):
    return _mark_of(snapshot.rest) if snapshot else None


# the last one before a shared page
def own_copy(page):
    rows = page.snapshots.order_by("-fetched_at", "-id")
    return next((s for s in rows if not shared_mark(s)), None) if shared_mark(rows.first()) else None


def prune_snapshots(page):
    keep = conf.get("SNAPSHOT_KEEP")
    old = list(page.snapshots.order_by("-fetched_at", "-id").values_list("id", flat=True)[keep:])
    if not old:
        return
    # these render only from snapshots
    pinned = set(
        Change.objects.filter(page=page, kind=Change.NEW_PAGE, after__isnull=False).values_list("after_id", flat=True)
    ) | set(
        Change.objects.filter(page=page, kind=Change.REMOVED, before__isnull=False).values_list("before_id", flat=True)
    )
    drop = [i for i in old if i not in pinned]
    own = own_copy(page) if drop else None
    if own is not None and own.pk in drop:
        drop.remove(own.pk)
    if drop:
        Snapshot.objects.filter(id__in=drop).delete()


def _is_bad(page):
    read = page.last_checked
    return bool(page.trouble) or page.tried_at is not None and (read is None or page.tried_at > read)


# back from an error that was told
def _was_away(page):
    return page.last_status != 200 or page.removed_at is not None or page.trouble_told and page.trouble in (FILE, UNREAD)


def _left_over(page):
    return page.trouble not in ("", UNREAD) and not page.trouble_told and page.last_status and page.removed_at is None


def _rotation_key(page):
    when = page.tried_at or page.last_checked
    return (not _left_over(page), not (page.pending_new and when is None), when is not None, when or NEVER, page.pk)


def trouble_of(result):
    if result.error:
        return {fetch.SERVER_ERROR: DOWN, fetch.REDIRECT_LOOP: LOOP}.get(result.error, "")
    if result.status in (404, 410):
        return GONE
    if 400 <= result.status < 500:
        return SHUT
    return FILE if result.status == 200 and not result.is_html else ""


def _is_busy(result):
    return result.status == 429 or result.asked_wait is not None


def _reason(kind, status):
    if kind == SHUT:
        return fetch.FORBIDDEN if status in (401, 403) else "http %s" % status
    return REASON[kind]


# a menu or footer edit, kept until the end
@dataclass
class Aside:
    page: MonitoredPage
    snapshot: int
    read_at: datetime
    etag: str
    last_modified: str
    edit: dict
    beside: tuple
    packed: bytes


# clocks and request numbers left out
def _text_key(copy):
    words = " ".join(w for w in copy.main_text.split() if w.isalpha() or not any(c.isdigit() for c in w))
    return content_hash(copy.title, "", "", copy.headings, words)


# a page as read now, against its last copy
@dataclass
class Reading:
    ex: object = None
    prev: Snapshot = None
    stats: dict = None
    rows: dict = None
    diff_hash: str = ""
    beside: tuple = None
    # mark of the last copy
    shared: list = None
    # shows its own words again
    back: bool = False

    # another page took its place
    def replaced(self):
        if self.prev is None or not self.stats or self.back:
            return False
        if self.shared and WORDS & self.stats.keys():
            return True
        gone = -self.stats.get("main_text", [0])[0]
        return "title" in self.stats or gone and 2 * gone >= len(self.prev.main_text.split("\n"))

    def key(self):
        return _text_key(self.ex)

    # which text took the place of which
    def swap(self, url):
        if not self.replaced():
            return {}
        return {"texts": [_text_key(self.prev)[:16], self.key()[:16]], "flags": self.flags(url)}

    def lasting(self):
        at = (self.prev.rest or {}).get("back")
        return not self.shared and (not at or timezone.now() - datetime.fromisoformat(at) >= OWN_FOR)

    # newly hidden, newly sent away
    def flags(self, url):
        was, now = self.prev, self.ex
        return [is_noindex(now.robots) and not is_noindex(was.robots),
                points_elsewhere(now, url) and not points_elsewhere(was, url)]


# waits for others that say the same
@dataclass(eq=False)
class Held:
    url: str
    page: MonitoredPage
    result: object
    key: str
    said: str
    before: str
    shared: list
    flags: tuple
    # had its own words for some days
    lasting: bool


class Checker:
    def __init__(self, competitor, max_pages=None, triage=True, fetcher=None, echo=None, seconds=None):
        self.c = competitor
        self.max_pages = max_pages or competitor.max_pages or conf.get("MAX_PAGES")
        self.max_tracked = max(conf.get("MAX_TRACKED_PAGES"), 2 * self.max_pages)
        self.seconds = seconds or conf.get("MAX_RUN_SECONDS")
        self.triage = triage
        self.fetcher = fetcher or Fetcher(competitor.hosts)
        self.echo = echo or (lambda msg: None)
        self.patterns = competitor.url_patterns()
        self.rules = competitor.scope_rules(self.patterns)
        self.selectors = competitor.css_selectors()
        self.run = None
        self.prev = None
        self.pages = {}
        # robots by page, since VERSION
        self.read = {}
        # address: trouble, seen before, answer
        self.doubts = {}
        # address: first answer, asked once more later
        self.again = {}
        self.again_at = 0
        # address: why, for pages that worked
        self.unread = {}
        self.tried = set()
        self.answered = []
        self.waited = self.slowest = self.busy = 0
        # some pages ask to wait, not the site
        self.choosy = self.stopped = False
        # the note is about the whole site
        self.lost = False
        self.shut = 0
        self.asides = {}
        self.held, self.held_bytes = [], 0
        # {page: group} at the last check, and their sizes
        self.marks, self.sizes = {}, Counter()
        self.everywhere = False
        # the row that told this already
        self.credit = None
        self.done = False

    def start_run(self, fd):
        now = timezone.now()
        if held_elsewhere(self.c.domain, fd):
            return None
        # only with the lock of this domain
        close_left(self.c.domain)
        self.prev = (
            CheckRun.objects.filter(competitor=self.c, finished__isnull=False, pages_checked__gt=0)
            .exclude(note=INTERRUPTED).order_by("-started").first()
        )
        lock = {"lock": lock_note(self.c.domain, fd)}
        type(self.c).objects.filter(pk=self.c.pk, waiting__isnull=False).update(waiting=None)
        return CheckRun.objects.create(competitor=self.c, started=now, baseline=self.prev is None, discovery=lock)

    # nobody could keep a second check out
    def _not_started(self, exc):
        log.error("%s: no lock file: %s", self.c.domain, exc)
        if is_running(self.c.domain):
            return None
        now, before = timezone.now(), CheckRun.objects.filter(competitor=self.c, pages_checked__gt=0).exists()
        self.run = write(CheckRun.objects.create, competitor=self.c, started=now, finished=now, partial=True, note=NO_LOCK,
                         baseline=not before)
        self._hook(page_alerts.after_run, self.run)
        return self.run

    def execute(self):
        try:
            fd = take(self.c.domain)
        except NoLock as exc:
            return self._not_started(exc)
        if fd is None:
            self.echo("%s: a check is already running" % self.c.domain)
            return None
        try:
            self.run = write(self.start_run, fd)
            if self.run is None:
                self.echo("%s: a check is already running" % self.c.domain)
                return None
            self._finish()
        finally:
            os.close(fd)
            if self.done:
                self._hook(links.after_run, self.run)
                self._hook(inbound.after_run, self.run)
                self._hook(page_alerts.after_run, self.run)
        return self.run

    def _finish(self):
        run = self.run
        try:
            self._execute()
            if self.triage and not run.baseline and run.changes.exists():
                try:
                    triage.triage_run(run)
                except Exception:
                    log.exception("triage failed for run %s", run.pk)
            self.done = True
        except Exception as exc:
            run.partial = self.done = True
            run.note = ("Error: %s" % exc)[:300]
            raise
        finally:
            if not self.done:
                # told to stop
                run.partial, run.note = True, INTERRUPTED
            run.partial = run.partial or run.pages_failed > 0
            run.failures = run.failures[:MAX_FAILURES_STORED]
            run.finished = timezone.now()
            write(run.save)

    def _hook(self, call, *args, **kwargs):
        if not self.c.is_own_site:
            return
        try:
            call(*args, **kwargs)
        except Exception:
            log.exception("%r failed for %s", call, self.c.domain)

    def _record(self, page, anchors, change):
        write(links.record, page, anchors, change=change)

    def fail(self, url, reason):
        self.run.pages_failed += 1
        self.run.failures.append({"url": url, "reason": reason})

    def _wanted(self, url):
        return (
            bool(url) and len(url) <= fetch.MAX_URL and urlsplit(url).hostname in self.c.hosts and is_page_url(url)
            and matches_scope(url, self.rules)
        )

    def _announce(self, url):
        info = self.prev.discovery if self.prev else None
        if self.run.baseline or not info or not info.get("complete"):
            return False
        if self.prev.source != self.run.source:
            return False
        # newly in scope is not new
        return matches_scope(url, info.get("scope") or {})

    def _add_pages(self, urls):
        now = timezone.now()
        rows = []
        for url in urls:
            if url in self.pages or len(self.pages) + len(rows) >= self.max_tracked:
                continue
            rows.append(MonitoredPage(
                competitor=self.c, url=url, url_hash=url_hash(url), first_seen=now, pending_new=self._announce(url)
            ))
        if not rows:
            return []
        MonitoredPage.objects.bulk_create(rows, batch_size=500)
        missing = [r.url_hash for r in rows if r.pk is None]
        for i in range(0, len(missing), 500):
            for p in self.c.pages.filter(url_hash__in=missing[i:i + 500]):
                self.pages[p.url] = p
        for r in rows:
            if r.pk is not None:
                self.pages[r.url] = r
        return [r.url for r in rows]

    def _execute(self):
        run = self.run
        fetcher = self.fetcher
        home = self.c.home_url
        fetcher.deadline = fetcher.clock() + self.seconds
        run.discovery = {"scope": self.rules, "complete": False}
        rules = fetcher.load_robots(urlsplit(home).hostname)
        if rules is None:
            run.partial = True
            run.note = NO_ROBOTS
            if fetcher.moved_to and fetcher.moved_to not in self.c.hosts:
                run.note, run.discovery["to"] = MOVED, fetcher.moved_to
            n = self.c.live_pages().count()
            kind = "moved" if run.note == MOVED else KINDS.get(fetcher.robots_error, "refused")
            run.discovery |= {"lost": [n, n], "kinds": {kind: n}, "home": True}
            return
        self.pages = {p.url: p for p in self.c.pages.filter(is_file=False)}
        self.read = dict(
            Snapshot.objects.filter(page__competitor=self.c, version__gte=VERSION)
            .order_by("fetched_at", "id").values_list("page_id", "robots")
        )
        self.marks, self.sizes = self._marks()
        # a web page is no robots.txt
        odd = rules.status == 200 and rules.text.lstrip("\ufeff \t\r\n").startswith("<")
        if not odd:
            self._process_robots(home, rules)
        active = [p for p in self.pages.values() if p.removed_at is None and self._wanted(p.url)]
        room = max(0, self.max_tracked - len(self.pages))
        discovery = Discovery(fetcher, self.c.hosts, accept=self._wanted, known=self.pages, limit=room)
        new_urls = discovery.from_sitemaps(home)
        run.failures.extend(discovery.failures)
        crawl = False
        if not (new_urls or discovery.listed):
            if active and (new_urls is not None or discovery.errored):
                run.partial = True
                run.note = "Sitemap could not be read" if new_urls is None else "No pages found in the sitemap"
            else:
                crawl = True
        run.source = "crawl" if crawl else "sitemap"

        seeds = []
        if crawl:
            seeds = [home]
            if self.c.scope == Competitor.SCOPE_PREFIXES and self.c.scope_prefixes:
                seeds = [normalize_url(p, home) for p in self.c.scope_prefixes]
            seeds = [s for s in dict.fromkeys(seeds) if self._wanted(s)]
        fresh = self._add_pages(seeds + (new_urls or []))
        listed = discovery.listed
        recent = timezone.now() - REMOVED_DAYS
        known = [
            p for p in self.pages.values()
            if (p.removed_at is None or p.removed_at >= recent or p.url in listed) and self._wanted(p.url)
        ]
        known.sort(key=_rotation_key)
        queue = list(dict.fromkeys(seeds + fresh + [p.url for p in known if not _is_bad(p)]))
        seen = set(queue)
        later = deque(p.url for p in known if _is_bad(p) and p.url not in seen)
        seen.update(later)
        overflow = discovery.extra
        run.pages_found = len(seen) + overflow
        self.echo("%s: %s pages found via %s" % (self.c.domain, run.pages_found, run.source))

        attempts = consecutive = lost = i = 0
        cut = False
        while i < len(queue) or later:
            last = i >= len(queue)
            kept = 0 if last else min(len(later), math.ceil(BAD_SHARE * self.max_pages))
            capped = attempts >= self.max_pages - kept
            if capped or self._out_of_time(bool(kept)):
                run.capped = run.capped or capped
                if not capped:
                    run.partial = True
                    run.note = "Time limit reached"
                if last or not later:
                    cut = True
                    break
                cut, queue = True, queue[:i]
                continue
            url = later.popleft() if last else queue[i]
            i += not last
            if not fetcher.allowed(url):
                self.fail(url, fetch.ROBOTS)
                continue
            page = self.pages.get(url)
            self.tried.add(url)
            result = self._told_to_wait(url, self._ask(url, page))
            if result.error == fetch.TIMEOUT and fetcher.expired():
                # our limit, not theirs
                later.append(url)
                continue
            attempts += 1
            if self._doubt(url, page, result):
                ok, found_links = True, []
            else:
                ok, found_links = self._process(url, page, result, crawl)
            if result.ok or result.status == 304:
                self.answered = [url] + self.answered[:1]
                self.slowest = max(self.slowest, fetcher.took)
            failed = result.error in TRANSIENT or not ok
            if result.error in TRANSIENT and not last and not (page and page.trouble_told):
                self._ask_later(url, result)
            lost += failed
            consecutive = consecutive + 1 if failed else 0
            if self.stopped or consecutive >= conf.get("MAX_CONSECUTIVE_ERRORS"):
                consecutive = 0
                # a bad page may ask for more time than we have
                asked = self.stopped
                if asked or not self._alive():
                    self.stopped = True
                    if not (last and asked):
                        run.partial = True
                        run.note = STOPPED
                    break
            found = []
            for link in found_links:
                if link in seen or not self._wanted(link):
                    continue
                if len(self.pages) + len(found) >= self.max_tracked:
                    overflow += 1
                    continue
                if fetcher.allowed(link):
                    seen.add(link)
                    found.append(link)
            if found:
                self._add_pages(found)
                if not cut:
                    queue.extend(found)
            if crawl:
                run.pages_found = len(seen) + overflow
            if attempts % 25 == 0:
                run.pages_checked += len(self.held)
                write(run.save, update_fields=["pages_found", "pages_checked", "pages_failed", "failures"])
                run.pages_checked -= len(self.held)
        if not self.stopped:
            self._settle(attempts, crawl)
        self._mostly_unread(attempts)
        if self.held or odd:
            self._settle_same(crawl)
        if odd and not self.everywhere:
            self._process_robots(home, rules)
        if not self.everywhere and (crawl or new_urls is not None):
            self._mark_listed(set() if crawl else listed | set(new_urls), crawl or discovery.complete)
        if crawl:
            complete = not cut and not self.stopped and not overflow and not lost
        else:
            complete = discovery.complete
        run.discovery = {"scope": self.rules, "complete": complete}
        if self.lost or run.note == STOPPED:
            run.discovery |= self._what_is_lost(attempts)
        if not attempts and any(f["reason"] == fetch.ROBOTS for f in run.failures):
            run.partial = True
            run.note = BLOCKED
            n = len(run.failures)
            run.discovery |= {"lost": [n, n], "kinds": {"blocked": n}, "home": True}
        elif not run.pages_checked and not run.note:
            run.partial = True
            run.note = "No pages found"
        self._settle_asides()
        group_sitewide(run)
        group_troubles(run)
        PageLink.objects.filter(page__competitor=self.c, removed_at__lt=timezone.now() - LINK_DAYS, pending=0).delete()

    def _mark_listed(self, listed, complete):
        rows = {True: [], False: []}
        for page in self.pages.values():
            value = page.url in listed
            if page.pk and page.in_sitemap is not value and (value or complete):
                page.in_sitemap = value
                rows[value].append(page.pk)
        for value, pks in rows.items():
            for i in range(0, len(pks), 500):
                MonitoredPage.objects.filter(pk__in=pks[i:i + 500]).update(in_sitemap=value)

    # noindex pages read in full
    def _conditions(self, page):
        headers = {}
        robots_then = self.read.get(page.pk) if page else None
        # an end date passes without an edit
        read = robots_then is not None and not is_noindex(robots_then) and "unavailable_after" not in robots_then
        if read and page.removed_at is None and page.last_status == 200:
            if page.etag:
                headers["If-None-Match"] = page.etag
            if page.last_modified:
                headers["If-Modified-Since"] = page.last_modified
        return headers

    def _ask(self, url, page):
        result = self.fetcher.get(url, headers=self._conditions(page), tries=1)
        if result.status == 304 and is_noindex(read_robots(header=result.headers.get("x-robots-tag"))):
            result = self.fetcher.get(url, tries=1)
        if result.error == fetch.TIMEOUT:
            self.waited += self.fetcher.took
            if self.waited > SLOW_SHARE * self.seconds:
                self.fetcher.patience = min(conf.get("REQUEST_SECONDS"), max(QUICK, 2 * self.slowest))
        return result

    # one page may ask, or the whole site
    def _told_to_wait(self, url, result):
        if not _is_busy(result):
            self.busy = 0
            return result
        self.busy += 1
        if self.busy % 10 != 1 + self.choosy:
            return result
        wait = result.asked_wait or 2 * self.fetcher.delay
        others = self._worked()
        if others and (result.status == 503 or self.choosy or wait > fetch.longest_wait()):
            other = self.fetcher.get(others[0], tries=1)
            if other.error not in TRANSIENT:
                # next question after ten more
                self.busy += not self.choosy
                self.choosy = True
                return result
            wait = max(wait, other.asked_wait or 0)
        if not self.fetcher.hold(wait):
            self.stopped = True
            return result
        again = self.fetcher.get(url, tries=1)
        if not _is_busy(again):
            self.busy = 0
            if result.status == 429:
                self.fetcher.slow_down()
        elif others:
            self.choosy = self._alive()
            self.stopped = not self.choosy
        return again

    def _ask_later(self, url, result):
        wait = result.asked_wait or 0
        if wait <= fetch.longest_wait():
            self.again[url] = result
            self.again_at = max(self.again_at, self.fetcher.clock() + wait)

    def _out_of_time(self, bad_waiting=False):
        left = self.fetcher.remaining()
        if left is None:
            return False
        waiting = bool(self.again) or any(kind != SHUT and not seen for kind, seen, _ in self.doubts.values())
        return left <= (KEPT_TIME * waiting + BAD_SHARE * bad_waiting) * self.seconds

    # pages that worked last time, far apart
    def _worked(self):
        good = [
            p for p in self.pages.values()
            if p.last_status == 200 and not p.trouble and p.removed_at is None and p.url not in self.tried
        ]
        good.sort(key=lambda p: p.last_checked or NEVER, reverse=True)
        home = [p for p in good if p.url == self.c.home_url]
        urls = self.answered + [p.url for p in home + good[:1] + good[len(good) // 2:][:1] + good[-1:]]
        return [url for url in dict.fromkeys(urls) if self.fetcher.allowed(url)][: max(2, 3 - len(self.answered))]

    def _alive(self):
        fetcher = self.fetcher
        patience, fetcher.patience = fetcher.patience, conf.get("REQUEST_SECONDS")
        try:
            if any(fetcher.get(url).error not in TRANSIENT for url in self._worked()):
                return True
        finally:
            fetcher.patience = patience
        # no time to tell
        return fetcher.expired()

    # home and a few good pages
    def _still_there(self):
        home = self.pages.get(self.c.home_url)
        urls = list(self.answered)
        if home and home.last_status == 200 and home.removed_at is None and not self.doubts.get(home.url, ("", False))[1]:
            urls.insert(0, home.url)
        for url in dict.fromkeys(urls + self._worked()):
            if self.fetcher.allowed(url) and trouble_of(self.fetcher.get(url)) == GONE:
                return False
        return True

    def _note(self, page, kind):
        page.trouble_checks = page.trouble_checks + 1 if page.trouble else 1
        page.trouble, page.trouble_told, page.tried_at = kind, False, timezone.now()
        page.save(update_fields=["trouble", "trouble_checks", "trouble_told", "tried_at"])

    # not reported at first sight
    def _doubt(self, url, page, result):
        kind = trouble_of(result)
        if not kind or self.run.baseline or not page or not page.pk or not page.last_status or page.removed_at:
            return False
        if kind == page.trouble and page.trouble_told or kind == DOWN and page.last_status >= 500:
            return False
        # failed last time too, in any way
        seen = page.trouble == kind or kind == DOWN and bool(page.trouble)
        self._note(page, kind)
        self.fail(url, _reason(kind, result.status))
        result.content = b""
        self.doubts[url] = (kind, seen, result)
        return True

    def _site_problem(self, note):
        self.run.partial = self.lost = True
        self.run.note = note

    # worked last time, not read tonight
    def _missed(self, url):
        page = self.pages.get(url)
        return bool(page and page.last_checked and page.last_checked < self.run.started
                    and page.removed_at is None and page.last_status < 400)

    # unread before, no time today
    def _left_unread(self):
        return sum(1 for p in self.pages.values() if p.trouble == UNREAD and p.removed_at is None and p.url not in self.tried)

    # how many pages, why, and is home one
    def _what_is_lost(self, asked):
        run, left = self.run, self._left_unread()
        failed = {f["url"]: f["reason"] for f in run.failures if f["reason"] != fetch.ROBOTS and self._missed(f["url"])}
        why = Counter(failed.values())
        lost = [sum(why.values()) + left, asked + left]
        if run.note == STOPPED:
            lost = [run.pages_found - run.pages_checked, run.pages_found]
        elif why:
            lost.append(why.most_common(1)[0][0])
        kinds = Counter()
        for reason, n in why.items():
            kinds[KINDS.get(reason, "refused")] += n
        home = self.pages.get(self.c.home_url)
        return {"lost": lost, "kinds": kinds, "home": self._missed(self.c.home_url) and not home.trouble_told}

    def _forget(self, url):
        failure = next((f for f in self.run.failures if f["url"] == url), None)
        if failure:
            self.run.failures.remove(failure)
            self.run.pages_failed -= 1

    # pages that failed without a lasting reason
    def _look_again(self, crawl):
        waiting = list(self.again)
        for pause in PAUSES[: 1 if self.run.baseline else None]:
            if not waiting or not self.fetcher.hold(max(pause, self.again_at - self.fetcher.clock())):
                return
            failing = []
            for url in waiting:
                if self.fetcher.expired():
                    return
                result = self.fetcher.get(url, tries=1)
                if result.error in TRANSIENT:
                    failing.append(url)
                    if url in self.doubts and trouble_of(result) == DOWN:
                        self.doubts[url] = (DOWN, True, result)
                    continue
                self._forget(url)
                self.doubts.pop(url, None)
                if not self._doubt(url, self.pages.get(url), result):
                    self._process(url, self.pages.get(url), result, crawl)
            waiting = failing if len(failing) <= FEW else []

    def _settle(self, asked, crawl=False):
        if len(self.again) > 1 and not self._alive():
            self._site_problem(SITE_DOWN)
            return
        self._look_again(crawl)
        by = {kind: [] for kind in (GONE, FILE, LOOP, DOWN, SHUT)}
        for url, (kind, _, _) in self.doubts.items():
            by[kind].append(url)
        if len(by[SHUT]) >= MANY and len(by[SHUT]) > conf.get("SITEWIDE_RATIO") * asked:
            self._site_problem(REFUSED)
        else:
            for url in by[SHUT]:
                # two checks in a row
                if self.doubts[url][1]:
                    self._resolve(url, self.doubts[url][2])
        if self._mass_missing(by[GONE], asked) or len(by[GONE]) > 1 and not self._still_there():
            self._site_problem(MISSING)
            by[GONE] = []
        if len(by[DOWN]) > 1 and not self._alive():
            self._site_problem(SITE_DOWN)
            by[DOWN] = by[LOOP] = []
        for url in by[GONE] + by[FILE] + by[LOOP] + by[DOWN]:
            kind, seen, result = self.doubts[url]
            if not seen:
                if self.fetcher.expired() or kind == DOWN:
                    continue
                result = self.fetcher.get(url)
                if result.error in TRANSIENT and kind != trouble_of(result):
                    continue
            self._resolve(url, result)
        self.shut = len(by[SHUT])

    # one note for all, or page by page
    def _mostly_unread(self, asked):
        if self.lost or self.run.baseline or self.run.note == STOPPED:
            return
        now = [url for url in self.unread if self.pages[url].trouble == UNREAD]
        left = self._left_unread()
        n, of = len(now) + self.shut + left, asked + left
        if now and 2 * n >= of and n > 1:
            self._site_problem(MOSTLY_UNREAD)
        elif not self.stopped:
            self._tell_unread(now)

    # worked before, unread for some nights
    def _tell_unread(self, urls):
        now = timezone.now()
        pages = [p for p in map(self.pages.get, urls) if not p.trouble_told and p.last_checked and now - p.last_checked >= UNREAD_FOR]
        if not pages:
            return
        oldest = min(p.last_checked for p in pages)
        starts = list(self.c.runs.filter(started__gt=oldest).order_by("started").values_list("started", flat=True))
        for page in pages:
            # the first check that failed
            failing = now - next((at for at in starts if at > page.last_checked), now)
            if failing >= FAILING_FOR:
                write(self._unreadable, page, self.unread[page.url], (failing + timedelta(hours=4)).days + 1)

    def _unreadable(self, page, reason, nights):
        self.change(page, Change.STATUS_CHANGE, detail={"unread": reason, "nights": nights})
        page.trouble_told, page.etag, page.last_modified = True, "", ""
        page.save(update_fields=["trouble_told", "etag", "last_modified"])

    def _mass_missing(self, gone, asked):
        most = len(gone) > 1 and len(gone) == asked or len(gone) >= 5 and 2 * len(gone) > asked
        if not most or not self.answered or self.c.home_url in gone:
            return most
        # lasts, so it is real
        return 2 * sum(self.doubts[url][1] for url in gone) <= len(gone)

    def _resolve(self, url, result):
        run, (kind, _, first) = self.run, self.doubts[url]
        failure = {"url": url, "reason": _reason(kind, first.status)}
        if failure in run.failures:
            run.failures.remove(failure)
            run.pages_failed -= 1
        now = trouble_of(result)
        if now and now != kind:
            self.fail(url, _reason(now, result.status))
            return
        self._process(url, self.pages[url], result, False, sure=True)

    def _aside_change(self, value, held):
        first = min(held, key=lambda h: (h.page.url != self.c.home_url, len(h.page.url), h.page.url))
        stats, rows, _ = first.beside
        return self.change(
            first.page, Change.UPDATED, field_stats=stats, diff=rows, diff_hash=value, sitewide_group=value,
            detail={"beside": True}, before_id=first.snapshot, after_id=first.snapshot, pages=len(held),
            page_ids=self._page_ids(h.page.pk for h in held),
        )

    # empty for all pages, every: removed ones too
    def _page_ids(self, pks, every=False):
        pks = sorted(set(pks))
        whole = self.c.pages.filter(is_file=False) if every else self.c.live_pages()
        return [] if len(pks) >= whole.count() else pks

    # late pages join the row
    def _join(self, change, pages):
        if change.page_ids:
            ids = {*change.page_ids, *(p.pk for p in pages)}
            change.pages, change.page_ids = len(ids), self._page_ids(ids)
            change.save(update_fields=["pages", "page_ids"])

    def _settle_asides(self):
        least = sitewide_threshold(self.run.pages_checked)
        for value, held in self.asides.items():
            earlier = self.c.changes.filter(sitewide_group=value).order_by("-detected_at").first()
            # not read since that edit
            late = [h for h in held if earlier and h.read_at and h.read_at < earlier.detected_at]
            held = [h for h in held if h not in late]
            if late:
                self._join(earlier, [h.page for h in late])
            change = self._aside_change(value, held) if len(held) >= least else None
            for h in late:
                self._apply(h, earlier)
            for h in held:
                self._apply(h, change)

    def _apply(self, held, change):
        try:
            write(self._store_aside, held, change)
        except Exception:
            log.exception("could not store the menu of %s", held.page.url)

    def _store_aside(self, held, change):
        fields, anchors = json.loads(zlib.decompress(held.packed))
        page = held.page
        if change is None and held.edit["field_stats"]:
            before = Snapshot.objects.get(pk=held.snapshot)
            after = Snapshot.objects.get(pk=held.snapshot)
            after.pk, after.fetched_at = None, page.last_checked
            for name, value in fields.items():
                setattr(after, name, value)
            after.save(force_insert=True)
            prune_snapshots(page)
            change = self.change(page, Change.UPDATED, before=before, after=after, **held.edit)
        else:
            Snapshot.objects.filter(pk=held.snapshot).update(**fields)
        page.etag, page.last_modified = held.etag, held.last_modified
        page.save(update_fields=["etag", "last_modified"])
        self._hook(self._record, page, anchors, change)

    # {page: group}, and how many show it now
    def _marks(self):
        last = Snapshot.objects.filter(page=OuterRef("page")).order_by("-fetched_at", "-id").values("pk")[:1]
        rows = Snapshot.objects.filter(page__competitor=self.c, pk=Subquery(last))
        marks, sizes = {}, Counter()
        for pk, rest, status, removed in rows.values_list("page_id", "rest", "page__last_status", "page__removed_at"):
            mark = _mark_of(rest)
            if mark:
                marks[pk] = mark[1]
                sizes[mark[1]] += status == 200 and removed is None
        return marks, sizes

    # all pages it ever had
    def _history(self, name):
        had, whole = set(), None
        for pks, at in self.c.changes.filter(detail__group=name).values_list("page_ids", "detected_at"):
            had.update(pks)
            if not pks:
                whole = max(whole or at, at)
        if whole:
            # all there were
            had.update(self.c.pages.filter(is_file=False, first_seen__lte=whole).values_list("pk", flat=True))
        return had

    # one page on many addresses, as in maintenance
    def _settle_same(self, crawl):
        groups, (now, sizes) = {}, self._marks()
        for h in self.held:
            groups.setdefault(h.key, []).append(h)
            # counted again below
            sizes[now.pop(h.page.pk, "")] -= h.page.last_status == 200
        least = sitewide_threshold(self.run.pages_checked + len(self.held))
        live = {h.page.pk for h in self.held}.union(self.c.live_pages().values_list("pk", flat=True))
        rows = self.c.changes.filter(kind=Change.UPDATED, detail__has_key="group").order_by("-detected_at", "-id").defer("diff")
        before, named = list(rows[:MAX_ROWS]), {}
        for key, group in groups.items():
            old = sum(1 for h in group if h.shared)
            alike = len(group) >= least and 2 * (old + len({h.before for h in group if not h.shared})) > len(group)
            row = next((r for r in before if r.detail["key"] == key[:16]), None)
            if row is None and alike:
                row = next((r for r in before if r.detail["same"] == group[0].said), None)
            if alike or row:
                name = row.detail["group"] if row else "%s-%s" % (self.run.pk, key[:8])
                named.setdefault(name, []).extend(group)
                now.update({h.page.pk: name for h in group})
                sizes[name] += len(group)
            else:
                for h in group:
                    self._store(h, crawl)
        for name, group in named.items():
            was, tonight = self.sizes[name], sizes[name]
            outbreak = tonight >= STEADY * was and tonight - was >= least
            self._share(name, group, was, outbreak, len(live), crawl)
        told = self.run.changes.filter(detail__has_key="group").exists()
        self.everywhere = 2 * len(now.keys() & live) > len(live) and (
            told or bool(before) and before[0].detected_at > timezone.now() - SETTLED)

    # new pages, new rules, and pages that were told
    def _share(self, name, group, was, outbreak, live, crawl):
        parts, had = {}, self._history(name)
        ever = len(had | {h.page.pk for h in group})
        for h in group:
            stays, known = self.marks.get(h.page.pk) == name, h.page.pk in had and h.url != self.c.home_url
            if not stays and (outbreak or not known or h.lasting or any(h.flags)):
                kind = "new"
            elif _was_away(h.page):
                kind = "again"
            else:
                kind = "rule" if any(h.flags) else ""
            parts.setdefault((kind, h.flags if kind else None), []).append(h)
        new = sum(len(part) for (kind, _), part in parts.items() if kind == "new")
        credit = self.c.changes.filter(detail__group=name).order_by("-pk").first()
        for (kind, flags), part in parts.items():
            told = kind in ("new", "rule")
            if told:
                more = {"group": name, "key": part[0].key[:16], "flags": list(flags), "ever": ever}
                if kind == "new":
                    more |= {"outbreak": True} if outbreak else {}
                    more |= {"more": len(part)} if was else {}
                credit, first = write(self._one_page, part, [new if kind == "new" else len(part), live], more)
            for h in part:
                stays = self.marks.get(h.page.pk) == name
                # works again: a row of its own
                self._store(h, crawl, [2 if stays else 1, name], credit if told or not (stays or kind) else None)
            if told:
                Change.objects.filter(pk=credit.pk).update(after=first.page.latest_snapshot())

    # mark: 0 for a page of its own
    def _store(self, held, crawl, mark=0, row=None):
        self.credit = row
        held.result.content = zlib.decompress(held.result.content)
        try:
            self._process(held.url, held.page, held.result, crawl, mark=mark)
        finally:
            self.credit, held.result.content = None, b""

    def _one_page(self, group, of, more):
        first = min(group, key=lambda h: (h.url != self.c.home_url, len(h.url), h.url))
        result = replace(first.result, content=zlib.decompress(first.result.content))
        reading = self._read(first.url, first.page, result)
        value = hashlib.sha256(json.dumps([of, more], sort_keys=True).encode()).hexdigest()
        return self.change(
            first.page, Change.UPDATED, read=reading.ex, before=reading.prev, field_stats=reading.stats, diff=reading.rows,
            diff_hash=value, sitewide_group=value, detail={"same": first.said, "of": of, **more},
            pages=len(group), page_ids=self._page_ids((h.page.pk for h in group), every=True),
        ), first

    def _process_robots(self, home, rules):
        def store():
            changed = robots.store(self, normalize_url("/robots.txt", home), rules)
            if changed:
                prune_snapshots(changed)
        try:
            write(store)
        except Exception:
            log.exception("could not store robots.txt of %s", self.c.domain)

    # mark: decided at the end, None until then
    def _read(self, url, page, result, want_links=False, mark=None):
        if result.error or result.status != 200 or trouble_of(result):
            return None
        try:
            ex = extract(
                result.content, result.redirect_to or url, self.selectors, result.charset, want_links,
                result.headers.get("x-robots-tag", ""), result.headers.get("link", ""),
            )
        except TooComplex:
            return Reading()
        ex.redirect_to = result.redirect_to
        prev = page.latest_snapshot() if page and page.pk and page.last_status is not None else None
        if prev is None:
            return Reading(ex, None, {}, {})
        found, shared, back = compare(prev, ex), shared_mark(prev), False
        own = own_copy(page) if shared and WORDS & found[0].keys() and not mark else None
        if own is not None:
            mine = compare(own, ex)
            back = mark == 0 or not WORDS & mine[0].keys()
            prev, found = (own, mine) if back else (prev, found)
        elif shared and mark and shared[1] == mark[1] and self.credit is None:
            # the words are known already
            found = compare(prev, ex, SIGNALS)
        return Reading(ex, prev, *found, beside(prev, ex, found[0]), shared, back)

    def _hold(self, url, page, result, reading):
        if self.run.baseline or not reading.replaced() or page.pending_new:
            return False
        # that is told as such
        if result.redirect_to and page.last_redirect_to != result.redirect_to:
            return False
        if self.held_bytes > HELD_BYTES:
            return False
        content, ex = zlib.compress(result.content, 1), reading.ex
        self.held_bytes += len(content)
        said = (ex.title or ex.main_text.partition("\n")[0])[:100]
        self.held.append(Held(url, page, replace(result, content=content), reading.key(), said, reading.prev.content_hash,
                              reading.shared, tuple(reading.flags(url)), reading.lasting()))
        return True

    # parsed first, so the database waits less
    def _process(self, url, page, result, crawl, sure=False, mark=None):
        run = self.run
        checked, failed, listed = run.pages_checked, run.pages_failed, len(run.failures)
        kept = {f.attname: getattr(page, f.attname) for f in page._meta.concrete_fields} if page else {}

        def reset():
            run.pages_checked, run.pages_failed = checked, failed
            del run.failures[listed:]
            for name, value in kept.items():
                setattr(page, name, value)

        def store():
            reset()
            return self.process(url, page, result, reading, sure, mark)

        try:
            reading = self._read(url, page, result, crawl, mark)
            if reading and reading.ex and mark is None:
                if self._hold(url, page, result, reading):
                    return True, reading.ex.crawl
                if reading.shared and not reading.back:
                    mark = [2, reading.shared[1]]
                    if WORDS & reading.stats.keys():
                        # new words, and not held
                        reading, mark = self._read(url, page, result, crawl, 0), 0
            return True, write(store)
        except Exception:
            log.exception("could not process %s", url)
            reset()
            self.fail(url, PROCESSING)
            return False, []

    # read: whole lists, the snapshot is cut
    def change(self, page, kind, read=None, **kwargs):
        if self.credit:
            return self.credit
        verdict = triage.judge(
            kind, kwargs.get("field_stats") or {}, kwargs.get("detail") or {}, kwargs.get("before"),
            read or kwargs.get("after"), page.url,
        )
        return Change.objects.create(
            competitor=self.c, page=page, check_run=self.run, kind=kind, detected_at=timezone.now(),
            **verdict, **kwargs
        )

    def _failed(self, url, page, reason):
        self.fail(url, reason)
        if not page.pk:
            return []
        works = page.last_status and page.last_status < 400 and page.removed_at is None
        if works:
            self.unread[url] = reason
        if works and not page.trouble_told:
            self._note(page, UNREAD)
        else:
            page.tried_at = timezone.now()
            page.save(update_fields=["tried_at"])
        return []

    def _tell(self, url, page, kind, result):
        now, status = timezone.now(), result.status
        if kind == GONE:
            self.change(
                page, Change.REMOVED, detail={"status": [page.last_status, status]}, before=page.latest_snapshot()
            )
            page.removed_at = now
            self.run.pages_checked += 1
        else:
            detail = {"status": [page.last_status, status], "redirect_to": ["", ""]}
            if kind == LOOP:
                detail = {"loop": True}
            elif kind == FILE:
                detail = {"type": ["", result.headers.get("content-type", "").partition(";")[0].strip().lower()[:100]]}
            self.change(page, Change.STATUS_CHANGE, detail=detail)
            self.fail(url, _reason(kind, status))
        page.last_status = status or 302
        if kind == LOOP:
            page.last_redirect_to = ""
        page.trouble, page.trouble_told = kind, True
        page.tried_at = page.last_checked = now
        page.etag = page.last_modified = ""
        page.save()

    # sure: asked twice
    def process(self, url, page, result, reading=None, sure=False, mark=None):
        run = self.run
        now = timezone.now()
        status = result.status
        if page is None:
            self._add_pages([url])
            page = self.pages.get(url) or MonitoredPage(competitor=self.c, url=url, first_seen=now)
        known = page.pk is not None and page.last_status is not None
        kind = trouble_of(result)
        if kind and sure:
            self._tell(url, page, kind, result)
            return []
        if result.error:
            return self._failed(url, page, result.error)
        if kind == GONE:
            if not known:
                return self._failed(url, page, fetch.NOT_FOUND)
            page.removed_at = page.removed_at or now
            page.last_status = status
            page.tried_at = page.last_checked = now
            page.etag = page.last_modified = ""
            page.save()
            run.pages_checked += 1
            return []
        if kind:
            return self._failed(url, page, _reason(kind, status))
        redirect = status in fetch.REDIRECT_CODES
        if redirect and not known:
            target = urlsplit(result.redirect_to or "").hostname
            return self._failed(url, page, fetch.ROBOTS if target in self.c.hosts else fetch.OFFSITE)
        if status not in (200, 304) and not redirect or status == 304 and not known:
            return self._failed(url, page, "http %s" % status)

        if status == 200 and reading.ex is None:
            return self._failed(url, page, TOO_COMPLEX)
        read_at, was = page.last_checked, page.trouble if page.trouble_told else ""
        page.trouble, page.trouble_checks, page.trouble_told = "", 0, False
        page.tried_at = page.last_checked = now
        if status == 304:
            page.last_seen = now
            page.save()
            run.pages_checked += 1
            return []
        before = (page.last_status, page.last_redirect_to)
        was_removed = known and page.removed_at is not None
        page.removed_at = None
        if redirect:
            after = (status, result.redirect_to)
            if (before != after or was_removed) and not run.baseline:
                self.change(
                    page, Change.STATUS_CHANGE,
                    detail={"status": [before[0], after[0]], "redirect_to": [before[1], after[1]]},
                )
            page.last_status, page.last_redirect_to = after
            page.etag = page.last_modified = ""
            page.save()
            run.pages_checked += 1
            return []

        ex, prev, stats = reading.ex, reading.prev, reading.stats
        content = ex.content_hash
        moved = was_removed or before != (200, result.redirect_to) or was in (FILE, UNREAD)
        announce = page.pending_new and not run.baseline
        aside = None if run.baseline or announce or moved else reading.beside
        page.last_seen = now
        page.last_status = 200
        page.last_redirect_to = result.redirect_to
        page.last_hash = content
        page.pending_new = False
        page.etag = strip_controls(result.headers.get("etag", ""))[:300]
        page.last_modified = strip_controls(result.headers.get("last-modified", ""))[:100]
        edit = {"field_stats": stats, "diff": reading.rows, "diff_hash": reading.diff_hash}
        run.pages_checked += 1
        stored = ex.hidden()
        if not mark and prev is not None:
            # since when it has its own words
            back = now.isoformat() if reading.shared else (prev.rest or {}).get("back")
            stored["rest"] |= {"back": back} if back else {}
        if mark:
            stored["rest"]["same"] = mark
            if mark[0] == 1:
                # its links are read tomorrow
                page.etag = page.last_modified = ""
        elif reading.shared:
            gone = [s.pk for s in page.snapshots.all() if shared_mark(s) and s.pk != prev.pk]
            page.snapshots.filter(pk__in=gone).delete()
        if aside:
            fields = {name: stored[name] for name in ("links", "images", "rest")}
            held = Aside(
                page, prev.pk, read_at, page.etag, page.last_modified, edit, aside,
                zlib.compress(json.dumps([fields, ex.anchors]).encode("ascii")),
            )
            # read again if this check dies
            page.etag = page.last_modified = ""
            page.save()
            self.asides.setdefault(aside[2], []).append(held)
            return ex.crawl
        page.save()
        snapshot = change = None
        text = {
            "title": ex.title, "meta_description": ex.meta_description, "canonical": ex.canonical,
            "headings": ex.headings, "main_text": ex.main_text, "content_hash": content,
        }
        if prev is None or stats:
            snapshot = Snapshot.objects.create(
                page=page, fetched_at=now, http_status=200, redirect_to=result.redirect_to, **text, **stored
            )
            prune_snapshots(page)
        # one night leaves the links alone
        relinked = prev is not None and prev.links != stored["links"]
        if reading.shared:
            relinked = relinked or reading.shared[0] == (2 if reading.back else 1)
        returned = reading.shared and not mark
        if snapshot is None and (prev.version < VERSION or relinked or returned or prev.content_hash != content):
            # nothing to report
            Snapshot.objects.filter(pk=prev.pk).update(**text, **stored)
        if run.baseline or not known and not announce:
            pass
        elif announce:
            change = self.change(page, Change.NEW_PAGE, read=ex, after=snapshot)
        elif moved:
            detail = {"status": [before[0], 200], "redirect_to": [before[1], result.redirect_to]}
            if was in (LOOP, FILE, UNREAD):
                detail["was"] = was
            change = self.change(
                page, Change.STATUS_CHANGE, read=ex, detail=detail, before=prev, after=snapshot or prev, **edit
            )
        elif snapshot is not None and prev is not None:
            change = self.change(
                page, Change.UPDATED, read=ex, detail=reading.swap(url), before=prev, after=snapshot, **edit
            )
        if not (mark and mark[0] == 1) and (snapshot is not None or relinked or prev.version < VERSION):
            self._hook(self._record, page, ex.anchors, change)
        return ex.crawl
