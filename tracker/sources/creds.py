import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial

import requests
from django.conf import settings
from django.views.decorators.debug import sensitive_variables
from google.auth.exceptions import RefreshError, TransportError

log = logging.getLogger(__name__)

TOKEN_URI = "https://oauth2.googleapis.com/token"
REFRESH_TIMEOUT = 30
BING_TOKEN_URI = "https://www.bing.com/webmasters/oauth/token"
RECONNECT = "Google no longer accepts this account. Connect it again."
BING_RECONNECT = "Bing no longer accepts this account. Connect it again."
_scope = ContextVar("creds_scope", default=None)
_unsaved = ContextVar("unsaved_bing", default=None)
# no such row, blocks server keys
NOT_THEIRS = 0
_lock = threading.Lock()
_google, _bing, _locks = {}, {}, {}


class ReconnectNeeded(RefreshError):
    pass


class BingReconnectNeeded(RuntimeError):
    pass


class _Scope:
    __slots__ = ("google", "bing")

    def __init__(self, google=None, bing=None):
        self.google = google
        self.bing = bing


@contextmanager
def use_connections(google=None, bing=None):
    token = _scope.set(_Scope(google, bing))
    try:
        yield
    finally:
        _scope.reset(token)


@contextmanager
def use_unsaved_bing(token=None, key=None):
    mark = _unsaved.set((token, key))
    try:
        yield
    finally:
        _unsaved.reset(mark)


@contextmanager
def use_site(site):
    from tracker.access import owned_site

    google, bing = getattr(site, "google_conn_id", None), getattr(site, "bing_conn_id", None)
    if (google is None) != (bing is None) and owned_site(site):
        google, bing = google or NOT_THEIRS, bing or NOT_THEIRS
    with use_connections(google, bing):
        yield


def _current(kind):
    scope = _scope.get()
    return getattr(scope, kind, None) if scope else None


def _conn_id(conn):
    return getattr(conn, "pk", conn)


def current_google():
    return _conn_id(_current("google"))


def current_bing():
    return _conn_id(_current("bing"))


# a slow sign-in blocks itself
def _lock_of(conn_id):
    with _lock:
        return _locks.setdefault(conn_id, threading.Lock())


def oauth_client(who="GOOGLE"):
    pair = tuple(os.environ.get(f"{who}_OAUTH_CLIENT_{k}", "").strip() for k in ("ID", "SECRET"))
    return pair if all(pair) else None


def error_code(data):
    code = data.get("error") if isinstance(data, dict) else None
    return code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code) else "unknown"


def _service_account(row, scopes):
    from google.oauth2 import service_account

    from tracker.crypto import decrypt

    if row is None:
        return service_account.Credentials.from_service_account_file(settings.GOOGLE_KEY_FILE, scopes=scopes)
    info = dict(json.loads(decrypt(row.secret)), token_uri=TOKEN_URI)
    return service_account.Credentials.from_service_account_info(info, scopes=scopes)


def _google_account(row):
    from google.oauth2.credentials import Credentials

    from tracker.crypto import decrypt

    client = oauth_client()
    if client is None:
        raise RuntimeError("Connecting Google is not set up on this server.")
    return Credentials(None, refresh_token=decrypt(row.secret), token_uri=TOKEN_URI, client_id=client[0],
                       client_secret=client[1])


def _refresh_failed(row, exc):
    code = error_code(exc.args[1] if len(exc.args) > 1 else None)
    log.warning("google token refresh failed: connection %s, %s", row.pk, code)
    if code != "invalid_grant":
        return RefreshError("Google refused the sign-in.")
    # skip if reconnected meanwhile
    type(row).objects.filter(pk=row.pk, updated=row.updated).update(needs_reconnect=True, last_error=RECONNECT)
    return ReconnectNeeded(RECONNECT)


def google_token(scopes):
    from google.auth.transport.requests import Request

    from tracker.models import GoogleConnection

    conn_id = current_google()
    row = None
    if conn_id is not None:
        row = (GoogleConnection.objects.filter(pk=conn_id)
               .only("updated", "secret", "kind", "needs_reconnect").first())
        if row is None:
            raise RuntimeError("This site's Google connection was removed.")
    oauth = row is not None and row.kind == GoogleConnection.OAUTH
    if oauth and not row.live:
        raise ReconnectNeeded(RECONNECT)
    stamp = row.updated if row else None
    try:
        with _lock_of(conn_id):
            entry = _google.get(conn_id)
            if entry is None or entry[0] != stamp:
                made = _google_account(row) if oauth else _service_account(row, scopes)
                entry = _google[conn_id] = (stamp, made)
            creds = entry[1]
            if not creds.valid:
                creds.refresh(partial(Request(), timeout=REFRESH_TIMEOUT))
            return creds.token
    except RefreshError as exc:
        if not oauth:
            raise
        forget(conn_id)
        raise _refresh_failed(row, exc) from None


def _bing_row():
    from tracker.models import BingConnection

    conn_id = _conn_id(_current("bing"))
    if conn_id is None:
        return None
    row = BingConnection.objects.filter(pk=conn_id).only("updated", "secret", "kind", "needs_reconnect").first()
    if row is None or not row.secret:
        raise RuntimeError("This site's Bing connection was removed.")
    return row


# one read, or a reconnect mixes them
@sensitive_variables()
def bing_login():
    from tracker.crypto import decrypt

    if _unsaved.get():
        return _unsaved.get()
    row = _bing_row()
    if row is None:
        return None, None
    if row.kind == row.KEY:
        return None, decrypt(row.secret).strip()
    return _bing_token(row), None


@sensitive_variables()
def _bing_token(row):
    from tracker.crypto import decrypt, encrypt

    if not row.live:
        raise BingReconnectNeeded(BING_RECONNECT)
    client = oauth_client("BING")
    if client is None:
        raise RuntimeError("Connecting Bing is not set up on this server.")
    with _lock_of(("bing", row.pk)):
        kept = _bing.get(row.pk)
        if kept and kept[0] == row.updated and kept[2] > time.monotonic():
            return kept[1]
        try:
            r = requests.post(BING_TOKEN_URI, timeout=REFRESH_TIMEOUT, allow_redirects=False, data={
                "grant_type": "refresh_token", "refresh_token": decrypt(row.secret), "client_id": client[0],
                "client_secret": client[1]})
        except requests.RequestException as exc:
            raise RuntimeError(f"Could not reach Bing ({type(exc).__name__}).") from None
        try:
            data = r.json()
        except ValueError:
            data = {}
        token = data.get("access_token") if isinstance(data, dict) else None
        mine = type(row).objects.filter(pk=row.pk, updated=row.updated, secret=row.secret)
        if r.status_code != 200 or not token:
            code = error_code(data)
            log.warning("bing token refresh failed: connection %s, %s %s", row.pk, r.status_code, code)
            if r.status_code >= 500:
                raise RuntimeError(f"Could not reach Bing ({r.status_code}).")
            if code != "invalid_grant":
                raise RuntimeError("Bing did not accept the sign-in.")
            # skip if reconnected meanwhile
            mine.update(needs_reconnect=True, last_error=BING_RECONNECT)
            raise BingReconnectNeeded(BING_RECONNECT)
        if data.get("refresh_token"):
            mine.update(secret=encrypt(data["refresh_token"]))
        try:
            life = int(data.get("expires_in"))
        except (TypeError, ValueError):
            life = 600
        _bing[row.pk] = (row.updated, token, time.monotonic() + life - 60)
        return token


def answer_text(r, limit=400):
    text = r.text.strip()
    # gateways answer with a web page
    return "The answer was an error page." if "<html" in text[:1000].lower() else text[:limit]


def short_error(exc, limit=2000):
    if isinstance(exc, ReconnectNeeded):
        return RECONNECT
    if isinstance(exc, (RefreshError, TransportError)):
        return "Google sign-in failed for this bot. Check the key and that its access is still valid."
    return str(exc)[:limit]


PUBLIC = (
    (("bing no longer",), BING_RECONNECT),
    (("bing did not accept", "invalidapikey"), "Bing did not accept this connection. Connect Bing again."),
    (("invalid_grant", "reconnect", "no longer lets us in", "no longer accepts this account", "sign-in failed", "refused the sign-in", "401"), RECONNECT),
    (("403", "permission", "access was refused"), "Access to this site was refused. Check that your account can see it."),
    (("429", "quota", "exhausted", "used up"), "The daily limit is used up. It is tried again later."),
    (("timed out", "timeout", "could not reach", "did not answer", "connection", "502", "503", "504"),
     "The service did not answer. It is tried again later."),
)


def public_error(text):
    # raw errors can name server files
    low = (text or "").lower()
    if not low:
        return ""
    return next((say for words, say in PUBLIC if any(w in low for w in words)), "The last try failed. It is tried again later.")


def forget(conn_id):
    with _lock:
        _google.pop(conn_id, None)


def forget_current():
    forget(current_google())


def forget_bing(conn_id):
    with _lock:
        _bing.pop(conn_id, None)


def forget_current_bing():
    forget_bing(_conn_id(_current("bing")))
