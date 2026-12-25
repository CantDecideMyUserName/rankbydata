from django.db import IntegrityError, transaction
from django.db.models import Count

from . import metrics
from .analytics.opps import keywords
from .api.common import BadInput
from .models import DismissedSuggestion, GscSiteDay, Keyword, KeywordGroup
from .sitechoice import save_choice

SOURCES = ("google", "bing")


def not_found(what):
    return BadInput(f"{what} not found.", code="not_found", status=404)


def find_group(site, pk):
    if not str(pk or 0).isdigit():
        return None
    return KeywordGroup.objects.filter(site=site, pk=pk or 0).first()


def resolve_group(site, group_id):
    if group_id in (None, "", 0, "0"):
        return None
    group = find_group(site, group_id)
    if group is None:
        raise not_found("Keyword group")
    return group


def clean_ids(ids):
    return [i for i in (str(x) for x in ids or []) if i.isdigit()]


def keyword_rows(site, group_filter=""):
    kws = Keyword.objects.filter(site=site).select_related("group")
    if group_filter == "none":
        kws = kws.filter(group__isnull=True)
    elif group_filter:
        kws = kws.filter(group__pk=group_filter) if str(group_filter).isdigit() else kws.none()
    return kws


def group_rows(site):
    return KeywordGroup.objects.filter(site=site).annotate(n=Count("keywords"))


def add_keywords(site, text, group=None):
    added = 0
    for line in text.splitlines():
        line = " ".join(line.lower().split())
        if not line:
            continue
        kw, created = Keyword.objects.get_or_create(site=site, text=line, defaults={"group": group})
        if not created and group:
            kw.group = group
            kw.save()
        added += created
    return added


def move_keywords(site, ids, group=None):
    return Keyword.objects.filter(site=site, pk__in=clean_ids(ids)).update(group=group)


def delete_keywords(site, ids):
    return Keyword.objects.filter(site=site, pk__in=clean_ids(ids)).delete()[0]


def set_volume(site, pk, raw):
    kw = Keyword.objects.filter(site=site, pk=pk if str(pk).isdigit() else 0).first()
    if kw is None:
        raise not_found("Keyword")
    v = str(raw if raw is not None else "").replace(",", "").strip()
    kw.volume = int(v) if v.isdigit() else None
    kw.save()
    return kw


def add_group(site, name, priority=False):
    name = (name or "").strip()[:80]
    if not name:
        raise BadInput("Give the group a name.")
    try:
        with transaction.atomic():
            return KeywordGroup.objects.create(site=site, name=name, priority=bool(priority))
    except IntegrityError:
        raise BadInput(f"A group called {name} already exists.") from None


def update_group(site, pk, name=None, priority=None):
    group = find_group(site, pk)
    if group is None:
        raise not_found("Keyword group")
    if name is not None:
        name = name.strip()[:80]
        if not name:
            raise BadInput("Give the group a name.")
        group.name = name
    if priority is not None:
        group.priority = bool(priority)
    try:
        with transaction.atomic():
            group.save()
    except IntegrityError:
        raise BadInput(f"A group called {name} already exists.") from None
    return group


def delete_group(site, pk):
    group = find_group(site, pk)
    if group is None:
        raise not_found("Keyword group")
    group.delete()


def suggestions(site, limit=100):
    return [(q, metrics.Stat(c, i, pos * i)) for q, c, i, pos in keywords.for_site(site, limit)]


def _clean_queries(queries):
    out = [" ".join((q or "").lower().split())[:300] for q in queries]
    return list(dict.fromkeys(q for q in out if q))


def accept_suggestions(site, queries, group=None):
    queries = _clean_queries(queries)
    for q in queries:
        Keyword.objects.get_or_create(site=site, text=q, defaults={"group": group})
    return len(queries)


def dismiss_suggestions(site, queries):
    queries = _clean_queries(queries)
    for q in queries:
        DismissedSuggestion.objects.get_or_create(site=site, query=q)
    return len(queries)


def keyword_detail(site, source, query):
    query = " ".join((query or "").lower().split())
    hist = metrics.keyword_history(site, source, query) if query else None
    weeks = []
    if hist:
        def pos(s):
            return s.position if s else None

        hist["pos_cur"] = [pos(s) for s in hist["cur"]]
        hist["pos_prev"] = [pos(s) for s in hist["prev"]]
        hist["clicks_cur"] = [s.clicks if s else None for s in hist["cur"]]
        hist["clicks_prev"] = [s.clicks if s else None for s in hist["prev"]]
        for i, d in enumerate(hist["labels"]):
            weeks.append((d, hist["cur"][i], hist["prev"][i]))
        weeks.reverse()
    keyword = Keyword.objects.filter(site=site, text=query).select_related("group").first()
    return {"query": query, "hist": hist, "weeks": weeks, "keyword": keyword}


def choose_sites(user, shown_ids):
    from .access import sites_for

    sites = list(sites_for(user).filter(active=True).order_by("domain"))
    valid = {s.pk for s in sites}
    shown = {int(x) for x in shown_ids if str(x).isdigit() and int(x) in valid}
    save_choice(user, shown)
    return len(shown), len(sites)


def sites_with_data(sites):
    return set(GscSiteDay.objects.filter(site__in=sites).values_list("site_id", flat=True).distinct())
