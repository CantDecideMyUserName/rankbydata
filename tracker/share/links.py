import secrets
from dataclasses import replace

from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone

from .. import setup_status
from ..access import can_access, name_for
from ..analytics import state as gstate
from ..models import SavedFilter, ShareLink
from . import options

MAX_PARAMS = 4000


def query_part(raw):
    text = str(raw or "").strip()
    if "?" in text:
        text = text.split("?", 1)[1]
    return text.split("#", 1)[0].lstrip("?")


def _expand_saved(state, site, user):
    out, seen, dropped = [], set(), []
    for f in state.filters:
        found = [f]
        if f.dim == "saved":
            sf = None
            if user is not None:
                sf = (SavedFilter.objects.filter(pk=int(f.value), user=user)
                      .filter(Q(site=site) | Q(site__isnull=True)).first())
            if sf is None:
                dropped.append(f.raw)
                continue
            found = [x for x in map(gstate.parse_filter, QueryDict(sf.params).getlist("f"))
                     if x is not None and x.dim != "saved"]
        for x in found:
            if x.raw not in seen:
                seen.add(x.raw)
                out.append(x)
    return replace(state, filters=tuple(out)), dropped


def clean_params(raw, site=None, user=None):
    text = query_part(raw)
    if len(text) > MAX_PARAMS:
        raise ValueError("That view is too long to share.")
    state = gstate.parse_state(QueryDict(text))
    state, dropped = _expand_saved(state, site, user)
    return gstate.state_to_query(state), state, dropped


def _hashed(password):
    return make_password(password) if password else ""


def create(site, user, params, password=None):
    token, hashed = secrets.token_urlsafe(24), None if password is None else _hashed(password)
    for attempt in range(2):
        try:
            with transaction.atomic():
                old = ShareLink.objects.filter(site=site, revoked__isnull=True)
                # none given: keep the old one
                kept = old.values_list("password", flat=True).first() or "" if hashed is None else hashed
                old.update(revoked=timezone.now())
                link = ShareLink.objects.create(site=site, token_hash=ShareLink.hash_token(token),
                                                prefix=token[:6], params=params or "", created_by=user,
                                                password=kept)
            return link, token
        except IntegrityError:
            # another request made one first
            if attempt:
                raise


def resolve(token):
    if not token or len(token) > 128:
        return None
    link = (ShareLink.objects.select_related("site", "created_by")
            .filter(token_hash=ShareLink.hash_token(token), revoked__isnull=True, site__active=True).first())
    # ends when its maker loses access
    if link is None or not (link.created_by and link.created_by.is_active and can_access(link.created_by, link.site)):
        return None
    return link


def change(site, params, password=None):
    # same address, new view
    new = {"params": params} if password is None else {"params": params, "password": _hashed(password)}
    return ShareLink.objects.filter(site=site, revoked__isnull=True).update(**new)


def revoke(site):
    return ShareLink.objects.filter(site=site, revoked__isnull=True).update(revoked=timezone.now())


def live(site):
    return ShareLink.objects.select_related("created_by").filter(site=site, revoked__isnull=True).first()


def url_for(token, params, request=None):
    url = setup_status.base_url(request) + reverse("rt:share", args=[token])
    return f"{url}?{params}" if params else url


def link_json(link, viewer=None):
    if link is None:
        return None
    view, chosen = options.split(link.params)
    return {"prefix": link.prefix, "params": view.urlencode(), "options": options.options_json(chosen),
            "has_password": bool(link.password), "created": _iso(link.created),
            "created_by": name_for(viewer, link.created_by), "views": link.views,
            "last_viewed": _iso(link.last_viewed)}


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None
