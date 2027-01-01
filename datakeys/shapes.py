import math
import re
from datetime import date, datetime

FEATURES = {
    "ai_overview": "AI answer", "featured_snippet": "Highlighted answer", "people_also_ask": "People also ask",
    "local_pack": "Map results", "images": "Images", "video": "Videos", "shopping": "Shopping", "ads": "Ads",
    "knowledge_panel": "Knowledge panel", "top_stories": "News", "discussions": "Forums", "sitelinks": "Site links",
    "reviews": "Reviews", "jobs": "Jobs", "events": "Events", "recipes": "Recipes", "hotels": "Hotels",
    "flights": "Flights", "answer_box": "Direct answer", "social": "Social posts", "apps": "Apps",
    "related_searches": "Related searches",
}
INTENTS = ("informational", "navigational", "commercial", "transactional")
SHOWN = 10
MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])\Z", re.ASCII)
DAY = re.compile(r"\d{4}-\d\d-\d\d", re.ASCII)


class BadShape(ValueError):
    pass


def number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        v = float(v)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def whole(v):
    v = number(v)
    return None if v is None or v < 0 else min(round(v), 10 ** 15)


def place(v):
    return whole(v) or None


def money(v):
    v = number(v)
    return None if v is None or v < 0 else round(v, 4)


def percent(v):
    v = number(v)
    return None if v is None else max(0, min(100, round(v)))


def share(v):
    v = number(v)
    return None if v is None else round(max(0, min(1, v)), 2)


def text(v):
    return " ".join(v.split())[:500] if isinstance(v, str) else ""


def link(v):
    v = v.strip() if isinstance(v, str) else ""
    return v[:2000] if v.startswith(("https://", "http://")) else ""


def host(v):
    v = text(v).lower().split("//")[-1].split("/")[0].split(":")[0]
    return v.removeprefix("www.")[:253]


def day(v):
    if isinstance(v, (date, datetime)):
        v = v.isoformat()
    return v[:10] if isinstance(v, str) and DAY.match(v) else ""


def flag(v):
    return v if isinstance(v, bool) else None


def yes(v):
    return v is True


def month(v):
    v = v[:7] if isinstance(v, str) else ""
    return v if MONTH.match(v) else ""


def _words(known):
    def words(v):
        return [w for w in dict.fromkeys(v) if w in known] if isinstance(v, (list, tuple, set)) else []
    return words


features, intents = _words(FEATURES), _words(INTENTS)


def rows(spec, most=None):
    def fit(v):
        if v is None:
            return []
        if not isinstance(v, (list, tuple)):
            raise BadShape("Expected a list of rows.")
        return [one(spec, x) for x in v[:most]]
    return fit


def one(spec, v):
    if not isinstance(v, dict):
        raise BadShape("Expected a row.")
    odd = set(v) - set(spec)
    if odd:
        raise BadShape(f"Not in the shape: {', '.join(sorted(odd))}")
    return {name: fit(v.get(name)) for name, fit in spec.items()}


FOUND = {"position": place, "domain": host, "url": link, "title": text}
NUMBERS = {"volume": whole, "difficulty": percent, "cpc": money, "competition": share, "intent": intents}
KEYWORD = {"keyword": text, **NUMBERS, "features": features}
POSITIONS = {"keyword": text, "position": place, "url": link, "depth": whole, "checked": day, "live": yes,
             "results": rows(FOUND, 100), "features": features}
VOLUME = {**KEYWORD, "history": rows({"month": month, "volume": whole}, 60), "trend": lambda v: v}
RANKED = {**KEYWORD, "position": place, "before": place, "url": link, "traffic": whole}
GAP = {**KEYWORD, "position": place, "url": link, "traffic": whole, "ours": place, "our_url": link}
TOTALS = {"links": whole, "domains": whole, "follow": whole, "nofollow": whole, "broken": whole, "pages": whole,
          "new": whole, "lost": whole, "score": number, "score_max": number, "score_name": text}
TREND = {"date": day, "links": whole, "domains": whole, "new_links": whole, "lost_links": whole,
         "new_domains": whole, "lost_domains": whole}
DOMAIN = {"domain": host, "score": number, "links": whole, "follow": whole, "first_seen": day, "last_seen": day,
          "new": flag, "lost": flag}
LINK = {"from": link, "to": link, "title": text, "anchor": text, "image": yes, "follow": flag, "score": number,
        "first_seen": day, "last_seen": day, "new": flag, "lost": flag, "status": whole, "redirect": link}
ANCHOR = {"anchor": text, "links": whole, "domains": whole}

PARTS = {"summary": "totals", "trend": "trend", "domains": "domains", "links": "links", "new": "links",
         "lost": "links", "broken": "links", "anchors": "anchors"}
BACKLINKS = {"total": whole, "totals": lambda v: None if v is None else one(TOTALS, v), "trend": rows(TREND),
             "domains": rows(DOMAIN), "links": rows(LINK), "anchors": rows(ANCHOR)}


def ours(address, domain):
    found, domain = host(address), host(domain)
    return bool(domain) and (found == domain or found.endswith("." + domain))


def _trend(history, given):
    if history:
        history.sort(key=lambda h: h["month"])
        top = max(h["volume"] or 0 for h in history)
        return [round(100 * (h["volume"] or 0) / top) if top else 0 for h in history][-24:]
    return [percent(v) or 0 for v in given][-24:] if isinstance(given, (list, tuple)) else []


def _position(row, ask):
    row = {"depth": ask.depth, "live": True, **row}
    given = "position" in row
    row = one(POSITIONS, row)
    row["results"] = [r for r in row["results"] if r["position"]]
    row["results"].sort(key=lambda r: r["position"])
    if not given:
        # first result on our site
        mine = next((r for r in row["results"] if ours(r["url"] or r["domain"], ask.domain)), None)
        row.update(position=mine and mine["position"], url=mine["url"] if mine else "")
    row["results"] = row["results"][:SHOWN]
    return row


def _volume(row, ask):
    row = one(VOLUME, row)
    row["history"] = [h for h in row["history"] if h["month"]]
    row["trend"] = _trend(row["history"], row["trend"])
    return row


def _table(spec):
    def fit(data, ask):
        data = one({"total": whole, "rows": rows(spec)}, data)
        data["rows"] = [r for r in data["rows"] if r["keyword"]]
        return data
    return fit


PROMPT = {"prompt": text, "mentions": whole, "visibility": share, "position": number, "sentiment": percent}


def _prompts(data, ask):
    data = one({"total": whole, "rows": rows(PROMPT)}, data)
    data["rows"] = [r for r in data["rows"] if r["prompt"]]
    return data


def _backlinks(data, ask):
    want = PARTS[ask.part]
    odd = set(data) - {want, "total"} if isinstance(data, dict) else {"list"}
    if odd:
        raise BadShape(f"{ask.part} gives {want} only, not {', '.join(sorted(odd))}")
    data = one(BACKLINKS, data)
    return {"total": data["total"], want: data[want]}


def _each(fit):
    def many(data, ask):
        if not isinstance(data, (list, tuple)):
            raise BadShape("Expected one row per keyword.")
        return [fit(row, ask) for row in data]
    return many


FIT = {
    "positions": _each(_position),
    "volume": _each(_volume),
    "ideas": _table(KEYWORD),
    "site_keywords": _table(RANKED),
    "compare": _table(GAP),
    "backlinks": _backlinks,
    "prompts": _prompts,
    "authority": lambda data, ask: one({"score": number, "max": number, "name": text, "rank": whole, "link": link}, data),
    "balance": lambda data, ask: one({"left": number, "total": number, "resets": day}, data),
}


def clean(job, data, ask=None):
    return FIT[job](data, ask)
