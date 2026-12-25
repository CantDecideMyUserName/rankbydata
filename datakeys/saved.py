import hashlib
import json
from datetime import timedelta

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from tracker.models import Keyword

from . import providers
from .models import DataResult, KeywordNumbers, LivePosition

TABLES = (DataResult, KeywordNumbers, LivePosition)
# asked again sooner: the saved answer
FRESH = {"positions": timedelta(hours=12), "volume": timedelta(days=30), "ideas": timedelta(days=30),
         "site_keywords": timedelta(days=7), "compare": timedelta(days=7), "backlinks": timedelta(days=7),
         "authority": timedelta(days=7)}
SAME = {"ideas": ("keyword", "kind", "country", "language", "limit"),
        "site_keywords": ("domain", "country", "language", "limit"),
        "compare": ("domain", "rival", "country", "language", "limit"),
        "backlinks": ("domain", "part", "limit"), "authority": ("domain",)}
# longest any table keeps rows
KEEP = {DataResult: 400, KeywordNumbers: 400, LivePosition: 800}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def question(job, ask):
    return {name: getattr(ask, name) for name in SAME[job]}


def expires(model, cls, now):
    days = [d for d in (KEEP[model], cls.terms.keep_days) if d]
    return now + timedelta(days=min(days))


def _alive(model, now):
    return model.objects.filter(Q(expires__isnull=True) | Q(expires__gt=now))


def _bring(row, site):
    # paid once, for all their sites
    if row.site_id != site.pk:
        row.pk, row.site, row._state.adding = None, site, True
        row.save(force_insert=True)
    return row


def answer(owner, site, tool, job, ask, fresh=True):
    now = timezone.now()
    rows = _alive(DataResult, now).filter(user=owner, tool=tool, job=job, ask_hash=digest(question(job, ask)))
    if fresh:
        rows = rows.filter(got__gt=now - FRESH[job])
    here = rows.filter(site=site).first()
    if here:
        return here
    row = rows.order_by("-got").first()
    if row is None:
        return None
    DataResult.objects.filter(site=site, tool=tool, job=job, ask_hash=row.ask_hash).delete()
    return _bring(row, site)


# newest answer to show, never paid
def find(site, job, want, tool=None, only=False):
    rows = [r for r in _alive(DataResult, timezone.now()).filter(site=site, job=job).defer("data").order_by("-got", "-pk")
            if all(r.ask.get(k) == v for k, v in want.items())]
    return next((r for r in rows if r.tool == tool), rows[0] if rows and not only else None)


def keep(site, owner, cls, job, ask, data):
    now, asked = timezone.now(), question(job, ask)
    return DataResult.objects.update_or_create(site=site, tool=cls.slug, job=job, ask_hash=digest(asked), defaults={
        "user": owner, "ask": asked, "data": data, "got": now, "expires": expires(DataResult, cls, now)})[0]


def numbers(owner, site, tool, ask, fresh=True):
    now = timezone.now()
    rows = _alive(KeywordNumbers, now).filter(user=owner, tool=tool, country=ask.country, language=ask.language)
    if fresh:
        rows = rows.filter(got__gt=now - FRESH["volume"])
    found = {}
    words = list(ask.keywords)
    for i in range(0, len(words), 500):
        for row in rows.filter(text__in=words[i:i + 500]).order_by("got"):
            # this site's own row wins
            if row.text not in found or row.site_id == site.pk:
                found[row.text] = row
    out = {}
    for text, row in found.items():
        if row.site_id != site.pk:
            KeywordNumbers.objects.filter(site=site, tool=tool, country=ask.country, language=ask.language,
                                          text=text).delete()
            fill(site, providers.tools().get(tool), text, row.volume)
        out[text] = _bring(row, site)
    return out


def fill(site, cls, text, volume, before=None):
    # typed numbers stay, some terms forbid
    if cls is None or not cls.terms.ai or volume is None or volume > 2 ** 31 - 1:
        return
    Keyword.objects.filter(site=site, text=text).filter(Q(volume__isnull=True) | Q(volume=before)).update(volume=volume)


def keep_numbers(site, owner, cls, ask, data):
    now, asked = timezone.now(), {w.lower(): w for w in ask.keywords}
    rows = {r["keyword"].lower(): r for r in data if r["keyword"].lower() in asked}
    for low, word in asked.items():
        # no row: the tool has no numbers
        r = rows.get(low) or {}
        same = {"site": site, "tool": cls.slug, "country": ask.country, "language": ask.language, "text": word}
        old = KeywordNumbers.objects.filter(**same).first()
        more = {k: r[k] for k in ("history", "trend", "intent", "competition", "features") if r.get(k)}
        KeywordNumbers.objects.update_or_create(**same, defaults={
            "user": owner, "volume": r.get("volume"), "difficulty": r.get("difficulty"), "cpc": r.get("cpc"),
            "more": more, "got": now, "expires": expires(KeywordNumbers, cls, now)})
        fill(site, cls, word, r.get("volume"), old and old.volume)
    return len(rows)


def recent(owner, site, tool, ask):
    # checked a moment ago, same settings
    since = timezone.now() - FRESH["positions"]
    rows = LivePosition.objects.filter(site=site, user=owner, tool=tool, country=ask.country, language=ask.language,
                                       device=ask.device, depth__gte=ask.depth, got__gt=since)
    return set(rows.values_list("text", flat=True))


def keep_positions(site, owner, cls, ask, data):
    now, asked = timezone.now(), {w.lower(): w for w in ask.keywords}
    rows = [LivePosition(site=site, user=owner, tool=cls.slug, text=asked[r["keyword"].lower()], country=ask.country,
                         language=ask.language, device=ask.device, day=r["checked"] or now.date().isoformat(),
                         depth=min(r["depth"] or ask.depth, 1000), position=r["position"], url=r["url"], live=r["live"],
                         results=r["results"], features=r["features"], got=now, expires=expires(LivePosition, cls, now))
            for r in data if r["keyword"].lower() in asked]
    LivePosition.objects.bulk_create(rows)
    return len(rows)


def _unfill(rows):
    # numbers we wrote go too
    ours = rows.filter(site=OuterRef("site"), text=OuterRef("text"), volume=OuterRef("volume"))
    Keyword.objects.filter(Exists(ours)).update(volume=None)


def forget(**where):
    _unfill(KeywordNumbers.objects.filter(**where))
    return sum(t.objects.filter(**where).delete()[0] for t in TABLES)


def purge():
    return forget(expires__lte=timezone.now())
