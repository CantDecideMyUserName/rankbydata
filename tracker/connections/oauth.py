import base64
import hashlib
import json
import logging
import os
import secrets
import time
from urllib.parse import urlencode

import requests
from django.core import signing
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_variables

from tracker import setup_status
from tracker.access import is_admin
from tracker.crypto import CryptoError, decrypt, encrypt
from tracker.models import AnalyticsPlace, GoogleConnection
from tracker.sources import creds

log = logging.getLogger(__name__)

AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
REVOKE_URI = "https://oauth2.googleapis.com/revoke"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
SEARCH_CONSOLE = "https://www.googleapis.com/auth/webmasters.readonly"
ANALYTICS = "https://www.googleapis.com/auth/analytics.readonly"
SCOPES = ("openid", "email", SEARCH_CONSOLE)
SESSION_KEY = "google_oauth"
SALT = "tracker.google_oauth"
STATE_AGE = 900

EXPIRED = "That Google sign-in has expired. Press Connect Google to start again."
REFUSED = "Google did not complete the sign-in. Press Connect Google to try again."
UNREACHABLE = "We could not reach Google. Try again in a minute."
NO_SEARCH_CONSOLE = ("Search Console was not approved, so we cannot see your sites. Press Connect Google again and "
                     "tick the Search Console box on Google's page.")
NEITHER = ("Search Console and Analytics were not approved, so we cannot see your sites. Press Connect Google again "
           "and tick both boxes on Google's page.")
NO_ANALYTICS = "Analytics was not approved, so your sites will not show visits. Press Approve Analytics to add it."


class OAuthError(Exception):
    pass


class ConsentNeeded(Exception):
    def __init__(self, email):
        super().__init__()
        self.email = email


def available(request):
    return bool(creds.oauth_client() and setup_status.base_url(request))


# unapproved, Google warns everyone and stops at 100 people
def asks_analytics(user):
    if is_admin(user):
        return True
    if os.environ.get("GOOGLE_ASK_ANALYTICS", "1").strip() == "0":
        return False
    places = _places()
    return (places is None or AnalyticsPlace.objects.count() < places
            or GoogleConnection.objects.filter(owner=user, scopes__contains=ANALYTICS).exists())


def _places():
    n = os.environ.get("GOOGLE_ANALYTICS_PLACES", "").strip()
    return int(n) if n else None


def warns(user):
    return _places() is not None and asks_analytics(user)


def redirect_uri(request):
    return setup_status.base_url(request) + reverse("rt:google_callback")


@sensitive_variables("verifier", "nonce")
def ask(request, key, salt, back, scopes, prompt="select_account", keep=(), **extra):
    nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    request.session[key] = {"nonce": nonce, "verifier": verifier, "user": request.user.pk, **dict(keep)}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return f"{AUTH_URI}?" + urlencode({
        "client_id": creds.oauth_client()[0],
        "redirect_uri": back,
        "response_type": "code",
        "scope": " ".join(scopes),
        "prompt": prompt,
        "state": signing.dumps(nonce, salt=salt),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        **extra,
    })


def begin(request, consent=False, email=""):
    if not available(request):
        raise OAuthError("Connecting Google is not set up on this server.")
    extra = {"access_type": "offline", "include_granted_scopes": "true"}
    if email:
        extra["login_hint"] = email
    return ask(request, SESSION_KEY, SALT, redirect_uri(request),
               (*SCOPES, ANALYTICS) if asks_analytics(request.user) else SCOPES,
               "consent" if consent else "select_account", {"consent": consent}, **extra)


def claim(request, key=SESSION_KEY, salt=SALT, expired=EXPIRED):
    pending = request.session.get(key)
    try:
        nonce = signing.loads(request.GET.get("state", ""), salt=salt, max_age=STATE_AGE)
    except signing.BadSignature:
        raise OAuthError(expired) from None
    if (not pending or pending["user"] != request.user.pk
            or not constant_time_compare(str(nonce), pending["nonce"])):
        raise OAuthError(expired)
    del request.session[key]
    return pending


def _json(r):
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@sensitive_variables()
def exchange(code, verifier, back):
    client_id, client_secret = creds.oauth_client()
    try:
        r = requests.post(creds.TOKEN_URI, timeout=20, allow_redirects=False, data={
            "grant_type": "authorization_code", "code": code, "code_verifier": verifier, "client_id": client_id,
            "client_secret": client_secret, "redirect_uri": back,
        })
    except requests.RequestException as exc:
        log.warning("google code exchange failed: %s", type(exc).__name__)
        raise OAuthError(UNREACHABLE) from None
    data = _json(r)
    if r.status_code != 200 or not data.get("access_token"):
        log.warning("google code exchange failed: %s %s", r.status_code, creds.error_code(data))
        raise OAuthError(REFUSED)
    return data


@sensitive_variables("token", "part")
def account_in(token):
    # straight from Google over TLS
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        good = (claims["iss"] in ISSUERS and claims["aud"] == creds.oauth_client()[0]
                and float(claims["exp"]) > time.time() - 60)
        account_id, email = str(claims["sub"]), str(claims["email"])
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        good = False
    if not good:
        log.warning("google sign-in returned an unusable id token")
        raise OAuthError(REFUSED)
    return account_id, email


@sensitive_variables()
def finish(request, pending):
    code = request.GET.get("code", "")
    if not code or not creds.oauth_client():
        raise OAuthError(REFUSED)
    data = exchange(code, pending["verifier"], redirect_uri(request))
    account_id, email = account_in(data.get("id_token"))
    granted = set(str(data.get("scope", "")).split())
    if SEARCH_CONSOLE not in granted:
        raise OAuthError(NEITHER if ANALYTICS not in granted and asks_analytics(request.user) else NO_SEARCH_CONSOLE)
    refresh = data.get("refresh_token")
    mine = {"owner": request.user, "kind": GoogleConnection.OAUTH, "account_id": account_id}
    had = GoogleConnection.objects.filter(**mine, scopes__contains=ANALYTICS).exists()
    values = {"client_email": email[:254], "needs_reconnect": False, "last_error": ""}
    if refresh:
        values.update(secret=encrypt(refresh), scopes=" ".join(sorted(granted)))
    else:
        conn = GoogleConnection.objects.filter(**mine).first()
        if conn is None or not conn.live or not granted <= set(conn.scopes.split()):
            if pending["consent"]:
                raise OAuthError(REFUSED)
            raise ConsentNeeded(email)
    conn, _ = GoogleConnection.objects.update_or_create(**mine, defaults=values)
    if ANALYTICS in granted and not had:
        AnalyticsPlace.objects.create()
    creds.forget(conn.pk)
    return conn


@sensitive_variables("token")
def revoke_token(token):
    try:
        r = requests.post(REVOKE_URI, data={"token": token}, timeout=10, allow_redirects=False)
    except requests.RequestException:
        return False
    # invalid_token: already ended
    return r.status_code == 200 or creds.error_code(_json(r)) == "invalid_token"


def token_of(conn):
    if conn.kind != GoogleConnection.OAUTH or not conn.secret:
        return ""
    try:
        return decrypt(conn.secret)
    except CryptoError:
        return ""
