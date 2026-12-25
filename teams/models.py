import hashlib

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

VIEWER, CONTRIBUTOR, MEMBER, ADMIN = "viewer", "contributor", "member", "admin"
ROLES = [(ADMIN, "Admin"), (MEMBER, "Member"), (CONTRIBUTOR, "Contributor"), (VIEWER, "Viewer")]


class TypedEmail(models.Model):
    # typed by the person, not confirmed yet
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="typed_email")
    email = models.EmailField(max_length=254)
    created = models.DateTimeField(auto_now=True)


# confirmed addresses only
def email_of(user):
    email, typed = (user.email or "").strip().lower(), getattr(user, "typed_email", None)
    return "" if typed and typed.email.lower() == email else email


def label_of(user):
    return email_of(user) or user.get_username()


class Team(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="own_team")
    name = models.CharField(max_length=60, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name or label_of(self.owner)


class Place(models.Model):
    role = models.CharField(max_length=12, choices=ROLES, default=VIEWER)
    all_sites = models.BooleanField(default=False, help_text="Sites added later too")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class Member(Place):
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="team_places")
    sites = models.ManyToManyField("tracker.Site", blank=True, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["team", "user"], name="teams_one_place_each")]


class Invite(Place):
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="invites")
    email = models.EmailField(max_length=254)
    sites = models.ManyToManyField("tracker.Site", blank=True, related_name="+")
    token_hash = models.CharField(max_length=64, unique=True)
    expires = models.DateTimeField()
    sent = models.DateTimeField(null=True, blank=True)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["team", "email"], name="teams_one_invite_each")]

    @staticmethod
    def hash_token(raw):
        return hashlib.sha256(raw.encode()).hexdigest()

    @property
    def live(self):
        return self.expires > timezone.now() and self.invited_by.is_active


class TeamSite(models.Model):
    # a member's own site
    site = models.OneToOneField("tracker.Site", on_delete=models.CASCADE, related_name="team_site")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="added_sites")
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    @staticmethod
    def still_theirs():
        # the site may change hands
        by = models.F("added_by")
        live = Q(added_by__is_active=True, team__owner__is_active=True)
        return live & (Q(site__google_conn__owner=by) | Q(site__bing_conn__owner=by))


class Task(models.Model):
    TODO, DOING, DONE, SKIPPED = "todo", "doing", "done", "skipped"
    STATES = [(TODO, "To do"), (DOING, "Doing"), (DONE, "Done"), (SKIPPED, "Skipped in Opportunities")]
    SOURCES = [("", "By hand"), ("opportunity", "Opportunity"), ("link", "Broken link"), ("change", "Page change")]

    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField(max_length=200)
    note = models.TextField(blank=True)
    page = models.TextField(blank=True)
    query = models.TextField(blank=True)
    state = models.CharField(max_length=8, choices=STATES, default=TODO)
    due = models.DateField(null=True, blank=True)
    done_on = models.DateField(null=True, blank=True)
    person = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="tasks")
    made_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="+")
    source = models.CharField(max_length=12, choices=SOURCES, blank=True)
    opp_kind = models.CharField(max_length=10, blank=True)
    opp_key = models.TextField(blank=True)
    key_hash = models.CharField(max_length=40, blank=True)
    ref = models.PositiveBigIntegerField(null=True, blank=True, help_text="Id of the link or the change")
    link = models.TextField(blank=True, help_text="The linked address, or the changed page")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["site", "state"], name="teams_task_site_state")]
        constraints = [
            models.UniqueConstraint(fields=["site", "opp_kind", "key_hash"], condition=Q(source="opportunity"),
                                    name="teams_task_opportunity"),
            models.UniqueConstraint(fields=["site", "source", "ref"], name="teams_task_open_ref",
                                    condition=Q(ref__isnull=False, state__in=["todo", "doing"])),
        ]

    def __str__(self):
        return self.title


class TaskPref(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="task_pref")
    tasks = models.BooleanField(default=True, help_text="Read together with EmailPref.mode")
