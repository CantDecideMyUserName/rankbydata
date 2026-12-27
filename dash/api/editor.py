import hashlib

from django.db import transaction
from django.db.models import F, Max
from django.http import JsonResponse, StreamingHttpResponse
from django.urls import path
from django.utils import timezone

from ask import keys, limits
from competitors.fetch import normalize_url
from competitors.models import Change
from editor import ai, clean, compare, formats, hints, source
from editor.models import Draft, Version
from moved.join import moves_of
from tracker.access import can_edit, is_admin, name_for
from tracker.api.common import BadInput, api, body, cached, get_site

PER, DRAFTS, VERSIONS = 25, 500, 100
FIELDS = {"title": 300, "description": 600}


def _iso(value):
    return timezone.localtime(value).isoformat() if value else None


def _site(request, domain, write=False):
    site = get_site(request.user, domain)
    if write and not can_edit(request.user, site):
        raise BadInput("You can look at this site, but not change it.", code="read_only", status=403)
    return site


def _gone(what):
    return BadInput(f"{what} not found.", code="not_found", status=404)


def _draft(site, pk):
    draft = Draft.objects.filter(site=site, pk=pk).first()
    if draft is None:
        raise _gone("Draft")
    return draft


def _content(row):
    return {"title": row.title, "description": row.description, "html": row.html}


def _change(site, draft):
    if not draft.page:
        return None
    row = (Change.objects.filter(competitor__site=site, competitor__is_own_site=True, page__url=draft.page,
                                 kind__in=(Change.UPDATED, Change.NEW_PAGE), detected_at__gt=draft.created)
           .order_by("-detected_at").first())
    return row and {"id": row.pk, "at": _iso(row.detected_at)}


def _row(user, draft):
    return {"id": draft.pk, "page": draft.page, "query": draft.query, "title": draft.title, "rev": draft.rev,
            "updated": _iso(draft.updated), "created": _iso(draft.created), "by": name_for(user, draft.by)}


def _full(user, site, draft):
    last = draft.versions.first()
    return {**_row(user, draft), "description": draft.description, "html": draft.html, "change": _change(site, draft),
            "version": last.number if last else 0, "saved": bool(last and _content(last) == _content(draft))}


def _fields(data):
    out = {}
    for name, most in FIELDS.items():
        if name not in data:
            continue
        value = data[name] if isinstance(data[name], str) else ""
        value = " ".join(value.split())
        if len(value) > most:
            raise BadInput(f"Keep the {name} under {most} characters.", code="too_long")
        out[name] = value
    if "html" in data:
        if not isinstance(data["html"], str) or len(data["html"]) > clean.MAX_CHARS:
            raise BadInput("This text is too long.", code="too_long")
        out["html"] = clean.clean(data["html"])
    return out


def _page(site, value):
    url = normalize_url(value) if isinstance(value, str) else None
    live = url and source.live(site, url)
    if not live:
        raise _gone("Page")
    return live


def _query(value):
    value = " ".join(value.split()) if isinstance(value, str) else ""
    if not value:
        raise BadInput("Type what the page is for.")
    if len(value) > 300:
        raise BadInput("Keep it under 300 characters.", code="too_long")
    return value


def _data(site, url, query, live=None):
    own, dates = source.own_site(site), hints.span(site)
    run = own and own.runs.filter(finished__isnull=False).order_by("-started").values_list("pk", flat=True).first()
    said = hashlib.sha256(f"{url}\n{query.casefold()}".encode()).hexdigest()[:32]
    live = live or (source.live(site, url) if url else None) or {}
    return cached(f"editor:{site.pk}:{dates and dates[1]}:{run}:{moves_of(site).version}:{said}", lambda: hints.build(
        site, own, url, query, live.get("title", ""), live.get("h1", "")))


def _state(site, draft, data=None):
    data = data or _data(site, draft.page, draft.query)
    return hints.state(data, draft.page, draft.title, draft.description, draft.html)


@api(("GET",))
def start(request, domain):
    site = _site(request, domain)
    own, dates = source.own_site(site), hints.span(site)
    rows, q = [], " ".join((request.GET.get("q") or "").split()).casefold()[:200]
    if own:
        run = own.runs.filter(finished__isnull=False).order_by("-started").values_list("pk", flat=True).first()
        rows = cached(f"editor:pages:{site.pk}:{dates and dates[1]}:{run}:{moves_of(site).version}", lambda: hints.worth(
            site, own, dates or (timezone.localdate(), timezone.localdate())))
    total = len(rows)
    rows = [r for r in rows if q in r["page"].casefold() or q in r["title"].casefold()] if q else rows
    last = max(1, -(-len(rows) // PER))
    try:
        page = min(max(1, int(request.GET.get("p") or 1)), last)
    except ValueError:
        page = 1
    drafts = [{**_row(request.user, d), "words": clean.words(d.html), "versions": n, "change": _change(site, d)}
              for d in Draft.objects.filter(site=site)[:50]
              for n in [d.versions.count()]]
    return JsonResponse({"ok": True, "can_edit": can_edit(request.user, site), "watched": own is not None,
                         "read": total, "drafts": drafts, "rows": rows[(page - 1) * PER:page * PER], "total": len(rows),
                         "page": page, "pages": last, "start": dates and dates[0], "end": dates and dates[1]})


# draft, live page or query
def _opened(request, site):
    if request.GET.get("draft"):
        if not request.GET["draft"].isdecimal():
            raise _gone("Draft")
        draft = _draft(site, int(request.GET["draft"]))
        return draft, source.live(site, draft.page) if draft.page else None
    if request.GET.get("page"):
        live = _page(site, request.GET["page"])
        return Draft(site=site, page=live["url"], title=live["title"], description=live["description"],
                     html=live["html"]), live
    return Draft(site=site, query=_query(request.GET.get("query"))), None


@api(("GET",))
def opened(request, domain):
    site = _site(request, domain)
    draft, live = _opened(request, site)
    old = Draft.objects.filter(site=site, page=draft.page).first() if draft.page and not draft.pk else None
    return JsonResponse({
        "ok": True, "can_edit": can_edit(request.user, site),
        "draft": _full(request.user, site, draft) if draft.pk else {
            "id": None, "page": draft.page, "query": draft.query, "rev": 0, "version": 0, "saved": False, "change": None,
            **_content(draft)},
        "live": live and {k: live[k] for k in ("url", "title", "description", "html", "moved")} | {
            "read": _iso(live["read"])},
        "other": old and old.pk})


@api(("GET",))
def data(request, domain):
    site = _site(request, domain)
    draft, live = _opened(request, site)
    found = _data(site, draft.page, draft.query, live)
    return JsonResponse({
        "ok": True, **{k: v for k, v in found.items() if k != "phrases"}, "state": _state(site, draft, found),
        "live": None if not live or live["moved"] else hints.state(
            found, live["url"], live["title"], live["description"], live["html"])})


@api(("POST",))
def create(request, domain):
    site = _site(request, domain, write=True)
    asked = body(request)
    if Draft.objects.filter(site=site).count() >= DRAFTS:
        raise BadInput(f"There are {DRAFTS} drafts already. Delete some first.", code="too_many", status=409)
    if asked.get("page"):
        live = _page(site, asked["page"])
        draft = Draft(site=site, by=request.user, page=live["url"], title=live["title"][:300],
                      description=live["description"][:600], html=live["html"])
    else:
        draft = Draft(site=site, by=request.user, query=_query(asked.get("query")))
    for name, value in _fields(asked).items():
        setattr(draft, name, value)
    draft.save()
    return JsonResponse({"ok": True, "draft": _full(request.user, site, draft), "state": _state(site, draft)}, status=201)


@api(("GET", "PATCH", "DELETE"))
def one(request, domain, pk):
    site = _site(request, domain, write=request.method != "GET")
    draft = _draft(site, pk)
    if request.method == "DELETE":
        draft.delete()
        return JsonResponse({"ok": True})
    if request.method == "PATCH":
        asked = body(request)
        values = _fields(asked)
        if asked.get("page") and not draft.page:
            values["page"] = _page(site, asked["page"])["url"]
        # somebody else may have saved
        done = Draft.objects.filter(pk=draft.pk, rev=asked.get("rev") if isinstance(asked.get("rev"), int) else 0).update(
            **values, rev=F("rev") + 1, updated=timezone.now())
        if not done:
            raise BadInput("This draft was changed in another window. Open it again to go on.", code="changed", status=409)
        draft.refresh_from_db()
    return JsonResponse({"ok": True, "draft": _full(request.user, site, draft), "state": _state(site, draft)})


def _keep(user, draft):
    with transaction.atomic():
        # one number for each version
        Draft.objects.select_for_update().get(pk=draft.pk)
        last = draft.versions.first()
        if last and _content(last) == _content(draft):
            return last
        number = (draft.versions.aggregate(m=Max("number"))["m"] or 0) + 1
        row = Version.objects.create(site_id=draft.site_id, draft=draft, number=number, by=user, **_content(draft))
        old = list(draft.versions.values_list("pk", flat=True)[VERSIONS:])
        Version.objects.filter(pk__in=old).delete()
    return row


@api(("GET", "POST"))
def versions(request, domain, pk):
    site = _site(request, domain, write=request.method != "GET")
    draft = _draft(site, pk)
    if request.method == "POST":
        if not clean.text(draft.html) and not draft.title:
            raise BadInput("There is nothing to save yet.")
        _keep(request.user, draft)
    rows = [{"number": v.number, "title": v.title, "created": _iso(v.created), "by": name_for(request.user, v.by),
             "words": clean.words(v.html)} for v in draft.versions.all()]
    return JsonResponse({"ok": True, "versions": rows, "draft": _full(request.user, site, draft)})


def _side(site, draft, name):
    if name == "draft":
        return _content(draft)
    if name == "live":
        live = source.live(site, draft.page) if draft.page else None
        if not live:
            raise _gone("Live page")
        return live
    row = draft.versions.filter(number=int(name)).first() if str(name).isdecimal() and len(str(name)) < 7 else None
    if row is None:
        raise _gone("Version")
    return _content(row)


@api(("POST",))
def restore(request, domain, pk):
    site = _site(request, domain, write=True)
    draft = _draft(site, pk)
    values = _side(site, draft, body(request).get("version"))
    # keep the current text too
    if clean.text(draft.html):
        _keep(request.user, draft)
    Draft.objects.filter(pk=draft.pk).update(
        title=values["title"][:300], description=values["description"][:600], html=values["html"], rev=F("rev") + 1,
        updated=timezone.now())
    draft.refresh_from_db()
    return JsonResponse({"ok": True, "draft": _full(request.user, site, draft), "state": _state(site, draft)})


@api(("GET",))
def sides(request, domain, pk):
    site = _site(request, domain)
    draft = _draft(site, pk)
    a = _side(site, draft, request.GET.get("a") or ("live" if draft.page else "draft"))
    b = _side(site, draft, request.GET.get("b") or "draft")
    return JsonResponse({"ok": True, "title": compare.pair(a["title"], b["title"]),
                         "description": compare.pair(a["description"], b["description"]),
                         "rows": compare.rows(a["html"], b["html"])})


@api(("GET",))
def export(request, domain, pk):
    site = _site(request, domain)
    draft = _draft(site, pk)
    kind = request.GET.get("kind")
    if kind not in formats.KINDS:
        raise BadInput("Pick Markdown, HTML or Word.")
    row = _side(site, draft, request.GET.get("v") or "draft")
    make, mime = formats.KINDS[kind]
    return JsonResponse({"ok": True, "text": make(row["title"], row["description"], row["html"]), "type": mime,
                         "html": row["html"]})


# pasted text goes through here
@api(("POST",))
def tidy(request, domain):
    _site(request, domain, write=True)
    return JsonResponse({"ok": True, "html": _fields({"html": body(request).get("html")})["html"]})


@api(("POST",))
def suggest(request, domain):
    site = _site(request, domain, write=True)
    asked = body(request)
    ask = ai.read(asked)
    url = asked.get("page")
    url = _page(site, url)["url"] if url else ""
    key = keys.choose(request.user, site, counted=True)
    limits.rate(request.user, "ask", limits.ASKS,
                "You have asked a lot of questions. Wait a few minutes, then ask again.")
    holder = keys.holder(request.user, site)
    limits.team_rate(request.user, holder)
    queries = _data(site, url, ask["query"])
    provider = keys.connect(key)
    try:
        slot = limits.take_slot(request.user, counted=key is None and not is_admin(request.user), holder=holder)
    except BadInput:
        provider.close()
        raise
    rows = sorted(queries["queries"] + queries["questions"], key=lambda r: -r["impressions"])
    out = StreamingHttpResponse(ai.Suggest(request, site, key, provider, slot, ask, rows),
                                content_type="application/x-ndjson")
    out["Cache-Control"] = "no-store"
    # nginx would hold it back
    out["X-Accel-Buffering"] = "no"
    return out


S = "s/<str:domain>/editor/"
D = f"{S}drafts/<int:pk>/"
urlpatterns = [
    path(S, start, name="editor"),
    path(f"{S}open/", opened, name="editor_open"),
    path(f"{S}data/", data, name="editor_data"),
    path(f"{S}tidy/", tidy, name="editor_tidy"),
    path(f"{S}suggest/", suggest, name="editor_suggest"),
    path(f"{S}drafts/", create, name="editor_create"),
    path(D, one, name="editor_draft"),
    path(f"{D}versions/", versions, name="editor_versions"),
    path(f"{D}restore/", restore, name="editor_restore"),
    path(f"{D}compare/", sides, name="editor_compare"),
    path(f"{D}export/", export, name="editor_export"),
]
