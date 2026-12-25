from datetime import date

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone

from tracker import registry
from tracker.analytics import impact as im
from tracker.analytics import tracking as tr
from tracker.analytics.dates import add_months
from tracker.models import GoogleUpdate, Note

from . import engine
from .common import BadInput, api, body, get_site, state_errors
from .views import number

UPDATE_KINDS = ("all",) + tuple(k for k, _ in GoogleUpdate.KINDS)


def _errors():
    return state_errors(engine.load("google"))


def _day(qd, key):
    raw = (qd.get(key) or "").strip()
    if not raw:
        return None
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        raise BadInput("Pick dates like 2026-11-23.")
    return max(d, tr.MIN_DATE)


def _clean(site, data, partial=False, index=None):
    try:
        return tr.validate_note(site, data, partial=partial)
    except ValueError as e:
        raise BadInput(str(e), extra={"index": index} if index is not None else None)


def _note(site, pk):
    note = Note.objects.filter(site=site, pk=pk).select_related("content_group", "author").first()
    if note is None:
        raise BadInput("Note not found.", code="not_found", status=404)
    return note


def _current(note):
    return {"date": note.date, "end_date": note.end_date, "scope": note.scope, "pages": note.page_list(),
            "group": note.content_group_id}


@api(("GET",))
def meta(request, domain):
    site = get_site(request.user, domain)
    state = tr.parse_tracking(request.GET, site)
    return JsonResponse({"ok": True, **tr.tracking_meta(site, state, request.user)})


@api(("GET",))
def timeline(request, domain):
    site = get_site(request.user, domain)
    state = tr.parse_tracking(request.GET, site)
    page = number(request.GET, "page", 1, 1, 100000)
    per = number(request.GET, "per", 50, 1, 200)
    with _errors():
        out = tr.timeline(site, state, request.user, page=page, per=per)
    return JsonResponse({"ok": True, **out})


def _window_json(site):
    return {"ok": True, "window_days": site.tracking_window, "windows": list(tr.WINDOWS)}


@api(("GET", "PUT"))
def settings_view(request, domain):
    site = get_site(request.user, domain)
    if request.method == "PUT":
        value = body(request).get("window_days")
        ok = isinstance(value, (int, str)) and not isinstance(value, bool)
        if not ok or str(value).strip() not in map(str, tr.WINDOWS):
            raise BadInput(tr.WINDOW_ERROR)
        site.tracking_window = int(value)
        site.save(update_fields=["tracking_window"])
    return JsonResponse(_window_json(site))


@api(("GET", "POST"))
def notes(request, domain):
    site = get_site(request.user, domain)
    if request.method == "POST":
        cleaned = _clean(site, body(request))
        note = Note.objects.create(site=site, author=request.user, **cleaned)
        return JsonResponse({"ok": True, "item": tr.note_json(note, request.user)}, status=201)
    qs = Note.objects.filter(site=site).select_related("content_group", "author")
    start, end = _day(request.GET, "start"), _day(request.GET, "end")
    if start and end and end < start:
        start, end = end, start
    if end:
        qs = qs.filter(date__lte=end)
    if start:
        qs = qs.filter(date__gte=start) | qs.filter(end_date__gte=start)
    q = " ".join((request.GET.get("q") or "").split()).lower()
    items = [n for n in qs.order_by("-date", "-id")
             if not q or q in " ".join([n.title, n.description, n.pages]).lower()]
    return JsonResponse({"ok": True, "items": [tr.note_json(n, request.user) for n in items]})


@api(("POST",))
def notes_batch(request, domain):
    site = get_site(request.user, domain)
    items = body(request).get("items")
    if not isinstance(items, list) or not items:
        raise BadInput("Add at least one note.")
    if len(items) > tr.MAX_BATCH:
        raise BadInput(f"Add {tr.MAX_BATCH} notes or fewer.")
    cleaned = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise BadInput("Each note must be an object.", extra={"index": i})
        cleaned.append(_clean(site, item, index=i))
    with transaction.atomic():
        made = [Note.objects.create(site=site, author=request.user, **c) for c in cleaned]
    return JsonResponse({"ok": True, "items": [tr.note_json(n, request.user) for n in made]}, status=201)


@api(("GET", "PATCH", "DELETE"))
def note(request, domain, pk):
    site = get_site(request.user, domain)
    obj = _note(site, pk)
    if request.method == "DELETE":
        obj.delete()
        return JsonResponse({"ok": True})
    if request.method == "PATCH":
        data = dict(body(request))
        cur = _current(obj)
        if "date" in data or "end_date" in data:
            data.setdefault("date", cur["date"])
            data.setdefault("end_date", cur["end_date"])
        if {"scope", "pages", "group"} & set(data):
            for k in ("scope", "pages", "group"):
                data.setdefault(k, cur[k])
        im.save_note(obj, _clean(site, data, partial=True))
        obj = _note(site, pk)
    return JsonResponse({"ok": True, "item": tr.note_json(obj, request.user)})


@api(("GET",))
def note_test(request, domain, pk):
    site = get_site(request.user, domain)
    obj = _note(site, pk)
    state = tr.parse_tracking(request.GET, site)
    test = tr.seo_test(site, tr.note_scope(obj), obj.date, obj.end_date, tr.window_of(state, site), state.source,
                       state.metric, user=request.user)
    return JsonResponse({"ok": True, "item": tr.note_json(obj, request.user), "test": test})


@api(("GET",))
def markers(request, domain):
    site = get_site(request.user, domain)
    source = request.GET.get("source") or "google"
    if source not in registry.SOURCES:
        raise BadInput(f"Unknown source: {source}.")
    eng = engine.load(source)
    with state_errors(eng):
        state = eng.state.parse_state(request.GET)
        ctx = eng.context.build_context(site, state, user=request.user)
        out = tr.markers(site, source, ctx)
    return JsonResponse({"ok": True, **out})


def _source(request):
    source = request.GET.get("src") or "google"
    if source not in registry.SOURCES:
        raise BadInput(f"Unknown source: {source}.")
    return source


@api(("GET",))
def impact(request, domain):
    site = get_site(request.user, domain)
    source = _source(request)
    sent = [(k, request.GET[k]) for k in ("change", "note") if request.GET.get(k)]
    if len(sent) != 1 or not sent[0][1].isascii() or not sent[0][1].isdigit() or len(sent[0][1]) > 18:
        raise BadInput("Send the number of one change or one note.")
    kind, pk = sent[0][0], int(sent[0][1])
    item = im.change_item(site, pk) if kind == "change" else im.note_item(site, pk)
    if item is None:
        raise BadInput(f"{kind.capitalize()} not found.", code="not_found", status=404)
    return JsonResponse({"ok": True, **im.impact(site, item, source, request.user)})


@api(("GET",))
def results(request, domain):
    site = get_site(request.user, domain)
    get = request.GET.get
    sort, kind = get("sort") or "date", get("kind") or "all"
    if sort not in im.SORTS:
        raise BadInput(f"Unknown sort: {sort}.")
    if kind not in im.KINDS:
        raise BadInput(f"Unknown kind: {kind}.")
    out = im.results(site, _source(request), request.user, page=number(request.GET, "page", 1, 1, 100000),
                     per=number(request.GET, "per", 50, 1, 200), q=" ".join((get("q") or "").split())[:200],
                     kind=kind, sort=sort, desc=get("dir") != "asc", metric=get("m"))
    return JsonResponse({"ok": True, **out})


@api(("GET",))
def google_updates(request):
    end = _day(request.GET, "end") or timezone.localdate()
    start = _day(request.GET, "start") or add_months(end, -36)
    if end < start:
        start, end = end, start
    kind = request.GET.get("kind") or "all"
    if kind not in UPDATE_KINDS:
        raise BadInput("Pick a kind: core, spam or other.")
    items = [u for u in tr.updates_in_range(start, end) if kind == "all" or u.kind == kind]
    return JsonResponse({"ok": True, "items": [tr.update_json(u) for u in items]})
