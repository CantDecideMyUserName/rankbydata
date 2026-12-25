import re
import secrets
from dataclasses import dataclass

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.db.models import F
from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accounts.ratelimit import client_ip, network, too_many
from tracker.access import can_edit, name_for, owners_of, sites_for
from tracker.models import ShareLink, Site
from tracker.share import links, options

from .design import holder_for, holder_of
from .models import Portal

NAME_MOST, SITES_MOST, PASSWORD_LEAST = 80, 100, 8
TOKEN = re.compile(r"portal-(\d{1,18}|draft)")
DRAFT = "portal_draft"
COOKIE = "rbd_portal"
# thirty days
STAYS = 30 * 86400
DATES = ("range", "start", "end", "cmp", "cstart", "cend", "mw", "g", "m")


class Locked(Exception):
    def __init__(self, opened):
        super().__init__("locked")
        self.opened = opened


@dataclass
class Opened:
    portal: Portal
    sites: list
    preview: bool = False

    def site(self, domain):
        return next((s for s in self.sites if s.domain == domain), None)

    def link(self, site):
        # the share code reads this
        return ShareLink(site=site, params=self.portal.params, created_by=self.portal.created_by,
                         prefix=self.portal.prefix)


def _live(user, sites):
    # ends when its maker loses access
    if user is None or not user.is_active:
        return []
    return list(sites_for(user).filter(pk__in=sites, active=True).order_by("domain").distinct()
                .select_related("google_conn__owner", "bing_conn__owner"))


def is_preview(token):
    return bool(TOKEN.fullmatch(token or ""))


def _previewed(request, which):
    user = request.user
    if which != "draft":
        portal = visible(user).filter(pk=which).first()
        return Opened(portal, _live(user, portal.sites.values("pk")), True) if portal else None
    kept = request.session.get(DRAFT)
    if not user.is_authenticated or not kept:
        return None
    portal = Portal(created_by=user, name=kept["name"], params=kept["params"], prefix="preview")
    return Opened(portal, _live(user, kept["sites"]), True)


def find(request, token):
    if not token or len(token) > 128:
        return None
    if is_preview(token):
        out = _previewed(request, TOKEN.fullmatch(token)[1])
        return out if out and out.sites else None
    portal = Portal.objects.select_related("created_by").filter(token_hash=ShareLink.hash_token(token)).first()
    out = Opened(portal, _live(portal.created_by, portal.sites.values("pk"))) if portal else None
    if out is None or not out.sites:
        return None
    if portal.password and not unlocked(request, portal):
        raise Locked(out)
    return out


def page_link(request, token, domain):
    out = find(request, token) if domain else None
    site = out.site(domain) if out else None
    return out.link(site) if site else None


def _key(portal):
    # a share link comes here too
    return f"link-{portal.pk}" if isinstance(portal, ShareLink) else portal.pk


# a new password closes every browser
def _pass(portal, until):
    return salted_hmac("reports.portal", f"{_key(portal)}:{portal.password}:{until}", algorithm="sha256").hexdigest()


def unlocked(request, portal):
    until, _, sign = request.COOKIES.get(COOKIE, "").partition(".")
    return until.isdecimal() and len(until) < 12 and int(until) > timezone.now().timestamp() and constant_time_compare(
        sign, _pass(portal, until))


def unlock(request, portal, password):
    # True, False, or None after too many
    if (too_many("portal", f"{_key(portal)}:{network(client_ip(request))}", 10, 900)
            or too_many("portal-all", _key(portal), 300, 3600)):
        return None
    return check_password(password[:200], portal.password)


def let_in(request, resp, token, portal):
    until = str(int(timezone.now().timestamp()) + STAYS)
    resp.set_cookie(COOKIE, f"{until}.{_pass(portal, until)}", max_age=STAYS, path=reverse("rt:share", args=[token]),
                    secure=request.is_secure(), httponly=True, samesite="Lax")


def seen(portal):
    Portal.objects.filter(pk=portal.pk).update(views=F("views") + 1, last_viewed=timezone.now())


def visible(user):
    # only with access to all its sites
    if not (user and user.is_authenticated):
        return Portal.objects.none()
    mine = sites_for(user).values("pk")
    others = Site.all_objects.exclude(pk__in=mine).filter(trashed_at=None).values("pk")
    through = Portal.sites.through.objects
    return (Portal.objects.filter(pk__in=through.filter(site__in=mine).values("portal"))
            .exclude(pk__in=through.filter(site__in=others).values("portal"))
            .select_related("created_by").order_by("name", "pk"))


def editable(user, portal):
    return all(can_edit(user, s) for s in _live(user, portal.sites.values("pk")))


def owns(user, portal):
    # its maker, or the sites' owner
    owners = owners_of(portal.sites.select_related("google_conn__owner", "bing_conn__owner")).values()
    return portal.created_by_id == user.pk or all(holder_for(o) == holder_for(user) for o in owners)


def clean_name(value):
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text:
        raise ValueError("Type the name of your client.")
    if len(text) > NAME_MOST:
        raise ValueError(f"The name can be up to {NAME_MOST} letters.")
    return text


def clean_password(value):
    if not isinstance(value, str) or (value and not PASSWORD_LEAST <= len(value) <= 200):
        raise ValueError(f"The password needs {PASSWORD_LEAST} letters or more.")
    return value


def clean_sites(user, domains):
    if not isinstance(domains, list) or not all(isinstance(d, str) for d in domains):
        raise ValueError("sites must be a list.")
    names = list(dict.fromkeys(domains))
    if not names:
        raise ValueError("Pick at least one site.")
    if len(names) > SITES_MOST:
        raise ValueError(f"Pick up to {SITES_MOST} sites.")
    found = list(sites_for(user).filter(domain__in=names, active=True).distinct()
                 .select_related("google_conn__owner", "bing_conn__owner"))
    if len(found) != len(names):
        raise ValueError("One of these sites was not found.")
    if not all(can_edit(user, s) for s in found):
        raise ValueError("You can look at one of these sites, not share it.")
    if len({getattr(holder_of(s), "pk", None) for s in found}) > 1:
        raise ValueError("These sites belong to different accounts. Make a portal for each account.")
    return found


def clean_params(raw, chosen):
    # dates only, filters fit one site
    given = QueryDict(links.query_part(raw))
    kept = QueryDict(mutable=True)
    for key in DATES:
        if key in given:
            kept[key] = given[key]
    text, state, _ = links.clean_params(kept.urlencode())
    return options.join(text, chosen), list(state.warnings)


def _token():
    raw = secrets.token_urlsafe(24)
    return raw, {"token_hash": ShareLink.hash_token(raw), "prefix": raw[:6]}


def create(user, name, sites, params, password=""):
    raw, fields = _token()
    with transaction.atomic():
        portal = Portal.objects.create(created_by=user, name=name, params=params,
                                       password=make_password(password) if password else "", **fields)
        portal.sites.set(sites)
    return portal, raw


def new_link(portal):
    raw, fields = _token()
    Portal.objects.filter(pk=portal.pk).update(**fields)
    for key, value in fields.items():
        setattr(portal, key, value)
    return raw


def as_json(portal, viewer):
    view, chosen = options.split(portal.params)
    sites = sorted(portal.sites.filter(active=True).values_list("domain", flat=True))
    return {"id": portal.pk, "name": portal.name, "sites": sites, "prefix": portal.prefix, "params": view.urlencode(),
            "options": options.options_json(chosen), "has_password": bool(portal.password), "views": portal.views,
            "last_viewed": links._iso(portal.last_viewed), "created": links._iso(portal.created),
            "created_by": name_for(viewer, portal.created_by), "edit": editable(viewer, portal),
            "owns": owns(viewer, portal)}
