from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q
from django.http import Http404

from teams.models import ADMIN, CONTRIBUTOR, MEMBER, VIEWER, Member, Team, TeamSite

from .models import Portfolio, Site

OWNER = "owner"
RANK = {role: n for n, role in enumerate((VIEWER, CONTRIBUTOR, MEMBER, ADMIN, OWNER), 1)}


def is_admin(user):
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


def name_for(viewer, user):
    # usernames can be emails
    if user is None:
        return None
    known = is_admin(viewer) or user == viewer or user.pk in teammates(viewer)
    return user.get_username() if known else "another user"


def key_sites(user):
    # set for a limited API key
    return getattr(user, "key_sites", None)


def _in_key(user, sites):
    limit = key_sites(user)
    return sites if limit is None else sites.filter(pk__in=limit)


def _admin_shares(user):
    admin_owner = Q(owner__is_staff=True) | Q(owner__is_superuser=True)
    return Portfolio.objects.filter(shared_with=user, owner__is_active=True).filter(admin_owner).values("pk")


# rows that let someone into a team
def places_of(user):
    return Member.objects.filter(user=user, team__owner__is_active=True)


def _led_by_admin(prefix=""):
    return Q(**{f"{prefix}owner__is_staff": True}) | Q(**{f"{prefix}owner__is_superuser": True})


def _added(**where):
    return TeamSite.objects.filter(TeamSite.still_theirs(), **where)


# what a team may be shown
def team_sites(team, sites=None):
    sites = Site.objects if sites is None else sites
    mine = Q(google_conn__owner=team.owner_id) | Q(bing_conn__owner=team.owner_id)
    mine |= Q(pk__in=_added(team__owner=team.owner_id).values("site"))
    if is_admin(team.owner):
        mine |= Q(google_conn=None, bing_conn=None)
    return sites.filter(pk__in=sites.filter(mine).values("pk"))


def _shared_with(user):
    places = places_of(user).filter(Q(all_sites=True) | Q(sites=OuterRef("pk")))
    led = Q(team__owner=OuterRef("google_conn__owner")) | Q(team__owner=OuterRef("bing_conn__owner"))
    added = _added(site=OuterRef(OuterRef("pk"))).values("team")
    loose = Q(google_conn=None, bing_conn=None) & Exists(places.filter(_led_by_admin("team__")))
    return Exists(places.filter(led | Q(team__in=added))) | loose


def sites_for(user):
    if is_admin(user):
        return _in_key(user, Site.objects.all())
    if not (user and user.is_authenticated):
        return Site.objects.none()
    mine = Q(portfolios__in=_admin_shares(user))
    mine |= Q(google_conn__owner=user) | Q(bing_conn__owner=user)
    mine |= Q(pk__in=_added(team__owner=user).values("site"))
    mine |= Q(pk__in=Site.objects.filter(_shared_with(user)).values("pk"))
    return _in_key(user, Site.objects.filter(pk__in=Site.objects.filter(mine).values("pk")))


def can_access(user, site):
    if is_admin(user) and key_sites(user) is None:
        return True
    return sites_for(user).filter(pk=site.pk).exists()


# can_access, from the site's side
def people(site):
    admin_owner = Q(owner__is_staff=True) | Q(owner__is_superuser=True)
    shares = Portfolio.objects.filter(admin_owner, sites=site, owner__is_active=True)
    owners = [c.owner_id for c in (site.google_conn, site.bing_conn) if c is not None]
    who = Q(is_staff=True) | Q(is_superuser=True) | Q(pk__in=owners) | Q(pk__in=shares.values("shared_with"))
    return get_user_model().objects.filter(who, is_active=True)


def owns_site(user, site):
    if key_sites(user) is not None and site.pk not in key_sites(user):
        return False
    if is_admin(user):
        return True
    if not (user and user.is_authenticated):
        return False
    return any(c is not None and c.owner_id == user.pk for c in (site.google_conn, site.bing_conn))


def _connected_by(site):
    return {c.owner_id for c in (site.google_conn, site.bing_conn) if c is not None}


def _links(sites):
    return {t.site_id: t for t in _added(site__in=sites).select_related("team__owner")}


def _team_leads(site, link, team):
    owners = _connected_by(site)
    return team.owner_id in owners or bool(link and link.team_id == team.pk) or (not owners and is_admin(team.owner))


def _places_with_sites(user):
    return [(p, {s.pk for s in p.sites.all()})
            for p in places_of(user).select_related("team__owner").prefetch_related("sites")]


# {site id: role}, no access left out
def roles_on(user, sites):
    sites = list(sites)
    if not (user and user.is_authenticated and sites):
        return {}
    opens = set(sites_for(user).filter(pk__in=[s.pk for s in sites]).values_list("pk", flat=True))
    if is_admin(user):
        return {pk: OWNER for pk in opens}
    links, places = _links(sites), _places_with_sites(user)
    shares = set(Site.objects.filter(portfolios__in=_admin_shares(user)).values_list("pk", flat=True))
    out = {}
    for site in sites:
        if site.pk not in opens:
            continue
        link, found = links.get(site.pk), [VIEWER]
        if user.pk in _connected_by(site):
            found.append(OWNER)
        if link and link.team.owner_id == user.pk:
            found.append(ADMIN)
        if site.pk in shares:
            found.append(MEMBER)
        found += [p.role for p, chosen in places
                  if (p.all_sites or site.pk in chosen) and _team_leads(site, link, p.team)]
        out[site.pk] = max(found, key=RANK.get)
    return out


def role_on(user, site):
    return roles_on(user, [site]).get(site.pk)


def has_role(user, site, need):
    return RANK.get(role_on(user, site), 0) >= RANK[need]


def can_contribute(user, site):
    # notes, topics, groups, keywords, tasks
    return has_role(user, site, CONTRIBUTOR)


def can_edit(user, site):
    return has_role(user, site, MEMBER)


def can_manage(user, site):
    return has_role(user, site, ADMIN)


# {site id: owner}, no team lookups left
def owners_of(sites):
    sites = list(sites)
    links = _links(sites)
    return {s.pk: links[s.pk].team.owner if s.pk in links
            else next((c.owner for c in (s.google_conn, s.bing_conn) if c is not None), None) for s in sites}


# {site id: team name}, "" for their own
def team_names(user, sites):
    sites, out = list(sites), {}
    links, owners, places = _links(sites), owners_of(sites), _places_with_sites(user)
    for site in sites:
        owner = owners[site.pk]
        mine = user.pk in _connected_by(site) or owner is not None and owner.pk == user.pk
        # only teams they are in
        teams = [] if mine else [p.team for p, chosen in places if (p.all_sites or site.pk in chosen)
                                 and _team_leads(site, links.get(site.pk), p.team)]
        teams.sort(key=lambda t: owner is None or t.owner_id != owner.pk)
        out[site.pk] = str(teams[0]) if teams else ""
    return out


def owner_of(site):
    # whose keys and branding apply
    return owners_of([site])[site.pk]


def _teams_on(site):
    owners = _connected_by(site)
    mine = Q(owner__in=owners) if owners else _led_by_admin()
    return Team.objects.filter(mine | Q(pk__in=_added(site=site).values("team")), owner__is_active=True)


def people_for(user, site):
    # who a task can go to
    if not can_access(user, site):
        return []
    placed = Member.objects.filter(team__in=_teams_on(site)).filter(Q(all_sites=True) | Q(sites=site))
    ids = _connected_by(site) | set(_added(site=site).values_list("team__owner", flat=True))
    ids |= {pk for row in placed.exclude(role=VIEWER).values_list("user", "team__owner") for pk in row}
    if can_contribute(user, site):
        ids.add(user.pk)
    return list(get_user_model().objects.filter(pk__in=ids, is_active=True).order_by("username"))


# people whose email this user may see
def teammates(user):
    if not (user and user.is_authenticated):
        return frozenset()
    if not hasattr(user, "_teammates"):
        user._teammates = frozenset(_teammates(user))
    return user._teammates


def _teammates(user):
    out = set(Member.objects.filter(team__owner=user).values_list("user", flat=True))
    for place in places_of(user).select_related("team"):
        out.add(place.team.owner_id)
        others = Member.objects.filter(team=place.team)
        if not place.all_sites:
            others = others.filter(Q(all_sites=True) | Q(sites__in=place.sites.all()))
        out |= set(others.values_list("user", flat=True))
    return out


def owned_site(site):
    # never read with server keys
    return any(c is not None and not is_admin(c.owner) for c in (site.google_conn, site.bing_conn))


def owned_sites():
    admin = {"owner__is_staff": False, "owner__is_superuser": False}
    google, bing = ({f"{c}__{k}": v for k, v in admin.items()} for c in ("google_conn", "bing_conn"))
    return Site.all_objects.filter(Q(**google) | Q(**bing))


def portfolios_for(user):
    if not (user and user.is_authenticated):
        return Portfolio.objects.none()
    mine = Q(owner=user) | Q(pk__in=_admin_shares(user))
    if is_admin(user):
        mine |= Q(shared=True)
    return Portfolio.objects.filter(pk__in=Portfolio.objects.filter(mine).values("pk"))


def can_edit_portfolio(user, portfolio):
    return is_admin(user) or portfolio.owner_id == user.pk


def get_site_or_404(user, domain):
    site = sites_for(user).filter(domain=domain).first()
    if site is None:
        raise Http404("Site not found.")
    return site
