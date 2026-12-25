import json
import socket
import ssl
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import certifi
from cryptography import x509
from cryptography.x509.oid import NameOID

from competitors import fetch

SECONDS = 25
MOST = 64 * 1024
SOURCES = "https://data.iana.org/rdap/dns.json"
# asked only when nothing answers
CONTROLS = ("https://www.gstatic.com/generate_204", "https://api.cloudflare.com/client/v4/ips")

NO_SERVER = "The domain does not lead to a server"
NO_ANSWER = f"No answer within {SECONDS} seconds"
NO_CONNECTION = "Could not connect"
CIRCLE = "The home page sends visitors round in a circle"
CERT_OVER = "The certificate has run out"
CERT_OTHER = "The certificate belongs to another address"
CERT_SELF = "Browsers do not trust the certificate"
CERT_CHAIN = "Part of the certificate is missing on the server. Some visitors may see a warning"
CERT_NONE = "Your site has no certificate"
CERT_UNREAD = "The certificate could not be read. The next try is tomorrow"
NOT_PUBLISHED = "The registry of .{tld} does not publish this date"
NOT_FOUND = "The registry does not know this domain"
NO_REGISTRY = "The registry did not answer. The next try is tomorrow"


def nap(seconds):
    # a site may ask for minutes
    time.sleep(min(seconds, 2))


def _fetcher(hosts, seconds=SECONDS):
    f = fetch.Fetcher(set(hosts), delay=0, sleep=nap)
    f.deadline = f.clock() + seconds
    return f


# home page

def _home(url, hosts):
    r = _fetcher(hosts).get(url, max_bytes=MOST, truncate=True, robots=False)
    out = {"url": url, "status": r.status or None, "ok": False, "reason": ""}
    if r.error == fetch.UNSAFE:
        out["reason"] = NO_SERVER
    elif r.error == fetch.REDIRECT_LOOP:
        out["reason"] = CIRCLE
    elif r.error == fetch.TIMEOUT:
        out["reason"] = NO_ANSWER
    elif r.status >= 500:
        # a bot test still answers
        out["ok"] = "cf-mitigated" in r.headers
        out["reason"] = "" if out["ok"] else f"Server error {r.status}"
    elif not r.status:
        out["reason"] = NO_CONNECTION
    else:
        out["ok"] = True
    return out


def home(url, domain, hosts):
    first = None
    for address in [url] if url else [f"https://{domain}/", f"https://www.{domain}/", f"http://{domain}/"]:
        found = _home(address, hosts)
        # others must have a page
        if found["ok"] and (first is None or found["status"] < 400):
            return found
        first = first or found
        if found["reason"] == NO_CONNECTION and address.startswith("https:"):
            why = certificate(urlsplit(address).hostname)
            if why.get("chain"):
                return {**found, "ok": True, "reason": "", "cert": why}
            if why.get("blocks"):
                return {**found, "reason": why["note"], "cert": why}
    return first


def line_works():
    # is it us or them
    for url in CONTROLS:
        r = _fetcher({urlsplit(url).hostname}, 10).get(url, max_bytes=MOST, truncate=True, robots=False)
        if r.status and r.status < 500:
            return True
    return False


# certificate

def _connect(host):
    ips = fetch.resolve_host(host, 443)
    if not ips or not all(fetch.ip_allowed(ip) for ip in ips):
        raise fetch.UnsafeURL("private address")
    last = OSError("no address")
    for ip in ips[:3]:
        try:
            return socket.create_connection((ip, 443), timeout=8)
        except OSError as e:
            last = e
    raise last


def _der(host, trust):
    context = ssl.create_default_context(cafile=certifi.where())
    if not trust:
        # only to read its dates
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    with _connect(host) as raw, fetch.Watchdog(15) as watch:
        watch.attach(SimpleNamespace(sock=raw), raw)
        with context.wrap_socket(raw, server_hostname=host) as tls:
            return tls.getpeercert(True)


def certificate(host):
    out = {"end": None, "start": None, "by": "", "note": ""}
    try:
        try:
            der = _der(host, True)
        except ssl.SSLCertVerificationError as e:
            code = e.verify_code
            der = _der(host, False)
            if code == 10:
                out.update(note=CERT_OVER, blocks=True)
            elif code == 62:
                out.update(note=CERT_OTHER, blocks=True)
            elif code in (2, 20, 21):
                out.update(note=CERT_CHAIN, chain=True)
            else:
                out.update(note=CERT_SELF, blocks=True)
        cert = x509.load_der_x509_certificate(der)
        by = [a.value for oid in (NameOID.ORGANIZATION_NAME, NameOID.COMMON_NAME) for a in cert.issuer.get_attributes_for_oid(oid)]
        out.update(end=cert.not_valid_after_utc, start=cert.not_valid_before_utc, by=fetch.strip_controls(str(by[0]))[:120] if by else "")
    except (OSError, ValueError, fetch.UnsafeURL):
        return {**out, "note": CERT_UNREAD}
    return out


# domain

def registries():
    r = _fetcher({urlsplit(SOURCES).hostname}).get(SOURCES, max_bytes=2 * 1024 * 1024, robots=False)
    if not r.ok:
        return None
    try:
        out = {}
        for endings, urls in json.loads(r.content)["services"]:
            best = sorted(u for u in urls if u.startswith(("https://", "http://")))
            for ending in endings if best else ():
                out[str(ending).lower()] = best[-1] if best[-1].startswith("https") else best[0]
        return out if len(out) > 100 else None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _ask(url):
    for _ in range(2):
        r = _fetcher({urlsplit(url).hostname}).get(url, headers={"Accept": "application/rdap+json, application/json"},
                                                   max_bytes=512 * 1024, robots=False)
        if r.status in fetch.REDIRECT_CODES and r.redirect_to and not r.error:
            url = r.redirect_to
            continue
        break
    return r


def domain(name, servers):
    # longest first, co.uk exists too
    parts = name.lower().rstrip(".").split(".")
    out = {"name": name, "end": None, "note": "", "days": 1}
    server = servers.get(parts[-1])
    if not server:
        return {**out, "note": NOT_PUBLISHED.format(tld=parts[-1]), "days": 30}
    for i in range(max(0, len(parts) - 4), len(parts) - 1):
        tried = ".".join(parts[i:])
        r = _ask(f"{server.rstrip('/')}/domain/{quote(tried)}")
        if r.status in (400, 404, 422):
            continue
        try:
            if not r.ok:
                raise ValueError
            events = json.loads(r.content).get("events") or []
            end = next((e["eventDate"] for e in events if e.get("eventAction") == "expiration"), None)
            out["name"] = tried
            if not end:
                return {**out, "note": NOT_PUBLISHED.format(tld=parts[-1]), "days": 30}
            return {**out, "end": datetime.fromisoformat(end).astimezone(timezone.utc).date(), "days": 7}
        except (ValueError, KeyError, TypeError, AttributeError):
            return {**out, "note": NO_REGISTRY}
    return {**out, "note": NOT_FOUND, "days": 7}
