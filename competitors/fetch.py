import ipaddress
import os
import re
import socket
import threading
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
import urllib3
from protego import Protego
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NameResolutionError, NewConnectionError

from tracker import profiles

from . import conf

TIMEOUT = "timeout"
ROBOTS = "blocked by robots"
NOT_FOUND = "404"
SERVER_ERROR = "5xx"
RATE_LIMITED = "429"
FORBIDDEN = "blocked"
REDIRECT_LOOP = "redirect loop"
OFFSITE = "redirect off site"
TOO_LARGE = "too large"
NOT_HTML = "not html"
UNSAFE = "unsafe address"
CONNECTION = "connection error"

REDIRECT_CODES = {301, 302, 303, 307, 308}
ALLOWED_PORTS = {None, 80, 443}
ROBOTS_MAX_BYTES = 500 * 1024
MAX_URL = 2000
C0 = "".join(chr(i) for i in range(33))
URL_CONTROLS = re.compile("[\x00-\x1f\x7f]")
CONTROLS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def strip_controls(value):
    return CONTROLS.sub("", value or "")


class UnsafeURL(Exception):
    pass


def ip_allowed(ip):
    addr = ipaddress.ip_address(ip.split("%")[0])
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not (
        addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast
        or addr.is_reserved or addr.is_unspecified
    )


def resolve_host(host, port):
    if profiles.is_key(host):
        raise OSError("a social profile is no website")
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def check_url(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURL("scheme")
    if not parts.hostname or parts.username or parts.password:
        raise UnsafeURL("host")
    try:
        port = parts.port
    except ValueError:
        raise UnsafeURL("port")
    if port not in ALLOWED_PORTS:
        raise UnsafeURL("port")
    try:
        ips = resolve_host(parts.hostname, port or (443 if parts.scheme == "https" else 80))
    except (OSError, UnicodeError):
        raise UnsafeURL("dns")
    if not ips or not all(ip_allowed(ip) for ip in ips):
        raise UnsafeURL("private address")


_active = threading.local()


def _shutdown(fd):
    try:
        sock = socket.socket(fileno=fd)
    except OSError:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    finally:
        sock.detach()


class Watchdog:
    # recv timeouts reset per byte
    def __init__(self, seconds):
        self.seconds = max(seconds, 0.01)
        self.fired = False
        self._ends = None
        self._fd = -1
        self._guard = threading.Lock()
        self._timer = None
        self._prev = None

    def left(self):
        return max(self._ends - time.monotonic(), 0)

    def attach(self, conn, sock=None):
        sock = getattr(conn, "sock", None) if sock is None else sock
        with self._guard:
            if sock is not None and sock.fileno() >= 0:
                self._release()
                # outlives conn.sock and TLS wrapping
                self._fd = os.dup(sock.fileno())
            if self.fired:
                raise TimeoutError("deadline passed")

    def _release(self):
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def _fire(self):
        with self._guard:
            self.fired = True
            if self._fd >= 0:
                _shutdown(self._fd)

    def __enter__(self):
        self._prev = getattr(_active, "watch", None)
        _active.watch = self
        self._ends = time.monotonic() + self.seconds
        self._timer = threading.Timer(self.seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()
        return self

    def __exit__(self, *exc):
        self._timer.cancel()
        _active.watch = self._prev
        with self._guard:
            self._release()


def _attach(conn, sock=None):
    watch = getattr(_active, "watch", None)
    if watch is not None:
        watch.attach(conn, sock)


class _PeerCheck:
    # all addresses share one deadline
    def _dial(self):
        watch = getattr(_active, "watch", None)
        if watch is None:
            return super()._new_conn()
        name, timeout = self._dns_host, self.timeout
        try:
            ips = resolve_host(name, self.port)
        except OSError as exc:
            raise NameResolutionError(self.host, self, exc) from exc
        error = NewConnectionError(self, "no address")
        try:
            for ip in dict.fromkeys(ips):
                if watch.left() <= 0:
                    break
                self._dns_host, self.timeout = ip, min(timeout, watch.left())
                try:
                    return super()._new_conn()
                except (ConnectTimeoutError, NewConnectionError) as exc:
                    error = exc
            if watch.left() <= 0:
                raise ConnectTimeoutError(self, "deadline passed")
            raise error
        finally:
            self._dns_host, self.timeout = name, timeout

    # blocks DNS rebinding after check_url
    def _new_conn(self):
        sock = self._dial()
        try:
            peer = sock.getpeername()[0]
        except OSError:
            peer = None
        if peer is None or not ip_allowed(peer):
            sock.close()
            raise UnsafeURL("private address")
        try:
            _attach(self, sock)
        except TimeoutError:
            sock.close()
            raise
        return sock

    def request(self, *args, **kwargs):
        _attach(self)
        return super().request(*args, **kwargs)


class GuardedHTTPConnection(_PeerCheck, HTTPConnection):
    pass


class GuardedHTTPSConnection(_PeerCheck, HTTPSConnection):
    pass


class GuardedHTTPPool(HTTPConnectionPool):
    ConnectionCls = GuardedHTTPConnection


class GuardedHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = GuardedHTTPSConnection


class GuardedAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": GuardedHTTPPool, "https": GuardedHTTPSPool}


class Session(requests.Session):
    # followed by hand, may be malformed
    def get_redirect_target(self, resp):
        return None


def make_session():
    s = Session()
    s.trust_env = False
    s.mount("http://", GuardedAdapter(max_retries=0))
    s.mount("https://", GuardedAdapter(max_retries=0))
    return s


def _clean_url(url):
    url = url.strip(C0).replace("\t", "").replace("\r", "").replace("\n", "")
    return URL_CONTROLS.sub(lambda m: "%%%02X" % ord(m.group()), url)


def normalize_url(url, base=None):
    url = _clean_url(url or "")
    try:
        if base:
            url = urljoin(base, url)
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        return None
    netloc = host if port in ALLOWED_PORTS else "%s:%s" % (host, port)
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: int = 0
    headers: dict = field(default_factory=dict)
    content: bytes = b""
    error: str = ""
    redirect_to: str = ""

    @property
    def ok(self):
        return not self.error and self.status == 200

    @property
    def is_html(self):
        ctype = self.headers.get("content-type", "").lower()
        return not ctype or "html" in ctype

    # seconds, only when asked to wait
    @property
    def asked_wait(self):
        return retry_after_seconds(self.headers.get("retry-after")) if self.status in (429, 503) else None

    @property
    def charset(self):
        ctype = self.headers.get("content-type", "")
        for part in ctype.split(";")[1:]:
            k, _, v = part.strip().partition("=")
            if k.lower() == "charset" and v:
                return v.strip("'\"")
        return None


def retry_after_seconds(value):
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def longest_wait():
    return conf.get("MAX_DELAY") * 5


class Robots:
    def __init__(self, parser=None, allow_all=False, text="", status=200, hosts=()):
        self.parser = parser
        self.allow_all = allow_all
        self.text = text
        self.status = status
        self.hosts = set(hosts)

    @classmethod
    def parse(cls, text, **kwargs):
        return cls(Protego.parse(text), text=text, **kwargs)

    def can_fetch(self, url, user_agent):
        if self.parser is None:
            return self.allow_all
        return self.parser.can_fetch(url, user_agent)

    def crawl_delay(self, user_agent):
        return self.parser.crawl_delay(user_agent) if self.parser else None

    def site_maps(self):
        return list(self.parser.sitemaps) if self.parser else []


class Fetcher:
    def __init__(self, hosts, delay=None, session=None, sleep=time.sleep, clock=time.monotonic):
        self.hosts = set(hosts)
        self.delay = conf.get("DELAY") if delay is None else delay
        self.session = session or make_session()
        self.sleep = sleep
        self.clock = clock
        self.timeout = conf.get("TIMEOUT")
        self.user_agent = conf.get("USER_AGENT")
        self.robots = {}
        # where robots.txt leads outside
        self.moved_to = self.robots_error = ""
        self.requests_made = 0
        self.deadline = None
        # most seconds for one answer
        self.patience = conf.get("REQUEST_SECONDS")
        self.took = 0
        self._last = None

    def remaining(self):
        return None if self.deadline is None else self.deadline - self.clock()

    def expired(self):
        left = self.remaining()
        return left is not None and left <= 0

    def _wait(self, extra=0.0):
        gap = extra
        if self._last is not None:
            gap = max(gap, self.delay - (self.clock() - self._last))
        left = self.remaining()
        if left is not None:
            gap = min(gap, max(left, 0))
        if gap > 0:
            self.sleep(gap)

    # False when that is too long
    def hold(self, seconds):
        left = self.remaining()
        if seconds > longest_wait() or left is not None and seconds >= left:
            return False
        if seconds > 0:
            self.sleep(seconds)
        return True

    def slow_down(self):
        self.delay = min(max(self.delay * 2, 1.0), conf.get("MAX_DELAY"))

    def _request(self, url, headers, max_bytes, truncate=False):
        began = self.clock()
        try:
            check_url(url)
        except UnsafeURL:
            return FetchResult(url, url, error=UNSAFE)
        hdrs = {"User-Agent": self.user_agent, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5"}
        hdrs.update(headers or {})
        limit = min(self.timeout * 3, conf.get("REQUEST_SECONDS"), self.patience) - (self.clock() - began)
        left = self.remaining()
        if left is not None:
            limit = min(limit, left)
        if limit <= 0:
            return FetchResult(url, url, error=TIMEOUT)
        self.requests_made += 1
        deadline = self.clock() + limit
        with Watchdog(limit) as watch:
            result = self._read(url, hdrs, max_bytes, truncate, deadline)
        if watch.fired:
            result.error = TIMEOUT
        self.took = self.clock() - began
        return result

    def _read(self, url, hdrs, max_bytes, truncate, deadline):
        try:
            resp = self.session.get(
                url, headers=hdrs, timeout=(10, self.timeout), allow_redirects=False, stream=True
            )
        except UnsafeURL:
            return FetchResult(url, url, error=UNSAFE)
        except requests.Timeout:
            return FetchResult(url, url, error=TIMEOUT)
        except (requests.RequestException, urllib3.exceptions.HTTPError, OSError, ValueError):
            return FetchResult(url, url, error=CONNECTION)
        finally:
            self._last = self.clock()
        result = FetchResult(url, url, status=resp.status_code, headers={k.lower(): v for k, v in resp.headers.items()})
        try:
            length = int(result.headers.get("content-length") or 0)
        except ValueError:
            length = 0
        if length > max_bytes and not truncate:
            resp.close()
            result.error = TOO_LARGE
            return result
        chunks, size = [], 0
        try:
            for chunk in resp.iter_content(16384):
                chunks.append(chunk)
                size += len(chunk)
                if size > max_bytes:
                    if not truncate:
                        result.error = TOO_LARGE
                    break
                if self.clock() > deadline:
                    result.error = TIMEOUT
                    break
        except requests.Timeout:
            result.error = TIMEOUT
        except (requests.RequestException, urllib3.exceptions.HTTPError, OSError):
            result.error = CONNECTION
        finally:
            resp.close()
            self._last = self.clock()
        if result.error:
            chunks = []
        content = b"".join(chunks)
        if truncate and size > max_bytes:
            content = content[:max_bytes]
            # drop the cut last line
            content = content[: content.rfind(b"\n") + 1]
        result.content = content
        return result

    def get(self, url, headers=None, max_bytes=None, truncate=False, robots=True, tries=None):
        max_bytes = max_bytes or conf.get("MAX_BYTES")
        seen = {url}
        current = url
        for _ in range(conf.get("MAX_REDIRECTS") + 1):
            result = self._get_with_retries(current, headers, max_bytes, truncate, tries or conf.get("RETRIES") + 1)
            result.url = url
            if result.error or result.status not in REDIRECT_CODES:
                if current != url:
                    result.redirect_to = current
                return result
            location = result.headers.get("location")
            nxt = normalize_url(location, current) if location else None
            if not nxt:
                return result
            if nxt in seen:
                result.error = REDIRECT_LOOP
                return result
            if urlsplit(nxt).hostname not in self.hosts or (robots and not self.allowed(nxt)):
                result.redirect_to = nxt
                return result
            seen.add(nxt)
            current = nxt
        return FetchResult(url, current, error=REDIRECT_LOOP)

    def _get_with_retries(self, url, headers, max_bytes, truncate, tries):
        extra = 0.0
        for attempt in range(1, tries + 1):
            self._wait(extra)
            if self.expired():
                return FetchResult(url, url, error=TIMEOUT)
            result = self._request(url, headers, max_bytes, truncate)
            result.final_url = url
            retryable = result.error in (TIMEOUT, CONNECTION) or result.status == 429 or result.status >= 500
            if not retryable:
                return result
            asked = result.asked_wait or 0.0
            if attempt == tries or asked > longest_wait():
                break
            if result.status == 429:
                self.slow_down()
            extra = min(max(asked, self.delay * 2 ** attempt), longest_wait())
        if not result.error:
            result.error = RATE_LIMITED if result.status == 429 else SERVER_ERROR
        return result

    def load_robots(self, host, scheme="https"):
        result = self.get(
            "%s://%s/robots.txt" % (scheme, host), max_bytes=ROBOTS_MAX_BYTES, truncate=True, robots=False
        )
        about = {"status": result.status, "hosts": {host, urlsplit(result.redirect_to or "").hostname or host}}
        if result.status in (401, 403):
            rp = Robots(allow_all=False, **about)
        elif 400 <= result.status < 500 and result.status != 429:
            rp = Robots(allow_all=True, **about)
        elif result.status == 200 and not result.error:
            rp = Robots.parse(result.content.decode("utf-8", "replace"), **about)
        else:
            self.robots[host] = None
            self.robots_error = result.error
            if result.status in REDIRECT_CODES:
                self.moved_to = urlsplit(result.redirect_to or "").hostname or ""
            return None
        self.robots[host] = rp
        crawl_delay = rp.crawl_delay(self.user_agent)
        if crawl_delay:
            try:
                self.delay = max(self.delay, min(float(crawl_delay), conf.get("MAX_DELAY")))
            except (TypeError, ValueError):
                pass
        return rp

    def allowed(self, url):
        parts = urlsplit(url)
        if parts.hostname not in self.robots:
            self.load_robots(parts.hostname, parts.scheme)
        rp = self.robots.get(parts.hostname)
        if rp is None:
            return False
        return rp.can_fetch(url, self.user_agent)
