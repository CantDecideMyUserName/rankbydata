import json
import re
import threading
from contextlib import contextmanager
from functools import wraps

from django.core.cache import cache
from django.db.models import Max
from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.views.decorators.csrf import csrf_exempt

from prepared.store import digest, hold_versions, site_state

from .. import profiles
from ..access import sites_for
from ..analytics.data import share_stores
from ..analytics.dates import hold_days
from ..models import SavedFilter, SyncRun

SAFE = ("GET", "HEAD", "OPTIONS")
TTL = 3600
HALF = re.compile("[\x00\ud800-\udfff]")
_guard, _busy = threading.Lock(), {}
_csrf = CsrfViewMiddleware(lambda request: None)


class BadInput(Exception):
    def __init__(self, message, code="bad_input", status=400, extra=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.extra = extra or {}


def error(status, code, message, **extra):
    return JsonResponse({"ok": False, "error": {"code": code, "message": message, **extra}}, status=status)


# reading needs everything only once
@contextmanager
def one_answer(method="GET"):
    if method not in SAFE:
        yield
        return
    with hold_versions(), hold_days(), share_stores():
        yield


def api(methods):
    def deco(fn):
        @wraps(fn)
        def view(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return error(401, "auth", "Log in again.")
            if request.method not in methods:
                resp = error(405, "method", f"Use {' or '.join(methods)}.")
                resp["Allow"] = ", ".join(methods)
                return resp
            # JSON 403 instead of Django's page
            if request.method not in SAFE and _csrf.process_view(request, None, (), {}) is not None:
                return error(403, "csrf", "Reload the page and try again.")
            try:
                with one_answer(request.method):
                    if profiles.no_api(fn, kwargs.get("domain")):
                        get_site(request.user, kwargs["domain"])
                        raise BadInput(profiles.WEBSITES_ONLY, code="websites_only", status=409)
                    return fn(request, *args, **kwargs)
            except BadInput as e:
                return error(e.status, e.code, str(e), **e.extra)

        return csrf_exempt(view)

    return deco


@contextmanager
def state_errors(eng):
    try:
        yield
    except eng.errors.StateError as e:
        raw = getattr(e, "raw", None)
        raise BadInput(str(e), code="bad_state", extra={"filter": raw} if raw else None) from e


def get_site(user, domain):
    site = sites_for(user).filter(domain=domain).first()
    if site is None:
        raise BadInput("Site not found.", code="not_found", status=404)
    return site


def _whole(value):
    # half an emoji, or a NUL
    if isinstance(value, str):
        return HALF.sub("", value)
    if isinstance(value, list):
        return [_whole(v) for v in value]
    if isinstance(value, dict):
        return {_whole(k): _whole(v) for k, v in value.items()}
    return value


def body(request):
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise BadInput("Send a JSON object.")
    if not isinstance(data, dict):
        raise BadInput("Send a JSON object.")
    return _whole(data)


def sync_stamp(site):
    last = SyncRun.objects.filter(site=site).aggregate(m=Max("finished"))["m"]
    return last.timestamp() if last else 0


def stamp(site, user):
    mine = SavedFilter.objects.filter(user=user).values_list("id", "site_id", "name", "params")
    return digest([site_state(site), list(mine)])


def cache_key(site, user, name, material):
    return f"rtapi:{site.pk}:{user.pk}:{name}:{digest([stamp(site, user), material])}"


# others wait, then share
@contextmanager
def _alone(key):
    with _guard:
        entry = _busy.setdefault(key, [threading.RLock(), 0])
        entry[1] += 1
    try:
        with entry[0]:
            yield
    finally:
        with _guard:
            entry[1] -= 1
            if not entry[1]:
                _busy.pop(key, None)


def cached(key, compute, keep=lambda value: True):
    value = cache.get(key)
    if value is None:
        with _alone(key):
            value = cache.get(key)
            if value is None:
                value = compute()
                if keep(value):
                    cache.set(key, value, TTL)
    return value
