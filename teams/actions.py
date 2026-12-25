import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from accounts.ratelimit import too_many
from hooks.models import Channel
from reports.common import LINKS
from reports.models import Portal, ReportSchedule
from reports.schedules import drop, take_off
from tracker import setup_status
from tracker.access import is_admin, owns_site, places_of, roles_on, sites_for, team_sites
from tracker.api.common import BadInput
from tracker.models import AlertEvent, AlertSetting, ApiKey, Portfolio, ShareLink, Site, UserSitePref
from tracker.notify import mail
from tracker.notify.models import PageAlert, PageAlertSetting
from tracker.notify.render import render

from . import address, tasks
from .models import ADMIN, MEMBER, ROLES, VIEWER, Invite, Member, Team, TeamSite, email_of, label_of

DAYS = 7
DAY = 86400
LABELS = dict(ROLES)
# stops spam, not team size
A_DAY, PER_PERSON, TO_ONE = 100, 5, 10
OVER = "This invite has expired or was already used. Ask for a new one."
KNOWN = "This person is already in the team or invited. Ask the owner."
CAN = {
    "admin": "Change everything on the sites and invite people",
    "member": "Work on the sites and add their own",
    "contributor": "Add notes, topics, keywords and tasks",
    "viewer": "Look at everything, change nothing",
}


def gone():
    return BadInput("Not found.", code="not_found", status=404)


def forbidden(text):
    return BadInput(text, code="forbidden", status=403)


def own_team(user):
    return Team.objects.filter(owner=user).first()


def make_team(user):
    return Team.objects.get_or_create(owner=user)[0]


# every site, some sites, or no say
class Scope:
    def __init__(self, team, user):
        self.team, self.user = team, user
        place = None if team.owner_id == user.pk else places_of(user).filter(team=team, role=ADMIN).first()
        self.leads = team.owner_id == user.pk or place is not None
        self.whole = team.owner_id == user.pk or bool(place and place.all_sites)
        shown = team_sites(team)
        self.sites = shown if self.whole else shown.filter(pk__in=place.sites.values("pk")) if place else shown.none()
        self.ids = set(self.sites.values_list("pk", flat=True))

    def over(self, place):
        # only people with no more than you
        if not self.leads:
            return False
        if self.whole:
            return True
        ids = set() if place.all_sites else linked(place)
        return bool(ids) and ids <= self.ids


# sites in the trash count too
def linked(place):
    rows = type(place).sites.through.objects.filter(**{place._meta.model_name: place})
    return set(rows.values_list("site", flat=True))


def link(place, sites):
    type(place).sites.through.objects.filter(**{place._meta.model_name: place}).delete()
    place.sites.add(*sites)


def team_for(user, pk=None):
    if pk is None:
        team = make_team(user)
    else:
        team = Team.objects.filter(pk=pk, owner__is_active=True).first() if type(pk) is int else None
    scope = Scope(team, user) if team else None
    if scope is None or not scope.leads:
        raise gone()
    return scope


def rename(user, name):
    name = " ".join(name.split()) if isinstance(name, str) else None
    if name is None or len(name) > 60:
        raise BadInput("Use 60 characters at most.")
    if LINKS.search(name):
        raise BadInput("Use a name without a web address or email in it.")
    team = make_team(user)
    team.name = name
    team.save(update_fields=["name"])
    return team


def _place(scope, data, now=None):
    role = data.get("role", now.role if now else None)
    if not isinstance(role, str) or role not in LABELS:
        raise BadInput(f"role must be one of: {', '.join(LABELS)}.")
    every = data.get("all_sites", now.all_sites if now else False)
    if not isinstance(every, bool):
        raise BadInput("all_sites must be true or false.")
    if every:
        if not scope.whole:
            raise forbidden("You do not have all the sites yourself, so pick the ones to share.")
        return role, True, []
    if "sites" not in data and now and not now.all_sites:
        return role, False, None
    names = data.get("sites") or []
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise BadInput("sites must be a list of domains.")
    names = {n.strip().lower() for n in names}
    found = list(scope.sites.filter(domain__in=names))
    if len(found) != len(names):
        raise BadInput("Site not found.", code="not_found", status=404)
    if not found:
        raise BadInput("Pick at least one site.")
    return role, False, found


def _email(value):
    value = value.strip().lower() if isinstance(value, str) else ""
    try:
        validate_email(value)
    except ValidationError:
        raise BadInput("Enter a valid email address.") from None
    if len(value) > 254:
        raise BadInput("Enter a valid email address.")
    return value


def _already_in(team, email):
    if email == email_of(team.owner):
        return True
    return any(email_of(m.user) == email for m in team.members.filter(user__email__iexact=email).select_related("user"))


def _slow_down(team, email):
    if too_many("team-invites", team.owner_id, A_DAY, DAY) or too_many("team-invite-to", email, TO_ONE, DAY) \
            or too_many("team-invite-one", f"{team.pk}:{email}", PER_PERSON, DAY):
        raise BadInput("Too many invites were sent. Try again tomorrow.", code="rate_limited", status=429)


def _send(request, invite):
    base = setup_status.base_url(request)
    if not base or not mail.configured():
        raise BadInput("Emails are off for now, so the invite could not be sent.", code="email_off", status=503)
    raw = secrets.token_urlsafe(32)
    ctx = {
        "team": invite.team, "by": label_of(invite.invited_by), "days": DAYS,
        "role": LABELS[invite.role], "can": CAN[invite.role], "email": invite.email,
        "sites": None if invite.all_sites else [s.domain for s in invite.sites.order_by("domain")[:11]],
        "url": f"{base}{reverse('accounts:join')}#token={raw}",
    }
    ctx["subject"] = f"{ctx['by']} invited you to Rank by Data"
    invite.token_hash = Invite.hash_token(raw)
    invite.expires = timezone.now() + timedelta(days=DAYS)
    invite.save(update_fields=["token_hash", "expires"])
    msg = render("team_invite", ctx)
    if not mail.send([invite.email], ctx["subject"], msg["text"], msg["html"])["sent"]:
        raise BadInput("The email could not be sent. Try again in a few minutes.", code="not_sent", status=503)
    invite.sent = timezone.now()
    invite.save(update_fields=["sent"])


@transaction.atomic
def _keep_invite(scope, email, role, every, sites):
    invite = scope.team.invites.filter(email=email).first() or Invite(team=scope.team, email=email)
    invite.role, invite.all_sites, invite.invited_by = role, every, scope.user
    invite.token_hash = Invite.hash_token(secrets.token_urlsafe(32))
    invite.expires = timezone.now()
    invite.save()
    link(invite, sites)
    return invite


# one answer, no hint who is in
def _refuse_known(scope, email):
    invite = scope.team.invites.filter(email=email).first()
    known = _already_in(scope.team, email)
    if scope.whole and known:
        raise BadInput(f"{email} is already in this team.", code="already_in", status=409)
    if known or invite and not scope.over(invite):
        raise BadInput(KNOWN, code="already_in", status=409)


def invite(request, scope, data):
    email = _email(data.get("email"))
    role, every, sites = _place(scope, data)
    _refuse_known(scope, email)
    _slow_down(scope.team, email)
    row = _keep_invite(scope, email, role, every, sites)
    _send(request, row)
    return row


def _led_teams(user):
    return Q(team__owner=user) | Q(team__in=places_of(user).filter(role=ADMIN).values("team"))


def find_invite(user, pk):
    row = Invite.objects.filter(_led_teams(user), pk=pk, team__owner__is_active=True).select_related("team__owner")
    row = row.first()
    if row is None or not Scope(row.team, user).over(row):
        raise gone()
    return row


def resend(request, row):
    _slow_down(row.team, row.email)
    row.invited_by = request.user
    row.save(update_fields=["invited_by"])
    _send(request, row)


def find_member(user, pk):
    row = Member.objects.filter(pk=pk, team__owner__is_active=True).select_related("team__owner", "user").first()
    # leaving is always allowed
    if row is None or row.user_id != user.pk and not Scope(row.team, user).over(row):
        raise gone()
    return row


def open_invite(raw):
    row = Invite.objects.filter(token_hash=Invite.hash_token(raw or ""), team__owner__is_active=True)
    row = row.select_related("team__owner", "invited_by").first()
    return row if row and row.live else None


def hidden_email(email):
    name, _, host = email.partition("@")
    return f"{name[:1]}***@{host}"


def join(request, raw):
    user, row = request.user, open_invite(raw)
    if row and address.waiting(user) and user.email.lower() == row.email:
        sent = address.ask(request, user)
        raise BadInput(f"Confirm your email address first. {'A link is in your inbox.' if sent else address.LATER}"
                       " Then open this invite again.", code="not_confirmed", status=409)
    return _join(user, raw)


@transaction.atomic
def _join(user, raw):
    # the lock makes it work once
    row = Invite.objects.select_for_update().filter(token_hash=Invite.hash_token(raw or "")).first()
    if row is None or not row.live or not row.team.owner.is_active:
        raise BadInput(OVER, code="expired")
    if email_of(user) != row.email:
        raise forbidden(f"This invite is for {hidden_email(row.email)}. Log out, then open the link again.")
    team = row.team
    if team.owner_id != user.pk:
        place, _ = Member.objects.update_or_create(team=team, user=user,
                                                   defaults={"role": row.role, "all_sites": row.all_sites})
        link(place, team_sites(team).filter(pk__in=row.sites.values("pk")))
    row.delete()
    return team


@transaction.atomic
def change(user, row, data):
    if row.user_id == user.pk:
        raise forbidden("You cannot change your own role.")
    role, every, sites = _place(Scope(row.team, user), data, row)
    had = {s.pk for s in sites_for(row.user)}
    # invites must not outlive the power
    if row.role == ADMIN and (role != ADMIN or not every):
        row.team.invites.filter(invited_by=row.user).delete()
    row.role, row.all_sites = role, every
    row.save(update_fields=["role", "all_sites"])
    if sites is not None:
        link(row, sites)
    cut(row.user, had)
    _forget_trashed(row.team, row.user, row)
    # viewers get no tasks
    if role == VIEWER:
        person = get_user_model().objects.get(pk=row.user_id)
        tasks.let_go(person, [pk for pk, got in roles_on(person, sites_for(person)).items() if got == VIEWER], tasks.OPEN)


@transaction.atomic
def remove(row):
    had = {s.pk for s in sites_for(row.user)}
    row.team.invites.filter(invited_by=row.user).delete()
    # their own sites go with them
    for own in TeamSite.objects.filter(team=row.team, added_by=row.user).select_related("site", "team__owner"):
        give_back(own)
    row.delete()
    cut(row.user, had)
    _forget_trashed(row.team, row.user)


# sites_for never shows the trash
def _forget_trashed(team, person, place=None):
    if place and place.all_sites:
        return
    away = team_sites(team, Site.all_objects).filter(trashed_at__isnull=False).exclude(
        pk__in=linked(place) if place else ()).exclude(Q(google_conn__owner=person) | Q(bing_conn__owner=person))
    _forget(person, set(away.values_list("pk", flat=True)))


# clears what a lost site leaves behind
def cut(user, had):
    person = get_user_model().objects.get(pk=user.pk)
    lost = had - set(sites_for(person).values_list("pk", flat=True))
    if lost:
        _forget(person, lost)


def _forget(person, lost):
    tasks.let_go(person, lost)
    mine = {"user": person, "site__in": lost}
    for model in (AlertSetting, AlertEvent, PageAlertSetting, PageAlert, UserSitePref):
        model.objects.filter(**mine).delete()
    ShareLink.objects.filter(created_by=person, site__in=lost, revoked__isnull=True).update(revoked=timezone.now())
    for model, who in ((ApiKey, "user"), (Channel, "user"), (Portfolio, "owner"), (Portal, "created_by")):
        through, name = model.sites.through, model._meta.model_name
        through.objects.filter(**{f"{name}__{who}": person, "site__in": lost}).delete()
    Portal.objects.filter(created_by=person, sites=None).delete()
    for row in ReportSchedule.objects.filter(created_by=person, site__in=lost).select_related("site"):
        drop(row)
    take_off({email_of(person), (person.email or "").strip().lower()} - {""}, lost)


# teams this person may add sites to
def open_teams(user):
    rows = places_of(user).filter(role__in=(ADMIN, MEMBER)).select_related("team__owner").order_by("created")
    return [] if is_admin(user) else [r.team for r in rows]


def team_to_add(user, pk):
    team = next((t for t in open_teams(user) if type(pk) is int and t.pk == pk), None)
    if team is None:
        raise gone()
    return team


def share_site(user, site, team):
    # their own site, into a team
    if not owns_site(user, site):
        raise forbidden("Only the person who connected this site can add it to a team.")
    row = TeamSite.objects.filter(site=site).select_related("team__owner").first()
    if row and row.team_id != team.pk and row.added_by_id == user.pk:
        raise BadInput(f"This site is in {row.team}. Take it out of there first.", code="in_a_team", status=409)
    TeamSite.objects.update_or_create(site=site, defaults={"team": team, "added_by": user})


def unshare_site(user, site):
    row = TeamSite.objects.filter(site=site).select_related("team").first()
    if row is None or user.pk not in (row.added_by_id, row.team.owner_id):
        raise gone()
    team = row.team
    give_back(row)
    return team


@transaction.atomic
def move_in(user, site, team):
    share_site(user, site, team)


@transaction.atomic
def take_back(user, site):
    return unshare_site(user, site)


def give_back(row):
    people = [m.user for m in row.team.members.select_related("user")] + [row.team.owner]
    had = {p.pk: {row.site_id} & set(sites_for(p).values_list("pk", flat=True)) for p in people}
    row.delete()
    for person in people:
        cut(person, had[person.pk])


def close_team(user):
    for row in TeamSite.objects.filter(team__owner=user).select_related("site", "team__owner"):
        give_back(row)
    Team.objects.filter(owner=user).delete()
