from collections import defaultdict
from datetime import timedelta

from django.db.models import Sum
from django.utils import timezone

from tracker import profiles
from tracker.access import is_admin, owner_of
from tracker.api.common import BadInput
from tracker.models import GscCountryDay, Keyword

from . import asks, jobs, keys, money, places, providers, saved, shapes
from .models import KeywordNumbers, LivePosition, LiveSetting
from .providers.base import ToolError

GAPS = {LiveSetting.DAILY: timedelta(days=1), LiveSetting.WEEKLY: timedelta(days=7)}
RUNS = {LiveSetting.HAND: 0, LiveSetting.WEEKLY: 365 / 12 / 7, LiveSetting.DAILY: 365 / 12}
SHOWN = 60


def guess(site):
    # where most of its searches are
    since = timezone.localdate() - timedelta(days=90)
    top = (GscCountryDay.objects.filter(site=site, date__gte=since).values("country").annotate(n=Sum("impressions"))
           .order_by("-n").first())
    return (places.BY_ALPHA3.get(top["country"]) if top else None) or places.for_domain(site.domain) or places.ALL["US"]


def setting(site):
    row = LiveSetting.objects.filter(site=site).first()
    if row is None:
        place = guess(site)
        row = LiveSetting(site=site, country=place.code, language=place.language)
    return row


# checked, not saved
def changed(user, site, data):
    row = setting(site)
    where = asks.where(data, row)
    row.country, row.language = where["country"], where["language"]
    row.device = asks.pick(data.get("device"), row.DEVICES, "Pick computer or phone.", row.device)
    row.depth = asks.pick(data.get("depth"), row.DEPTHS, "Pick how many results.", row.depth)
    every = asks.pick(data.get("every"), row.EVERY, "Pick how often.", row.every)
    if every != row.every or row.pk is None:
        row.every, row.by = every, user
        row.next_run = timezone.now() + timedelta(minutes=5) if every in GAPS else None
        # a check from today counts
        if row.next_run and row.last_run:
            row.next_run = max(row.next_run, row.last_run + GAPS[every])
    row.error = ""
    return row


def change(user, site, data):
    row = changed(user, site, data)
    row.save()
    return row


def per_month(site, owner, row=None):
    # what each choice would use
    row = row or setting(site)
    key = keys.chosen(owner, "positions") if owner else None
    if key is None:
        return None
    cls = providers.offered()[key.tool]
    words = [t for t in Keyword.objects.filter(site=site).values_list("text", flat=True) if asks.askable(t)]
    asked = {"domain": site.domain, "country": row.country, "language": row.language, "device": row.device,
             "keywords": words}
    out = {}
    for depth in row.DEPTHS:
        once = money.plain(jobs.price(cls, "positions", asks.split(cls, "positions", {**asked, "depth": depth})))
        out[depth] = {"once": jobs.nice(cls, once),
                      **{e: jobs.nice(cls, once * n) for e, n in RUNS.items() if n}}
    return {"tool": cls.name, "note": cls.notes.get("positions", ""), "words": len(words), "uses": out}


def owner_for(row):
    owner = owner_of(row.site)
    return owner if owner else row.by if row.by and is_admin(row.by) else None


def due(now=None):
    now = now or timezone.now()
    return LiveSetting.objects.select_related("site", "by").filter(next_run__lte=now, site__active=True,
                                                                   site__trashed_at__isnull=True)


def _next(row, now):
    at = row.next_run
    while at <= now:
        at += GAPS[row.every]
    return at


def plan(row, now=None):
    now = now or timezone.now()
    at = _next(row, now)
    # claimed once, by one run
    if not LiveSetting.objects.filter(pk=row.pk, next_run=row.next_run).update(next_run=at):
        return None
    site, error, job = row.site, "", None
    try:
        if site.platform:
            raise BadInput(profiles.WEBSITES_ONLY)
        owner = owner_for(row)
        key = keys.need(owner, "positions")
        cls = providers.offered()[key.tool]
        asked = asks.read(site, "positions", {}, row)
        calls = jobs.missing(cls, owner, site, "positions", asked)
        if calls:
            job = jobs.create(key, cls, None, site, "positions", asked, calls, jobs.price(cls, "positions", calls),
                              planned=True)
    except (BadInput, ToolError) as e:
        error = str(e)
    LiveSetting.objects.filter(pk=row.pk).update(error=error[:300])
    return job


def after(job):
    if job is None or job.job != "positions":
        return
    values = {"error": job.error if job.planned or not job.error else ""}
    if job.done:
        values["last_run"] = timezone.now()
    LiveSetting.objects.filter(site_id=job.site_id).update(**values)


def _names(rows):
    known = providers.tools()
    return {r.tool: known[r.tool].name if r.tool in known else r.tool for r in rows}


def _engine(tool):
    cls = providers.tools().get(tool)
    return cls.engine if cls else ""


def _shown(site, row):
    since = timezone.now() - timedelta(days=400)
    return LivePosition.objects.filter(site=site, country=row.country, language=row.language, device=row.device,
                                       got__gt=since)


# whose terms let an AI agent read
def for_agents():
    return [slug for slug, cls in providers.tools().items() if cls.terms.ai]


# names of tools an agent cannot read
def kept_back(site, row):
    slugs = _shown(site, row).exclude(tool__in=for_agents()).order_by().values_list("tool", flat=True).distinct()
    known = providers.tools()
    return sorted(known[s].name if s in known else s for s in slugs)


# newest first, one row per day
def board(site, row, only=None):
    words = set(Keyword.objects.filter(site=site).values_list("text", flat=True))
    rows = _shown(site, row) if only is None else _shown(site, row).filter(tool__in=only)
    seen = defaultdict(dict)
    for r in rows.order_by("-got", "-pk").defer("results").iterator(chunk_size=2000):
        if r.text in words:
            seen[r.text].setdefault(r.day, r)
    tools, out = {}, {}
    for text, days in seen.items():
        every = list(days.values())
        now, before = every[0], every[1] if len(every) > 1 else None
        tools.update(_names([now]))
        out[text] = {"id": now.pk, "position": now.position, "url": now.url, "day": now.day.isoformat(), "live": now.live,
                     "depth": now.depth, "features": now.features, "tool": tools[now.tool],
                     "before": {"position": before.position, "day": before.day.isoformat(), "depth": before.depth}
                     if before else None,
                     "days": [[r.day.isoformat(), r.position] for r in every[:SHOWN]][::-1]}
    return out


def not_for_agents(name):
    return f"{name} does not allow its results to go to an AI agent. Read them in Rank by Data."


def one(site, pk, only=None):
    r = LivePosition.objects.filter(site=site, pk=pk).first()
    if r is None:
        raise BadInput("Not found.", code="not_found", status=404)
    if only is not None and r.tool not in only:
        raise BadInput(not_for_agents(_names([r])[r.tool]), code="tool_terms", status=403)
    return {"keyword": r.text, "day": r.day.isoformat(), "position": r.position, "url": r.url,
            "results": [{**x, "ours": shapes.ours(x["url"] or x["domain"], site.domain)} for x in r.results],
            "features": r.features, "tool": _names([r])[r.tool], "live": r.live, "country": r.country,
            "device": r.device, "depth": r.depth}


def numbers(site, owner, row):
    if owner is None:
        return {}
    words = list(Keyword.objects.filter(site=site).values_list("text", flat=True))
    key = keys.chosen(owner, "volume")
    best = {}
    rows = KeywordNumbers.objects.filter(site=site, country=row.country, language=row.language, text__in=words) \
        if len(words) < 900 else KeywordNumbers.objects.filter(site=site, country=row.country, language=row.language)
    for r in rows.order_by("got"):
        if r.expires and r.expires <= timezone.now():
            continue
        # the picked tool wins
        if r.text not in best or key and r.tool == key.tool or best[r.text].tool != (key and key.tool):
            best[r.text] = r
    known = _names(best.values())
    return {t: {"volume": r.volume, "difficulty": r.difficulty, "cpc": r.cpc, "trend": r.more.get("trend") or [],
                "history": r.more.get("history") or [], "intent": r.more.get("intent") or [], "tool": known[r.tool],
                "engine": _engine(r.tool), "got": r.got.date().isoformat()} for t, r in best.items()}


def tidy():
    # words no longer tracked
    old = timezone.now() - timedelta(days=90)
    gone = 0
    for site_id in LivePosition.objects.order_by().values_list("site", flat=True).distinct():
        words = Keyword.objects.filter(site=site_id).values("text")
        gone += LivePosition.objects.filter(site=site_id, got__lt=old).exclude(text__in=words).delete()[0]
    return gone + saved.purge()
