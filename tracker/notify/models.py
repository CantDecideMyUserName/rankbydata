from django.conf import settings
from django.db import models
from django.db.models import Q

MIN_IMPRESSIONS = 100


class AlertRule(models.Model):
    setting = models.OneToOneField("tracker.AlertSetting", on_delete=models.CASCADE, related_name="rule")
    min_impressions = models.PositiveIntegerField(default=MIN_IMPRESSIONS,
                                                  help_text="Impressions a keyword needs the week before")


class PageAlertPref(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="page_alert_pref")
    page_changes = models.BooleanField(default=True, help_text="Read together with EmailPref.mode")


class PageAlertSetting(models.Model):
    CRITICAL = "critical"
    IMPORTANT = "important"
    ALL = "all"
    LEVELS = [(CRITICAL, "Critical only"), (IMPORTANT, "Critical and important"), (ALL, "Everything")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="page_alert_settings")
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="page_alert_settings")
    dashboard = models.BooleanField(default=True, help_text="Show in the dashboard")
    enabled = models.BooleanField(default=False, help_text="Send by email")
    level = models.CharField(max_length=10, choices=LEVELS, default=IMPORTANT)
    broken_links = models.BooleanField(default=True)
    competitors = models.BooleanField(default=False)
    since = models.DateTimeField(null=True, blank=True, help_text="Checks finished before this are old news")
    looked_at = models.DateTimeField(null=True, blank=True, help_text="Checks of our own site up to here are settled")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "site"], name="page_alert_setting_one")]


# one for each check and person
class PageAlert(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="page_alerts")
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="page_alerts")
    run = models.ForeignKey("competitors.CheckRun", null=True, blank=True, on_delete=models.SET_NULL,
                            related_name="page_alerts", help_text="Empty for the daily alert about competitors")
    own = models.BooleanField(default=True, help_text="Our own site, not competitors")
    title = models.CharField(max_length=300)
    about = models.CharField(max_length=300, blank=True, help_text="The page that matters most")
    counts = models.JSONField(default=dict, blank=True, help_text="Pages by importance, links, file for robots.txt")
    unread = models.CharField(max_length=100, blank=True, help_text="Why the site could not be read")
    content = models.JSONField(default=dict, blank=True, help_text="What it says, kept as it was told")
    rank = models.PositiveSmallIntegerField(default=3, help_text="0 critical, 1 important, 2 broken links, 3 minor")
    created = models.DateTimeField()
    read_at = models.DateTimeField(null=True, blank=True, help_text="Empty while new in the dashboard")
    by_email = models.BooleanField(default=False, help_text="Email was on when it was found")
    claimed_at = models.DateTimeField(null=True, blank=True, help_text="A process is sending it, or died doing so")
    emailed_at = models.DateTimeField(null=True, blank=True)
    email_note = models.CharField(max_length=200, blank=True, help_text="Why not emailed")

    class Meta:
        ordering = ["-created", "-id"]
        indexes = [models.Index(fields=["user", "site", "-created"], name="page_alert_user_site"),
                   models.Index(fields=["user", "site"], condition=Q(read_at__isnull=True), name="page_alert_new")]


# what this person was told
class PageAlertItem(models.Model):
    alert = models.ForeignKey(PageAlert, on_delete=models.CASCADE, related_name="items")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    change = models.ForeignKey("competitors.Change", null=True, blank=True, on_delete=models.CASCADE,
                               related_name="+")
    target = models.ForeignKey("competitors.LinkTarget", null=True, blank=True, on_delete=models.CASCADE,
                               related_name="+")
    broke_at = models.DateTimeField(null=True, blank=True, help_text="When the link died or was added")
    mended = models.BooleanField(default=False, help_text="Works again or taken out, so the next break is new")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "change"], condition=Q(change__isnull=False),
                                    name="page_alert_change_once"),
            models.UniqueConstraint(fields=["user", "target", "broke_at"], condition=Q(target__isnull=False),
                                    name="page_alert_link_once"),
        ]
