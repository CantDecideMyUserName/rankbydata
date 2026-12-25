import hashlib
import json

from django.core.cache import cache

from tracker.models import GscPageDay, GscQueryDay

from .rx import SlowRegex

TTL = 600
SLOW = "slow"
MODELS = {"query": GscQueryDay, "page": GscPageDay}


def _universe(site, field, through, memo):
    key = f"rt:uni:{site.pk}:{field}:{through}"
    if key in memo:
        return memo[key]
    uni = cache.get(key)
    if uni is None:
        uni = frozenset(MODELS[field].objects.filter(site=site).values_list(field, flat=True).distinct())
        cache.set(key, uni, TTL)
    memo[key] = uni
    return uni


def cached_pred(site, field, rules, pred, through, memo=None):
    if pred is None or through is None or field not in MODELS:
        return pred
    digest = hashlib.sha1(json.dumps(rules, sort_keys=True, default=str).encode()).hexdigest()
    key = f"rt:mem:{site.pk}:{field}:{digest}:{through}"
    uni = _universe(site, field, through, {} if memo is None else memo)
    members = cache.get(key)
    if members == SLOW:
        raise SlowRegex()
    if members is None:
        try:
            members = frozenset(k for k in uni if pred(k))
        except SlowRegex:
            cache.set(key, SLOW, TTL)
            raise
        cache.set(key, members, TTL)

    def test(k):
        if k in uni:
            return k in members
        return pred(k)

    return test


def field_rules(rules, field):
    return [r for r in rules if r.get("field") == field]
