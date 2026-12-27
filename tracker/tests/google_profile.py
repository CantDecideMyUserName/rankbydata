import json
import random
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, timedelta
from unittest import mock
from urllib.parse import unquote

import requests

from tracker.sources import google, limits

SITES = "https://www.googleapis.com/webmasters/v3/sites"
WORDS = ("sourdough", "bread", "starter", "crust", "rye", "oven", "knead", "flour")
ASKED = ("how to", "easy", "best", "what is", "overnight", "")
PLACES, DEVICES = ("gbr", "usa", "aus", "irl"), ("MOBILE", "DESKTOP", "TABLET")
# what Google refuses, by type
NO_DIMENSION = {"discover": {"query", "device"}, "ai_disc": {"query", "device"}, "googleNews": {"query"}}


def entry(prop, platform="", handle=None, level="siteOwner"):
    out = {"siteUrl": prop, "permissionLevel": level}
    if platform:
        out["platformProperty"] = {"platform": platform, **({"handle": handle} if handle else {})}
    return out


# answers like Google, for one account
class Google:
    def __init__(self, entries, today=None):
        self.entries, self.today = entries, today or date.today()
        self.found, self.calls, self.refuse = {}, [], set()
        self.headers = {}

    def fill(self, prop, pages, first, brand="", busy=40, seed=7):
        rnd, rows = random.Random(seed), []
        queries = [" ".join(w for w in (a, b, c) if w) for a in ASKED for b in WORDS[:5] for c in WORDS[5:]]
        queries += [brand, f"{brand} recipes"] if brand else []
        day = first
        while day < self.today:
            week = 1.25 if day.weekday() > 4 else 1
            grown = 0.5 + min(1, (day - first).days / 60)
            for n in range(round(busy * week * grown)):
                q = rnd.choices(range(len(queries)), [1 / (i + 2) for i in range(len(queries))])[0]
                seen = rnd.randint(4, 60)
                kind = rnd.choices(("web", "discover", "video", "ai", "googleNews"), (70, 14, 8, 6, 2))[0]
                rows.append({"type": kind, "date": day.isoformat(), "query": queries[q],
                             "page": pages[(q * 3 + n % 2) % len(pages)], "country": rnd.choice(PLACES),
                             "device": rnd.choices(DEVICES, (80, 15, 5))[0], "impressions": seen,
                             "clicks": min(seen, round(seen * rnd.random() / (3 + q % 9))),
                             "position": 1 + q % 17 + rnd.random()})
            day += timedelta(days=1)
        self.found[prop] = rows

    def answer(self, status, body):
        out = requests.Response()
        out.status_code, out._content = status, json.dumps(body).encode()
        out.headers["Content-Type"] = "application/json; charset=UTF-8"
        return out

    def error(self, status, message, reason):
        return self.answer(status, {"error": {"code": status, "message": message, "errors": [
            {"message": message, "domain": "global", "reason": reason}]}})

    def get(self, url, timeout=None):
        self.calls.append(("GET", url, None))
        if "accountSummaries" in url:
            return self.answer(200, {})
        assert url == SITES, url
        return self.answer(200, {"siteEntry": self.entries} if self.entries else {})

    def post(self, url, json=None, timeout=None):
        self.calls.append(("POST", url, json))
        assert url.startswith(f"{SITES}/") and url.endswith("/searchAnalytics/query"), url
        prop = unquote(url[len(SITES) + 1:].split("/", 1)[0])
        if prop not in {e["siteUrl"] for e in self.entries}:
            return self.error(403, f"User does not have sufficient permission for site '{prop}'.", "forbidden")
        ai = {"web": "ai", "discover": "ai_disc"}
        kind = ai[json["type"]] if json.get("scope") == "generativeAi" else json["type"]
        dims = json["dimensions"]
        if set(dims) & NO_DIMENSION.get(kind, set()) or self.refuse & {kind, *dims}:
            return self.error(400, "Request contains an invalid argument.", "badRequest")
        return self.answer(200, self.table(prop, kind, dims, json))

    def table(self, prop, kind, dims, body):
        sums = defaultdict(lambda: [0, 0, 0.0])
        for r in self.found.get(prop, ()):
            if r["type"] != kind or not body["startDate"] <= r["date"] <= body["endDate"]:
                continue
            if not all(self.fits(r, f) for g in body.get("dimensionFilterGroups", ()) for f in g["filters"]):
                continue
            s = sums[tuple(r[d] for d in dims)]
            s[0] += r["clicks"]
            s[1] += r["impressions"]
            s[2] += r["impressions"] * r["position"]
        rows = [{**({"keys": list(k)} if dims else {}), "clicks": c, "impressions": i, "ctr": c / i,
                 **({} if kind in ("discover", "googleNews", "ai", "ai_disc") else {"position": p / i})}
                for k, (c, i, p) in sums.items()]
        rows.sort(key=lambda r: r["keys"] if dims == ["date"] else (-r["clicks"], r.get("keys", [])))
        at = body.get("startRow", 0)
        rows = rows[at:at + body.get("rowLimit", 1000)]
        return {**({"rows": rows} if rows else {}), "responseAggregationType": "byPage" if "page" in dims else "byProperty"}

    def fits(self, row, f):
        value, want, how = row[f["dimension"]].lower(), f["expression"].lower(), f.get("operator", "equals")
        hit = want in value if "ontains" in how else value == want
        return not hit if how.startswith("not") else hit

    @contextmanager
    def on(self):
        with mock.patch.object(google, "session", lambda: self), mock.patch.object(limits, "wait_for", lambda url: None):
            yield self
