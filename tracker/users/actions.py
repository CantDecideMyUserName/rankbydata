import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from .. import access
from ..api.common import BadInput
from ..models import Portfolio

User = get_user_model()
GUARDED = ("reset", "deactivate", "demote")
ACTIONS = ("create", "reset", "deactivate", "reactivate", "promote", "demote")


def rows():
    users = User.objects.order_by("username").prefetch_related("shared_portfolios")
    return [{"u": u, "admin": access.is_admin(u),
             "shared": sorted(p.name for p in u.shared_portfolios.all())} for u in users]


def user_json(u):
    return {"id": u.pk, "username": u.username, "admin": access.is_admin(u), "superuser": u.is_superuser,
            "active": u.is_active}


def find(name):
    name = (name or "").strip()
    exact = User.objects.filter(username=name).first()
    if exact:
        return exact
    loose = list(User.objects.filter(username__iexact=name)[:2])
    # two case variants: refuse
    return loose[0] if len(loose) == 1 else None


def _admin(acting):
    if not access.is_admin(acting):
        raise BadInput("Not found.", code="not_found", status=404)


def guard(acting, user, action):
    _admin(acting)
    if user is None or (user.is_superuser and not acting.is_superuser and action in GUARDED):
        raise BadInput("Not found.", code="not_found", status=404)


def check_change(acting, user, action):
    guard(acting, user, action)
    if user.pk == acting.pk:
        raise BadInput("You can't change your own access.")


def new_password(user):
    for _ in range(10):
        password = secrets.token_urlsafe(12)
        try:
            validate_password(password, user)
        except ValidationError:
            continue
        return password
    raise BadInput("Could not make a password. Try again.")


def create_user(acting, name, password=None, admin=False):
    _admin(acting)
    name = " ".join((name or "").split())
    if not name:
        raise BadInput("Enter a username.")
    if len(name) > User._meta.get_field("username").max_length:
        raise BadInput("That username is too long.")
    if User.objects.filter(username__iexact=name).exists():
        raise BadInput("That username is taken.")
    user = User(username=name)
    try:
        user.full_clean(exclude=["password"])
        if password is None:
            password = new_password(user)
        validate_password(password, user)
    except ValidationError as e:
        raise BadInput(" ".join(e.messages)) from None
    user.set_password(password)
    user.is_staff = bool(admin)
    try:
        user.save()
    except IntegrityError:
        raise BadInput("That username is taken.") from None
    return user, password


def reset_password(acting, user, password=None):
    guard(acting, user, "reset")
    if password is None:
        password = new_password(user)
    try:
        validate_password(password, user)
    except ValidationError as e:
        raise BadInput(" ".join(e.messages)) from None
    user.set_password(password)
    user.save(update_fields=["password"])
    return f"Password changed for {user.username}.", password


def change_access(acting, user, action):
    check_change(acting, user, action)
    if action == "deactivate":
        user.is_active = False
        fields, msg = ["is_active"], f"Deactivated {user.username}."
    elif action == "reactivate":
        user.is_active = True
        fields, msg = ["is_active"], f"Reactivated {user.username}."
    elif action == "demote":
        user.is_staff = user.is_superuser = False
        Portfolio.shared_with.through.objects.filter(portfolio__owner=user).delete()
        fields, msg = ["is_staff", "is_superuser"], f"{user.username} is no longer an admin."
    else:
        user.is_staff = True
        fields, msg = ["is_staff"], f"{user.username} is now an admin."
    user.save(update_fields=fields)
    return msg
