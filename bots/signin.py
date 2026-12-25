import base64
import hashlib
import json
import logging
import secrets
from datetime import timedelta
from urllib.parse import urlencode

import requests
from django.core import signing
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from tracker import setup_status
from tracker.connections import oauth
from tracker.crypto import decrypt, encrypt
from tracker.sources import creds

from .cloudflare import CloudflareError
from .models import BotCloudflare

log = logging.getLogger(__name__)
HOME = "https://dash.cloudflare.com"
SCOPES = ("zone.read", "analytics.read", "offline_access")
KEY = "cloudflare_oauth"
SALT = "bots.cloudflare_oauth"
EXPIRED = "That Cloudflare login has expired. Press Connect with Cloudflare to start again."
# they last an hour, one day fits in
AHEAD = timedelta(minutes=20)


def available(request):
    return bool(creds.oauth_client("CLOUDFLARE") and setup_status.base_url(request))


def redirect_uri(request):
    return setup_status.base_url(request) + reverse("rt:cloudflare_callback")


@sensitive_variables("verifier", "nonce")
def begin(request, site):
    nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    request.session[KEY] = {"nonce": nonce, "verifier": verifier, "user": request.user.pk, "site": site.domain}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return f"{HOME}/oauth2/auth?" + urlencode({
        "response_type": "code", "client_id": creds.oauth_client("CLOUDFLARE")[0], "redirect_uri": redirect_uri(request),
        "scope": " ".join(SCOPES), "state": signing.dumps(nonce, salt=SALT), "code_challenge": challenge, "code_challenge_method": "S256"})


def claim(request):
    return oauth.claim(request, KEY, SALT, EXPIRED)


@sensitive_variables()
def _post(path, **data):
    client = creds.oauth_client("CLOUDFLARE")
    if not client:
        raise CloudflareError("app")
    try:
        return requests.post(HOME + path, timeout=20, allow_redirects=False, data={**data, "client_id": client[0], "client_secret": client[1]})
    except requests.RequestException as e:
        log.warning("cloudflare login failed: %s", type(e).__name__)
        raise CloudflareError("down") from None


@sensitive_variables()
def _tokens(**data):
    r = _post("/oauth2/token", **data)
    found = oauth._json(r)
    if r.status_code == 200 and found.get("access_token") and found.get("refresh_token"):
        return found
    why = creds.error_code(found)
    log.warning("cloudflare login failed: %s %s", r.status_code, why)
    if r.status_code == 429:
        raise CloudflareError("slow")
    raise CloudflareError("down" if r.status_code >= 500 else "token" if why == "invalid_grant" else "app")


@sensitive_variables()
def finish(request, pending):
    return _tokens(grant_type="authorization_code", code=request.GET.get("code", ""), code_verifier=pending["verifier"],
                   redirect_uri=redirect_uri(request))


@sensitive_variables()
def saved(found):
    try:
        age = min(max(int(found.get("expires_in") or 0), 0), 30 * 86400)
    except (TypeError, ValueError):
        age = 0
    both = {"access": found["access_token"], "refresh": found["refresh_token"]}
    return {"login": True, "secret": encrypt(json.dumps(both)), "until": timezone.now() + timedelta(seconds=age)}


@sensitive_variables()
def fresh(row):
    if not row.login:
        return decrypt(row.secret)
    both = json.loads(decrypt(row.secret))
    if row.until and row.until > timezone.now() + AHEAD:
        return both["access"]
    found = _tokens(grant_type="refresh_token", refresh_token=both["refresh"])
    new = saved(found)
    # the old one works only once
    if not BotCloudflare.objects.filter(pk=row.pk, secret=row.secret).update(**new):
        revoke(found["refresh_token"])
        return None
    row.secret, row.until = new["secret"], new["until"]
    return found["access_token"]


@sensitive_variables()
def revoke(refresh):
    try:
        return _post("/oauth2/revoke", token=refresh, token_type_hint="refresh_token").status_code == 200
    except CloudflareError:
        return False


@sensitive_variables()
def end(row):
    # a pasted token stays theirs
    return revoke(json.loads(decrypt(row.secret))["refresh"]) if row.login else True
