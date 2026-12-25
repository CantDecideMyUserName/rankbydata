from django.conf import settings
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone


from .. import setup_status
from ..access import is_admin, sites_for
from ..api.common import BadInput, api, body
from ..models import ApiKey, McpCall
from . import auth

NAME_MAX = 80
LOG_ROWS = 20
LEVELS = tuple(k for k, _ in ApiKey.LEVELS)
APP_LEVELS = ("read", "change")


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def levels_for(user):
    return LEVELS if is_admin(user) else APP_LEVELS


def item_json(key):
    # sites lost since are not named
    mine = sites_for(key.user).filter(pk__in=key.sites.values("pk")) if key.limited else ()
    return {"id": key.pk, "name": key.name, "prefix": key.prefix, "level": key.level, "can_write": key.can_write,
            "limited": key.limited, "sites": sorted(s.domain for s in mine),
            "via": key.via, "app_name": key.app_name, "app_host": key.app_host,
            "created": _iso(key.created), "last_used": _iso(key.last_used), "revoked": _iso(key.revoked)}


def log_json(c):
    return {"id": c.pk, "created": _iso(c.created), "tool": c.tool, "status": c.status, "error": c.error,
            "args": c.args, "user": c.user.username if c.user else None, "key": c.key.prefix if c.key else None}


def log_for(user):
    calls = McpCall.objects.filter(level="full") if is_admin(user) else McpCall.objects.filter(user=user)
    return [log_json(c) for c in calls.select_related("key", "user")[:LOG_ROWS]]


def mcp_url(request=None):
    base = setup_status.base_url(request)
    return f"{base}{reverse('rt:mcp')}" if base else ""


def _name(data, required=True):
    if "name" not in data and not required:
        return None
    name = data.get("name")
    name = " ".join(name.split()) if isinstance(name, str) else ""
    if not name:
        raise BadInput("Give the key a name.")
    if len(name) > NAME_MAX:
        raise BadInput(f"Names can be {NAME_MAX} characters at most.")
    return name


def _flag(data, key):
    if key not in data:
        return None
    if not isinstance(data[key], bool):
        raise BadInput(f"{key} must be true or false.")
    return data[key]


def _sites(user, data):
    # empty means all of theirs
    if "sites" not in data:
        return None
    names = data["sites"]
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise BadInput("sites must be a list of domains.")
    names = {n.strip().lower() for n in names}
    found = list(sites_for(user).filter(domain__in=names))
    if len(found) != len(names):
        raise BadInput("Site not found.", code="not_found", status=404)
    return found


def _level(user, data, via="key"):
    if "level" in data:
        levels = levels_for(user) if via == "key" else APP_LEVELS
        if data["level"] not in levels:
            raise BadInput(f"level must be one of: {', '.join(levels)}.")
        return data["level"]
    # older clients send can_write
    flag = _flag(data, "can_write")
    return None if flag is None else ("change" if flag else "read")


def check_room(user):
    have = ApiKey.objects.filter(user=user, revoked__isnull=True).count()
    if have >= auth.MAX_LIVE:
        raise BadInput(f"You have {auth.MAX_LIVE} keys. Revoke one first.", code="limit")


@api(("GET", "POST"))
def keys(request):
    mine = ApiKey.objects.filter(user=request.user)
    if request.method == "GET":
        return JsonResponse({"ok": True, "items": [item_json(k) for k in mine], "mcp_url": mcp_url(request),
                             "setup": setup_status.share(request.user), "levels": levels_for(request.user),
                             "app_levels": APP_LEVELS, "sign_in": bool(mcp_url(request)),
                             "limits": {"minute": settings.MCP_PER_MINUTE, "day": settings.MCP_PER_DAY},
                             "log": log_for(request.user)})
    data = body(request)
    name = _name(data)
    level = _level(request.user, data) or "read"
    sites = _sites(request.user, data) or ()
    check_room(request.user)
    key, raw = auth.new_key(request.user, name, level=level, sites=sites)
    return JsonResponse({"ok": True, "key": raw, "item": item_json(key)}, status=201)


@api(("PATCH", "DELETE"))
def key(request, pk):
    obj = ApiKey.objects.filter(user=request.user, pk=pk).first()
    if obj is None:
        raise BadInput("Key not found.", code="not_found", status=404)
    if request.method == "DELETE":
        if obj.revoked is None:
            obj.revoked = timezone.now()
            obj.save(update_fields=["revoked"])
        return JsonResponse({"ok": True, "item": item_json(obj)})
    if obj.revoked is not None:
        raise BadInput("This key is revoked. Make a new one.")
    data = body(request)
    name = _name(data, required=False)
    level = _level(request.user, data, obj.via)
    sites = _sites(request.user, data)
    if name is None and level is None and sites is None:
        raise BadInput("Send a name, level or sites.")
    if name is not None:
        obj.name = name
    if level is not None:
        obj.level = level
    if sites is not None:
        obj.limited = bool(sites)
        obj.sites.set(sites)
    obj.save(update_fields=["name", "level", "limited"])
    return JsonResponse({"ok": True, "item": item_json(obj)})
