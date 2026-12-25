import secrets

from django.conf import settings
from django.db import models
from django.db.models import Q


class ReportDesign(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                              related_name="report_designs", help_text="Empty: the sites of the server itself")
    site = models.ForeignKey("tracker.Site", null=True, blank=True, on_delete=models.CASCADE,
                             related_name="report_designs", help_text="Empty: every site of the owner")
    enabled = models.BooleanField(default=False)
    name = models.CharField(max_length=60, blank=True)
    color = models.CharField(max_length=7, default="#1D4FD8")
    footer = models.CharField(max_length=160, blank=True)
    logo = models.BinaryField(null=True, blank=True, help_text="Always a PNG we made ourselves")
    logo_w = models.PositiveSmallIntegerField(default=0)
    logo_h = models.PositiveSmallIntegerField(default=0)
    logo_light = models.BooleanField(default=False)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner"], condition=Q(site=None, owner__isnull=False),
                                    name="report_design_one"),
            models.UniqueConstraint(fields=["site"], condition=Q(owner=None, site__isnull=False),
                                    name="report_design_server_site"),
            models.UniqueConstraint(fields=["owner", "site"], condition=Q(owner__isnull=False, site__isnull=False),
                                    name="report_design_one_per_site"),
        ]


class Portal(models.Model):
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="client_portals")
    name = models.CharField(max_length=80)
    sites = models.ManyToManyField("tracker.Site", related_name="client_portals")
    token_hash = models.CharField(max_length=64, unique=True)
    prefix = models.CharField(max_length=8, blank=True)
    params = models.TextField(blank=True)
    password = models.CharField(max_length=128, blank=True)
    views = models.PositiveIntegerField(default=0)
    last_viewed = models.DateTimeField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)


def make_secret():
    return secrets.token_urlsafe(24)


class ReportReader(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="report_readers")
    email = models.CharField(max_length=254)
    secret = models.CharField(max_length=40, unique=True, default=make_secret, help_text="In the unsubscribe link")
    stopped_at = models.DateTimeField(null=True, blank=True, help_text="Unsubscribed, never mailed")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "email"], name="report_reader_one")]


class ReportSchedule(models.Model):
    WEEKLY, MONTHLY = "weekly", "monthly"

    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="report_schedules")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="report_schedules")
    every = models.CharField(max_length=8, default=WEEKLY)
    day = models.PositiveSmallIntegerField(default=0, help_text="0 is Monday, or the day of the month")
    params = models.TextField(blank=True)
    subject = models.CharField(max_length=120, blank=True)
    message = models.TextField(blank=True)
    attach = models.BooleanField(default=True)
    on = models.BooleanField(default=True)
    ask = models.BooleanField(default=False, help_text="Wait for the user's OK")
    since = models.DateTimeField(help_text="Nothing is sent for days before this")
    waiting = models.CharField(max_length=20, blank=True, help_text="Why the due report is not out yet")
    readers = models.ManyToManyField(ReportReader, related_name="schedules")
    secret = models.CharField(max_length=40, default=make_secret, help_text="Signs the links in its emails")
    created = models.DateTimeField(auto_now_add=True)


class ReportDelivery(models.Model):
    schedule = models.ForeignKey(ReportSchedule, on_delete=models.CASCADE, related_name="deliveries")
    reader = models.ForeignKey(ReportReader, on_delete=models.CASCADE, related_name="deliveries")
    period = models.DateField(help_text="First day of the week or month")
    start = models.DateField()
    end = models.DateField()
    before = models.DateField(null=True, blank=True, help_text="First day compared with")
    before_end = models.DateField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    tried_at = models.DateTimeField(null=True, blank=True)
    tries = models.PositiveSmallIntegerField(default=0)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["schedule", "period", "reader"], name="report_delivery_once")]


class ReportHold(models.Model):
    WAITING, SEND, SKIP = "waiting", "send", "skip"

    schedule = models.ForeignKey(ReportSchedule, on_delete=models.CASCADE, related_name="holds")
    period = models.DateField(help_text="First day of the week or month")
    start = models.DateField()
    end = models.DateField()
    before = models.DateField(null=True, blank=True)
    before_end = models.DateField(null=True, blank=True)
    state = models.CharField(max_length=8, default=WAITING)
    note = models.TextField(blank=True, help_text="Goes on top of the email")
    created = models.DateTimeField(auto_now_add=True)
    asked_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)
    tried_at = models.DateTimeField(null=True, blank=True)
    tries = models.PositiveSmallIntegerField(default=0)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["schedule", "period"], name="report_hold_once")]
