import re
from datetime import datetime, timezone
from pathlib import Path

import requests
from django.conf import settings

from . import creds, limits

BASE = "https://ssl.bing.com/webmaster/api.svc/json/"
# learn.microsoft.com/en-us/bingwebmaster/oauth2
SIGNED_IN = "https://www.bing.com/webmaster/api.svc/json/"


# Bing says 400 for an ended token
INVALID_TOKEN = 18
# people wait for this one
TIMEOUTS = {"GetUserSites": 30}


def address(token):
    return SIGNED_IN if token else BASE


def _token_ended(r):
    if r.status_code == 401:
        return True
    try:
        return r.status_code == 400 and r.json().get("ErrorCode") == INVALID_TOKEN
    except (AttributeError, ValueError):
        return False


def call(method, **params):
    for fresh in (False, True):
        limits.check_time()
        token, key = creds.bing_login()
        auth = {} if token else {"apikey": key or Path(settings.BING_KEY_FILE).read_text().strip()}
        try:
            r = requests.get(address(token) + method, params={**auth, **params}, timeout=TIMEOUTS.get(method, 120),
                             headers={"Authorization": f"Bearer {token}"} if token else None)
        except requests.RequestException as e:
            raise RuntimeError(f"Could not reach Bing ({type(e).__name__}).") from None
        if fresh or not token or not _token_ended(r):
            break
        creds.forget_current_bing()
    if r.status_code == 401:
        raise RuntimeError("Bing did not accept the sign-in.")
    if r.status_code >= 500:
        raise RuntimeError(f"Could not reach Bing ({r.status_code}). {creds.answer_text(r, 200)}")
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code} {creds.answer_text(r)}")
    try:
        return r.json()["d"]
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("Bing sent an answer that could not be read.") from None


def to_date(value):
    ms = int(re.search(r"-?\d+", value).group())
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).date()


def list_sites():
    return [s["Url"] for s in call("GetUserSites") if s.get("IsVerified")]


def query_stats(site_url):
    return call("GetQueryStats", siteUrl=site_url)


def traffic_stats(site_url):
    return call("GetRankAndTrafficStats", siteUrl=site_url)


def page_stats(site_url):
    return call("GetPageStats", siteUrl=site_url)


def page_query_stats(site_url, page):
    return call("GetPageQueryStats", siteUrl=site_url, page=page)
