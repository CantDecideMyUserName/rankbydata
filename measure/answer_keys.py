from dataclasses import dataclass

from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ask import keys as ask_keys
from ask import providers
from tracker import access
from tracker.api.common import BadInput
from tracker.crypto import CryptoError, decrypt, encrypt

from .askers import COMPANIES
from .models import AnswerKey


# who pays for the calls
def holder(site, state=None):
    owner, by = access.owner_of(site), state.by if state else None
    if owner is not None:
        # never on somebody else's settings
        return owner if state is None or by == owner else None
    return by if by and access.owns_site(by, site) else None


# keys, limit and the switch
def manages(user, site):
    owner = access.owner_of(site)
    if owner is None:
        return access.owns_site(user, site)
    return owner.pk == user.pk and access.can_access(user, site)


@dataclass
class Held:
    company: str
    row: object
    # the key saved for Ask AI
    shared: bool

    @property
    def hint(self):
        return f"ends {self.row.hint}"

    @sensitive_variables()
    def secret(self):
        try:
            return decrypt(self.row.secret)
        except CryptoError:
            raise providers.ProviderError("ai_key_refused", COMPANIES[self.company].label) from None

    def mark(self, error=None):
        if self.shared:
            return ask_keys.mark(self.row, error)
        rows = AnswerKey.objects.filter(pk=self.row.pk, secret=self.row.secret)
        if error is None:
            rows.update(last_ok=timezone.now(), last_error="")
        elif error.code in providers.OWNER_FIXES:
            rows.update(last_error=str(error)[:300])


def held(user):
    if user is None:
        return {}
    found = {}
    ask_key = ask_keys.find(user)
    for c in COMPANIES.values():
        if ask_key and ask_key.provider == c.provider:
            found[c.id] = Held(c.id, ask_key, True)
    found.update({k.company: Held(k.company, k, False) for k in AnswerKey.objects.filter(user=user)
                  if k.company in COMPANIES})
    return found


def company(value):
    c = COMPANIES.get(value) if isinstance(value, str) else None
    if c is None:
        raise BadInput("Pick an assistant.")
    return c


@sensitive_variables()
def save(user, c, value):
    text = value.strip() if isinstance(value, str) else ""
    other = next((o for o in COMPANIES.values() if o is not c and o.id == "perplexity"
                  and text.startswith(o.asker.mark)), None)
    if other:
        raise BadInput(f"That is a {other.key_name}. Add it next to {other.label}.")
    text = ask_keys.clean(c.asker, text)
    client = c.asker(text, c.asker.default())
    try:
        client.check()
    except providers.ProviderError as e:
        # the key works, that model not
        if e.code != "ai_model":
            raise BadInput(f"{c.maker} could not check this key. Try again." if e.code == "ai_failed" else str(e),
                           code=e.code) from None
    finally:
        client.close()
    now = timezone.now()
    AnswerKey.objects.update_or_create(user=user, company=c.id, defaults={
        "secret": encrypt(text), "hint": text[-4:], "added": now, "last_ok": now, "last_error": ""})


def remove(user, c):
    AnswerKey.objects.filter(user=user, company=c.id).delete()
