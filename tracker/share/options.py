from dataclasses import dataclass
from urllib.parse import urlencode

from django.http import QueryDict

from ..models import ContentGroup, Keyword, TopicCluster

SECTIONS = (("queries", "Queries"), ("pages", "Pages"), ("clusters", "Topics"), ("groups", "Sections"),
            ("branded", "Branded and other"), ("counting", "Queries by position"), ("countries", "Countries"),
            ("devices", "Devices"), ("new", "New rankings"), ("tracked", "Tracked keywords"))
KEYS = tuple(k for k, _ in SECTIONS)
OPTIONS = ("show", "notes", "fixed")
ALWAYS = ("meta", "chart", "markers")
PART = {"new_queries": "new", "new_pages": "new"}
# a filter needs its own card
NEEDS = {"query": "queries", "pos": "queries", "preset": "queries", "brand": "branded", "page": "pages",
         "country": "countries", "device": "devices", "cluster": "clusters", "group": "groups"}
# our own groups stay ours
SKIP = ("Group",)
DATES = (("range", "start", "end"), ("cmp", "cstart", "cend", "mw"))


@dataclass(frozen=True)
class Options:
    show: tuple = KEYS
    notes: bool = True
    fixed: bool = False


def split(params):
    # (view, options) from one stored text
    view = QueryDict(params, mutable=True)
    raw = {k: view.pop(k)[-1] for k in OPTIONS if k in view}
    if "show" not in raw:
        # links from before options
        return view, Options()
    chosen = raw["show"].split(",")
    return view, Options(tuple(k for k in KEYS if k in chosen), raw.get("notes") == "1", raw.get("fixed") == "1")


def join(params, options):
    extra = {"show": ",".join(options.show)}
    extra.update({k: "1" for k in ("notes", "fixed") if getattr(options, k)})
    return "&".join(filter(None, (params, urlencode(extra))))


def clean(data):
    if not isinstance(data, dict):
        raise ValueError("options must be an object.")
    show = data.get("show", list(KEYS))
    if not isinstance(show, list) or not all(k in KEYS for k in show):
        raise ValueError("Pick from the cards on this page.")
    flags = [data.get("notes", False), data.get("fixed", False)]
    if not all(isinstance(f, bool) for f in flags):
        raise ValueError("notes and fixed must be true or false.")
    return Options(tuple(k for k in KEYS if k in show), *flags)


def options_json(options):
    return {"show": list(options.show), "notes": options.notes, "fixed": options.fixed}


def ready(site):
    # cards that have something to show
    empty = {"branded": not (site.brand_regex or site.brand_terms()),
             "clusters": not TopicCluster.objects.filter(site=site).exists(),
             "tracked": not Keyword.objects.filter(site=site).exists()}
    auto = not ContentGroup.objects.filter(site=site).exists()
    return [{"id": k, "label": label, "ready": not empty.get(k), "auto": k == "groups" and auto}
            for k, label in SECTIONS]


def allowed(options, section):
    return section in ALWAYS or PART.get(section, section) in options.show


def _may_filter(options, raw):
    return NEEDS.get(raw.split(":", 1)[0]) in options.show


def guard(query, link):
    # the saved view always wins
    base, options = split(link.params)
    q = query.copy()
    for keys in DATES:
        if options.fixed or keys[0] not in q:
            for k in keys:
                q.pop(k, None)
                if k in base:
                    q[k] = base[k]
    q.pop("type", None)
    if "type" in base:
        q["type"] = base["type"]
    if "g" not in q and "g" in base:
        q["g"] = base["g"]
    kept = base.getlist("f")
    q.setlist("f", kept + [f for f in q.getlist("f") if f not in kept and _may_filter(options, f)])
    return q


def scrub(data, section, link):
    view, options = split(link.params)
    if section == "meta":
        return _scrub_meta(data, view, options)
    if section == "markers":
        return {"ok": True, "range": data["range"], "updates": data["updates"],
                "notes": [{k: n[k] for k in ("id", "date", "end_date", "title", "description")} for n in data["notes"]]
                if options.notes else []}
    for row in data.get("rows") or []:
        for k in ("priority", "tracked", "group", "volume", "id", "old"):
            row.pop(k, None)
        if not _may_filter(options, row.get("filter") or ""):
            row.pop("filter", None)
    return data


def _scrub_meta(data, view, options):
    kept = len(view.getlist("f"))
    data["only"], data["chips"] = [c["label"] for c in data["chips"][:kept]], data["chips"][kept:]
    data["state"]["f"] = data["state"]["f"][kept:]
    data["query"], data["saved_filters"], data["warnings"] = "", [], []
    data["site"] = {"domain": data["site"]["domain"], "name": data["site"]["name"], "gsc": data["site"]["gsc"]}
    data["search_types"] = [t for t in data["search_types"] if t["id"] == data["state"]["type"]]
    for key in ("clusters", "groups"):
        data[key] = [{"id": x["id"], "name": x["name"]} for x in data[key]] if key in options.show else []
    for key in ("countries", "devices"):
        data[key] = data[key] if key in options.show else []
    data["brand_configured"] = data["brand_configured"] and "branded" in options.show
    return data
