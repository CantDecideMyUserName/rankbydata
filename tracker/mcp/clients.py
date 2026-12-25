import json
import re
import secrets
import unicodedata
from datetime import timedelta
from urllib.parse import unquote, urlsplit

import requests
import urllib3
from django.utils import timezone

from competitors.fetch import UnsafeURL, Watchdog, check_url, make_session

from ..models import OAuthClient

ID_PREFIX = "rtapp_"
ID_MAX = 300
URI_MAX = 500
URIS = 10
NAME_MAX = 80
DOC_MAX = 10 * 1024
DOC_SECONDS = 6
AGENT = "RankByDataBot/1.0"
LOOPBACK = ("localhost", "127.0.0.1", "::1")
PRINTABLE = re.compile(r"[\x21-\x7e]+")
MAX_AGE = re.compile(r"max-age=(\d{1,9})")
KEEP_MIN, KEEP_MAX, KEEP = 300, 86400, 3600


class BadClient(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def split(url, longest=URI_MAX):
    if not isinstance(url, str) or len(url) > longest or not PRINTABLE.fullmatch(url) or "\\" in url or "#" in url:
        return None
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        return None
    return parts if parts.hostname and "@" not in parts.netloc else None


def is_local(url):
    parts = split(url)
    return bool(parts) and parts.scheme == "http" and parts.hostname in LOOPBACK


def good_redirect(url):
    parts = split(url)
    return bool(parts) and (parts.scheme == "https" or is_local(url))


def returns_to(client, url):
    if url in client.redirect_uris:
        return True
    if not is_local(url):
        return False
    # local apps pick any port
    asked = split(url)
    return any(is_local(u) and (split(u).hostname, split(u).path, split(u).query) ==
               (asked.hostname, asked.path, asked.query) for u in client.redirect_uris)


def host_of(url):
    parts = split(url)
    return parts.hostname if parts else ""


def clean_name(value):
    # no hidden or reversing characters
    text = "".join(" " if unicodedata.category(c)[0] == "C" else c for c in value) if isinstance(value, str) else ""
    return " ".join(text.split())[:NAME_MAX].strip()


def _details(data):
    uris = data.get("redirect_uris")
    if not isinstance(uris, list):
        raise BadClient("invalid_redirect_uri", "Send redirect_uris as a list.")
    # other schemes are left out
    uris = [u for u in dict.fromkeys(u for u in uris if isinstance(u, str)) if good_redirect(u)][:URIS]
    if not uris:
        raise BadClient("invalid_redirect_uri", "Use an https address, or http on localhost.")
    for name, needed in (("grant_types", "authorization_code"), ("response_types", "code")):
        given = data.get(name)
        if given is not None and (not isinstance(given, list) or needed not in given):
            raise BadClient("invalid_client_metadata", f"{name} must include {needed}.")
    return {"name": clean_name(data.get("client_name")) or host_of(uris[0])[:NAME_MAX], "redirect_uris": uris}


def register(data):
    if not isinstance(data, dict):
        raise BadClient("invalid_client_metadata", "Send a JSON object.")
    return OAuthClient.objects.create(client_id=ID_PREFIX + secrets.token_urlsafe(24), kind="registered",
                                      **_details(data))


def _good_document_url(url):
    parts = split(url, ID_MAX)
    return (bool(parts) and parts.scheme == "https" and parts.port in (None, 443) and parts.path not in ("", "/")
            and not any(unquote(p) in (".", "..") for p in parts.path.split("/")))


def _fetch(url):
    try:
        check_url(url)
        with make_session() as session, Watchdog(DOC_SECONDS) as watch:
            headers = {"User-Agent": AGENT, "Accept": "application/json", "Accept-Encoding": "identity"}
            with session.get(url, headers=headers, timeout=(3, 3), allow_redirects=False, stream=True) as resp:
                if resp.status_code != 200:
                    raise BadClient("invalid_client", "The app's details could not be read.")
                body = resp.raw.read(DOC_MAX + 1, decode_content=False)
                caching = resp.headers.get("Cache-Control", "").lower()
    except (UnsafeURL, requests.RequestException, urllib3.exceptions.HTTPError, OSError):
        raise BadClient("invalid_client", "The app's details could not be read.")
    if watch.fired or len(body) > DOC_MAX:
        raise BadClient("invalid_client", "The app's details could not be read.")
    return body, caching


def _keep_for(caching):
    if "no-store" in caching or "no-cache" in caching:
        return KEEP_MIN
    age = MAX_AGE.search(caching)
    return min(max(int(age[1]), KEEP_MIN), KEEP_MAX) if age else KEEP


def _public(data):
    # no client secrets here
    if "client_secret" in data:
        return False
    also = data.get("token_endpoint_auth_methods_supported")
    return data.get("token_endpoint_auth_method", "none") == "none" or (isinstance(also, list) and "none" in also)


def _read_document(url):
    body, caching = _fetch(url)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or data.get("client_id") != url or not clean_name(data.get("client_name")):
        raise BadClient("invalid_client", "The app's details are not right.")
    if not _public(data):
        raise BadClient("invalid_client", "The app needs a sign-in method this server does not have.")
    row, _ = OAuthClient.objects.update_or_create(client_id=url, defaults={
        "kind": "document", "fresh_until": timezone.now() + timedelta(seconds=_keep_for(caching)), **_details(data)})
    return row


def known(client_id):
    return OAuthClient.objects.filter(client_id=client_id).first()


def find(client_id, may_fetch):
    row = known(client_id)
    if not client_id.startswith("https://"):
        return row
    if not _good_document_url(client_id):
        return None
    if row and row.fresh_until and row.fresh_until > timezone.now():
        return row
    if not may_fetch():
        raise BadClient("temporarily_unavailable", "Too many tries. Wait a while, then try again.")
    return _read_document(client_id)
