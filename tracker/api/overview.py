import re

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.http import JsonResponse

from .. import access
from ..analytics import overview as ov
from ..analytics.errors import StateError
from ..models import PORTFOLIO_COLORS, Portfolio, SiteMigration, UserSitePref
from .common import BadInput, api, body, get_site
from .views import TABS, choice, number

COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
NAME_MAX = 60


def _bad_state(e):
    raw = getattr(e, "raw", None)
    return BadInput(str(e), code="bad_state", extra={"filter": raw} if raw else None)


def _scope_sites(request):
    pid, mid = request.GET.get("portfolio"), request.GET.get("migration")
    if pid and pid.isdigit():
        p = ov.visible_portfolios(request.user).filter(pk=int(pid)).first()
        if p is None:
            raise BadInput("Portfolio not found.", code="not_found", status=404)
        return sorted((s for s in ov.portfolio_sites(p, request.user) if s.active), key=lambda s: s.domain), True
    if mid and mid.isdigit():
        m = ov.visible_migrations(request.user).filter(pk=int(mid)).first()
        if m is None:
            raise BadInput("Site migration not found.", code="not_found", status=404)
        return [m.from_site, m.to_site], True
    return None, False


@api(("GET",))
def meta(request):
    sites, group = _scope_sites(request)
    state = ov.parse_overview(request.GET, request.user, multi_metric=group)
    return JsonResponse({"ok": True, **ov.overview_meta(request.user, state, sites=sites)})


@api(("GET",))
def cards(request):
    state = ov.parse_overview(request.GET, request.user)
    try:
        out = ov.overview(request.user, state)
    except StateError as e:
        raise _bad_state(e) from e
    return JsonResponse({"ok": True, **out})


def _bool(data, key):
    v = data.get(key)
    if not isinstance(v, bool):
        raise BadInput(f"{key} must be true or false.")
    return v


@api(("GET", "PUT"))
def prefs(request, domain):
    site = get_site(request.user, domain)
    pref = UserSitePref.objects.filter(user=request.user, site=site).first()
    if request.method == "PUT":
        data = body(request)
        changes = {k: _bool(data, k) for k in ("favourite", "hidden") if k in data}
        if not changes:
            raise BadInput("Send favourite or hidden.")
        pref, _ = UserSitePref.objects.update_or_create(user=request.user, site=site, defaults=changes)
    return JsonResponse({"ok": True, "domain": site.domain, "favourite": bool(pref and pref.favourite),
                         "hidden": bool(pref and pref.hidden)})


def _name(data, required):
    if "name" not in data:
        if required:
            raise BadInput("Name is required.")
        return None
    name = " ".join(str(data.get("name") or "").split())
    if not name:
        raise BadInput("Name is required.")
    if len(name) > NAME_MAX:
        raise BadInput(f"Name must be {NAME_MAX} characters or fewer.")
    return name


def _site_by_domain(user, domain):
    site = access.sites_for(user).filter(domain=str(domain or "").strip().lower()).first()
    if site is None:
        raise BadInput(f"Unknown site: {domain}.")
    return site


def _sites(user, value):
    if isinstance(value, str):
        value = [v for v in re.split(r"[\s,]+", value) if v]
    if not isinstance(value, list):
        raise BadInput("Send sites as a list of domains.")
    out, seen = [], set()
    for d in value:
        s = _site_by_domain(user, d)
        if s.pk not in seen:
            seen.add(s.pk)
            out.append(s)
    return out


def _visible(qs_fn, user, pk, what):
    obj = qs_fn(user).filter(pk=pk).first()
    if obj is None:
        raise BadInput(f"{what} not found.", code="not_found", status=404)
    return obj


def _owner(obj, user):
    if obj.owner_id != user.pk and not (isinstance(obj, Portfolio) and access.is_admin(user)):
        raise BadInput("Only the owner can change this.", code="forbidden", status=403)


def _save(obj, user, sites=None, shared_with=None):
    try:
        with transaction.atomic():
            obj.save()
            if sites is not None:
                obj.sites.set(sites)
            if shared_with is not None:
                obj.shared_with.set(shared_with)
    except IntegrityError:
        raise BadInput("You already have one with this name.", code="duplicate") from None


def _shared_with(user, value):
    if not isinstance(value, list) or not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        raise BadInput("Send shared_with as a list of user ids.")
    ids = set(value) - {user.pk}
    found = set(get_user_model().objects.filter(pk__in=ids, is_active=True).values_list("pk", flat=True))
    if found != ids:
        raise BadInput("Pick users from the list.")
    return sorted(found)


def _portfolio_fields(p, user, data, create):
    name = _name(data, create)
    if name is not None:
        p.name = name
    if "color" in data or create:
        color = data.get("color", PORTFOLIO_COLORS[0]) if create else data.get("color")
        if not isinstance(color, str) or not COLOR.match(color):
            raise BadInput("Pick a colour like #3b6fe8.")
        p.color = color.lower()
    if "shared" in data:
        p.shared = _bool(data, "shared")
    if "shared_with" in data and not access.is_admin(user):
        raise BadInput("Only admins can share a portfolio.", code="forbidden", status=403)
    sites = None
    if "sites" in data or create:
        sites = _sites(user, data.get("sites", []))
        if create and not sites:
            raise BadInput("Pick at least one site.")
    return sites, (_shared_with(p.owner, data["shared_with"]) if "shared_with" in data else None)


def _dup(model, user, name, pk=None):
    qs = model.objects.filter(owner=user, name=name)
    if pk:
        qs = qs.exclude(pk=pk)
    if qs.exists():
        what = "a portfolio" if model is Portfolio else "a site migration"
        raise BadInput(f"You already have {what} called {name}.", code="duplicate")


@api(("GET", "POST"))
def portfolios(request):
    user = request.user
    if request.method == "GET":
        return JsonResponse({"ok": True, "items": [ov.portfolio_item(p, user) for p in ov.visible_portfolios(user)]})
    data = body(request)
    p = Portfolio(owner=user)
    sites, shared_with = _portfolio_fields(p, user, data, True)
    _dup(Portfolio, user, p.name)
    _save(p, user, sites, shared_with)
    p = ov.visible_portfolios(user).get(pk=p.pk)
    return JsonResponse({"ok": True, "item": ov.portfolio_item(p, user)}, status=201)


@api(("GET", "PATCH", "DELETE"))
def portfolio(request, pk):
    user = request.user
    p = _visible(ov.visible_portfolios, user, pk, "Portfolio")
    if request.method == "GET":
        return JsonResponse({"ok": True, "item": ov.portfolio_item(p, user)})
    _owner(p, user)
    if request.method == "DELETE":
        p.delete()
        return JsonResponse({"ok": True})
    data = body(request)
    sites, shared_with = _portfolio_fields(p, user, data, False)
    _dup(Portfolio, p.owner, p.name, p.pk)
    _save(p, user, sites, shared_with)
    p = ov.visible_portfolios(user).get(pk=p.pk)
    return JsonResponse({"ok": True, "item": ov.portfolio_item(p, user)})


@api(("PUT", "DELETE"))
def portfolio_site(request, pk, domain):
    user = request.user
    p = _visible(ov.visible_portfolios, user, pk, "Portfolio")
    _owner(p, user)
    site = _site_by_domain(user, domain)
    if request.method == "PUT":
        p.sites.add(site)
    else:
        p.sites.remove(site)
    p = ov.visible_portfolios(user).get(pk=p.pk)
    return JsonResponse({"ok": True, "item": ov.portfolio_item(p, user)})


def _group_state(request):
    return ov.parse_overview(request.GET, request.user, multi_metric=True)


def _group_out(request, kind, obj, sites, state):
    section = request.GET.get("section")
    try:
        if not section:
            return ov.group_view(kind, obj, sites, state, request.user)
        if section not in ov.GROUP_SECTIONS[state.source]:
            raise BadInput("Unknown section.", code="not_found", status=404)
        qd = request.GET
        return ov.group_section(kind, obj, sites, state, request.user, section,
                                tab=choice(qd, "tab", TABS, "all"),
                                metric=choice(qd, "sm", ov.CHART_METRICS[state.source], "clicks"),
                                limit=number(qd, "limit", 10, 1, 100))
    except StateError as e:
        raise _bad_state(e) from e


@api(("GET",))
def portfolio_view(request, pk):
    user = request.user
    p = _visible(ov.visible_portfolios, user, pk, "Portfolio")
    sites = sorted((s for s in ov.portfolio_sites(p, user) if s.active), key=lambda s: s.domain)
    return JsonResponse({"ok": True, **_group_out(request, "portfolio", p, sites, _group_state(request))})


def _migration_fields(m, user, data, create):
    name = _name(data, create)
    if name is not None:
        m.name = name
    for key, attr in (("from", "from_site"), ("to", "to_site")):
        if key in data or create:
            if not data.get(key):
                raise BadInput("Pick two different sites.")
            setattr(m, attr, _site_by_domain(user, data.get(key)))
    if m.from_site_id == m.to_site_id:
        raise BadInput("Pick two different sites.")
    if "shared" in data:
        m.shared = _bool(data, "shared")


@api(("GET", "POST"))
def migrations(request):
    user = request.user
    if request.method == "GET":
        return JsonResponse({"ok": True, "items": [ov.migration_item(m, user) for m in ov.visible_migrations(user)]})
    data = body(request)
    m = SiteMigration(owner=user)
    _migration_fields(m, user, data, True)
    _dup(SiteMigration, user, m.name)
    _save(m, user)
    m = ov.visible_migrations(user).get(pk=m.pk)
    return JsonResponse({"ok": True, "item": ov.migration_item(m, user)}, status=201)


@api(("GET", "PATCH", "DELETE"))
def migration(request, pk):
    user = request.user
    m = _visible(ov.visible_migrations, user, pk, "Site migration")
    if request.method == "GET":
        return JsonResponse({"ok": True, "item": ov.migration_item(m, user)})
    _owner(m, user)
    if request.method == "DELETE":
        m.delete()
        return JsonResponse({"ok": True})
    data = body(request)
    _migration_fields(m, user, data, False)
    _dup(SiteMigration, user, m.name, m.pk)
    _save(m, user)
    m = ov.visible_migrations(user).get(pk=m.pk)
    return JsonResponse({"ok": True, "item": ov.migration_item(m, user)})


@api(("GET",))
def migration_view(request, pk):
    user = request.user
    m = _visible(ov.visible_migrations, user, pk, "Site migration")
    return JsonResponse({"ok": True, **_group_out(request, "migration", m, [m.from_site, m.to_site],
                                                  _group_state(request))})
