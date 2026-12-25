import hashlib
import json
import re
from datetime import date, timedelta

import requests
from django.db import DatabaseError
from django.utils import timezone
from google.auth.exceptions import GoogleAuthError

from tracker.crypto import CryptoError
from tracker.models import LiveCache

from . import creds, gsc, offline

LIVE_DAYS = 486
FRESH_RECENT = timedelta(hours=6)
FRESH_OLD = timedelta(days=7)
RECENT_DAYS = 4
PRUNE_DAYS = 8
# lookarounds and backreferences, not RE2
NOT_RE2 = re.compile(r"\(\?<?[=!]|\(\?P=|\\[1-9]|\\k<")
# web requests fail fast
RETRY = {"tries": 2, "timeout": 20, "backoff": 1}


class LiveRangeError(Exception):
    pass


class LiveError(Exception):
    pass


def live_earliest(today=None):
    return (today or date.today()) - timedelta(days=LIVE_DAYS)


def cache_key(prop, start, end, dimensions, filters, search_type, row_limit):
    raw = json.dumps({"p": prop, "s": start, "e": end, "d": list(dimensions), "f": [dict(f) for f in filters],
                      "t": search_type, "n": row_limit}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


# our Google project number
PROJECT = re.compile(r"['\"]?\bprojects?[_/ ](?:number:)?\d{6,}['\"]?")


def _short(exc):
    text = str(exc)
    m = re.search(r'"message":\s*"((?:[^"\\]|\\.)*)"', text)
    msg = PROJECT.sub("this app", m.group(1) if m else text)
    return " ".join(msg.split())[:200] or "Google request failed."


def _row(r, dimensions):
    keys = []
    for dim, k in zip(dimensions, r.get("keys", [])):
        if dim == "country":
            k = k.lower()
        elif dim == "device":
            k = k.upper()
        keys.append(k)
    clicks = int(r.get("clicks", 0))
    impressions = int(r.get("impressions", 0))
    ctr = r.get("ctr")
    if ctr is None:
        ctr = clicks / impressions if impressions else 0.0
    pos = r.get("position")
    return {"keys": keys, "clicks": clicks, "impressions": impressions, "ctr": float(ctr),
            "position": float(pos) if pos is not None else None}


def live_query(site, start, end, dimensions, filters=(), search_type="web", row_limit=50000):
    if not site.gsc_property:
        raise LiveError("This site has no Search Console property.")
    today = date.today()
    if start < live_earliest(today):
        raise LiveRangeError(f"Live data starts on {live_earliest(today).isoformat()}.")
    dimensions = list(dimensions)
    filters = [dict(f) for f in filters]
    for f in filters:
        # Google returns no rows, not an error
        if f.get("operator", "").endswith("Regex") and NOT_RE2.search(f.get("expression", "")):
            raise LiveError("Google regex does not support lookarounds or backreferences.")
    offline.note("google")
    # new owner, new cache
    key = cache_key(f"{site.pk}:{site.gsc_property}", start, end, dimensions, filters, search_type, row_limit)
    fresh = FRESH_RECENT if end >= today - timedelta(days=RECENT_DAYS) else FRESH_OLD
    hit = LiveCache.objects.filter(key=key, created__gte=timezone.now() - fresh).first()
    if hit is not None:
        return hit.payload
    if why := offline.reason(site):
        raise LiveError(why)
    try:
        with creds.use_site(site):
            raw = list(gsc.fetch(site.gsc_property, start, end, dimensions, search_type=search_type,
                                 filters=filters or None, row_limit=row_limit, retry=RETRY))
    except RuntimeError as exc:
        raise LiveError(_short(exc)) from exc
    except requests.RequestException as exc:
        raise LiveError("Google did not answer. Try again.") from exc
    except (CryptoError, GoogleAuthError, OSError, ValueError) as exc:
        raise LiveError("Google sign-in failed.") from exc
    rows = [_row(r, dimensions) for r in raw]
    try:
        # one statement, avoids SQLite lock upgrade
        LiveCache.objects.bulk_create([LiveCache(key=key, site=site, payload=rows)], update_conflicts=True,
                                      unique_fields=["key"], update_fields=["payload", "created"])
    except DatabaseError:
        pass
    return rows


def prune(days=PRUNE_DAYS):
    return LiveCache.objects.filter(created__lt=timezone.now() - timedelta(days=days)).delete()[0]
