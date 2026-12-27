from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.urls import path
from django.views.decorators.debug import sensitive_variables

from tracker.access import is_admin
from tracker.api.common import BadInput, api, body
from tracker.trash import actions as trash
from tracker.users import actions as people

User = get_user_model()


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def _admin(user):
    if not is_admin(user):
        raise BadInput("Not found.", code="not_found", status=404)


def _user_json(viewer, row):
    user = row["u"]
    return {"id": user.pk, "name": user.username, "email": user.email if user.email != user.username else "",
            "me": user.pk == viewer.pk, "admin": row["admin"], "active": user.is_active,
            "shared": row["shared"], "joined": _iso(user.date_joined), "last_seen": _iso(user.last_login),
            "can_reset": viewer.is_superuser or not user.is_superuser,
            "can_change": user.pk != viewer.pk and (viewer.is_superuser or not user.is_superuser)}


def _users(viewer):
    return [_user_json(viewer, row) for row in people.rows()]


@sensitive_variables("data")
@api(("GET", "POST"))
def users(request):
    _admin(request.user)
    if request.method == "POST":
        data = body(request)
        name, password = (data.get(k) if isinstance(data.get(k), str) else "" for k in ("name", "password"))
        people.create_user(request.user, name, password, data.get("admin") is True)
        return JsonResponse({"ok": True, "users": _users(request.user)}, status=201)
    return JsonResponse({"ok": True, "users": _users(request.user)})


@sensitive_variables("data")
@api(("POST",))
def user(request, pk):
    _admin(request.user)
    data, found = body(request), User.objects.filter(pk=pk).first()
    action = data.get("action")
    if action not in people.ACTIONS or action == "create":
        raise BadInput("Unknown action.")
    if action == "reset":
        people.guard(request.user, found, action)
        password = data.get("password")
        people.reset_password(request.user, found, password if isinstance(password, str) else "")
    else:
        people.change_access(request.user, found, action)
    return JsonResponse({"ok": True, "users": _users(request.user)})


def _trash_json(user):
    return [{"id": s.pk, "domain": s.domain, "name": s.name, "deleted": _iso(s.trashed_at),
             "by": s.trashed_by.get_username() if s.trashed_by else ""} for s in trash.trashed(user)]


@api(("GET",))
def trash_list(request):
    return JsonResponse({"ok": True, "sites": _trash_json(request.user)})


@api(("POST", "DELETE"))
def trash_site(request, pk):
    done = (trash.restore if request.method == "POST" else trash.purge)(request.user, pk)
    return JsonResponse({"ok": True, "message": done, "sites": _trash_json(request.user)})


urlpatterns = [
    path("account/users/", users, name="account_users"),
    path("account/users/<int:pk>/", user, name="account_user"),
    path("account/trash/", trash_list, name="account_trash"),
    path("account/trash/<int:pk>/", trash_site, name="account_trash_site"),
]
