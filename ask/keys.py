import re

from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from tracker.access import is_admin, owner_of, places_of
from tracker.api.common import BadInput
from tracker.crypto import CryptoError, decrypt, encrypt
from tracker.models import Site

from . import free, providers
from .models import AiKey

KEY = re.compile(r"[\x21-\x7e]{20,400}")
MODEL = re.compile(r"[\w~][\w./:@-]{1,99}", re.ASCII)
CHECK_FAILED = {"claude": "Claude could not check this key. Make a key for one workspace, then try again."}


def blocked(code, message):
    return BadInput(message, code=code, status=409)


def no_key():
    return blocked("no_ai_key", "Add your own AI key under Account, AI first.")


def need_consent():
    return blocked("ai_consent_needed", f"Agree to send this site's data to {free.host_name()} first.")


def used_up():
    return blocked("free_used_up", "You have used all your free questions. Add your own AI key under Account, AI to "
                                   "ask more.")


def not_yours():
    return blocked("ai_owner_consent", "The owner of this site has not agreed to send its data to an AI company.")


# message when the owner has to act
OWNER_OFF = {
    "no_ai_key": "The owner of this site has not turned on AI yet.",
    "ai_consent_needed": str(not_yours()),
    "free_used_up": "Your team has used all its free questions. The owner can add an AI key in Account.",
}


def holder(user, site):
    # a team uses its owner's key
    if site is None or is_admin(user) or any(c.pk == user.pk for c in owners(site)):
        return user
    owner = owner_of(site)
    return owner if owner and places_of(user).filter(team__owner=owner).exists() else user


def find(user):
    if not (user and user.is_authenticated):
        return None
    key = AiKey.objects.filter(user=user).first()
    return key if key and key.provider in providers.registry() else None


def key_json(key):
    if key is None:
        return None
    return {"provider": key.provider, "model": key.model, "hint": f"ends {key.hint}", "added": key.added,
            "last_error": key.last_error}


def state(user, site=None):
    who = holder(user, site)
    out = {"ok": True, "key": key_json(find(who)), "providers": providers.listing(), "free": free.state(who),
           "team": who != user, "off": ""}
    if who != user:
        if out["key"]:
            out["key"].update(hint="", last_error="", added=None)
        try:
            choose(user, site, counted=True)
        except BadInput as e:
            out["off"] = str(e)
    return out


@sensitive_variables()
def clean(cls, value):
    value = value.strip() if isinstance(value, str) else ""
    if not value:
        raise BadInput(f"Enter your {cls.label} key.")
    # never send it to the wrong company
    other = next((c for c in providers.registry().values()
                  if c is not cls and c.mark and re.match(c.mark, value)), None)
    if other and not (cls.mark and re.match(cls.mark, value)):
        raise BadInput(f"That is a {other.label} key. Pick {other.label} first.")
    if not KEY.fullmatch(value) or not value.startswith(cls.prefix):
        raise BadInput(f"That does not look like a {cls.label} key.")
    return value


@sensitive_variables()
def save(user, provider, value, model=None):
    cls = providers.registry().get(provider) if isinstance(provider, str) else None
    if cls is None:
        raise BadInput("Pick a company.")
    old = find(user)
    same = old if old and old.provider == cls.id else None
    model = model or (same.model if same else cls.default())
    if not isinstance(model, str) or not (model in dict(cls.models) or cls.any_model and MODEL.fullmatch(model)):
        raise BadInput(f"Type the model name the way {cls.label} writes it." if cls.any_model
                       else f"Pick one of the {cls.label} models.")
    # no key: only the model changes
    fresh = not (same and value in (None, ""))
    value = clean(cls, value) if fresh else _secret(same)
    client = cls(value, model)
    try:
        client.check()
    except providers.ProviderError as e:
        failed = CHECK_FAILED.get(cls.id, f"{cls.label} could not check this key. Try again.")
        text = failed if e.code == "ai_failed" else str(e)
        raise BadInput(text, code=e.code) from None
    finally:
        client.close()
    now = timezone.now()
    values = {"provider": cls.id, "model": model, "last_ok": now, "last_error": ""}
    if fresh:
        values.update(secret=encrypt(value), hint=value[-4:], added=now)
    AiKey.objects.update_or_create(user=user, defaults=values)


def remove(user):
    AiKey.objects.filter(user=user).delete()


def _secret(key):
    try:
        return decrypt(key.secret)
    except CryptoError:
        raise blocked("ai_key_refused", "Your saved key can no longer be read. Add it again under Account, AI.") from None


@sensitive_variables()
def connect(key):
    if key is None:
        return providers.server()
    return providers.registry()[key.provider](_secret(key), key.model)


def mark(key, error=None):
    if key is None:
        return
    rows = AiKey.objects.filter(pk=key.pk, secret=key.secret)
    if error is None:
        rows.update(last_ok=timezone.now(), last_error="")
    elif error.code in providers.OWNER_FIXES:
        rows.update(last_error=str(error)[:300])


def owners(site):
    # people whose data this is
    found = {}
    if site is None:
        return []
    for conn in (site.google_conn, site.bing_conn, getattr(site, "clarity", None)):
        if conn is not None and not is_admin(conn.owner):
            found.setdefault(conn.owner_id, conn.owner)
    return list(found.values())


def owned_sites():
    owned = Q()
    for conn in ("google_conn", "bing_conn", "clarity"):
        owned |= Q(**{f"{conn}__isnull": False, f"{conn}__owner__is_staff": False,
                      f"{conn}__owner__is_superuser": False})
    return Site.all_objects.filter(owned).values("pk")


def known_owner(site):
    # a cut connection leaves data behind
    return site is None or bool(site.gsc_property or site.bing_site_url or site.ga4_property)


# None means the server key
def choose(user, site, counted=False):
    who = holder(user, site)
    if who == user:
        return _choose(user, site, counted)
    try:
        return _choose(who, site, counted)
    except BadInput as e:
        if e.code not in OWNER_OFF:
            raise
        raise blocked("ai_owner_off", OWNER_OFF[e.code]) from None


def _choose(user, site, counted):
    others = [c for c in owners(site) if c.pk != user.pk]
    key = find(user)
    if key is not None:
        if others or not known_owner(site):
            raise not_yours()
        return key
    if not free.offered(user):
        raise no_key()
    if not is_admin(user):
        if counted and not free.left(user):
            raise used_up()
        if not free.agreed(user):
            raise need_consent()
    if not known_owner(site) or not all(free.agreed(c) for c in others):
        raise not_yours()
    return None
