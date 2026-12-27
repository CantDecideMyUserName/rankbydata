import logging
import threading
from collections import deque
from urllib.parse import urljoin, urlsplit

import requests
import urllib3
from django.core.cache import cache
from django.utils.html import escape

from tracker import profiles

from . import conf
from .fetch import REDIRECT_CODES, UnsafeURL, Watchdog, check_url, make_session

MAX_BYTES = 100 * 1024
MAX_REDIRECTS = 3
HOP_SECONDS = 6
OK_TTL = 7 * 86400
FAIL_TTL = 3600
THREADS = 4
log = logging.getLogger(__name__)
_lock = threading.Lock()
_queue = deque()
_queued = set()
_running = 0

SIGNATURES = [
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\x00\x00\x01\x00", "image/x-icon"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"\xff\xd8\xff", "image/jpeg"),
]


def sniff(data):
    for magic, ctype in SIGNATURES:
        if data.startswith(magic):
            return ctype
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def fetch_icon(domain):
    url = "https://%s/favicon.ico" % domain
    session = make_session()
    try:
        for _ in range(MAX_REDIRECTS + 1):
            check_url(url)
            with Watchdog(HOP_SECONDS) as watch:
                resp = session.get(
                    url, headers={"User-Agent": conf.get("USER_AGENT")}, timeout=(3, 4),
                    allow_redirects=False, stream=True,
                )
                try:
                    if resp.status_code in REDIRECT_CODES and resp.headers.get("location"):
                        url = urljoin(url, resp.headers["location"])
                        if urlsplit(url).scheme not in ("http", "https"):
                            return None
                        continue
                    if resp.status_code != 200:
                        return None
                    data = b""
                    for chunk in resp.iter_content(16384):
                        data += chunk
                        if len(data) > MAX_BYTES:
                            return None
                finally:
                    resp.close()
            if watch.fired:
                return None
            ctype = sniff(data)
            return (ctype, data) if ctype else None
    except (UnsafeURL, requests.RequestException, urllib3.exceptions.HTTPError, OSError, ValueError):
        return None
    finally:
        session.close()
    return None


def _key(domain):
    return "competitors:favicon:%s" % domain


def get_icon(domain):
    hit = "" if profiles.is_key(domain) else cache.get(_key(domain))
    if hit is None and conf.get("ICONS"):
        _later(domain)
    return hit or None


def _later(domain):
    global _running
    with _lock:
        if domain in _queued:
            return
        _queued.add(domain)
        _queue.append(domain)
        if _running >= THREADS:
            return
        _running += 1
    threading.Thread(target=_work, name="favicon", daemon=True).start()


def _work():
    global _running
    while True:
        with _lock:
            if not _queue:
                _running -= 1
                return
            domain = _queue.popleft()
        icon = None
        try:
            icon = fetch_icon(domain)
        except Exception:
            log.exception("favicon %s", domain)
        try:
            cache.set(_key(domain), icon or "", OK_TTL if icon else FAIL_TTL)
        except Exception:
            log.exception("favicon cache %s", domain)
        with _lock:
            _queued.discard(domain)


def letter_svg(domain):
    letter = next((ch for ch in domain if ch.isalnum()), "?").upper()
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect x="0.5" y="0.5" width="31" height="31" rx="7.5" fill="#ffffff" stroke="#e5e7eb"/>'
        '<text x="16" y="21.5" text-anchor="middle" font-family="system-ui, -apple-system, Arial, sans-serif" '
        'font-size="15" font-weight="600" fill="#4b5563">%s</text></svg>' % escape(letter)
    ).encode("utf-8")
