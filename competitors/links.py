import json
import logging
import os
import queue
import socket
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.db.models import Case, Count, Exists, F, Min, OuterRef, Q, Subquery, When
from django.utils import timezone

from tracker.connections import service

from . import conf, fetch
from .fetch import MAX_URL, Fetcher, Robots, UnsafeURL, check_url, make_session, normalize_url, strip_controls
from .models import Change, LinkTarget, MonitoredPage, PageLink, matches_scope, url_hash
from .running import NoLock, open_lock

log = logging.getLogger(__name__)

BATCH = 500
# per page
MAX_LINKS, MAX_CHARS = 5000, 500_000
BROKEN_CODES = (404, 410)
REFUSED = (401, 402, 403)
NO_HOST = "no such website"
NO_DNS = "name server trouble"
PORT = "unusual port"
TOO_MANY = "too many redirects"
BAD_REDIRECT = "bad redirect"
# no links there to read
NO_PAGE = {fetch.NOT_FOUND, fetch.NOT_HTML, fetch.OFFSITE}
# four hours for uneven starts
WEEK, THIRD_DAY, DAY = timedelta(days=7), timedelta(days=2, hours=20), timedelta(hours=20)
LATE, AGAIN = timedelta(days=4), timedelta(minutes=1)
SEP = " | "
SECONDS = getattr(settings, "COMPETITORS_LINK_SECONDS", 900)
WORKERS = 4
TIMEOUT = 10
MISSES = 3
GONE_HOST = {getattr(socket, name) for name in ("EAI_NONAME", "EAI_NODATA") if hasattr(socket, name)}


def _texts(texts):
    out = ""
    for text in dict.fromkeys(texts):
        more = f"{out}{SEP}{text}" if out else text
        if len(more) > 300:
            break
        out = more
    return out


def _clean(links, page):
    base = page.last_redirect_to or page.url
    skip = {normalize_url(page.url), normalize_url(base)}
    out, left = {}, MAX_CHARS
    for row in links:
        if len(out) >= MAX_LINKS or left <= 0:
            break
        try:
            url = normalize_url(row.get("url"), base)
            if not url or url in skip or len(url) > MAX_URL or urlsplit(url).path.startswith("/cdn-cgi/"):
                continue
            key = url_hash(url)
        except ValueError:
            continue
        new = out.get(key)
        if new is None:
            new = out[key] = {"url": url, "nofollow": True, PageLink.MAIN: [], PageLink.NAV: [], "place": PageLink.NAV}
            left -= len(url)
        place = PageLink.NAV if row.get("place") == PageLink.NAV else PageLink.MAIN
        text = " ".join(strip_controls(row.get("anchor")).split())[:300]
        new[place] += [text] if text else []
        # content beats menu
        new["place"] = PageLink.MAIN if PageLink.MAIN in (place, new["place"]) else PageLink.NAV
        new["nofollow"] = new["nofollow"] and bool(row.get("nofollow"))
    for new in out.values():
        new["anchor"] = _texts(new.pop(PageLink.MAIN) + new.pop(PageLink.NAV))
    return out


def _targets(competitor, found):
    mine = LinkTarget.objects.filter(competitor=competitor)
    have = dict(mine.filter(url_hash__in=found).values_list("url_hash", "pk"))
    new = [key for key in found if key not in have]
    if new:
        pages = dict(MonitoredPage.objects.filter(competitor=competitor, url_hash__in=new).values_list("url_hash", "pk"))
        hosts = competitor.hosts
        LinkTarget.objects.bulk_create(
            [LinkTarget(competitor=competitor, url=found[key]["url"], url_hash=key, page_id=pages.get(key),
                        internal=urlsplit(found[key]["url"]).hostname in hosts) for key in new],
            batch_size=BATCH, ignore_conflicts=True,
        )
        have.update(mine.filter(url_hash__in=new).values_list("url_hash", "pk"))
    return have


def record(page, links, change=None):
    now, known = timezone.now(), page.links_read
    if not page.links_read:
        page.links_read = True
        MonitoredPage.objects.filter(pk=page.pk).update(links_read=True)
    found = _clean(links, page)
    targets = _targets(page.competitor, found)
    old = {link.target_id: link for link in PageLink.objects.filter(page=page)}
    # first reading adds nothing
    read_before = bool(old) or change is not None and (
        change.kind == Change.NEW_PAGE or change.before is not None and change.before.version > 1)
    by = change if read_before else None
    fresh, edited = [], []
    for key, row in found.items():
        values = {"anchor": row["anchor"], "place": row["place"], "nofollow": row["nofollow"]}
        link = old.pop(targets[key], None)
        if link is None:
            fresh.append(PageLink(page=page, target_id=targets[key], first_seen=now, added_by=by,
                                  pending=int(known or read_before), **values))
            continue
        if link.removed_at is not None:
            link.removed_at = link.removed_by = None
            link.pending += 1
            if by:
                link.first_seen, link.added_by = now, by
        elif all(getattr(link, name) == value for name, value in values.items()):
            continue
        for name, value in values.items():
            setattr(link, name, value)
        edited.append(link)
    for link in old.values():
        if link.removed_at is None:
            link.removed_at, link.removed_by = now, change
            link.pending -= 1
            edited.append(link)
    PageLink.objects.bulk_create(fresh, batch_size=BATCH, ignore_conflicts=True)
    PageLink.objects.bulk_update(
        edited, ["anchor", "place", "nofollow", "first_seen", "added_by", "removed_at", "removed_by", "pending"],
        batch_size=BATCH)


def _moved(competitor):
    # their links belong to another page
    rows = dict(competitor.pages.filter(removed_at__isnull=True).exclude(last_redirect_to="")
                .values_list("pk", "last_redirect_to"))
    if not rows:
        return []
    known = set(competitor.pages.filter(url_hash__in={url_hash(u) for u in rows.values()}).values_list("url", flat=True))
    return [pk for pk, to in rows.items() if to in known]


def live_links(competitor):
    links = PageLink.objects.filter(page__competitor=competitor, page__removed_at__isnull=True, removed_at__isnull=True)
    moved = _moved(competitor)
    if moved:
        links = links.exclude(page_id__in=moved)
    return links.exclude(page__last_status__in=fetch.REDIRECT_CODES)


def blame(added, seen, broken_by, since):
    # added while already dead
    return added if added and since and seen >= since else broken_by


def dead_links(competitor):
    return live_links(competitor).filter(target__state=LinkTarget.BROKEN, target__ignored=False)


def recount(competitor):
    rows = dead_links(competitor).values_list("added_by", "first_seen", "target__broken_by", "target__state_since")
    counts = Counter(blame(*row) for row in rows)
    counts.pop(None, None)
    edited = []
    for change in competitor.changes.filter(Q(broken_links__gt=0) | Q(pk__in=list(counts))).only("pk", "broken_links"):
        if change.broken_links != counts[change.pk]:
            change.broken_links = counts[change.pk]
            edited.append(change)
    Change.objects.bulk_update(edited, ["broken_links"], batch_size=BATCH)


# pages linking to each address
def tally(competitor):
    now = dict(live_links(competitor).order_by().values_list("target").annotate(Count("pk")))
    had = LinkTarget.objects.filter(competitor=competitor).values_list("pk", "pages")
    edited = [LinkTarget(pk=pk, pages=now.get(pk, 0)) for pk, n in had if n != now.get(pk, 0)]
    LinkTarget.objects.bulk_update(edited, ["pages"], batch_size=BATCH)


def _after(change, name):
    pair = (change.detail or {}).get(name) if change else None
    return pair[1] if pair else None


def _newer(one, other):
    return bool(one and other and one > other)


# another website, asked since the move
def _asked(target, change):
    return bool(target.hops and target.checked_at) and not (change and _newer(change.detected_at, target.checked_at))


def _ask_soon(target, page):
    if not _newer(page.last_checked, target.checked_at):
        return False
    target.checked_at = None
    return True


# page: the watched page it leads to
def _from_page(target, page, change, run):
    own = target.page_id == page.pk
    status, to = page.last_status, page.last_redirect_to if own else target.redirect_to
    was = (target.state, target.status, target.redirect_to, target.broken_by_id, target.reason)
    by = since = None
    if page.removed_at or status in BROKEN_CODES:
        state, since = LinkTarget.BROKEN, page.removed_at
        by = change if change and change.kind == Change.REMOVED else None
    elif status >= 500:
        again = target.state == LinkTarget.BROKEN or bool(
            target.state == LinkTarget.UNSURE and (target.status or 0) >= 500 and run
            and target.state_since < run.started)
        state, since = LinkTarget.BROKEN if again else LinkTarget.UNSURE, again and target.state_since
        by = change if again and (_after(change, "status") or 0) >= 500 else None
    elif not own:
        if status in fetch.REDIRECT_CODES:
            return bool(change and _newer(change.detected_at, target.checked_at)) and _ask_soon(target, page)
        state, status = LinkTarget.REDIRECT, 200
    elif status in fetch.REDIRECT_CODES or to and to != target.url:
        by = change if to and _after(change, "redirect_to") == to else None
        if status in fetch.REDIRECT_CODES and _asked(target, change):
            if target.state != LinkTarget.REDIRECT or not by or target.broken_by_id == by.pk:
                return False
            target.broken_by = by
            return True
        state = LinkTarget.REDIRECT
    else:
        state = LinkTarget.OK if status < 300 else LinkTarget.UNSURE
    if own and state != LinkTarget.REDIRECT:
        to = ""
    now = (state, status, to, by and by.pk, "")
    if now == was:
        return False
    # asked after the page was read
    if state != target.state and target.state not in (LinkTarget.UNCHECKED, LinkTarget.UNSURE) and _newer(
            target.checked_at, page.last_checked):
        return False
    if (state, by and by.pk) != (target.state, target.broken_by_id):
        target.state_since = by.detected_at if by else since or timezone.now()
    if to != target.redirect_to or state != LinkTarget.REDIRECT or status in fetch.REDIRECT_CODES:
        target.hops = 0 if own else target.hops
    target.state, target.status, target.redirect_to, target.broken_by_id, target.reason = now
    return True


# target: where a watched page redirects
def _from_end(target, page, change):
    if page.removed_at is None and page.last_status == 200:
        if target.url != page.last_redirect_to or not (
                target.checked_at is None or _newer(page.last_checked, target.checked_at)):
            return False
        if target.state != LinkTarget.OK:
            target.state, target.state_since = LinkTarget.OK, timezone.now()
        target.status, target.reason, target.redirect_to, target.hops, target.broken_by = 200, "", "", 0, None
        target.checked_at = page.last_checked
        return True
    if target.state != LinkTarget.BROKEN:
        return _ask_soon(target, page)
    if not change or change.kind != Change.REMOVED or target.broken_by_id == change.pk or (
            target.state_since < change.detected_at):
        return False
    target.broken_by, target.state_since = change, change.detected_at
    return True


FIELDS = ["state", "status", "reason", "redirect_to", "hops", "broken_by", "state_since", "checked_at",
          "missing_since"]


def refresh(competitor):
    mine = LinkTarget.objects.filter(competitor=competitor)
    same = MonitoredPage.objects.filter(competitor=competitor, url_hash=OuterRef("url_hash")).values("pk")[:1]
    mine.filter(Exists(same), internal=True, page__isnull=True).update(page=Subquery(same))
    moves = {c.page_id: c for c in competitor.changes.filter(kind__in=(Change.REMOVED, Change.STATUS_CHANGE))
             .only("page_id", "kind", "detail", "detected_at").order_by("detected_at", "id")}
    run = competitor.runs.filter(finished__isnull=False).order_by("-started").first()
    known = mine.filter(page__last_status__isnull=False)
    edited = [t for t in known.select_related("page") if _from_page(t, t.page, moves.get(t.page_id), run)]
    # other spellings of watched pages
    pages = {p.url_hash: p for p in competitor.pages.filter(last_status__isnull=False, is_file=False)}
    ends = {url_hash(p.last_redirect_to): p for p in sorted(pages.values(), key=lambda p: p.removed_at is None)
            if p.last_redirect_to}
    for t in mine.filter(internal=True, page__isnull=True):
        to = url_hash(t.redirect_to) if t.redirect_to else ""
        page = pages.get(to)
        end = None if page else ends.get(t.url_hash) or ends.get(to)
        if page and _from_page(t, page, moves.get(page.pk), run) or end and _from_end(t, end, moves.get(end.pk)):
            edited.append(t)
    LinkTarget.objects.bulk_update(edited, FIELDS, batch_size=BATCH)
    known.exclude(page__last_status__in=fetch.REDIRECT_CODES).filter(
        Q(checked_at__isnull=True) | Q(checked_at__lt=F("page__last_checked"))
    ).update(checked_at=Subquery(MonitoredPage.objects.filter(pk=OuterRef("page_id")).values("last_checked")[:1]))


WORKS = Q(state__in=(LinkTarget.OK, LinkTarget.REDIRECT))


# the rest is known from its page
def _ours_to_ask(competitor):
    return LinkTarget.objects.filter(
        Q(page__isnull=True) | Q(page__last_status__isnull=True) | Q(page__last_status__in=fetch.REDIRECT_CODES)
        | Q(state__in=(LinkTarget.BROKEN, LinkTarget.UNSURE)) | Q(state=LinkTarget.REDIRECT, hops=0)
        | Q(checked_at__gt=F("page__last_checked")), competitor=competitor, pages__gt=0)


def due(competitor, again=False):
    now = timezone.now()
    daily = Q(state=LinkTarget.BROKEN) | (
        Q(state=LinkTarget.UNSURE) & ~Q(status__in=REFUSED) & ~Q(reason=fetch.ROBOTS))
    when = (Q(checked_at__isnull=True) | Q(checked_at__lt=now - WEEK) | WORKS & Q(checked_at__lt=now - THIRD_DAY)
            | Q(state=LinkTarget.REDIRECT, hops=0, page__isnull=False)
            | daily & Q(ignored=False, checked_at__lt=now - DAY))
    if again:
        when |= Q(state__in=(LinkTarget.BROKEN, LinkTarget.UNSURE), checked_at__lt=now - AGAIN)
    return _ours_to_ask(competitor).filter(when)


# working links wait for the rest
def _in_order(rows):
    return rows.annotate(wait=Case(When(WORKS & Q(checked_at__isnull=False), then=1), default=0)).order_by(
        "wait", F("checked_at").asc(nulls_first=True), "pk")


def late(competitor):
    return _ours_to_ask(competitor).filter(WORKS, checked_at__lt=timezone.now() - LATE).count()


@dataclass
class Found:
    state: str
    status: int = None
    reason: str = ""
    redirect_to: str = ""
    hops: int = 0


class OutOfTime(Exception):
    pass


class _Head:
    def __init__(self, session):
        self.session = session

    def get(self, url, **kwargs):
        return self.session.head(url, **kwargs)


def _refusal(url):
    try:
        check_url(url)
    except UnsafeURL as exc:
        if exc.args == ("dns",):
            return NO_HOST if getattr(exc.__context__, "errno", None) in GONE_HOST else NO_DNS
        if exc.args == ("port",):
            return PORT
    return fetch.UNSAFE


class Asker:
    sleep, clock = staticmethod(time.sleep), staticmethod(time.monotonic)

    def __init__(self, seconds=None):
        self.deadline = self.clock() + (SECONDS if seconds is None else seconds)
        self.guard = threading.Lock()
        self.gates = {}
        self.robots = {}

    # one at a time per host
    @contextmanager
    def _turn(self, host):
        with self.guard:
            gate = self.gates.setdefault(host, [threading.Lock(), None])
        with gate[0]:
            wait = 0 if gate[1] is None else gate[1] + conf.get("DELAY") - self.clock()
            if self.clock() + max(wait, 0) >= self.deadline:
                raise OutOfTime
            if wait > 0:
                self.sleep(wait)
            try:
                yield
            finally:
                gate[1] = self.clock()

    def _tools(self):
        session = make_session()
        tools = []
        for way in (_Head(session), session):
            fetcher = Fetcher((), delay=0, session=way, sleep=self.sleep, clock=self.clock)
            fetcher.timeout, fetcher.deadline = TIMEOUT, self.deadline
            tools.append(fetcher)
        return tools

    def _request(self, fetcher, url, max_bytes=1):
        with self._turn(urlsplit(url).hostname):
            result = fetcher._request(url, None, max_bytes, truncate=True)
        # our limit, not theirs
        if self.clock() >= self.deadline:
            raise OutOfTime
        return result

    def _allowed(self, url, tools):
        parts = urlsplit(url)
        key = (parts.scheme, parts.netloc)
        if key not in self.robots:
            self._load_robots(key, tools)
        return self.robots[key].can_fetch(url, tools[1].user_agent)

    # rules at the end count
    def _load_robots(self, key, tools):
        url, keys = "%s://%s/robots.txt" % key, [key]
        for _ in range(conf.get("MAX_REDIRECTS") + 1):
            result = self._request(tools[1], url, fetch.ROBOTS_MAX_BYTES)
            place = result.headers.get("location") if result.status in fetch.REDIRECT_CODES else ""
            url = normalize_url(place, url) if place and not result.error else None
            if not url:
                break
            parts = urlsplit(url)
            if parts.path == "/robots.txt":
                keys.append((parts.scheme, parts.netloc))
        rules = Robots.parse(result.content.decode("utf-8", "replace")) if result.ok else Robots(allow_all=True)
        self.robots.update(dict.fromkeys(keys, rules))

    def _ask(self, url, tools):
        result = self._request(tools[0], url)
        if result.error == fetch.UNSAFE or result.status == 429 or not result.error and result.status < 400:
            return result
        # many servers refuse HEAD
        return self._request(tools[1], url)

    def look(self, url, tools):
        now, hops, seen = url, 0, {url}
        while True:
            to = now if now != url else ""
            if not self._allowed(now, tools):
                return Found(LinkTarget.UNSURE, None, fetch.ROBOTS, to, hops)
            result = self._ask(now, tools)
            if result.error:
                reason = _refusal(now) if result.error == fetch.UNSAFE else result.error
                return Found(LinkTarget.UNSURE, None, reason, to, hops)
            if result.status not in fetch.REDIRECT_CODES:
                break
            place = result.headers.get("location")
            onward = normalize_url(place, now) if place else None
            if not onward:
                return Found(LinkTarget.UNSURE, result.status, BAD_REDIRECT, to, hops)
            now, hops = onward, hops + 1
            if now in seen:
                return Found(LinkTarget.UNSURE, None, fetch.REDIRECT_LOOP, now, hops)
            if hops > conf.get("MAX_REDIRECTS"):
                return Found(LinkTarget.UNSURE, None, TOO_MANY, now, hops)
            seen.add(now)
        if 200 <= result.status < 300:
            return Found(LinkTarget.REDIRECT, result.status, "", to, hops) if to else Found(LinkTarget.OK, result.status)
        return Found(LinkTarget.BROKEN if result.status in BROKEN_CODES else LinkTarget.UNSURE, result.status, "", to, hops)

    def _host(self, rows, out):
        misses = 0
        try:
            tools = self._tools()
            for n, (pk, url, _) in enumerate(rows):
                try:
                    found = self.look(url, tools)
                except OutOfTime:
                    break
                except Exception:
                    log.exception("could not check link %s", pk)
                    continue
                out.put((pk, found))
                misses = misses + 1 if found.reason in (fetch.TIMEOUT, fetch.CONNECTION) else 0
                # asked to stop, or down
                if found.status == 429 or misses >= MISSES:
                    same = Found(LinkTarget.UNSURE, found.status, found.reason)
                    for later, _, checked in rows[n + 1:]:
                        if checked is None:
                            out.put((later, same))
                    break
        finally:
            out.put(None)

    def run(self, rows, save, tell=lambda done, total: None, first=()):
        hosts = {}
        for row in rows:
            hosts.setdefault(urlsplit(row[1]).hostname, []).append(row)
        out, batch, done, left = queue.Queue(), {}, 0, len(hosts)
        tell(0, len(rows))
        with ThreadPoolExecutor(max(1, min(WORKERS, left))) as pool:
            try:
                for host in sorted(hosts, key=lambda h: h not in first):
                    pool.submit(self._host, hosts[host], out)
                while left:
                    try:
                        item = out.get(timeout=2)
                    except queue.Empty:
                        item = ()
                    if item is None:
                        left -= 1
                    elif item:
                        batch[item[0]] = item[1]
                        done += 1
                        tell(done, len(rows))
                    if batch and (len(batch) >= 20 or not left or not item):
                        save(batch)
                        batch = {}
            except BaseException:
                self.deadline = 0
                raise
        return done


def _apply_to_page(target, found, now):
    page, clear = target.page, found.state in (LinkTarget.OK, LinkTarget.BROKEN) and not found.hops
    if target.state == LinkTarget.REDIRECT and page.last_status == 200:
        target.hops = max(found.hops, 1)
        return
    target.checked_at = now
    if page.removed_at is None and page.last_status in fetch.REDIRECT_CODES and not clear:
        state = LinkTarget.REDIRECT if found.state == LinkTarget.OK else found.state
        # the other website changed since
        if target.hops and state != target.state and not (state == LinkTarget.BROKEN and target.reason == NO_HOST):
            target.broken_by, target.state_since = None, now
        target.state, target.status, target.reason = state, found.status, found.reason
        target.redirect_to, target.hops = found.redirect_to or target.redirect_to, max(found.hops, 1)
        return
    if found.state == LinkTarget.UNSURE:
        return
    if found.state != target.state:
        target.broken_by, target.state_since = None, now
    target.state, target.status, target.reason = found.state, found.status, found.reason
    target.redirect_to, target.hops = found.redirect_to, found.hops


# hours, not dates: midnight, time zones
def _missing(target, found, now):
    if found.reason != NO_HOST:
        target.missing_since = None
        return found
    if target.reason != NO_HOST or not target.missing_since:
        target.missing_since = now
    gone = target.state == LinkTarget.BROKEN and target.reason == NO_HOST or now - target.missing_since >= DAY
    return replace(found, state=LinkTarget.BROKEN) if gone else found


def _apply(target, found, first, now):
    found = _missing(target, found, now)
    if target.page_id and target.page.last_status is not None:
        return _apply_to_page(target, found, now)
    state, reason = found.state, found.reason
    if target.state == LinkTarget.UNCHECKED:
        # never seen working
        target.state_since = first or now
    elif reason == NO_HOST and target.reason != NO_HOST or state != target.state and reason != NO_HOST:
        target.state_since = now
    if not state == target.state == LinkTarget.BROKEN:
        target.broken_by = None
    target.state, target.reason, target.status = state, reason, found.status
    target.redirect_to, target.hops, target.checked_at = found.redirect_to, found.hops, now


def _save(batch):
    now = timezone.now()
    targets = list(LinkTarget.objects.filter(pk__in=list(batch)).select_related("page"))
    new = [t.pk for t in targets if t.state == LinkTarget.UNCHECKED]
    first = dict(PageLink.objects.filter(target__in=new, removed_at__isnull=True).order_by()
                 .values_list("target").annotate(Min("first_seen")))
    for target in targets:
        _apply(target, batch[target.pk], first.get(target.pk), now)
    LinkTarget.objects.bulk_update(targets, FIELDS, batch_size=BATCH)


def _lock_name(competitor):
    return service.site_lock("links", competitor.pk)


# a file nobody can open counts as busy
def _lock(competitor):
    try:
        return open_lock(_lock_name(competitor))
    except NoLock as exc:
        log.error("%s: links not checked: %s", competitor.domain, exc)
        return None


def _take(competitor, tries=5):
    for n in range(tries):
        if n:
            time.sleep(0.2)
        fd = _lock(competitor)
        if fd is not None:
            os.ftruncate(fd, 0)
            return fd
    return None


def _tell(fd, **said):
    # one length, never half written
    os.pwrite(fd, json.dumps(said).encode().ljust(80), 0)


def _said(competitor):
    try:
        text = Path(tempfile.gettempdir(), f"rank-by-data-{_lock_name(competitor)}.lock").read_text()
        said = json.loads(text)
        return said if isinstance(said, dict) else {}
    except (OSError, ValueError):
        return {}


def progress(competitor):
    try:
        fd = open_lock(_lock_name(competitor))
    except NoLock:
        return None
    if fd is not None:
        os.close(fd)
        return None
    said = _said(competitor)
    return {"done": said.get("done", 0), "total": said.get("total", 0)}


# when the last check had no internet
def offline(competitor):
    return _said(competitor).get("offline")


def start(competitor):
    fd = _take(competitor, 2)
    if fd is None:
        return False
    try:
        # child keeps the lock
        service.spawn(["check_links", "--competitor", str(competitor.pk), "--again", "--fd", str(fd)], keep_fds=(fd,))
    finally:
        os.close(fd)
    return True


def _online(competitor):
    for host in competitor.hosts:
        try:
            check_url("https://%s/" % host)
            return True
        except UnsafeURL:
            pass
    return False


def _settle(competitor):
    refresh(competitor)
    recount(competitor)


def check(competitor, again=False, fd=None, seconds=None):
    _settle(competitor)
    tally(competitor)
    fd = _take(competitor) if fd is None else fd
    if fd is None:
        return None
    try:
        rows = list(_in_order(due(competitor, again)).values_list("pk", "url", "checked_at"))
        done = 0
        if rows and _online(competitor):
            done = Asker(seconds).run(rows, _save, lambda done, total: _tell(fd, done=done, total=total),
                                      competitor.hosts)
            # answers about watched pages
            _settle(competitor)
        elif rows:
            _tell(fd, offline=timezone.localtime().isoformat(timespec="seconds"))
            log.warning("%s: no connection, links not checked", competitor.domain)
    finally:
        os.close(fd)
    return done, len(rows)


def after_run(run):
    if run.competitor.is_own_site:
        check(run.competitor)


def _plain(url):
    parts = urlsplit(url)
    return (parts.hostname or "").removeprefix("www."), parts.path.rstrip("/"), parts.query


def lonely(competitor):
    linked = LinkTarget.objects.filter(competitor=competitor, internal=True, pages__gt=0)
    pages = list(competitor.pages.filter(is_file=False, removed_at__isnull=True, last_status=200)
                 .exclude(pk__in=_moved(competitor)).exclude(Exists(linked.filter(page=OuterRef("pk")))))
    pages = [p for p in pages if urlsplit(p.url).path not in ("", "/")]
    if not pages:
        return []
    # linked by another spelling
    others = linked.filter(page__isnull=True)
    ends = set(linked.exclude(redirect_to="").values_list("redirect_to", flat=True))
    ends |= set(others.values_list("url", flat=True))
    near = {_plain(u) for u in others.filter(state__in=(LinkTarget.UNCHECKED, LinkTarget.UNSURE))
            .values_list("url", flat=True)}
    return [p for p in pages if p.url not in ends and p.last_redirect_to not in ends and _plain(p.url) not in near]


def pages_read(competitor):
    pages = competitor.pages.filter(is_file=False, removed_at__isnull=True).exclude(
        last_status__in=fetch.REDIRECT_CODES)
    left = list(pages.filter(links_read=False).values_list("url", flat=True))
    skip = 0
    if left:
        run = competitor.runs.filter(finished__isnull=False, pages_checked__gt=0).order_by("-started").first()
        none = {f["url"] for f in run.failures if f["reason"] in NO_PAGE} if run else ()
        rules = competitor.scope_rules()
        skip = sum(1 for url in left if url in none or not matches_scope(url, rules))
    total = pages.count()
    return total - len(left), total - skip
