import json
import re

from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from tracker.access import can_edit, is_admin, owner_of
from tracker.api.common import BadInput
from tracker.crypto import CryptoError, decrypt, encrypt

from . import money, providers, saved
from .models import DataChoice, DataKey, DataMonth
from .providers.base import JOBS, KEY, OWNER_FIXES, ToolError

MAX_LIMIT = 10 ** 9


def blocked(code, message, **extra):
    return BadInput(message, code=code, status=409, extra=extra)


def holder(user, site):
    # whose keys answer for this site
    owner = owner_of(site)
    if owner is None:
        return user if is_admin(user) else None
    return owner


def may_spend(user, site):
    owner = holder(user, site)
    if owner is None or not can_edit(user, site):
        return False
    # admins never spend others' credits
    return owner == user or not is_admin(user) or is_admin(owner)


def of(user):
    if user is None:
        return {}
    known = providers.offered()
    return {k.tool: k for k in DataKey.objects.filter(user=user).order_by("added", "pk") if k.tool in known}


def able(owner, job):
    known = providers.offered()
    keys = [k for k in of(owner).values() if known[k.tool].can(job)]
    return sorted(keys, key=lambda k: job in known[k.tool].last_choice)


def chosen(owner, job):
    keys = able(owner, job)
    if not keys:
        return None
    want = DataChoice.objects.filter(user=owner, job=job).values_list("tool", flat=True).first()
    return next((k for k in keys if k.tool == want), keys[0])


def need(owner, job):
    key = chosen(owner, job)
    if key is None:
        raise blocked("no_data_key", f"{JOBS[job]} needs a key from an SEO tool. Add one under Data keys.")
    return key


def choose(user, job, tool):
    if job not in JOBS or job == "balance":
        raise BadInput("Pick a job.")
    if tool not in [k.tool for k in able(user, job)]:
        raise BadInput("Pick a tool you have a key for.")
    DataChoice.objects.update_or_create(user=user, job=job, defaults={"tool": tool})


def read_limit(value):
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_LIMIT:
        raise BadInput("The monthly limit must be a number.")
    return money.micro(value)


def set_limit(user, tool, value):
    if not DataKey.objects.filter(user=user, tool=tool).update(limit=read_limit(value)):
        raise BadInput("Add a key for this tool first.", code="not_found", status=404)


@sensitive_variables()
def clean(cls, values):
    if not isinstance(values, dict):
        raise BadInput("Fill in the key.")
    out = {}
    for f in cls.fields:
        value = values.get(f.name)
        value = value.strip() if isinstance(value, str) else ""
        if not value:
            raise BadInput(f"Fill in {f.label}.")
        # never send it to the wrong company
        for other in providers.tools().values():
            if other is not cls and any(g.pattern and re.fullmatch(g.pattern, value) for g in other.fields):
                raise BadInput(f"That looks like a key from {other.name}. Pick {other.name} first.")
        if not KEY.fullmatch(value) or f.pattern and not re.fullmatch(f.pattern, value):
            raise BadInput(f"That does not look like {f.label} from {cls.name}.")
        out[f.name] = value
    return out


@sensitive_variables()
def save(user, slug, values, limit):
    cls = providers.offered().get(slug) if isinstance(slug, str) else None
    if cls is None:
        raise BadInput("Pick a tool.")
    values, limit = clean(cls, values), read_limit(limit)
    balance = None
    if cls.free_check:
        try:
            balance = cls(values).check()
        except ToolError as e:
            raise BadInput(str(e), code=e.code) from None
    now = timezone.now()
    secret = next((values[f.name] for f in cls.fields if f.secret), "")
    DataKey.objects.update_or_create(user=user, tool=slug, defaults={
        "secret": encrypt(json.dumps(values)), "hint": secret[-4:] if len(secret) > 8 else "", "limit": limit,
        "added": now, "checked": cls.free_check, "last_ok": now if cls.free_check else None, "last_error": "",
        "balance": balance, "balance_at": now if balance else None})


def remove(user, slug):
    cls = providers.tools().get(slug)
    with transaction.atomic():
        DataKey.objects.filter(user=user, tool=slug).delete()
        DataChoice.objects.filter(user=user, tool=slug).delete()
        if cls is None or cls.terms.drop_with_key:
            saved.forget(user=user, tool=slug)


@sensitive_variables()
def connect(key):
    cls = providers.offered().get(key.tool)
    if cls is None:
        raise ToolError("not_in_plan", key.tool)
    try:
        values = json.loads(decrypt(key.secret))
    except (CryptoError, ValueError):
        raise ToolError("key_refused", cls.name) from None
    return cls(values)


def mark(key, error=None, balance=None):
    # the key may have changed since
    rows, now = DataKey.objects.filter(pk=key.pk, secret=key.secret), timezone.now()
    if error is None:
        rows.update(last_ok=now, last_error="", checked=True, **({"balance": balance, "balance_at": now} if balance else {}))
    elif error.code in OWNER_FIXES:
        rows.update(last_error=str(error)[:300])


def check(user, slug):
    key = of(user).get(slug)
    if key is None:
        raise BadInput("Add a key for this tool first.", code="not_found", status=404)
    tool = connect(key)
    if not tool.free_check:
        raise BadInput(f"{tool.name} has no free way to check a key. The first question will show if it works.")
    try:
        mark(key, balance=tool.check())
    except ToolError as e:
        mark(key, e)
        raise BadInput(str(e), code=e.code) from None


def export(user):
    # for the user's data download
    names = {slug: cls.name for slug, cls in providers.tools().items()}
    return {
        "keys": [{"tool": names.get(k.tool, k.tool), "added": k.added, "monthly_limit": money.plain(k.limit)}
                 for k in DataKey.objects.filter(user=user)],
        "chosen": [{"job": JOBS.get(c.job, c.job), "tool": names.get(c.tool, c.tool)}
                   for c in DataChoice.objects.filter(user=user)],
        "used": [{"tool": names.get(m.tool, m.tool), "month": m.month, "used": money.plain(m.used)}
                 for m in DataMonth.objects.filter(user=user).order_by("month", "tool")]}
