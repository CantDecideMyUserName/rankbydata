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

from . import creds, google, offline

API = "https://analyticsdata.googleapis.com/v1beta/"
PAGE = 100000
BATCH = 5
LIVE_LIMIT = 100000
FRESH_RECENT = timedelta(hours=6)
FRESH_OLD = timedelta(days=7)
RECENT_DAYS = 4
# web requests fail fast
RETRY = {"tries": 2, "timeout": 20, "backoff": 1}
QUOTA_MSG = "GA4 quota reached. Try again in an hour."
RANGE_NAMES = ("cur", "prev", "r2", "r3")
NOT_FOUND_FILTER = {"orGroup": {"expressions": [
    {"filter": {"fieldName": "pageTitle", "stringFilter": {"matchType": "CONTAINS", "value": "not found",
                                                             "caseSensitive": False}}},
    {"filter": {"fieldName": "pageTitle", "stringFilter": {"matchType": "CONTAINS", "value": "404"}}},
]}}


class LiveError(Exception):
    pass


class QuotaError(LiveError):
    pass


def list_properties():
    return [(p["id"], p["name"]) for p in named_properties()]


def named_properties():
    out = []
    token = ""
    while True:
        url = "https://analyticsadmin.googleapis.com/v1beta/accountSummaries?pageSize=200"
        if token:
            url += f"&pageToken={token}"
        data = google.get(url)
        for acc in data.get("accountSummaries", []):
            for p in acc.get("propertySummaries", []):
                out.append({"id": p["property"], "name": p["displayName"], "account": acc.get("displayName", "")})
        token = data.get("nextPageToken")
        if not token:
            return out


def default_stream_hosts(prop):
    data = google.session().get(f"https://analyticsadmin.googleapis.com/v1beta/{prop}/dataStreams", timeout=60).json()
    return [s["webStreamData"]["defaultUri"] for s in data.get("dataStreams", []) if "webStreamData" in s]


def body(start, end, dims, metrics, dim_filter=None, limit=PAGE, offset=0):
    out = {
        "dateRanges": [{"startDate": start.isoformat(), "endDate": end.isoformat()}],
        "dimensions": [{"name": d} for d in dims],
        "metrics": [{"name": m} for m in metrics],
        "limit": limit,
        "offset": offset,
    }
    if dim_filter:
        out["dimensionFilter"] = dim_filter
    return out


def _parse(report):
    for r in report.get("rows", []) or []:
        dims = [d.get("value", "") for d in r.get("dimensionValues", [])]
        yield dims, [m.get("value", "0") for m in r.get("metricValues", [])]


def report(prop, start, end, dims, metrics, dim_filter=None, offset=0):
    while True:
        data = google.post(f"{API}{prop}:runReport", body(start, end, dims, metrics, dim_filter, offset=offset))
        rows = list(_parse(data))
        yield from rows
        offset += len(rows)
        if not rows or offset >= int(data.get("rowCount", 0) or 0):
            return


def batch(prop, specs):
    # specs: dicts of body() kwargs
    out = []
    for i in range(0, len(specs), BATCH):
        chunk = specs[i:i + BATCH]
        data = google.post(f"{API}{prop}:batchRunReports", {"requests": [body(**s) for s in chunk]})
        reports = data.get("reports", [])
        for n, spec in enumerate(chunk):
            rep = reports[n] if n < len(reports) else {}
            rows = list(_parse(rep))
            if rows and len(rows) < int(rep.get("rowCount", 0) or 0):
                rows += list(report(prop, spec["start"], spec["end"], spec["dims"], spec["metrics"],
                                    spec.get("dim_filter"), offset=len(rows)))
            out.append(rows)
    return out


def cache_key(prop, req):
    raw = json.dumps({"src": "ga4", "p": prop, "b": req}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


# our Google project number
PROJECT = re.compile(r"['\"]?\bprojects?[_/ ](?:number:)?\d{6,}['\"]?")


def _short(exc):
    text = str(exc)
    m = re.search(r'"message":\s*"((?:[^"\\]|\\.)*)"', text)
    msg = PROJECT.sub("this app", m.group(1) if m else text)
    return " ".join(msg.split())[:200] or "GA4 request failed."


def _quota(text):
    return text.startswith("429") or "RESOURCE_EXHAUSTED" in text or "exhausted" in text.lower()


def live_report(site, ranges, dims, metrics, dim_filter=None, limit=LIVE_LIMIT):
    if not site.ga4_property:
        raise LiveError("Connect Google Analytics under Account, Connections.")
    names = RANGE_NAMES[:len(ranges)]
    req = {
        "dateRanges": [{"startDate": a.isoformat(), "endDate": b.isoformat(), "name": n}
                       for (a, b), n in zip(ranges, names)],
        "dimensions": [{"name": d} for d in dims],
        "metrics": [{"name": m} for m in metrics],
        "limit": limit,
    }
    if dim_filter:
        req["dimensionFilter"] = dim_filter
    offline.note("ga4")
    # new owner, new cache
    key = cache_key(f"{site.pk}:{site.ga4_property}", req)
    today = date.today()
    fresh = FRESH_RECENT if max(b for _, b in ranges) >= today - timedelta(days=RECENT_DAYS) else FRESH_OLD
    hit = LiveCache.objects.filter(key=key, created__gte=timezone.now() - fresh).first()
    if hit is not None:
        return hit.payload
    if why := offline.reason(site):
        raise LiveError(why)
    try:
        with creds.use_site(site):
            data = google.post(f"{API}{site.ga4_property}:runReport", req, **RETRY)
    except RuntimeError as exc:
        if _quota(str(exc)):
            raise QuotaError(QUOTA_MSG) from exc
        raise LiveError(_short(exc)) from exc
    except requests.RequestException as exc:
        raise LiveError("GA4 did not answer. Try again.") from exc
    except (CryptoError, GoogleAuthError, OSError, ValueError) as exc:
        raise LiveError("Google sign-in failed.") from exc
    heads = [h.get("name") for h in data.get("dimensionHeaders", [])]
    at = heads.index("dateRange") if "dateRange" in heads else None
    rows = []
    for keys, vals in _parse(data):
        rng = names[0]
        if at is not None and at < len(keys):
            rng = keys[at]
            keys = keys[:at] + keys[at + 1:]
        rows.append({"r": rng, "k": keys, "m": [float(v or 0) for v in vals]})
    payload = {"rows": rows, "count": int(data.get("rowCount", 0) or 0)}
    try:
        # one statement, avoids SQLite lock upgrade
        LiveCache.objects.bulk_create([LiveCache(key=key, site=site, payload=payload)], update_conflicts=True,
                                      unique_fields=["key"], update_fields=["payload", "created"])
    except DatabaseError:
        pass
    return payload
