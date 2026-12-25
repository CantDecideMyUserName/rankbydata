import io
import re
import time
import zlib
from datetime import datetime, time as dtime, timezone as dt_timezone
from itertools import islice
from urllib.parse import urlsplit, urlunsplit

import requests
import urllib3
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from django.utils import dateparse, timezone
from google.auth.exceptions import GoogleAuthError
from urllib3.connection import HTTPConnection

from competitors.fetch import (
    ALLOWED_PORTS, REDIRECT_CODES, UnsafeURL, Watchdog, _active, _shutdown, check_url, make_session, normalize_url,
)

from ..crypto import CryptoError
from ..models import IndexPage, IndexSetting, IndexSitemap
from ..sources import creds, inspection, limits

USER_AGENT = "RankByDataBot/1.0"
TIMEOUT = 20
MAX_SECONDS = 120
WEB_SECONDS = 60
MAX_REDIRECTS = 5
DELAY = 1.0
WEB_DELAY = 0.2
MAX_BYTES = 20 * 1024 * 1024
MAX_CHILDREN = 50
MAX_URLS = 50000
MAX_URL_LEN = 600
MAX_LISTED = 500
MAX_DEPTH = 10
MAX_TAGS = 1_000_000
MAX_NAMES = 1000
# far past real tags
LONG_TAG = re.compile(rb"<[^<]{1000000}")
BOM = b"\xef\xbb\xbf"
BATCH = 500
ENTRY = ("url", "sitemap")


class FetchError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NotSitemap(Exception):
    pass


UNSAFE = "Points to a private or blocked address."
TOO_SLOW = "Took too long to answer."
NO_TIME = "Not read, the time for this check ran out."
TOO_COMPLEX = "This sitemap has too many tags."


class _Watch(Watchdog):
    sock = None

    def attach(self, conn, sock=None):
        # conn lets go early
        self.sock = sock or conn.sock or self.sock
        super().attach(conn, sock)

    def _fire(self):
        super()._fire()
        if self.sock is not None and self.sock.fileno() >= 0:
            _shutdown(self.sock.fileno())


class _Options:
    # urllib3 reads this per address
    def __iter__(self):
        if _active.watch.fired:
            raise TimeoutError
        return iter(HTTPConnection.default_socket_options)


def _session():
    s = make_session()
    for adapter in s.adapters.values():
        adapter.poolmanager.connection_pool_kw["socket_options"] = _Options()
    return s


class Fetcher:
    def __init__(self, sleep=time.sleep, session=None, seconds=None):
        self.session = session or _session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.sleep = sleep
        self.last = None
        self.delay = WEB_DELAY if seconds else DELAY
        self.until = time.monotonic() + seconds if seconds else None

    def get(self, url, max_bytes=MAX_BYTES):
        seen = {url}
        until = time.monotonic() + MAX_SECONDS
        if self.until is not None:
            until = min(until, self.until)
        for _ in range(MAX_REDIRECTS + 1):
            status, data, location = self._one(url, max_bytes, until)
            if location is None:
                return status, data
            nxt = normalize_url(location, url)
            if not nxt:
                raise FetchError("Redirects to a bad address.", status)
            if nxt in seen:
                raise FetchError("Redirect loop.", status)
            seen.add(nxt)
            url = nxt
        raise FetchError("Too many redirects.")

    def _one(self, url, max_bytes, until):
        if self.last is not None:
            wait = min(self.last + self.delay, until) - time.monotonic()
            if wait > 0:
                self.sleep(wait)
        limits.check_time()
        left = until - time.monotonic()
        if left <= 0:
            raise FetchError(NO_TIME)
        out = error = None
        with _Watch(left) as watch:
            try:
                out = self._read(url, max_bytes)
            except FetchError as e:
                error = e
        # a cut answer looks finished
        if watch.fired:
            raise FetchError(TOO_SLOW)
        if error:
            raise error
        return out

    def _read(self, url, max_bytes):
        try:
            check_url(url)
            with self.session.get(url, timeout=TIMEOUT, stream=True, allow_redirects=False) as r:
                if r.status_code in REDIRECT_CODES and r.headers.get("location"):
                    return r.status_code, b"", r.headers["location"]
                if r.status_code >= 400:
                    raise FetchError(f"Failed with status {r.status_code}.", r.status_code)
                data = bytearray()
                for chunk in r.iter_content(65536):
                    data += chunk
                    if len(data) > max_bytes:
                        raise FetchError("Larger than 20 MB.", r.status_code)
                return r.status_code, bytes(data), None
        except UnsafeURL as e:
            if str(e) == "dns":
                raise FetchError("Could not be reached (DNS lookup failed).") from None
            raise FetchError(UNSAFE) from None
        except requests.Timeout:
            raise FetchError("Timed out after 20 seconds.") from None
        except (requests.RequestException, urllib3.exceptions.HTTPError, OSError) as e:
            raise FetchError(f"Could not be reached ({type(e).__name__}).") from None
        finally:
            self.last = time.monotonic()


def gunzip(data, limit=MAX_BYTES):
    try:
        d = zlib.decompressobj(47)
        out = d.decompress(data, limit + 1)
    except zlib.error:
        raise NotSitemap("Bad gzip file.") from None
    if len(out) > limit:
        raise NotSitemap("Larger than 20 MB.")
    return out


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _when(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        dt = dateparse.parse_datetime(text)
        if dt is None:
            d = dateparse.parse_date(text[:10])
            dt = datetime.combine(d, dtime.min) if d else None
    except ValueError:
        return None
    if dt is None:
        return None
    return dt if timezone.is_aware(dt) else dt.replace(tzinfo=dt_timezone.utc)


def parse(data):
    if data[:2] == b"\x1f\x8b":
        data = gunzip(data)
    data = data.lstrip()
    if data.startswith(BOM):
        data = data[len(BOM):].lstrip()
    if not data.startswith(b"<"):
        lines = (x.strip() for x in io.TextIOWrapper(io.BytesIO(data), "utf-8", "replace"))
        urls = ((x, None) for x in lines if x.lower().startswith(("http://", "https://")))
        urls = list(islice(urls, MAX_URLS))
        if not urls:
            raise NotSitemap("This is not a sitemap.")
        return "urlset", urls
    if LONG_TAG.search(data):
        raise NotSitemap(TOO_COMPLEX)
    kind, out, path, names, tags = None, [], [], set(), 0
    loc = mod = None
    try:
        for event, elem in ElementTree.iterparse(io.BytesIO(data), events=("start", "end"), forbid_dtd=True):
            name = _local(elem.tag)
            if event == "start":
                if kind is None:
                    if name not in ("urlset", "sitemapindex"):
                        raise NotSitemap("This is not a sitemap.")
                    kind = name
                path.append(elem)
                names.add(elem.tag)
                tags += 1
                if len(path) > MAX_DEPTH or len(names) > MAX_NAMES or tags > MAX_TAGS:
                    raise NotSitemap(TOO_COMPLEX)
                if name in ENTRY:
                    loc = mod = None
                continue
            path.pop()
            if name in ENTRY:
                if loc:
                    out.append((loc, _when(mod)))
                if len(out) >= MAX_URLS:
                    break
            elif path and _local(path[-1].tag) in ENTRY and elem.text:
                if name == "loc":
                    loc = elem.text.strip()
                elif name == "lastmod":
                    mod = elem.text
            if path:
                # drop it from its parent
                del path[-1][:]
    except (ElementTree.ParseError, DefusedXmlException, UnicodeError):
        raise NotSitemap("This sitemap is not valid XML.") from None
    if kind is None:
        raise NotSitemap("This is not a sitemap.")
    return ("index" if kind == "sitemapindex" else "urlset"), out


def hosts_of(domain):
    d = domain.lower().strip(".")
    bare = d[4:] if d.startswith("www.") else d
    return {bare, f"www.{bare}"}


def clean_url(url, hosts):
    url = (url or "").strip()
    if not url or len(url) > MAX_URL_LEN:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or (parts.hostname or "") not in hosts:
        return None
    if parts.username or parts.password or port not in ALLOWED_PORTS:
        return None
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def robots_sitemaps(fetcher, domain):
    try:
        _, data = fetcher.get(f"https://{domain}/robots.txt", max_bytes=500 * 1024)
    except FetchError:
        return []
    out = []
    for line in data.decode("utf-8", "replace").splitlines():
        if line.strip().lower().startswith("sitemap:"):
            url = line.split(":", 1)[1].strip()
            if url and url not in out:
                out.append(url)
        if len(out) >= MAX_LISTED:
            break
    return out


def _upsert(site, urls, origin, index_flags=None):
    rows = {r.url: r for r in IndexSitemap.objects.filter(site=site)}
    out = []
    for url in urls:
        row = rows.get(url)
        if row is None:
            row = IndexSitemap.objects.create(site=site, url=url, origin=origin,
                                              is_index=bool((index_flags or {}).get(url)))
            rows[url] = row
        if row not in out:
            out.append(row)
    keep = {r.pk for r in out}
    IndexSitemap.objects.filter(site=site).exclude(origin="custom").exclude(pk__in=keep).delete()
    return out


def pick_sitemaps(site, fetcher, errors):
    custom = list(IndexSitemap.objects.filter(site=site, origin="custom").order_by("created", "id"))
    if custom:
        return [r for r in custom if r.selected]
    hosts = hosts_of(site.domain)
    if site.gsc_property:
        try:
            with creds.use_site(site):
                listed = inspection.list_sitemaps(site.gsc_property)
        except (RuntimeError, CryptoError, GoogleAuthError, OSError, ValueError) as e:
            # raw text can name server files
            text = str(e)[:300] if isinstance(e, RuntimeError) else creds.public_error(creds.short_error(e))
            errors.append({"url": "Search Console sitemaps", "error": text})
            stale = list(IndexSitemap.objects.filter(site=site, origin="gsc"))
            if stale:
                return [r for r in stale if r.selected]
        else:
            urls = [s["url"] for s in listed if clean_url(s["url"], hosts)]
            if urls:
                flags = {s["url"]: s["is_index"] for s in listed}
                return [r for r in _upsert(site, urls, "gsc", flags) if r.selected]
    urls = [u for u in robots_sitemaps(fetcher, site.domain) if clean_url(u, hosts)]
    if urls:
        return [r for r in _upsert(site, urls, "robots") if r.selected]
    return [r for r in _upsert(site, [f"https://{site.domain}/sitemap.xml"], "default") if r.selected]


class Reader:
    def __init__(self, site, fetcher, now):
        self.hosts = hosts_of(site.domain)
        self.fetcher = fetcher
        self.now = now
        self.found = {}
        self.visited = set()
        self.failed = set()
        self.errors = []

    def _add(self, row, entries):
        n, seen = 0, set()
        for loc, mod in entries:
            url = clean_url(loc, self.hosts)
            if not url or url in seen:
                continue
            seen.add(url)
            n += 1
            if url not in self.found and len(self.found) < MAX_URLS:
                self.found[url] = (row.pk, mod)
        return n

    def _get(self, url):
        status, data = self.fetcher.get(url)
        kind, entries = parse(data)
        return status, kind, entries

    def read(self, row):
        self.visited.add(row.url)
        row.last_fetched = self.now
        try:
            status, kind, entries = self._get(row.url)
        except (FetchError, NotSitemap) as e:
            row.last_status = getattr(e, "status", None) or (200 if isinstance(e, NotSitemap) else None)
            row.last_error = str(e)[:300]
            self.failed.add(row.pk)
            self.errors.append({"url": row.url, "error": str(e)})
            row.save()
            return
        row.last_status = status
        row.last_error = ""
        row.is_index = kind == "index"
        if kind == "urlset":
            row.url_count = self._add(row, entries)
            row.save()
            return
        total, bad = 0, []
        children = [u for u in (clean_url(loc, self.hosts) for loc, _ in entries) if u][:MAX_CHILDREN]
        for child in children:
            if child in self.visited:
                continue
            self.visited.add(child)
            try:
                _, ckind, centries = self._get(child)
                if ckind == "index":
                    raise NotSitemap("A sitemap index inside a sitemap index. Add its child sitemaps instead.")
            except (FetchError, NotSitemap) as e:
                bad.append(f"{child}: {e}")
                self.errors.append({"url": child, "error": str(e)})
                continue
            total += self._add(row, centries)
        row.url_count = total
        if bad:
            self.failed.add(row.pk)
            row.last_error = (f"{len(bad)} of {len(children)} child sitemaps failed. " + bad[0])[:300]
        row.save()


def _apply(site, setting, reader, now):
    urls = list(reader.found)
    keep = set(urls[:setting.max_pages])
    existing = {p.url: p for p in IndexPage.objects.filter(site=site).only(
        "id", "url", "active", "sitemap_id", "sitemap_lastmod", "last_seen_in_sitemap")}
    new, changed = [], []
    for url in urls:
        sm, mod = reader.found[url]
        active = url in keep
        page = existing.get(url)
        if page is None:
            new.append(IndexPage(site=site, url=url, sitemap_id=sm, first_seen=now, last_seen_in_sitemap=now,
                                 sitemap_lastmod=mod, active=active))
            continue
        page.sitemap_id, page.sitemap_lastmod, page.last_seen_in_sitemap, page.active = sm, mod, now, active
        changed.append(page)
    # someone may refresh meanwhile
    IndexPage.objects.bulk_create(new, batch_size=BATCH, ignore_conflicts=True)
    IndexPage.objects.bulk_update(changed, ["sitemap", "sitemap_lastmod", "last_seen_in_sitemap", "active"],
                                  batch_size=BATCH)
    # pages of failed sitemaps keep their state
    gone = [p.pk for u, p in existing.items()
            if p.active and u not in reader.found and p.sitemap_id not in reader.failed]
    _deactivate(gone)
    return len(new), len(gone)


def _deactivate(ids):
    for i in range(0, len(ids), BATCH):
        IndexPage.objects.filter(pk__in=ids[i:i + BATCH]).update(active=False)


def refresh(site, now=None, fetcher=None):
    from .rotation import snapshot_day

    now = now or timezone.now()
    setting, _ = IndexSetting.objects.get_or_create(site=site)
    fetcher = fetcher or Fetcher(seconds=WEB_SECONDS)
    errors = []
    rows = pick_sitemaps(site, fetcher, errors)
    reader = Reader(site, fetcher, now)
    for row in rows:
        reader.read(row)
    errors += reader.errors
    new = dropped = 0
    if not rows:
        gone = list(IndexPage.objects.filter(site=site, active=True).values_list("pk", flat=True))
        _deactivate(gone)
        dropped = len(gone)
    elif reader.found or len(reader.failed) < len(rows):
        new, dropped = _apply(site, setting, reader, now)
    setting.discovered_at = now
    setting.save(update_fields=["discovered_at", "updated"])
    snapshot_day(site, timezone.localdate(now))
    pages = IndexPage.objects.filter(site=site, active=True).count()
    return {"sitemaps": len(rows), "pages": pages, "new": new, "dropped": dropped, "errors": errors}


def validate(urls, fetcher=None):
    fetcher = fetcher or Fetcher(seconds=WEB_SECONDS)
    out = []
    for url in urls:
        item = {"url": url, "ok": False, "status": None, "count": 0, "is_index": False, "error": ""}
        try:
            status, data = fetcher.get(url)
            item["status"] = status
            kind, entries = parse(data)
        except (FetchError, NotSitemap) as e:
            item["status"] = item["status"] or getattr(e, "status", None)
            item["error"] = str(e)
        else:
            item.update(ok=True, count=len(entries), is_index=kind == "index")
            if not entries:
                item.update(ok=False, error="This sitemap lists no URLs.")
        out.append(item)
    return out
