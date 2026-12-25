from collections import Counter
from datetime import timedelta

from django.utils import timezone

from competitors.models import Competitor
from tracker.models import Keyword

from . import asks, places, providers, saved, shapes, site
from .models import DataResult, LivePosition
from .questions import is_question

# what each tab asks a tool
SHOWS = {"ideas": "ideas", "questions": "ideas", "site": "site_keywords", "gap": "compare"}
OWN = 300
RECENT, ABOVE = 8, 12


def _words(text):
    return text.lower().split()


def own_rows(found, show, text, language, tracked):
    want, rows = _words(text), []
    for q, m in found.items():
        if want and not all(w in q for w in want) or show == "questions" and not is_question(q, language):
            continue
        rows.append({"keyword": q, "ours": m, "tracked": q in tracked})
    rows.sort(key=lambda r: (-r["ours"]["impressions"], r["keyword"]))
    return {"total": len(rows), "rows": rows[:OWN]}


def question(show, asked):
    # what makes two answers the same
    out = {"country": asked["country"], "language": asked["language"]}
    if show in ("ideas", "questions"):
        return {**out, "keyword": asked["keyword"], "kind": show}
    if show == "gap":
        return {**out, "rival": asked["rival"], "domain": asked["domain"]}
    return {**out, "domain": asked["domain"]}


def recent(where):
    shows = {"ideas": lambda a: "questions" if a["kind"] == "questions" else "ideas", "site_keywords": lambda a: "site",
             "compare": lambda a: "gap"}
    rows = DataResult.objects.filter(site=where, job__in=shows).order_by("-got").values("job", "ask", "got", "tool")
    out, names = [], {slug: cls.name for slug, cls in providers.tools().items()}
    for r in rows[:40]:
        a = r["ask"]
        out.append({"show": shows[r["job"]](a), "q": a.get("keyword") or a.get("rival") or a["domain"],
                    "country": a["country"], "language": a["language"], "got": r["got"].isoformat(),
                    "tool": names.get(r["tool"], r["tool"])})
    seen = {}
    for r in out:
        seen.setdefault((r["show"], r["q"], r["country"], r["language"]), r)
    return list(seen.values())[:RECENT]


# who sits above us, from saved checks
def above(where, setting):
    rows = LivePosition.objects.filter(site=where, country=setting.country, language=setting.language, device=setting.device,
                                       got__gt=timezone.now() - timedelta(days=60)).order_by("-got", "-pk")
    seen, sites = set(), Counter()
    for r in rows.only("text", "position", "results")[:5000]:
        if r.text in seen:
            continue
        seen.add(r.text)
        higher = {x["domain"].removeprefix("www.") for x in r.results if r.position is None or x["position"] < r.position}
        sites.update(d for d in higher if d and not shapes.ours(d, where.domain))
    return {"of": len(seen), "sites": [[d, n] for d, n in sites.most_common(ABOVE)]}


def board(user, where, setting, data):
    show = asks.pick(data.get("show"), SHOWS, "Pick a tab.", "ideas")
    text = " ".join((data.get("q") or "").split())
    place = asks.where(data, setting)
    job = SHOWS[show]
    state = site.state(user, where, job, "ideas", "site_keywords", "compare")
    tracked = set(Keyword.objects.filter(site=where).values_list("text", flat=True))
    found = site.searches(where)
    result = None
    if text or show == "site":
        given = {"kind": show} if job == "ideas" else {}
        field = {"ideas": "keyword", "questions": "keyword", "site": "domain", "gap": "rival"}[show]
        asked = asks.read(where, job, {**place, **given, field: text}, setting)
        key = state["tools"][job]
        row = saved.find(where, job, question(show, asked), key and key["slug"])
        text = asked.get(field) or text
        if row:
            cls = providers.tools().get(row.tool)
            result = {**row.data, "got": row.got.isoformat(), "limit": row.ask["limit"], "tool": cls.name if cls else row.tool,
                      "engine": cls.engine if cls else "", "days": cls.days.get(job) if cls else None}
            for r in result["rows"]:
                r["ours_now"], r["tracked"] = found.get(r["keyword"].lower()), r["keyword"].lower() in tracked
    mine = show != "gap" and not (show == "site" and text and text != where.domain)
    own = own_rows(found, show, "" if show == "site" else text, place["language"], tracked) if mine else None
    rivals = Competitor.objects.filter(site=where, is_own_site=False).order_by("name").values_list("domain", flat=True)
    return {"show": show, "q": text, **place, "country_name": places.ALL[place["country"]].name, "keys": state, "result": result,
            "own": own, "recent": recent(where), "rivals": list(rivals),
            "above": above(where, setting) if show in ("site", "gap") else None}
