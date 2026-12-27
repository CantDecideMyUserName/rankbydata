from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from django.http import QueryDict

from tracker.analytics import tracking
from tracker.api import engine
from tracker.api import views as V
from tracker.api.common import state_errors
from tracker.share import options
from tracker.sources import offline

METRICS = ("clicks", "impressions", "ctr", "position")
LABELS = {"clicks": "Clicks", "impressions": "Impressions", "ctr": "CTR", "position": "Position"}
BRANDS = (("branded", "Branded"), ("non_branded", "Other"), ("anonymized", "Hidden"), ("other", "Hidden"))
RANKS = ("1-3", "4-10", "11-20", "21+")
# (part, title, wide)
PARTS = {
    "queries": (("queries", "Queries", True),),
    "pages": (("pages", "Pages", True),),
    "clusters": (("clusters", "Topics", False),),
    "groups": (("groups", "Sections", False),),
    "branded": (("branded", "Branded and other", False),),
    "counting": (("counting", "Queries by position", False),),
    "countries": (("countries", "Countries", False),),
    "devices": (("devices", "Devices", False),),
    "new": (("new_queries", "New queries", True), ("new_pages", "New pages", True)),
    "tracked": (("tracked", "Tracked keywords", True),),
}
# cards without web search
KINDS = {"web": "Google Search", "ai": "Google AI answers", "ai_disc": "AI in Google Discover", "discover": "Google Discover"}
FEW = {"ai": ("pages", "groups", "countries", "devices"), "ai_disc": ("pages", "groups", "countries"),
       "discover": ("pages", "groups")}


@dataclass
class Part:
    key: str
    title: str
    wide: bool
    rows: list = field(default_factory=list)
    total: int = 0
    # charts of parts of a whole
    names: list = field(default_factory=list)
    values: list = field(default_factory=list)
    before: list = field(default_factory=list)
    series: list = field(default_factory=list)
    note: str = ""

    @property
    def is_list(self):
        return not self.names


@dataclass
class Report:
    site: object
    query: str
    range: dict
    compare: dict | None
    had: bool
    through: str
    only: list
    metrics: tuple
    totals: dict | None
    chart: dict | None
    parts: list
    notes: list
    kind: str = KINDS["web"]
    shown: tuple = METRICS
    # a comparison was asked for
    bare: bool = False
    # first number orders the lists
    cols: tuple = METRICS[:2]
    said: tuple = ()
    # why there is no chart
    why: str = ""

    @property
    def has_data(self):
        return any((self.totals.get(k) or {}).get("impressions") for k in ("cur", "prev")) if self.totals else False


def path(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme:
        return url
    return unquote(parts.path or "/") + (f"?{parts.query}" if parts.query else "") + (
        f"#{parts.fragment}" if parts.fragment else "")


def label(row):
    text = path(row["url"]) if row.get("url") else str(row.get("label") or row.get("key") or "")
    return "Home page" if text == "/" else text


class Source:
    # the numbers of the client page
    def __init__(self, link, query=None):
        self.link, self.site, self.user = link, link.site, link.created_by
        self.eng = engine.load("google")
        self.query = options.guard(query if query is not None else QueryDict(), link)
        self.view, self.options = options.split(link.params)

    def get(self, name, **extra):
        q = self.query.copy()
        for key, value in extra.items():
            q[key] = value
        data = V.section_data(self.user, self.site, q, name, V.ENGINE_FN.get(name, name), V.PARAMS[name])
        return options.scrub(data, name, self.link)

    def meta(self):
        with state_errors(self.eng):
            state, _ = V._state(self.eng, self.query)
            query = V._meta(self.eng, self.site, state, self.user)
        shown = query["query"]
        return {**options.scrub(query, "meta", self.link), "query": shown}

    def markers(self, since=""):
        with state_errors(self.eng):
            state, _ = V._state(self.eng, self.query)
            ctx = self.eng.context.build_context(self.site, state, user=self.user)
        out = options.scrub({**tracking.markers(self.site, "google", ctx)}, "markers", self.link)
        # over before the first number
        since = max(since, out["range"]["start"])
        found = [(max(u["start"], out["range"]["start"]), u["name"]) for u in out["updates"]
                 if not (u.get("end") and u["end"] < since)]
        found += [(n["date"], n["title"]) for n in out["notes"] if n["date"] >= out["range"]["start"]]
        return sorted(f for f in found if f[0] <= out["range"]["end"])


def _list(src, key, title, wide, limit, by, left):
    if key.startswith("new_"):
        data = src.get("new", kind=key[4:], sm="impressions", limit=str(limit))
    else:
        data = src.get(key, sm=by, limit=str(limit))
    gone = data.get("unavailable")
    if gone and gone.get("message") == offline.SHARED:
        left.append(title)
    if gone or not data.get("rows"):
        return None
    return Part(key, title, wide, rows=data["rows"], total=data.get("total_rows") or len(data["rows"]))


def _split(src, key, title, wide, left):
    data = src.get(key, sm="clicks") if key == "branded" else src.get(key)
    if (data.get("unavailable") or {}).get("message") == offline.SHARED:
        left.append(title)
    if data.get("unavailable"):
        return None
    now = data["series"]["cur"]
    names = [(k, n) for k, n in BRANDS if k in now] if key == "branded" else [(k, k.replace("-", " to ")) for k in RANKS]
    part = "totals" if key == "branded" else "avg"
    cur, prev = data[part]["cur"], (data[part].get("prev") or {})
    if not any(cur.get(k) for k, _ in names):
        return None
    return Part(key, title, wide, names=[n for _, n in names], values=[cur.get(k) for k, _ in names],
                before=[prev.get(k) for k, _ in names], series=[now[k] for k, _ in names],
                note="Clicks" if key == "branded" else "Queries on an average day")


def build(link, query=None, limit=10):
    src = Source(link, query)
    with offline.no_live(offline.SHARED):
        meta = src.meta()
        chart, notes = src.get("chart"), src.markers(meta.get("earliest") or "")
        few, kind = FEW.get(meta["state"]["type"]), meta["search_types"][0]
        shown = METRICS[:3] if few else METRICS
        asked = ",".join(src.query.getlist("m") or src.view.getlist("m")).split(",")
        wanted = tuple(m for m in shown if m in asked) or shown[:1]
        cols = wanted if len(wanted) > 1 else (wanted[0], "clicks" if wanted[0] == "impressions" else "impressions")
        parts, left = [], []
        for name in src.options.show:
            if few and name not in few:
                continue
            for key, title, wide in PARTS[name]:
                part = _split(src, key, title, wide, left) if key in ("branded", "counting") else _list(
                    src, key, title, wide or len(cols) > 2, limit, cols[0], left)
                if part:
                    parts.append(part)
    compare, first = meta.get("compare"), meta.get("earliest") or ""
    # part of a period misleads
    had = bool(compare) and first <= min(compare["start"], meta["range"]["start"])
    if not had:
        parts = [p for p in parts if not p.key.startswith("new_")]
    said = tuple(chart.get("warnings") or ()) + ((f"{', '.join(left)}: {offline.SHARED}",) if left else ())
    why = (chart.get("unavailable") or {}).get("message") or ""
    chart = None if chart.get("unavailable") else chart
    only = meta["only"] + [c["label"] for c in meta["chips"] if not c.get("error")]
    kind = KINDS.get(kind["id"]) or f"{KINDS['web']}, {kind['label'].lower()}"
    return Report(site=link.site, query=meta["query"], range=meta["range"], compare=compare, had=had,
                  through=meta["through"], only=only, metrics=wanted, totals=chart and chart["totals"],
                  chart=chart, parts=parts, notes=notes, kind=kind,
                  shown=shown, cols=cols, said=said, why=why, bare=not had and meta["state"]["cmp"] != "off")
