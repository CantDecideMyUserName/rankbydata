from django.conf import settings
from django.db import models
from django.db.models import Q


class Watch(models.Model):
    UP, DOWN = "up", "down"
    STATES = [(UP, "Answers"), (DOWN, "Down")]

    site = models.OneToOneField("tracker.Site", on_delete=models.CASCADE, related_name="watch")
    on = models.BooleanField(default=False)
    since = models.DateTimeField(null=True, blank=True)
    url = models.URLField(max_length=300, blank=True, help_text="The address that answered first")
    state = models.CharField(max_length=4, choices=STATES, blank=True, help_text="Empty before the first answer")
    status = models.PositiveSmallIntegerField(null=True, blank=True)
    reason = models.CharField(max_length=200, blank=True, help_text="What the last check found wrong")
    checked = models.DateTimeField(null=True, blank=True)
    answered = models.DateTimeField(null=True, blank=True, help_text="Last check with an answer")
    failed = models.DateTimeField(null=True, blank=True, help_text="First bad check, a second one decides")
    counted = models.DateTimeField(null=True, blank=True, help_text="Its last turn in WatchDay")
    next_at = models.DateTimeField(null=True, blank=True)
    cert_end = models.DateTimeField(null=True, blank=True)
    cert_start = models.DateTimeField(null=True, blank=True)
    cert_from = models.CharField(max_length=120, blank=True, help_text="Who gave it out")
    cert_note = models.CharField(max_length=200, blank=True)
    cert_checked = models.DateTimeField(null=True, blank=True)
    domain = models.CharField(max_length=253, blank=True, help_text="The part that was bought")
    domain_end = models.DateField(null=True, blank=True)
    domain_note = models.CharField(max_length=200, blank=True)
    domain_checked = models.DateTimeField(null=True, blank=True)
    domain_next = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.site.domain


class WatchDay(models.Model):
    # one check every four hours
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, db_index=False, related_name="watch_days")
    day = models.DateField()
    checks = models.PositiveSmallIntegerField(default=0)
    answered = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "day"], name="one_watch_day")]


class WatchPref(models.Model):
    # Account, Emails
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="watch_pref")
    site_checks = models.BooleanField(default=True)


class WatchPerson(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="watched")
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="watch_people")
    emails = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "site"], name="one_watch_person")]


class WatchEvent(models.Model):
    DOWN, CERT, DOMAIN = "down", "cert", "domain"
    KINDS = [(DOWN, "Site was down"), (CERT, "Certificate runs out"), (DOMAIN, "Domain runs out")]

    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="watch_events")
    kind = models.CharField(max_length=6, choices=KINDS)
    start = models.DateTimeField()
    end = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=200, blank=True)
    expires = models.DateField(null=True, blank=True)
    mark = models.SmallIntegerField(null=True, blank=True, help_text="Days left that caused this")

    class Meta:
        ordering = ["-start", "-id"]
        constraints = [models.UniqueConstraint(fields=["site", "kind", "expires", "mark"], condition=~Q(kind="down"),
                                               name="one_watch_warning")]


class WatchMail(models.Model):
    # one row, one email
    START, END = "start", "end"

    event = models.ForeignKey(WatchEvent, on_delete=models.CASCADE, related_name="mails")
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="watch_mails")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="watch_mails")
    part = models.CharField(max_length=5, choices=[(START, "Problem"), (END, "Solved")], default=START)
    claimed = models.DateTimeField(null=True, blank=True)
    sent = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, help_text="Why not emailed")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "user", "part"], name="one_watch_mail")]


class Registry(models.Model):
    # public list of domain registries
    servers = models.JSONField(default=dict)
    fetched = models.DateTimeField()
