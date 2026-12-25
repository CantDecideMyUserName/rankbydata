import base64
import hashlib
import re
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from ..access import sites_for
from ..api.common import BadInput
from ..models import ApiKey, OAuthClient, OAuthCode, OAuthToken, hash_secret
from . import auth
from .api import check_room
from .clients import host_of

REFRESH_PREFIX = "rtr_"
CODE_PREFIX = "rtc_"
CODE_LIFE = timedelta(minutes=2)
ACCESS_LIFE = timedelta(hours=1)
REFRESH_LIFE = timedelta(days=60)
# apps retry after lost answers
RETRY = timedelta(seconds=30)
UNUSED_CLIENT = timedelta(days=30)
OFFLINE = "offline_access"
SCOPES = {"read": ("read",), "change": ("read", "change")}
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")


class Refused(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def _raw(prefix):
    return prefix + secrets.token_urlsafe(32)


def _proves(verifier, challenge):
    if not VERIFIER.fullmatch(verifier):
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return secrets.compare_digest(digest, challenge)


def open_code(user, client, redirect_uri, challenge, level, sites=(), offline=False):
    raw = _raw(CODE_PREFIX)
    OAuthCode.objects.create(
        code_hash=hash_secret(raw), client=client, user=user, redirect_uri=redirect_uri, challenge=challenge,
        level=level, limited=bool(sites), site_ids=[s.pk for s in sites], offline=offline,
        expires=timezone.now() + CODE_LIFE)
    return raw


def end(key):
    if key is not None:
        ApiKey.objects.filter(pk=key.pk, revoked__isnull=True).update(revoked=timezone.now())


def _connect(code):
    client = code.client
    key = ApiKey.objects.create(
        user=code.user, name=client.name, prefix="app_" + secrets.token_hex(4), key_hash=hash_secret(_raw("")),
        level=code.level, limited=code.limited, via="app", client=client, app_name=client.name,
        app_host=host_of(code.redirect_uri)[:253])
    if code.limited:
        key.sites.set(sites_for(code.user).filter(pk__in=code.site_ids))
    return key


def _issue(key, offline):
    now, access, refresh = timezone.now(), _raw(auth.ACCESS_PREFIX), _raw(REFRESH_PREFIX)
    OAuthToken.objects.create(key=key, access_hash=hash_secret(access), access_until=now + ACCESS_LIFE,
                              refresh_hash=hash_secret(refresh), refresh_until=now + REFRESH_LIFE, offline=offline)
    OAuthClient.objects.filter(pk=key.client_id).update(last_used=now)
    return {"access_token": access, "token_type": "Bearer", "expires_in": int(ACCESS_LIFE.total_seconds()),
            "refresh_token": refresh, "scope": " ".join(SCOPES[key.level] + ((OFFLINE,) if offline else ()))}


def swap_code(raw, client, redirect_uri, verifier):
    wrong = Refused("invalid_grant", "This code is not valid. Start again.")
    code = OAuthCode.objects.select_related("client", "user", "key").filter(code_hash=hash_secret(raw)).first()
    if code is None or code.client_id != client.pk:
        raise wrong
    if code.used:
        # someone else may hold it
        end(code.key)
        raise wrong
    if code.expires <= timezone.now() or redirect_uri != code.redirect_uri or not _proves(verifier, code.challenge):
        raise wrong
    if not auth.may_connect(code.user):
        raise wrong
    try:
        check_room(code.user)
    except BadInput as e:
        raise Refused("invalid_grant", str(e))
    mine = OAuthCode.objects.filter(pk=code.pk)
    with transaction.atomic():
        if mine.filter(used__isnull=True).update(used=timezone.now()):
            key = _connect(code)
            mine.update(key=key)
            return _issue(key, code.offline)
    code.refresh_from_db()
    end(code.key)
    raise wrong


def swap_refresh(raw, client):
    wrong = Refused("invalid_grant", "This sign-in has ended. Connect again.")
    row = OAuthToken.objects.select_related("key__user").filter(refresh_hash=hash_secret(raw)).first()
    if row is None or row.key.client_id != client.pk or row.key.revoked:
        raise wrong
    now = timezone.now()
    if row.used and now - row.used > RETRY:
        # used twice: one copy leaked
        end(row.key)
        raise wrong
    if row.refresh_until <= now or not auth.allowed(row.key):
        raise wrong
    with transaction.atomic():
        # retries keep the first time
        OAuthToken.objects.filter(pk=row.pk, used__isnull=True).update(used=now)
        return _issue(row.key, row.offline)


def revoke(raw, client_id=""):
    hashed, tokens = hash_secret(raw), OAuthToken.objects.select_related("key")
    if client_id:
        tokens = tokens.filter(key__client__client_id=client_id)
    if raw.startswith(auth.ACCESS_PREFIX):
        tokens.filter(access_hash=hashed).update(access_until=timezone.now())
        return
    row = tokens.filter(refresh_hash=hashed).first()
    if row:
        end(row.key)


def clean_up():
    now = timezone.now()
    OAuthCode.objects.filter(expires__lt=now - timedelta(days=1)).delete()
    alive = OAuthToken.objects.filter(refresh_until__gt=now).values("key")
    ended = ApiKey.objects.filter(via="app", revoked__isnull=True).exclude(pk__in=alive).update(revoked=now)
    OAuthToken.objects.exclude(pk__in=OAuthToken.objects.filter(refresh_until__gt=now, key__revoked__isnull=True)
                               .values("pk")).delete()
    unused = OAuthClient.objects.filter(last_used__isnull=True, created__lt=now - UNUSED_CLIENT)
    return ended, unused.delete()[1].get("tracker.OAuthClient", 0)
