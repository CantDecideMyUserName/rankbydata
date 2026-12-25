from urllib.parse import urlsplit

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from tracker.access import is_admin

from .models import AiUse


def server_ready():
    return bool(settings.DEEPSEEK_API_KEY)


def host_name():
    # a company name, never an address
    host = urlsplit(settings.DEEPSEEK_BASE_URL).hostname or ""
    return (settings.AI_HOST_NAME or ("DeepSeek" if host == "api.deepseek.com" else ""))[:120]


def offered(user):
    # nobody can agree to an unnamed company
    return server_ready() and (is_admin(user) or bool(host_name()))


def limit(user):
    return max(0, settings.ASK_FREE_QUESTIONS)


def _row(user):
    return AiUse.objects.filter(user=user).first()


def left(user):
    row = _row(user)
    return max(0, limit(user) - (row.free_used if row else 0))


def agreed(user):
    row = _row(user)
    return row.agreed_at if row and row.agreed_at and row.agreed_to == host_name() else None


def agree(user):
    AiUse.objects.update_or_create(user=user, defaults={"agreed_at": timezone.now(), "agreed_to": host_name()})


def withdraw(user):
    AiUse.objects.filter(user=user).update(agreed_at=None, agreed_to="")


def reserve(user):
    # one statement, two requests cannot share
    AiUse.objects.get_or_create(user=user)
    return bool(AiUse.objects.filter(user=user, free_used__lt=limit(user)).update(free_used=F("free_used") + 1))


def refund(user_id):
    AiUse.objects.filter(user_id=user_id, free_used__gt=0).update(free_used=F("free_used") - 1)


def state(user):
    if not offered(user):
        return None
    if is_admin(user):
        return {"limit": None, "used": 0, "left": None, "provider": host_name(), "agreed": True}
    row, n = _row(user), limit(user)
    used = row.free_used if row else 0
    return {"limit": n, "used": used, "left": max(0, n - used), "provider": host_name(), "agreed": agreed(user)}
