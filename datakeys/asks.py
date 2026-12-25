import re

from competitors.models import normalize_domain
from tracker.api.common import BadInput
from tracker.models import Keyword

from . import places, shapes
from .providers.base import JOBS, Ask

MAX_WORDS = 5000
LIMITS = (50, 100, 200, 500, 1000)
LONGEST = 80
MOST_WORDS = 10
HOST = re.compile(r"[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+\Z", re.ASCII)


def domain(value):
    value = value if isinstance(value, str) else ""
    try:
        found = normalize_domain(value[:300]).removeprefix("www.")
    except ValueError:
        found = ""
    if not HOST.match(found):
        raise BadInput("Type a website address, for example example.com.")
    return found


def word(value):
    text = " ".join(value.lower().split()) if isinstance(value, str) else ""
    if not text:
        raise BadInput("Type a keyword first.")
    if len(text) > LONGEST or len(text.split()) > MOST_WORDS:
        raise BadInput(f"Keep the keyword under {LONGEST} letters and {MOST_WORDS + 1} words.")
    return text


def askable(text):
    return len(text) <= LONGEST and len(text.split()) <= MOST_WORDS


def pick(value, known, message, default):
    if value in (None, ""):
        return default
    if isinstance(value, bool) or value not in known:
        raise BadInput(message)
    return value


def where(data, setting):
    return {"country": pick(data.get("country"), places.ALL, "Pick a country.", setting.country),
            "language": pick(data.get("language"), places.LANGUAGES, "Pick a language.", setting.language)}


def tracked(site, data):
    rows = Keyword.objects.filter(site=site)
    ids = data.get("ids")
    if ids is not None:
        if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            raise BadInput("Pick at least one keyword.")
        rows = rows.filter(pk__in=ids[:MAX_WORDS])
    words = [t for t in rows.values_list("text", flat=True)[:MAX_WORDS] if askable(t)]
    if not words:
        raise BadInput("Track at least one keyword first." if ids is None else "Pick at least one keyword.")
    return words


# what the user asked, checked
def read(site, job, data, setting):
    if job not in JOBS or job == "balance":
        raise BadInput("Pick a job.")
    out = {"domain": site.domain, **where(data, setting)}
    if job == "positions":
        return {**out, "keywords": tracked(site, data), "device": setting.device, "depth": setting.depth,
                "country": setting.country, "language": setting.language}
    if job == "volume":
        words = data.get("words")
        if words is None:
            return {**out, "keywords": tracked(site, data)}
        if not isinstance(words, list) or not 0 < len(words) <= MAX_WORDS:
            raise BadInput("Pick at least one keyword.")
        return {**out, "keywords": list(dict.fromkeys(word(w) for w in words))}
    if job == "backlinks":
        parts = data.get("parts")
        if not isinstance(parts, list) or not parts or not all(p in shapes.PARTS for p in parts):
            raise BadInput("Pick what to get.")
        out["parts"] = list(dict.fromkeys(parts))
    if job == "ideas":
        out["keyword"] = word(data.get("keyword"))
        out["kind"] = pick(data.get("kind"), ("ideas", "questions"), "Pick ideas or questions.", "ideas")
    if job == "compare":
        out["rival"] = domain(data.get("rival"))
        if out["rival"] == site.domain:
            raise BadInput("Pick another website to compare with.")
    if job == "site_keywords" and data.get("domain"):
        out["domain"] = domain(data["domain"])
    if job != "authority":
        out["limit"] = pick(data.get("limit"), LIMITS, "Pick how many rows.", 100)
    return out


# one Ask per call to the tool
def split(cls, job, asked):
    q = {k: v for k, v in asked.items() if k not in ("keywords", "parts")}
    if "limit" in q:
        q["limit"] = min(q["limit"], cls.most.get(job, max(LIMITS)))
    base = Ask(**q)
    if "keywords" in asked:
        words, size = asked["keywords"], cls.batch.get(job, 1)
        return [base.but(keywords=tuple(words[i:i + size])) for i in range(0, len(words), size)]
    if job == "backlinks":
        return [base.but(part=p) for p in asked["parts"] if p in cls.parts]
    return [base]
