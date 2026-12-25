import time

import requests
from requests.adapters import HTTPAdapter

from . import creds, limits

SCOPES = [
    "https://www.googleapis.com/auth/webmasters.readonly",
    "https://www.googleapis.com/auth/analytics.readonly",
]
# connections stay open for the next request
_adapter = HTTPAdapter(pool_maxsize=64)


def session():
    token = creds.google_token(SCOPES)
    s = requests.Session()
    s.mount("https://", _adapter)
    s.headers["Authorization"] = f"Bearer {token}"
    return s


def get(url, timeout=60):
    for fresh in (False, True):
        limits.wait_for(url)
        try:
            r = session().get(url, timeout=timeout)
        except requests.RequestException as e:
            raise RuntimeError(f"Could not reach Google ({type(e).__name__}).") from None
        if r.status_code != 401 or fresh:
            break
        creds.forget_current()
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code} {creds.answer_text(r)}")
    return r.json()


def post(url, body, tries=4, timeout=120, backoff=5):
    renewed = False
    for attempt in range(tries):
        limits.wait_for(url)
        try:
            r = session().post(url, json=body, timeout=timeout)
        except requests.ConnectionError as e:
            if attempt == tries - 1:
                raise RuntimeError(f"Could not reach Google ({type(e).__name__}).") from None
            time.sleep(backoff * attempt)
            continue
        # access revoked since last token
        if r.status_code == 401 and not renewed and attempt < tries - 1:
            renewed = True
            creds.forget_current()
            continue
        if r.status_code in (429, 500, 502, 503) and attempt < tries - 1:
            time.sleep(backoff * (attempt + 1))
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"{r.status_code} {creds.answer_text(r)}")
        return r.json()
