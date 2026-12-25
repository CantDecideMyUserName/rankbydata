import logging
import time
from datetime import date

import requests
from django.conf import settings

log = logging.getLogger(__name__)

# developer.chrome.com/docs/crux/history-api
URL = "https://chromeuxreport.googleapis.com/v1/records:"
METRICS = {"lcp": "largest_contentful_paint", "inp": "interaction_to_next_paint", "cls": "cumulative_layout_shift",
           "fcp": "first_contentful_paint", "ttfb": "experimental_time_to_first_byte"}
# developers.google.com/speed/docs/insights/v5/about
LIMITS = {"lcp": (2500, 4000), "inp": (200, 500), "cls": (0.1, 0.25), "fcp": (1800, 3000), "ttfb": (800, 1800)}
PERIODS = 40
# Google allows 150 per project
PER_MINUTE = 120
TRIES, WAIT = 3, 61


class CruxError(Exception):
    # stop asking for now
    pass


class Refused(CruxError):
    # key wrong or not allowed
    pass


class BadAddress(Exception):
    pass


class Pace:
    def __init__(self, per_minute):
        self.gap, self.next = 60 / per_minute, 0

    def wait(self):
        now = time.monotonic()
        if self.next > now:
            time.sleep(self.next - now)
        self.next = max(now, self.next) + self.gap


pace = Pace(PER_MINUTE)


def ready():
    return bool(settings.CRUX_API_KEY)


# None: Google has no data
def _ask(method, body):
    if not ready():
        raise Refused("There is no key.")
    for attempt in range(TRIES):
        pace.wait()
        try:
            res = requests.post(URL + method, json=body, timeout=20, allow_redirects=False,
                                headers={"X-Goog-Api-Key": settings.CRUX_API_KEY, "User-Agent": "RankByDataBot"})
        except requests.RequestException as e:
            log.warning("speed data: no answer (%s)", type(e).__name__)
            if attempt == TRIES - 1:
                raise CruxError("Google did not answer.") from None
            time.sleep(5)
            continue
        if res.status_code == 200:
            try:
                return res.json().get("record") or None
            except (ValueError, AttributeError):
                raise CruxError("Google sent something unreadable.") from None
        if res.status_code == 404:
            return None
        if res.status_code == 429 or res.status_code >= 500:
            if attempt < TRIES - 1:
                time.sleep(WAIT if res.status_code == 429 else 5)
            continue
        if res.status_code == 400 and "API key" not in _message(res):
            raise BadAddress(_message(res))
        raise Refused(f"Google refused the key ({res.status_code}).")
    raise CruxError("Google is busy.")


def _message(res):
    try:
        return str(res.json()["error"]["message"])[:200]
    except (ValueError, KeyError, TypeError):
        return ""


def _day(d):
    return date(d["year"], d["month"], d["day"]).isoformat()


def _number(v):
    # CLS is text, gaps are "NaN"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if v != v else v


def _weeks(record):
    ends = [_day(p["lastDate"]) for p in record.get("collectionPeriods") or []]
    out = [{"end": e} for e in ends]
    for short, name in METRICS.items():
        found = (record.get("metrics") or {}).get(name) or {}
        p75s = (found.get("percentilesTimeseries") or {}).get("p75s") or []
        bins = [b.get("densities") or [] for b in found.get("histogramTimeseries") or []]
        for n, week in enumerate(out):
            top = _number(p75s[n]) if n < len(p75s) else None
            parts = [_number(b[n]) if n < len(b) else None for b in bins]
            if top is not None and len(parts) == 3 and None not in parts:
                week[short] = [top if short == "cls" else round(top), *(round(p, 4) for p in parts)]
    return [w for w in out if len(w) > 1]


def history(target, device, periods=PERIODS):
    record = _ask("queryHistoryRecord", {**target, "formFactor": device, "metrics": list(METRICS.values()),
                                         "collectionPeriodCount": periods})
    return _weeks(record) if record else []


def split(origin):
    # share of visits per device
    record = _ask("queryRecord", {"origin": origin, "metrics": ["form_factors"]})
    parts = (((record or {}).get("metrics") or {}).get("form_factors") or {}).get("fractions") or {}
    return {k: v for k in ("phone", "desktop", "tablet") if (v := _number(parts.get(k))) is not None}


def rate(metric, value):
    good, middling = LIMITS[metric]
    return "good" if value <= good else "middling" if value <= middling else "slow"


# as Google does, None: cannot say
def passes(week):
    if not week or "lcp" not in week or "cls" not in week:
        return None
    return all(rate(m, week[m][0]) == "good" for m in ("lcp", "inp", "cls") if m in week)
