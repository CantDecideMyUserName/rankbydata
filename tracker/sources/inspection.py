from datetime import datetime
from urllib.parse import quote

import requests

from . import google, limits

INSPECT_URL = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
SITEMAPS_URL = "https://www.googleapis.com/webmasters/v3/sites/{prop}/sitemaps"
TIMEOUT = 60


class QuotaError(RuntimeError):
    pass


class PageError(RuntimeError):
    pass


def _message(r):
    try:
        msg = r.json().get("error", {}).get("message") or ""
    except ValueError:
        msg = ""
    msg = " ".join(str(msg).split())[:200]
    return f"Google answered {r.status_code}" + (f": {msg}" if msg else ".")


def _check(r):
    if r.status_code == 429:
        raise QuotaError(_message(r))
    if r.status_code >= 400:
        raise RuntimeError(_message(r))
    try:
        return r.json()
    except ValueError:
        raise RuntimeError("Google sent a reply that could not be read.") from None


def _when(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _rich(raw):
    if not raw:
        return {}
    types, issues = [], 0
    for item in raw.get("detectedItems") or []:
        kind = item.get("richResultType")
        if kind and kind not in types:
            types.append(kind)
        for sub in item.get("items") or []:
            issues += len(sub.get("issues") or [])
    return {"verdict": raw.get("verdict") or "", "types": types, "issues": issues}


def normalize(data):
    res = (data or {}).get("inspectionResult") or {}
    idx = res.get("indexStatusResult") or {}
    return {
        "verdict": idx.get("verdict") or "",
        "coverage_state": idx.get("coverageState") or "",
        "indexing_state": idx.get("indexingState") or "",
        "robots_state": idx.get("robotsTxtState") or "",
        "page_fetch_state": idx.get("pageFetchState") or "",
        "last_crawl": _when(idx.get("lastCrawlTime")),
        "google_canonical": idx.get("googleCanonical") or "",
        "user_canonical": idx.get("userCanonical") or "",
        "crawled_as": idx.get("crawledAs") or "",
        "rich_results": _rich(res.get("richResultsResult")),
    }


def inspect(prop, url):
    limits.wait("inspect", prop)
    body = {"inspectionUrl": url, "siteUrl": prop, "languageCode": "en-GB"}
    try:
        r = google.session().post(INSPECT_URL, json=body, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise RuntimeError(f"Could not reach Google ({type(e).__name__}).") from None
    # bad URL, not the property
    if r.status_code == 400:
        raise PageError(_message(r))
    return normalize(_check(r))


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def list_sitemaps(prop):
    limits.wait("other")
    url = SITEMAPS_URL.format(prop=quote(prop, safe=""))
    try:
        r = google.session().get(url, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise RuntimeError(f"Could not reach Google ({type(e).__name__}).") from None
    out = []
    for s in _check(r).get("sitemap") or []:
        if not s.get("path"):
            continue
        out.append({"url": s["path"], "is_index": bool(s.get("isSitemapsIndex")),
                    "last_downloaded": s.get("lastDownloaded") or "",
                    "errors": _int(s.get("errors")), "warnings": _int(s.get("warnings"))})
    return out
