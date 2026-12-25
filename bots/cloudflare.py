import json
import logging
import re
import time
from collections import Counter, namedtuple
from datetime import datetime, timedelta, timezone
from datetime import time as clock
from urllib.parse import quote

import requests

from .catalogue import BOTS, find
from .logs import CONTROLS, FILES, LONGEST_PATH
from .models import REAL, SAYS

log = logging.getLogger(__name__)
API = "https://api.cloudflare.com/client/v4"
MOST_BYTES = 20 * 1024 * 1024
ROWS = 10000
MOST_DAYS = 30
DAY = timedelta(days=1)
# smallest piece of a day
SHORTEST = timedelta(minutes=45)
# they allow 300 in five minutes
PAUSE = 1
sleep = time.sleep

RIGHTS = [{"key": "zone", "type": "read"}, {"key": "analytics", "type": "read"}]
# opens their form, rights filled in
MAKE = ("https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys=" + quote(json.dumps(RIGHTS, separators=(",", ":")))
        + "&accountId=*&zoneId=all&name=" + quote("Rank by Data reads bot visits"))

TOKEN = re.compile(r"[\x21-\x7e]{20,400}")
# also inside a pasted command
NEW_TOKEN = re.compile(r"\bcf(?:ut|at)_[0-9A-Za-z_-]{20,}")
GLOBAL_KEY = re.compile(r"cfk_.*|[0-9a-f]{37,45}")
AN_ID = re.compile(r"[0-9a-f]{32}")

# while connecting, later at night
TEXTS = {
    "shape": ("This is not a whole Cloudflare token. Copy it again with the copy button at Cloudflare.",) * 2,
    "id": ("This is the ID of a site or an account, not a token. Make a token with the steps here and paste that.",) * 2,
    "key": ("This is your Global API Key. It can change everything in your account, so do not use it here. "
            "Make a token with the steps here and paste that.",) * 2,
    "token": ("Cloudflare does not accept this token. Copy all of it and paste it again, or make a new one.",
              "Cloudflare no longer accepts the token. It was deleted or it has expired. Make a new one and paste it here."),
    "place": ("This token only works from certain addresses. Make a new one and leave Client IP address filtering empty.",) * 2,
    "rights": ("This token may not read the numbers. Make a new one with two rights, both to read: Zone and Analytics.",
               "The token may no longer read the numbers. It was changed or deleted. Make a new one and paste it here."),
    "zone": ("This token cannot see {domain}. Make a new one and pick {domain} under Specific zone. "
             "If you have more than one Cloudflare account, use the one with {domain} in it.",) * 2,
    "pending": ("{zone} is not active at Cloudflare yet, so there is nothing to count. Open it there and finish the setup, then connect again.",) * 2,
    "paused": ("Cloudflare is paused for {zone}, so it counts nothing. Open the site there, press Advanced Actions on the Overview page "
               "and turn it on. Then connect again.",) * 2,
    "empty": ("No visit to {domain} went through Cloudflare on the last day. At Cloudflare open DNS, then Records, "
              "and set the Proxy status of {domain} to Proxied. Numbers come the night after. If you cannot do that, send a server log.",) * 2,
    "plan": ("Cloudflare does not give these numbers for {zone}. Send a server log instead.",) * 2,
    "slow": ("Cloudflare got too many questions from your account. Wait five minutes, then press Connect again.",
             "Cloudflare got too many questions from your account. The rest is read tonight, or press Try again in five minutes."),
    "down": ("Cloudflare is not answering. Wait five minutes, then press Connect again.",
             "Cloudflare did not answer. The rest is read tonight, or press Try again."),
    "odd": ("Cloudflare sent an answer that could not be read. Wait five minutes, then press Connect again.",
            "Cloudflare sent an answer that could not be read. It is tried again tonight, or press Try again."),
}
# connected by logging in
LOGIN_TEXTS = {
    "token": ("Cloudflare did not accept the login. Press Connect with Cloudflare and try again.",
              "Cloudflare no longer accepts the login. It was removed there or it has expired. Connect again."),
    "rights": ("This login may not read the numbers of {domain}. Connect again with an account that may see its analytics.",) * 2,
    "zone": ("The account you picked at Cloudflare does not have {domain}. Connect again and pick the account with {domain} in it.",) * 2,
    "app": ("Logging in at Cloudflare does not work right now. Use a token instead, or try again later.",
            "Logging in at Cloudflare does not work right now. It is tried again tonight, or press Try again."),
}
NEED_TOKEN = {"shape", "id", "key", "token", "place", "rights", "zone"}
PASSES = {"slow", "down", "odd", "app"}

SETTINGS = """query($zone: string) { viewer { zones(filter: {zoneTag: $zone}) {
  settings { httpRequestsAdaptiveGroups { enabled notOlderThan maxDuration maxPageSize availableFields } } } } }"""
ANYONE = """query($zone: string, $where: ZoneHttpRequestsAdaptiveGroupsFilter_InputObject) {
  viewer { zones(filter: {zoneTag: $zone}) { all: httpRequestsAdaptiveGroups(limit: 1, filter: $where) { count } } } }"""
VISITS = """query($zone: string, $where: ZoneHttpRequestsAdaptiveGroupsFilter_InputObject) {
  viewer { zones(filter: {zoneTag: $zone}) {
    totals: httpRequestsAdaptiveGroups(limit: %d, orderBy: [count_DESC], filter: $where) {
      count dimensions { userAgent edgeResponseStatus %s } }
    pages: httpRequestsAdaptiveGroups(limit: %d, orderBy: [count_DESC], filter: $where) {
      count dimensions { userAgent edgeResponseStatus clientRequestPath %s } }
  } } }"""
NEEDED = {"userAgent", "edgeResponseStatus", "clientRequestPath"}
# used at once, never saved
WHO = ("clientIP", "verifiedBotCategory")
Limits = namedtuple("Limits", "first span rows who")


class CloudflareError(Exception):
    def __init__(self, code, zone=""):
        super().__init__(code)
        self.code, self.zone = code, zone


class NoField(CloudflareError):
    pass


class TooMuch(CloudflareError):
    pass


def say(code, domain, zone="", saved=False, login=False):
    texts = {**TEXTS, **LOGIN_TEXTS} if login else TEXTS
    return texts.get(code, TEXTS["odd"])[bool(saved)].format(domain=domain, zone=zone or domain)


def clean(text):
    text = text.strip() if isinstance(text, str) else ""
    found = NEW_TOKEN.search(text)
    if found:
        return found[0]
    if AN_ID.fullmatch(text):
        raise CloudflareError("id")
    if GLOBAL_KEY.fullmatch(text):
        raise CloudflareError("key")
    if not TOKEN.fullmatch(text):
        raise CloudflareError("shape")
    return text


def _check(status, found):
    errors = found.get("errors")
    if status == 200 and not errors:
        return
    first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    more = first.get("extensions")
    kind = str(more.get("code") or "") if isinstance(more, dict) else ""
    text = str(first.get("message") or "").lower()
    log.warning("cloudflare said %s %s", status, kind[:30] or first.get("code") or "")

    def has(*words):
        return any(w in text for w in words)

    if has("excessive resources", "time range"):
        raise TooMuch("slow")
    if status == 429 or kind in ("budget", "quota") or has("rate limit", "too many nodes"):
        raise CloudflareError("slow")
    if status >= 500 or has("try again later"):
        raise CloudflareError("down")
    if has("access to the field", "unknown field"):
        raise NoField("plan")
    if has("access to the path"):
        raise CloudflareError("plan")
    if has("from location"):
        raise CloudflareError("place")
    # a wrong token may be 400, 401 or 403
    if status == 401 or has("invalid access token", "invalid api token", "expired") or status == 400 and "data" not in found:
        raise CloudflareError("token")
    if status == 403 or kind == "authz" or has("authorized", "permission", "authentication"):
        raise CloudflareError("rights")
    raise CloudflareError("odd")


def _call(token, method, path, params=None, data=None):
    try:
        with requests.Session() as s:
            s.trust_env = False
            with s.request(method, API + path, params=params, json=data, headers={"Authorization": f"Bearer {token}"},
                           timeout=(10, 60), allow_redirects=False, stream=True) as r:
                raw = b""
                for part in r.iter_content(65536):
                    raw += part
                    if len(raw) > MOST_BYTES:
                        raise CloudflareError("odd")
                status = r.status_code
    except (requests.RequestException, OSError):
        raise CloudflareError("down") from None
    try:
        found = json.loads(raw)
    except ValueError:
        found = None
    _check(status, found if isinstance(found, dict) else {})
    if not isinstance(found, dict):
        raise CloudflareError("odd")
    return found


def _ask(token, query, **variables):
    found = _call(token, "POST", "/graphql", data={"query": query, "variables": variables})
    try:
        return found["data"]["viewer"]["zones"][0]
    except (KeyError, IndexError, TypeError):
        raise CloudflareError("rights") from None


def zone(token, domain):
    # blog.example.com lives in example.com
    parts = domain.split(".")
    for i in range(max(1, len(parts) - 1)):
        name = ".".join(parts[i:])
        found = [z for z in _call(token, "GET", "/zones", params={"name": name}).get("result") or []
                 if z.get("name") == name and AN_ID.fullmatch(str(z.get("id")))]
        if not found:
            continue
        # two accounts can hold one name
        waits = [z for z in found if z.get("status") in ("initializing", "pending", "moved")]
        live = [z for z in found if z not in waits]
        if not live:
            raise CloudflareError("pending", name)
        z = min(live, key=lambda z: z.get("paused") is True)
        if z.get("paused") is True:
            raise CloudflareError("paused", name)
        return z["id"], name, str((z.get("plan") or {}).get("name") or "")[:80]
    raise CloudflareError("zone")


def limits(token, zone_id, now):
    found = ((_ask(token, SETTINGS, zone=zone_id).get("settings") or {}).get("httpRequestsAdaptiveGroups")) or {}
    fields = {str(f).removeprefix("dimensions_") for f in found.get("availableFields") or ()}
    if found.get("enabled") is False or fields and not NEEDED <= fields:
        raise CloudflareError("plan")

    def number(key, most):
        n = found.get(key)
        return min(n, most) if isinstance(n, int) and n > 0 else most

    # the first whole day they keep
    first = (now - timedelta(seconds=number("notOlderThan", 31 * 86400))).date() + DAY
    return Limits(max(first, now.date() - MOST_DAYS * DAY), max(SHORTEST, timedelta(seconds=number("maxDuration", 86400))),
                  number("maxPageSize", ROWS), [f for f in WHO if not fields or f in fields])


def _where(hosts, start, long):
    return {"datetime_geq": f"{start:%Y-%m-%dT%H:%M:%SZ}", "datetime_lt": f"{start + long:%Y-%m-%dT%H:%M:%SZ}",
            "requestSource": "eyeball", "clientRequestHTTPHost_in": sorted(hosts)}


def _midnight(date):
    return datetime.combine(date, clock(), timezone.utc)


def anyone(token, zone_id, hosts, date):
    try:
        found = _ask(token, ANYONE, zone=zone_id, where=_where(hosts, _midnight(date), DAY)).get("all") or []
        return any(r.get("count") for r in found)
    except TooMuch:
        # too many visits is some
        return True
    except (AttributeError, TypeError):
        raise CloudflareError("odd") from None


def _visits(token, zone_id, hosts, start, long, limits):
    where = {**_where(hosts, start, long), "OR": [{"userAgent_like": f"%{b.word}%"} for b in BOTS]}
    who = " ".join(limits.who)
    try:
        return _ask(token, VISITS % (limits.rows, who, limits.rows, who), zone=zone_id, where=where)
    except NoField:
        # only the name is left
        return _ask(token, VISITS % (limits.rows, "", limits.rows, ""), zone=zone_id, where=where)
    finally:
        sleep(PAUSE)


def day(token, zone_id, hosts, date, book, limits):
    days, pages, todo = Counter(), Counter(), [(_midnight(date), DAY)]

    def proof(bot, d):
        return REAL if d.get("verifiedBotCategory") else book.proof(bot, d["clientIP"]) if d.get("clientIP") else SAYS

    while todo:
        start, long = todo.pop()
        found = None
        if long <= limits.span:
            try:
                found = _visits(token, zone_id, hosts, start, long, limits)
            except TooMuch:
                if long <= SHORTEST:
                    raise
        try:
            # too much for one question
            if found is None or len(found["totals"]) >= limits.rows and long > SHORTEST:
                todo += [(start, long / 2), (start + long / 2, long / 2)]
                continue
            for row in found["totals"]:
                d = row["dimensions"]
                bot = find(d["userAgent"])
                if bot:
                    days[bot.id, proof(bot, d), int(d["edgeResponseStatus"])] += int(row["count"])
            for row in found["pages"]:
                d = row["dimensions"]
                bot, path = find(d["userAgent"]), CONTROLS.sub("", d["clientRequestPath"].split("?")[0])[:LONGEST_PATH]
                if bot and path and not FILES.search(path):
                    pages[bot.id, proof(bot, d), int(d["edgeResponseStatus"]), path] += int(row["count"])
        except (KeyError, TypeError, ValueError, AttributeError):
            raise CloudflareError("odd") from None
    return days, pages
