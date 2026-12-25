from django.conf import settings
from django.urls import reverse

from tracker.crypto import CryptoError, decrypt, encrypt

INVITE_KEY = "team_invite"


def keep_invite(request, raw):
    request.session[INVITE_KEY] = encrypt(raw)


def kept_invite(request):
    try:
        return decrypt(request.session.get(INVITE_KEY) or "")
    except CryptoError:
        return ""


def forget_invite(request):
    request.session.pop(INVITE_KEY, None)


def home_url():
    return reverse(settings.LOGIN_REDIRECT_URL)


def next_url(request):
    return reverse("accounts:join") if INVITE_KEY in request.session else home_url()
