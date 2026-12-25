import re
from urllib.parse import quote, unquote, unquote_plus, urlsplit, urlunsplit

from .discovery import SKIP_EXTENSIONS
from .fetch import normalize_url

SESSION = {
    "phpsessid", "jsessionid", "sessionid", "session_id", "sid", "_wpnonce", "nonce", "csrf", "csrf_token",
    "token", "ts", "timestamp", "_", "_t", "cachebust", "cachebuster", "cache_bust", "nocache",
}
VERSION = {
    "v", "ver", "version", "rev", "t", "cb", "cache", "hash", "h", "dpl", "updated", "modified", "mtime", "itok",
    "expires", "signature", "sig", "key-pair-id", "policy", "se", "sp", "sv", "sr", "st", "oh", "oe", "ccb",
}
SIZES = {"w", "h", "q", "s", "width", "height", "quality", "dpr", "auto", "fit", "crop", "format", "fm", "resize", "ssl"}
WRAPPERS = ("/_next/image", "/_vercel/image", "/.netlify/images", "/_image")
IN_PATH = re.compile(r"/(?:cdn-cgi/image|_ipx)/[^/]+/(.+)$")
# logo.3f2a1b9c.png, logo-3f2a1b9c.png
HEX_NAME = re.compile(
    r"(?:\.[0-9a-f]{8,64}|[-_](?=[0-9]*[a-f])(?=[a-f]*[0-9])[0-9a-f]{8,64})(?=\.[a-z0-9]{2,5}$)", re.I
)
BUNDLE = re.compile(r"/(?:_next/static|_astro|_nuxt|assets|build|static|dist)/")
# Vite and Astro file names
BUNDLE_NAME = re.compile(r"[.-]([\w-]{8})(?:_\w{4,8})?(?=\.[A-Za-z0-9]{2,5}$)")
HASH_FOLDER = re.compile(r"(?<=/static)/[0-9a-f]{32}(?:/[0-9a-f]{5})?(?=/)|/v\d{8,}(?=/)")
# /2026-12-24_18-15-02_806/
DATED_FOLDER = re.compile(r"/\d{4}-\d{2}-\d{2}[_T]\d{2}-\d{2}-\d{2}(?:_\d+)?(?=/)")
HASH_KEY = re.compile(r"^(?:[0-9a-f]{8,64}|\d+)$", re.I)


ESCAPE = re.compile(r"%([0-9a-fA-F]{2})")
UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
KEEP = "%/:?#[]@!$&'()*+,;=-._~"


def _escape(match):
    char = chr(int(match.group(1), 16))
    return char if char in UNRESERVED else match.group().upper()


# one spelling for each address
def plain_address(url):
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
        if not host.isascii():
            host = host.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        return url
    if port and port != {"http": 80, "https": 443}.get(parts.scheme):
        host = "%s:%s" % (host, port)
    path, query = (quote(ESCAPE.sub(_escape, part), safe=KEEP) for part in (parts.path or "/", parts.query))
    return urlunsplit((parts.scheme, host, path, query, ""))


def is_file(url):
    return urlsplit(url).path.lower().endswith(SKIP_EXTENSIONS)


def _random(token):
    return any(c.isupper() for c in token[1:]) and any(c.islower() for c in token)


def _plain_path(path):
    path = HEX_NAME.sub("", HASH_FOLDER.sub("", path))
    if BUNDLE.search(path):
        path = BUNDLE_NAME.sub(lambda m: "" if _random(m.group(1)) else m.group(), path)
    return path


def _query(query, drop, file):
    keep = []
    for part in query.split("&"):
        key, _, value = part.partition("=")
        key = unquote_plus(key).lower()
        if not key or key in drop or key.startswith(("x-amz-", "_nc_")):
            continue
        if not value and (file or HASH_KEY.match(key)):
            continue
        keep.append(part)
    return "&".join(keep)


def _tidy(url, drop, file):
    parts = urlsplit(url)
    path = _plain_path(parts.path) if file else parts.path
    return urlunsplit((parts.scheme, parts.netloc, path, _query(parts.query, drop, file), ""))


def _inner(url):
    parts = urlsplit(url)
    if parts.path.rstrip("/").endswith(WRAPPERS):
        for part in parts.query.split("&"):
            key, _, value = part.partition("=")
            if key in ("url", "href") and value:
                return unquote(value)
    found = IN_PATH.search(parts.path)
    if not found:
        return ""
    inner = found.group(1)
    return inner if "://" in inner else "/" + inner


def stable_image(raw, base=None):
    try:
        for _ in range(3):
            inner = _inner(raw)
            if not inner:
                break
            raw = inner
        url = normalize_url(raw, base) if base else raw
        return _tidy(url, SESSION | VERSION | SIZES, True) if url else ""
    except ValueError:
        return ""


def stable_link(url):
    try:
        file = is_file(url)
        return _tidy(url, SESSION | VERSION if file else SESSION, file)
    except ValueError:
        return url
