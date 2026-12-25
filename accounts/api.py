from django.contrib.auth import logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.http import FileResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.debug import sensitive_variables

from teams import actions as teams
from teams.models import label_of
from tracker.access import is_admin, sites_for
from tracker.api.common import BadInput, api, body
from tracker.connections import actions, bing_oauth, oauth, service
from tracker.connections import views as conn_views
from tracker.models import ApiKey, BingConnection, ClarityConnection, GoogleConnection

from . import exports, onboarding, removal
from .models import Removal
from .ratelimit import too_many
from .views import HOUR, TOO_MANY

WRONG_PASSWORD = ("That password is not right.", "wrong_password", 403)


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def _refuse(problem):
    raise BadInput(problem[0], code=problem[1], status=problem[2])


def _slow_down(request, scope, limit):
    if too_many(scope, request.user.pk, limit, HOUR):
        _refuse((TOO_MANY, "rate_limited", 429))


def _confirm_text(user):
    return user.email or user.get_username()


@api(("GET",))
def setup_status(request):
    return JsonResponse({"ok": True, **onboarding.status(request)})


@api(("POST",))
def setup_retry(request):
    _slow_down(request, "first-sync-retry", 10)
    return JsonResponse({"ok": True, "started": onboarding.retry(request.user)})


@api(("GET",))
def account(request):
    user = request.user
    return JsonResponse({
        "ok": True, "email": user.email, "joined": _iso(user.date_joined), "is_admin": is_admin(user),
        "confirm_text": _confirm_text(user), "can_delete": not is_admin(user),
        "counts": {"sites": sites_for(user).count(),
                   "keys": ApiKey.objects.filter(user=user, revoked__isnull=True).count()},
    })


@sensitive_variables("data", "old", "new")
@api(("POST",))
def password(request):
    data, user = body(request), request.user
    old, new = (data.get(k) if isinstance(data.get(k), str) else "" for k in ("current", "password"))
    _slow_down(request, "password-change", 10)
    if not user.check_password(old):
        _refuse(WRONG_PASSWORD)
    try:
        validate_password(new, user)
    except ValidationError as e:
        raise BadInput(" ".join(e.messages), code="weak_password") from None
    user.set_password(new)
    user.save(update_fields=["password"])
    update_session_auth_hash(request, user)
    return JsonResponse({"ok": True, "changed": True})


def _google_json(user, c):
    return {"id": c.pk, "kind": c.kind, "email": c.client_email,
            "state": "connected" if c.live else "ended" if c.secret else "off",
            "analytics": c.live and c.has_scope(oauth.ANALYTICS), "connected": _iso(c.created),
            "last_ok": _iso(c.last_ok), "error": actions.shown_error(user, c), "sites": _domains(c)}


def _bing_json(user, c):
    return {"id": c.pk, "kind": c.kind, "live": c.live, "connected": _iso(c.created), "last_ok": _iso(c.last_ok),
            "error": actions.shown_error(user, c), "sites": _domains(c)}


def _domains(conn):
    return sorted(conn.sites(manager="objects").values_list("domain", flat=True))


@api(("GET",))
def connections(request):
    user = request.user
    bing = BingConnection.objects.filter(owner=user).exclude(secret="").first()
    return JsonResponse({
        "ok": True, "can_connect_google": oauth.available(request), "connect_google_url": reverse("rt:google_connect"),
        "asks_analytics": oauth.asks_analytics(user), "google_warns": oauth.warns(user),
        "google": [_google_json(user, c) for c in GoogleConnection.objects.filter(owner=user)],
        "can_connect_bing": bing_oauth.available(request), "connect_bing_url": reverse("rt:bing_connect"),
        "bing": _bing_json(user, bing) if bing else None,
        "clarity": [{"site": c.site.domain, "project_id": c.project_id, "last_ok": _iso(c.last_ok),
                     "error": actions.shown_error(user, c)}
                    for c in ClarityConnection.objects.filter(owner=user, site__in=sites_for(user))
                    .select_related("site")],
    })


@api(("POST",))
def bing_key(request):
    key = body(request).get("key")
    try:
        done = actions.connect_bing(request.user, key if isinstance(key, str) else "")
    except actions.BingRefused as e:
        return JsonResponse({"ok": True, "works": False, "message": str(e), "added": [], "linked": [], "errors": []},
                            status=201)
    n = done["sites"]
    return JsonResponse({"ok": True, "works": True, "added": done["added"], "linked": done["linked"],
                         "message": f"Works. This key can see {n} Bing site{'' if n == 1 else 's'}.",
                         "errors": done["notes"]}, status=201)


@api(("POST", "DELETE"))
def connection(request, kind, pk):
    if request.method == "POST":
        _slow_down(request, "connection-test", 30)
        works, message = actions.test(kind, request.user, pk)
        return JsonResponse({"ok": True, "works": works, "message": message})
    conn = actions.get_conn(kind, request.user, pk)
    revokes = kind == "google" and conn.kind == GoogleConnection.OAUTH
    ended = actions.delete(kind, request.user, pk)
    return JsonResponse({"ok": True, "revoked": bool(ended) if revokes else None})


def _teams(user):
    return [{"id": t.pk, "name": str(t), "owner": label_of(t.owner)}
            for t in teams.open_teams(user)]


@api(("GET", "POST"))
def google_sites(request, pk):
    if request.method == "GET":
        conn, props, ga4_props, errors = conn_views.scan(request, pk, fresh=True)
        rows = service.pick_rows(request.user, conn, props, ga4_props)
        return JsonResponse({"ok": True, "account": _google_json(request.user, conn), "sites": rows, "errors": errors,
                             "teams": _teams(request.user)})
    data = body(request)
    names = data.get("sites")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise BadInput("sites must be a list of domains.")
    conn, props, ga4_props, _ = conn_views.scan(request, pk)
    out = actions.add_google_sites(request.user, conn, names, props, ga4_props, data.get("team"))
    request.session.pop(conn_views.SCAN_KEY, None)
    return JsonResponse({"ok": True, **out}, status=201)


@api(("GET",))
def google_properties(request, pk):
    _slow_down(request, "google-properties", 60)
    conn, found = actions.google_properties(request.user, pk)
    return JsonResponse({"ok": True, "account": _google_json(request.user, conn), **found})


@api(("GET",))
def sites(request):
    mine = {s.pk for s in removal.own_sites(request.user)}
    rows = sites_for(request.user).select_related("google_conn").order_by("domain")
    return JsonResponse({"ok": True, "sites": [
        {"domain": s.domain, "name": s.name, "added": _iso(s.created), "can_remove": s.pk in mine,
         "google": bool(s.gsc_property), "analytics": bool(s.ga4_property), "bing": bool(s.bing_site_url),
         **(_used(s) if s.pk in mine else {})}
        for s in rows]})


def _used(site):
    conn = site.google_conn
    return {"google_account": {"id": conn.pk, "email": conn.client_email} if conn else None,
            "search_console": site.gsc_property, "analytics_property": site.ga4_property}


@api(("PATCH", "DELETE"))
def site(request, domain):
    found = sites_for(request.user).filter(domain=domain).first()
    if found is None:
        raise BadInput("Site not found.", code="not_found", status=404)
    if found.pk not in {s.pk for s in removal.own_sites(request.user)}:
        raise BadInput("This site was shared with you, so you cannot change it here.", code="forbidden", status=403)
    if request.method == "PATCH":
        return _set_properties(request, found)
    if body(request).get("confirm") != domain:
        raise BadInput(f"Send confirm with {domain} to remove it.", code="confirm_mismatch")
    removal.remove_site(found)
    return JsonResponse({"ok": True, "removed": domain}, status=202)


def _set_properties(request, found):
    data, picks = body(request), {}
    for key in ("search_console", "analytics_property"):
        if key in data:
            if not isinstance(data[key], str):
                raise BadInput(f"{key} must be text.")
            picks[key] = data[key].strip()
    if not picks:
        raise BadInput("Pick a property.")
    pk = data.get("google_account", found.google_conn_id)
    if type(pk) is not int:
        raise BadInput("Connect Google first.", code="connect_first")
    _slow_down(request, "google-properties", 60)
    changed = actions.set_properties(request.user, found, pk, picks.get("search_console"),
                                     picks.get("analytics_property"))
    found.refresh_from_db()
    return JsonResponse({"ok": True, "changed": changed, "site": {"domain": found.domain, **_used(found)}})


def _export_json(row):
    if row is None:
        return {"state": "none"}
    ready = row.state == "ready"
    return {"state": row.state, "asked": _iso(row.created), "size": row.size if ready else None,
            "expires": _iso(row.finished + exports.KEEP) if ready else None,
            "url": reverse("accounts:account_export_file") if ready else None}


@api(("GET", "POST"))
def export(request):
    user, row = request.user, exports.current(request.user)
    if request.method == "POST" and not (row and row.state == "working"):
        if too_many("account-export", user.pk, 3, 24 * HOUR):
            _refuse(("You can make 3 downloads a day.", "rate_limited", 429))
        exports.start(user)
        row = exports.current(user)
        return JsonResponse({"ok": True, "export": _export_json(row)}, status=202)
    return JsonResponse({"ok": True, "export": _export_json(row)})


@api(("GET",))
def export_file(request):
    row = exports.current(request.user)
    if row is None or row.state != "ready":
        raise BadInput("There is no download ready.", code="not_found", status=404)
    return FileResponse(open(exports.path_of(row), "rb"), as_attachment=True, filename="rank-by-data-export.zip",
                        content_type="application/zip")


@sensitive_variables("data", "password")
@api(("POST",))
def delete(request):
    user, data = request.user, body(request)
    if is_admin(user):
        raise BadInput("Admin accounts are managed on the Users page.", code="forbidden", status=403)
    confirm, password = data.get("confirm"), data.get("password")
    if not isinstance(confirm, str) or confirm.strip().lower() != _confirm_text(user).lower():
        raise BadInput(f"Type {_confirm_text(user)} exactly.", code="confirm_mismatch")
    _slow_down(request, "account-delete", 5)
    if not user.check_password(password if isinstance(password, str) else ""):
        _refuse(WRONG_PASSWORD)
    Removal.objects.filter(user=user).delete()
    removal.close(Removal.objects.create(user=user))
    logout(request)
    return JsonResponse({"ok": True, "deleting": True, "next": reverse("rt:login")}, status=202)
