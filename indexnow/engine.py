import os
from collections import Counter
from datetime import timedelta
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import F, Min, OuterRef, Q, Subquery
from django.utils import timezone
from django.utils.crypto import salted_hmac
from requests.utils import requote_uri

from competitors import conf, fetch
from competitors.models import Change, MonitoredPage, Snapshot, site_hosts, url_hash
from tracker.connections import service
from tracker.models import IndexPage

from .models import IndexNow, IndexNowPage as Page

# indexnow.org/documentation and indexnow.org/faq
URL = "https://api.indexnow.org/indexnow"
MOST = 10000
LONGEST = 2048
DAY = timedelta(days=1)
GAP = timedelta(minutes=5)
SLOW = timedelta(minutes=10)
WAIT = timedelta(days=7)
KEEP = timedelta(days=365)
SECONDS = 25
FILE_BYTES = 100_000
PART = 500
ENGINES = ("Bing", "Yandex", "Naver", "Seznam", "Yep", "Amazon")
ANSWERS = {
    200: "Received",
    202: "Received, the key is still being checked",
    400: "Refused, they could not read the message",
    403: "Refused, they could not open the key file",
    422: "Refused, wrong address for this key file or sent too often",
    429: "They asked to wait",
}
PROBLEMS = {
    400: "The search engines could not read the last message (400), so its pages were not taken.",
    403: "The search engines could not open the key file, although it opens here. A firewall can cause this. "
         "The next try is tomorrow.",
    422: "The search engines refused the last pages (422). The addresses do not belong to this key file, "
         "or the pages were sent too often.",
}
LATE = "Waited more than 7 days"
SHUT = "Not sent, the page is hidden from search engines"
FOREIGN = "Not sent, the page is not on this site"
CLOUDFLARE = ("Cloudflare stopped the check to ask if it is a person. In Cloudflare, turn off Bot Fight Mode or add a "
              "Skip rule for this address, then check again.")
WEB_PAGE = "The address opens a web page, not the file. Check the folder and the name of the file."
EMPTY = "The file is there, but it is empty. Download it again and replace it."
OTHER_TEXT = "The file is there, but it holds another text. Download it again and replace it."
# so many to one address may be a closed site
SAME = 3
# menus, related pages, share tags
SMALL = {"links", "social"}
HIDDEN_STATES = ("BLOCKED_BY_META_TAG", "BLOCKED_BY_HTTP_HEADER", "BLOCKED_BY_ROBOTS_TXT")


def endpoint():
    # empty: nothing leaves this server
    return os.environ.get("INDEXNOW_URL", "" if settings.DEBUG else URL).strip()


def answer(code):
    if code in ANSWERS:
        return ANSWERS[code]
    return f"Their server had an error ({code})" if code else "No answer"


def key_for(site):
    # same key until it is saved
    return salted_hmac("indexnow", str(site.pk)).hexdigest()[:32]


def setting(site, save=False):
    if save:
        return IndexNow.objects.get_or_create(site=site, defaults={"key": key_for(site)})[0]
    return IndexNow.objects.filter(site=site).first() or IndexNow(site=site, key=key_for(site))


def file_url(row):
    return f"https://{row.host or main_host(row.site)}/{row.key}.txt"


def main_host(site):
    known = (MonitoredPage.objects.filter(competitor__site=site, competitor__is_own_site=True).values_list("url", flat=True)
             .first() or IndexPage.objects.filter(site=site).values_list("url", flat=True).first()
             or site.bing_site_url or site.gsc_property)
    host = (urlsplit(known).hostname or "") if "://" in known else ""
    return host if host in site_hosts(site.domain) else site.domain


def clean(site, url):
    url = fetch.normalize_url(url)
    if not url or len(url) > LONGEST:
        return None
    parts = urlsplit(url)
    return url if parts.hostname in site_hosts(site.domain) and parts.netloc == parts.hostname else None


def _wrong(r, host, key):
    status = r.status
    if r.headers.get("cf-mitigated") == "challenge":
        return CLOUDFLARE
    if status in (404, 410):
        return f"There is no file at this address yet ({status}). Check the folder and the name of the file."
    if status in (401, 403):
        return f"{host} does not let the check open the file ({status}). A login or a firewall can cause this."
    if r.error == fetch.UNSAFE:
        return f"{host} was not found on the internet."
    if r.error == fetch.REDIRECT_LOOP:
        return "The address sends visitors round in a circle, so the file never opens."
    if status == 429 or status >= 500:
        return f"{host} had an error ({status}). Try again in a minute."
    if r.error and r.error != fetch.TOO_LARGE:
        return f"{host} did not answer. Try again in a minute."
    if status != 200:
        return f"{host} did not show the file ({status})."
    text = r.content.decode("utf-8-sig", "replace").strip()
    if text == key:
        return ""
    if r.error or text.startswith("<") or text and "html" in r.headers.get("content-type", "").lower():
        return WEB_PAGE
    return OTHER_TEXT if text else EMPTY


def look(site, host, key):
    fetcher = fetch.Fetcher({host}, delay=0)
    fetcher.deadline = fetcher.clock() + SECONDS
    r = fetcher.get(f"https://{host}/{key}.txt", max_bytes=FILE_BYTES, robots=False)
    if r.status in fetch.REDIRECT_CODES and not r.error:
        to = urlsplit(r.redirect_to).hostname or ""
        return (to if to in site_hosts(site.domain) else None,
                f"The address sends visitors on to {to or 'another page'}. The file must open on {host}.")
    problem = _wrong(r, host, key)
    return None if problem else host, problem


def find_file(site, host, key):
    found, problem = look(site, host, key)
    # www or not, one hop
    if problem and found and found != host:
        found, problem = look(site, found, key)
    return (host if problem else found), problem


def check(row):
    row.host, problem = find_file(row.site, row.host or main_host(row.site), row.key)
    row.problem, row.checked_at = problem[:300], timezone.now()
    # someone may turn it off meanwhile
    row.save(update_fields=["host", "problem", "checked_at"])
    return not row.problem


def switch(row, on):
    if on and check(row):
        waiting = Page.objects.filter(site=row.site, state=Page.WAITING)
        if not row.on:
            row.on, row.since = True, timezone.now()
        # refused for the key: ask again now
        elif waiting.filter(code=403).update(sent_at=None) and not waiting.filter(code=429).exists():
            row.next_at = None
        row.save(update_fields=["on", "since", "next_at"])
    elif not on and row.on:
        row.on, row.problem = False, ""
        row.save(update_fields=["on", "problem"])
        Page.objects.filter(site=row.site, state=Page.WAITING).delete()
    return row


def _redirect(change):
    was, to = (change.detail or {}).get("redirect_to") or ("", "")
    return was or "", to or ""


def _why(change):
    if change.kind == Change.NEW_PAGE:
        return Page.NEW
    if change.kind == Change.REMOVED:
        return Page.REMOVED
    return Page.MOVED if change.kind == Change.STATUS_CHANGE and _redirect(change)[1] else Page.CHANGED


def _edited(change):
    stats = set(change.field_stats or {})
    return bool(stats) and (change.triage_label == Change.MEANINGFUL or not stats <= SMALL)


# errors, refusals and coming back are no news
def _lasting(change):
    if change.kind == Change.UPDATED:
        return _edited(change)
    if change.kind != Change.STATUS_CHANGE:
        return True
    detail, (was, to) = change.detail or {}, _redirect(change)
    before, now = detail.get("status") or (0, 0)
    if now in fetch.REDIRECT_CODES:
        return True
    if now != 200:
        return False
    back = "was" not in detail and (before in (404, 410) or before in fetch.REDIRECT_CODES)
    return back or was != to or _edited(change)


# the next check saw it too
def _confirmed(change):
    page = change.page
    return page.last_redirect_to == _redirect(change)[1] and page.last_checked and page.last_checked > change.detected_at


def _changes(row, since):
    changes = list(Change.objects.filter(
        competitor__site=row.site, competitor__is_own_site=True, detected_at__gt=since, check_run__finished__isnull=False,
        check_run__baseline=False, page__is_file=False)
        .exclude(triage_label=Change.AUTOMATED)
        # the page itself is the same
        .exclude(kind=Change.LINKS)
        # the same edit on many pages
        .exclude(kind=Change.UPDATED, sitewide_group__gt="")
        .annotate(text_before=F("before__content_hash"), text_after=F("after__content_hash"))
        .select_related("page").defer("diff", "page_ids").order_by("detected_at", "id"))
    same = Counter((c.check_run_id, _redirect(c)[1]) for c in changes if _why(c) == Page.MOVED)
    told = set(Page.objects.filter(site=row.site, why=Page.MOVED).values_list("url_hash", flat=True))
    held = {}
    for change in changes:
        moved, page = _why(change) == Page.MOVED, change.page
        if moved and same[change.check_run_id, _redirect(change)[1]] >= SAME and not _confirmed(change):
            if page.url_hash not in told:
                held.setdefault(page.pk, change)
            continue
        if change.kind == Change.UPDATED and page.pk in held:
            continue
        closed = held.pop(page.pk, None) if change.kind == Change.STATUS_CHANGE else None
        if closed is None:
            news = _lasting(change)
        # open again, was it edited meanwhile
        elif closed.text_before:
            news = change.text_after != closed.text_before
        else:
            news = _edited(change)
        if news:
            yield change


def _news(row, since):
    out = {}
    pages = IndexPage.objects.filter(site=row.site, active=True, first_seen__gt=since)
    # first reading holds old pages
    pages = pages.filter(first_seen__gt=F("sitemap__created") + DAY)
    pages = pages.filter(Q(sitemap_lastmod__isnull=True) | Q(sitemap_lastmod__gt=row.since - DAY))
    first = dict(IndexPage.objects.filter(site=row.site).order_by().values_list("sitemap").annotate(at=Min("first_seen")))
    for url, sitemap, at in pages.values_list("url", "sitemap", "first_seen"):
        if at > first[sitemap]:
            out[url] = (Page.NEW, at)
    for change in _changes(row, since):
        out[change.page.url] = (_why(change), change.detected_at)
    return out


def _noindex(robots):
    # googlebot's own rule says nothing here
    return not {"noindex", "bingbot:noindex"}.isdisjoint((robots or "").split(", "))


# pages no search engine may list
def hidden(site, urls):
    urls, out = {url_hash(url): url for url in urls}, set()
    mine = MonitoredPage.objects.filter(competitor__site=site, competitor__is_own_site=True)
    last = Snapshot.objects.filter(page=OuterRef("pk")).order_by("-fetched_at", "-id")
    text = mine.filter(is_file=True).annotate(text=Subquery(last.values("main_text")[:1])).values_list("text", flat=True).first()
    rules = fetch.Robots.parse(text or "")
    out.update(url for url in urls.values() if not rules.can_fetch(url, "Bingbot"))
    keys, read = list(urls), set()
    for i in range(0, len(keys), PART):
        part = keys[i:i + PART]
        rows = mine.filter(is_file=False, url_hash__in=part).annotate(robots=Subquery(last.values("robots")[:1]))
        for h, robots in rows.exclude(robots=None).values_list("url_hash", "robots"):
            read.add(urls[h])
            if _noindex(robots):
                out.add(urls[h])
        # what Google saw, when nobody else looked
        seen = IndexPage.objects.filter(site=site, url__in=[urls[h] for h in part]).filter(
            Q(latest__indexing_state__in=HIDDEN_STATES) | Q(latest__robots_state="DISALLOWED"))
        out.update(url for url in seen.values_list("url", flat=True) if url not in read)
    return out


def queue(site, rows):
    # {url: (why, at)}, newest news wins
    hashes = {url_hash(url): url for url in rows}
    waiting = {p.url_hash: p for p in Page.objects.filter(site=site, state=Page.WAITING)}
    new = []
    for h, url in hashes.items():
        why, at = rows[url]
        old = waiting.get(h)
        if old is None:
            new.append(Page(site=site, url=url, url_hash=h, why=why, found_at=at))
        elif old.found_at < at:
            Page.objects.filter(pk=old.pk).update(why=why, found_at=at)
    Page.objects.bulk_create(new, batch_size=500, ignore_conflicts=True)
    return len(new)


def collect(row):
    since = max(row.since, timezone.now() - WAIT)
    done = {}
    for h, at in Page.objects.filter(site=row.site, found_at__gte=since - WAIT).values_list("url_hash", "found_at"):
        done[h] = max(at, done.get(h, at))
    rows = {}
    for url, (why, at) in _news(row, since).items():
        url = clean(row.site, url)
        told = done.get(url_hash(url)) if url else None
        # sitemap and check both find it
        if url and (told is None or told < at and why != Page.NEW):
            rows[url] = (why, at)
    shut = hidden(row.site, rows)
    return queue(row.site, {url: news for url, news in rows.items() if url not in shut})


def sent_today(site, now=None):
    return Page.objects.filter(site=site, sent_at__gt=(now or timezone.now()) - DAY)


def _whole(row, text):
    if "://" in text:
        return text
    return f"https://{row.host}{text}" if text.startswith("/") else f"https://{text}"


def add(row, text):
    now, out, rows = timezone.now(), {"added": 0, "today": [], "outside": [], "hidden": []}, {}
    today = set(sent_today(row.site, now).values_list("url_hash", flat=True))
    for line in text.split():
        url = clean(row.site, _whole(row, line))
        if url is None:
            out["outside"].append(line[:200])
        elif url_hash(url) in today:
            out["today"].append(url)
        else:
            rows[url] = (Page.HAND, now)
    out["hidden"] = sorted(hidden(row.site, rows))
    for url in out["hidden"]:
        del rows[url]
    queue(row.site, rows)
    out["added"] = len(rows)
    return out


def _post(host, key, urls):
    # encoded addresses only, RFC 3986
    data = {"host": host, "key": key, "keyLocation": f"https://{host}/{key}.txt",
            "urlList": list(dict.fromkeys(requote_uri(url) for url in urls))}
    try:
        r = requests.post(endpoint(), json=data, timeout=(10, 30), allow_redirects=False, headers={
            "Content-Type": "application/json; charset=utf-8", "User-Agent": conf.get("USER_AGENT")})
    except requests.RequestException:
        return None, None
    return r.status_code, fetch.retry_after_seconds(r.headers.get("Retry-After"))


def _record(row, pages, code, wait, now):
    ids, hold = [p.pk for p in pages], GAP
    mine = Page.objects.filter(pk__in=ids)
    if code in (200, 202):
        mine.update(code=code, note="")
    elif code in (400, 422):
        mine.update(state=Page.REFUSED, code=code, note=answer(code))
    else:
        # tried again after a day
        with transaction.atomic():
            again = Page.objects.filter(site=row.site, state=Page.WAITING).values("url_hash")
            mine.filter(url_hash__in=list(again.values_list("url_hash", flat=True))).delete()
            mine.update(state=Page.WAITING, code=code, note=answer(code), sent_at=None if code == 429 else now)
        if code == 429:
            hold = min(max(SLOW, timedelta(seconds=min(wait or 0, 7 * 86400))), WAIT)
        elif code == 403:
            hold = DAY
    row.next_at = now + hold
    row.problem = PROBLEMS.get(code, row.problem)
    row.save(update_fields=["next_at", "problem"])


def send(row):
    now = timezone.now()
    waiting = Page.objects.filter(site=row.site, state=Page.WAITING)
    waiting.filter(found_at__lt=now - WAIT).update(state=Page.DROPPED, note=LATE)
    Page.objects.filter(site=row.site, found_at__lt=now - KEEP).delete()
    if not endpoint() or (row.next_at and row.next_at > now):
        return 0
    ready = waiting.exclude(url_hash__in=sent_today(row.site, now).values("url_hash")).order_by("found_at", "id")
    hosts, ready = {}, list(ready[:MOST])
    shut = hidden(row.site, [p.url for p in ready])
    # they may have changed since
    for page in ready:
        note = FOREIGN if clean(row.site, page.url) is None else SHUT if page.url in shut else ""
        if note:
            Page.objects.filter(pk=page.pk).update(state=Page.DROPPED, note=note)
        else:
            hosts.setdefault(urlsplit(page.url).hostname, []).append(page)
    if not hosts:
        return 0
    if not check(row):
        return 0
    sent = 0
    for host, pages in hosts.items():
        problem = "" if host == row.host else look(row.site, host, row.key)[1]
        ids = [p.pk for p in pages]
        if problem:
            waiting.filter(pk__in=ids).update(note=f"The key file does not open on {host}")
            continue
        # marked first, so never twice
        Page.objects.filter(pk__in=ids).update(state=Page.SENT, sent_at=now, code=None, note=answer(None))
        code, wait = _post(host, row.key, [p.url for p in pages])
        _record(row, pages, code, wait, now)
        sent += len(pages) if code in (200, 202) else 0
        if code in (403, 429):
            break
    return sent


def run(site):
    fd = service.lock(service.site_lock("indexnow", site.pk))
    if fd is None:
        return None
    try:
        row = IndexNow.objects.select_related("site").filter(site=site, on=True).first()
        if row is None:
            return 0
        collect(row)
        return send(row)
    finally:
        os.close(fd)


def start(site):
    service.spawn(["send_indexnow", "--site", site.domain])
