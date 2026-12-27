from django.core.cache import cache
from django.db.models import Q
from django.http import JsonResponse
from django.urls import path

from tracker.access import is_admin, sites_for
from tracker.api.common import BadInput, api, body, get_site
from tracker.connections import actions, oauth, service
from tracker.models import ClarityConnection, GoogleConnection, Site

SERVER = "server"
KEEP = 900
SHARED_KEY = "Google key on this server"
NOT_FOUND = "Not found."


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def _refuse():
    raise BadInput(NOT_FOUND, code="not_found", status=404)


def search_json(site):
    prop = site.gsc_property
    if not prop:
        return None
    if site.platform:
        return {"id": prop, "name": site.name, "type": "profile"}
    whole = prop.startswith("sc-domain:")
    return {"id": prop, "name": prop.split(":", 1)[1] if whole else prop, "type": "domain" if whole else "address"}


def clarity_json(conn, manage):
    if conn is None:
        return None
    return {"project": conn.project_id, "last_ok": _iso(conn.last_ok), "problem": bool(manage and conn.last_error)}


def _used_account(user, site):
    conn = site.google_conn
    if conn is None:
        return {"id": SERVER, "email": SHARED_KEY, "mine": is_admin(user), "live": True} if site.gsc_property else None
    mine = conn.owner_id == user.pk
    return {"id": conn.pk, "email": conn.client_email if mine or is_admin(user) else "", "mine": mine,
            "live": conn.live}


def row_json(user, site, clarity=None):
    manage = service.is_theirs(user, site)
    if clarity is None:
        clarity = ClarityConnection.objects.filter(site=site).first()
    return {"domain": site.domain, "name": site.name, "can_edit": manage, "waiting": site.backfill_pending,
            "account": _used_account(user, site) if manage else None,
            "search": search_json(site) if manage else None, "google": bool(site.gsc_property),
            "analytics": site.ga4_property if manage else "", "has_analytics": bool(site.ga4_property),
            "bing": bool(site.bing_site_url),
            "bing_ended": bool(site.bing_site_url and site.bing_conn and not site.bing_conn.live), "clarity": clarity_json(clarity or None, manage)}


# None is our own key
def accounts(user):
    found = [c for c in GoogleConnection.objects.filter(owner=user) if c.live]
    return found + [None] if is_admin(user) and service.server_bot_email() else found


def _key(conn):
    return f"dash:properties:{conn.pk}:{conn.updated.timestamp()}" if conn else f"dash:properties:{SERVER}"


def listed(conn, fresh=False):
    key = _key(conn)
    found = None if fresh else cache.get(key)
    if found is None:
        found = service.properties(conn)
        if not found["errors"]:
            cache.set(key, found, KEEP)
    return found


def _account_json(conn, found):
    return {"id": conn.pk if conn else SERVER, "email": conn.client_email if conn else SHARED_KEY,
            "analytics_allowed": conn is None or conn.has_scope(oauth.ANALYTICS), **found}


@api(("GET",))
def properties(request):
    fresh = request.GET.get("fresh") == "1"
    return JsonResponse({"ok": True, "accounts": [_account_json(c, listed(c, fresh)) for c in accounts(request.user)]})


@api(("GET",))
def sites(request):
    rows = list(sites_for(request.user).select_related("google_conn", "bing_conn").order_by("domain"))
    clarity = {c.site_id: c for c in ClarityConnection.objects.filter(site__in=rows)}
    return JsonResponse({"ok": True, "sites": [row_json(request.user, s, clarity.get(s.pk, False)) for s in rows]})


def _admin(user):
    if not is_admin(user):
        _refuse()


# accounts/api.py does this for Google accounts
@api(("PATCH",))
def our_key(request, domain):
    _admin(request.user)
    site, data = get_site(request.user, domain), body(request)
    if not service.server_bot_email():
        raise BadInput("There is no Google key to read this site with.")
    if not service.is_theirs(request.user, site):
        raise BadInput("This site belongs to another account.", code="forbidden", status=403)
    search, analytics = data.get("search_console", site.gsc_property), data.get("analytics_property", site.ga4_property)
    found = listed(None, fresh=True)
    new = site.google_conn_id is not None
    if (new or search != site.gsc_property) and not any(
            p["id"] == search and p["domain"] == site.domain for p in found["search_console"]):
        raise BadInput(f"The key on this server cannot read {site.label} in Search Console.")
    if analytics and (new or analytics != site.ga4_property) and analytics not in [p["id"] for p in found["analytics"]]:
        raise BadInput("Pick an Analytics property from the list.")
    return JsonResponse({"ok": True, "changed": service.use_properties(site, None, search, analytics)})


def _on_our_key():
    return Site.objects.filter(google_conn__isnull=True).filter(Q(gsc_property__gt="") | Q(ga4_property__gt="")).count()


@api(("GET", "POST"))
def google_key(request):
    _admin(request.user)
    if request.method == "POST":
        key = body(request).get("key")
        conn = actions.save_google(request.user, key if isinstance(key, str) else "")
        works, message = actions.test("google", request.user, conn.pk)
        return JsonResponse({"ok": True, "email": conn.client_email, "works": works, "message": message}, status=201)
    return JsonResponse({"ok": True, "email": service.server_bot_email(), "sites": _on_our_key()})


@api(("POST",))
def use_mine(request):
    _admin(request.user)
    return JsonResponse({"ok": True, **actions.attach(request.user)})


@api(("POST",))
def find_sites(request):
    _admin(request.user)
    found = actions.find(request.user)
    return JsonResponse({"ok": True, **{k: found.get(k, []) for k in ("created", "linked", "trashed", "errors")}})


urlpatterns = [
    path("s/<str:domain>/our-key/", our_key, name="our_key"),
    path("account/properties/", properties, name="account_properties"),
    path("account/site-connections/", sites, name="account_site_connections"),
    path("account/google-key/", google_key, name="account_google_key"),
    path("account/use-my-access/", use_mine, name="account_use_mine"),
    path("account/find-sites/", find_sites, name="account_find_sites"),
]
