import logging

from accounts.ratelimit import too_many, used
from ask import free, keys, providers

from .. import setup_status
from ..access import is_admin
from ..api.common import BadInput
from . import client

log = logging.getLogger(__name__)

DAY = 86400


def pick(user, site):
    # None means the server key
    if user is None and site is not None:
        return pick_for_site(site)
    try:
        return keys.choose(user, site)
    except BadInput as e:
        if e.code == "no_ai_key" and is_admin(user):
            raise client.NotConfigured("AI is not set up.") from None
        raise


def pick_for_site(site):
    # background jobs have no user
    owners = keys.owners(site)
    if not owners:
        if not free.server_ready() or not keys.known_owner(site):
            raise keys.no_key()
        return None
    for n, owner in enumerate(owners, 1):
        try:
            return keys.choose(owner, site)
        except BadInput:
            if n == len(owners):
                raise


def _holder(user, site=None):
    user = next(iter(keys.owners(site)), None) if user is None else keys.holder(user, site)
    # admins pay for the key
    return None if user is None or is_admin(user) else user


# call only for the server key
def spend(user, site, scope, limit):
    holder = _holder(user, site)
    return holder is None or not too_many(scope, holder.pk, limit, DAY)


def left(user, site, scope, limit):
    holder = _holder(user, site)
    if holder is None or keys.find(holder):
        return None
    return max(0, limit - used(scope, holder.pk, DAY))


def status(user, site=None):
    try:
        key = pick(user, site)
    except client.NotConfigured:
        return setup_status.ai(user)
    except BadInput as e:
        return {"key": "ai", "ready": False, "show": True, "title": "AI is off", "body": str(e), "env": [],
                "code": e.code}
    return {"key": "ai", "ready": True, "show": False, "title": "AI is on", "env": [],
            "body": f"Uses {who(user, site) if key else _host()}."}


def who(user, site=None):
    key = keys.find(keys.holder(user, site) if user else user)
    return providers.registry()[key.provider].label if key else _host()


def _host():
    return free.host_name() or "the AI provider"


def _server_chat(*args, **kwargs):
    try:
        return client.chat(*args, **kwargs)
    except client.NotConfigured:
        raise
    except client.AiError as e:
        # users cannot fix the server's account
        log.error("Server AI key: %s", e)
        raise client.AiError(providers.SERVER_DOWN) from None


def chatter(key, user=None):
    if key is None:
        return client.chat if is_admin(user) else _server_chat

    def chat(system, user, max_tokens=4000):
        provider = keys.connect(key)
        try:
            res = provider.complete(system, user, max_tokens)
        except providers.ProviderError as e:
            keys.mark(key, e)
            raise client.AiError(str(e)) from None
        finally:
            provider.close()
        keys.mark(key)
        content, repaired = client.parse_json(res["text"], provider.label)
        return {"content": content, "tokens_in": res["tokens_in"], "tokens_out": res["tokens_out"],
                "model": str(res["model"])[:60], "partial": repaired or res["cut"]}

    return chat
