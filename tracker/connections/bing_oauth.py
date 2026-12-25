import logging
import secrets
from urllib.parse import urlencode

import requests
from django.core import signing
from django.urls import reverse
from django.views.decorators.debug import sensitive_variables

from tracker import setup_status
from tracker.sources import creds

from . import actions, oauth
from .oauth import OAuthError

log = logging.getLogger(__name__)

AUTH_URI = "https://www.bing.com/webmasters/oauth/authorize"
SCOPE = "webmaster.read"
SESSION_KEY = "bing_oauth"
SALT = "tracker.bing_oauth"

EXPIRED = "That Bing sign-in has expired. Press Connect Bing to start again."
REFUSED = "Bing did not complete the sign-in. Press Connect Bing to try again."
UNREACHABLE = "We could not reach Bing. Try again in a minute."


def available(request):
    return bool(creds.oauth_client("BING") and setup_status.base_url(request))


def redirect_uri(request):
    return setup_status.base_url(request) + reverse("rt:bing_callback")


def begin(request):
    if not available(request):
        raise OAuthError("Connecting Bing is not set up on this server.")
    nonce = secrets.token_urlsafe(32)
    request.session[SESSION_KEY] = {"nonce": nonce, "user": request.user.pk}
    return AUTH_URI + "?" + urlencode({
        "response_type": "code", "client_id": creds.oauth_client("BING")[0], "redirect_uri": redirect_uri(request),
        "scope": SCOPE, "state": signing.dumps(nonce, salt=SALT)})


def claim(request):
    return oauth.claim(request, SESSION_KEY, SALT, EXPIRED)


@sensitive_variables()
def finish(request):
    code, client = request.GET.get("code", ""), creds.oauth_client("BING")
    if not code or not client:
        raise OAuthError(REFUSED)
    try:
        r = requests.post(creds.BING_TOKEN_URI, timeout=20, allow_redirects=False, data={
            "grant_type": "authorization_code", "code": code, "client_id": client[0], "client_secret": client[1],
            "redirect_uri": redirect_uri(request)})
    except requests.RequestException as exc:
        log.warning("bing code exchange failed: %s", type(exc).__name__)
        raise OAuthError(UNREACHABLE) from None
    data = oauth._json(r)
    if r.status_code != 200 or not data.get("refresh_token") or not data.get("access_token"):
        log.warning("bing code exchange failed: %s %s", r.status_code, creds.error_code(data))
        raise OAuthError(REFUSED)
    return actions.connect_bing(request.user, refresh=data["refresh_token"], access=data["access_token"])
