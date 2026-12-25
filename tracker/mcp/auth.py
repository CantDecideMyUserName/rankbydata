import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from accounts.ratelimit import too_many

from ..access import is_admin
from ..models import ApiKey

KEY_PREFIX = "rtk_"
ACCESS_PREFIX = "rta_"
PREFIX_LEN = 12
MAX_LIVE = 20
TOUCH_EVERY = timedelta(minutes=1)
MINUTE, DAY = 60, 86400


def new_key(user, name, can_write=False, level=None, sites=()):
    raw = KEY_PREFIX + secrets.token_urlsafe(32)
    level = level or ("change" if can_write else "read")
    key = ApiKey.objects.create(user=user, name=name, prefix=raw[:PREFIX_LEN], key_hash=ApiKey.hash_key(raw),
                                level=level, limited=bool(sites))
    key.sites.set(sites)
    return key, raw


def over_limit(key):
    if too_many("mcp-minute", key.user_id, settings.MCP_PER_MINUTE, MINUTE):
        return MINUTE
    return DAY // 24 if too_many("mcp-day", key.user_id, settings.MCP_PER_DAY, DAY) else 0


def may_connect(user):
    return user.is_active


def allowed(key):
    if not key.user.is_active or (key.via == "app" and key.level == "full"):
        return False
    return is_admin(key.user) or key.level != "full"


def bearer(request):
    scheme, _, raw = request.META.get("HTTP_AUTHORIZATION", "").strip().partition(" ")
    if scheme.lower() != "bearer":
        return ""
    raw = raw.strip()
    return raw if raw.startswith((KEY_PREFIX, ACCESS_PREFIX)) and len(raw) <= 128 else ""


def _find(raw):
    live, hashed = ApiKey.objects.select_related("user").filter(revoked__isnull=True), ApiKey.hash_key(raw)
    if raw.startswith(ACCESS_PREFIX):
        return live.filter(tokens__access_hash=hashed, tokens__access_until__gt=timezone.now()).first()
    return live.filter(key_hash=hashed).first()


def authenticate(request):
    raw = bearer(request)
    if not raw:
        return None
    key = _find(raw)
    if key is None or not allowed(key):
        return None
    now = timezone.now()
    if key.last_used is None or now - key.last_used >= TOUCH_EVERY:
        ApiKey.objects.filter(pk=key.pk).update(last_used=now)
        key.last_used = now
    if key.limited:
        # access checks read this
        key.user.key_sites = frozenset(key.sites.values_list("pk", flat=True))
    request.user = key.user
    request.api_key = key
    return key
