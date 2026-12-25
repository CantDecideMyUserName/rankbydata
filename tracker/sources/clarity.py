import logging
import re

import requests

log = logging.getLogger(__name__)

# learn.microsoft.com/en-us/clarity/setup-and-installation/clarity-data-export-api
URL = "https://www.clarity.ms/export-data/api/v1/project-live-insights"
DAILY_LIMIT = 10
ROW_LIMIT = 1000
TIMEOUT = 60
DIMS = {"site": None, "url": "URL", "device": "Device", "country": "Country/Region", "source": "Source"}
FRICTION = {"rageclickcount": "rage_clicks", "deadclickcount": "dead_clicks", "quickbackclick": "quick_backs",
            "excessivescroll": "excessive_scroll", "scripterrorcount": "script_errors",
            "errorclickcount": "error_clicks"}
FIELDS = {"sessionscount", "sessionswithmetricpercentage", "sessionswithoutmetricpercentage", "pagesviews",
          "subtotal", "averagescrolldepth", "totalsessioncount", "totalbotsessioncount", "distinctusercount",
          "distantusercount", "pagespersessionpercentage", "totaltime", "activetime"}


class ClarityError(RuntimeError):
    pass


class LimitReached(ClarityError):
    pass


def fetch(token, dim):
    params = {"numOfDays": 1}
    if DIMS[dim]:
        params["dimension1"] = DIMS[dim]
    try:
        r = requests.get(URL, params=params, timeout=TIMEOUT, allow_redirects=False,
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    except requests.RequestException as e:
        raise ClarityError(f"Could not reach Clarity ({type(e).__name__}).") from None
    if r.status_code in (401, 403):
        raise ClarityError("Clarity did not accept this API token.")
    if r.status_code == 429:
        raise LimitReached("Clarity's limit of 10 requests a day is used up. Try again tomorrow.")
    if r.status_code != 200:
        raise ClarityError(f"Clarity answered with an error ({r.status_code}).")
    try:
        data = r.json()
    except ValueError:
        data = None
    if not isinstance(data, list):
        raise ClarityError("Clarity sent an answer that could not be read.")
    return data


def _name(value):
    return re.sub(r"[^a-z]", "", str(value).lower())


def _num(value):
    try:
        out = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return out if 0 <= out < 1e12 else 0.0


def _key(row, dim):
    if dim == "site":
        return ""
    # the echo is the only unknown field
    value = next((v for k, v in row.items() if k not in FIELDS), "")
    return str("" if value is None else value).replace("\x00", "")[:600]


def parse(data, dim):
    out, traffic = {}, False
    for metric in data:
        if not isinstance(metric, dict):
            continue
        name = _name(metric.get("metricName"))
        if name not in FRICTION and name not in ("traffic", "scrolldepth", "engagementtime"):
            continue
        traffic = traffic or name == "traffic"
        seen = set()
        for raw in metric.get("information") or []:
            if not isinstance(raw, dict):
                continue
            row = {_name(k): v for k, v in raw.items()}
            key = _key(row, dim)
            if key in seen:
                continue
            seen.add(key)
            item = out.setdefault(key, {"friction": {}})
            if name == "traffic":
                item.update(sessions=int(_num(row.get("totalsessioncount"))),
                            bots=int(_num(row.get("totalbotsessioncount"))),
                            users=int(_num(row.get("distinctusercount", row.get("distantusercount")))),
                            pages_per_session=_num(row.get("pagespersessionpercentage")))
            elif name == "scrolldepth":
                item["scroll"] = _num(row.get("averagescrolldepth"))
            elif name == "engagementtime":
                item.update(total_time=int(_num(row.get("totaltime"))), active_time=int(_num(row.get("activetime"))))
            else:
                item["friction"][FRICTION[name]] = [_num(row.get("sessionswithmetricpercentage")),
                                                    int(_num(row.get("subtotal"))),
                                                    int(_num(row.get("sessionscount")))]
        if len(seen) >= ROW_LIMIT:
            log.warning("Clarity cut %s for %s at %s rows", name, dim, ROW_LIMIT)
    if data and not traffic:
        raise ClarityError("Clarity sent an answer that could not be read.")
    if dim == "site":
        out.setdefault("", {"friction": {}})
    return out
