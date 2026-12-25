import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone


def new_uid():
    return f"msg_{secrets.token_hex(16)}"


class Channel(models.Model):
    SLACK, TEAMS, DISCORD, TELEGRAM, WEBHOOK = "slack", "teams", "discord", "telegram", "webhook"
    KINDS = [(SLACK, "Slack"), (TEAMS, "Microsoft Teams"), (DISCORD, "Discord"), (TELEGRAM, "Telegram"),
             (WEBHOOK, "Webhook")]
    DROPS, PAGES, COMPETITORS, INDEXING, UPTIME = "drops", "pages", "competitors", "indexing", "uptime"
    ALERTS = [(DROPS, "Drops"), (PAGES, "Page changes"), (COMPETITORS, "Competitor changes"),
              (INDEXING, "Indexing, every Monday"), (UPTIME, "Site checks")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alert_channels")
    kind = models.CharField(max_length=8, choices=KINDS)
    name = models.CharField(max_length=80)
    secret = models.TextField(help_text="Encrypted address")
    signing = models.TextField(blank=True, help_text="Encrypted signing secret, webhooks only")
    hint = models.CharField(max_length=120, help_text="Host and last four characters, or bot and chat")
    alerts = models.JSONField(default=list, help_text="Keys of ALERTS")
    limited = models.BooleanField(default=False, help_text="Only the sites below, even when none are left")
    sites = models.ManyToManyField("tracker.Site", blank=True, related_name="+")
    paused = models.BooleanField(default=False)
    off_at = models.DateTimeField(null=True, blank=True, help_text="Switched off after failures")
    off_note = models.CharField(max_length=200, blank=True)
    since = models.DateTimeField(default=timezone.now, help_text="Alerts before this are old news")
    fails = models.PositiveIntegerField(default=0, help_text="Tries in a row that failed")
    fail_since = models.DateTimeField(null=True, blank=True)
    last_ok = models.DateTimeField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created", "id"]

    @property
    def on(self):
        return not self.paused and self.off_at is None


class Delivery(models.Model):
    WAITING, SENT, FAILED, UNSURE, SKIPPED = "waiting", "sent", "failed", "unsure", "skipped"
    STATES = [(WAITING, "Waiting"), (SENT, "Sent"), (FAILED, "Failed"), (UNSURE, "No answer, it may have arrived"),
              (SKIPPED, "Not sent")]

    channel = models.ForeignKey(Channel, on_delete=models.CASCADE, related_name="deliveries")
    uid = models.CharField(max_length=40, unique=True, default=new_uid, help_text="Same on every try")
    alert = models.CharField(max_length=12, blank=True, help_text="Key of Channel.ALERTS, empty for a test")
    title = models.CharField(max_length=300)
    message = models.JSONField(default=dict)
    sites = models.ManyToManyField("tracker.Site", blank=True, related_name="+")
    state = models.CharField(max_length=8, choices=STATES, default=WAITING)
    tries = models.PositiveSmallIntegerField(default=0)
    next_try = models.DateTimeField(default=timezone.now)
    claimed_at = models.DateTimeField(null=True, blank=True, help_text="A process is sending it, or died doing so")
    status = models.PositiveSmallIntegerField(null=True, blank=True, help_text="HTTP status of the last answer")
    note = models.CharField(max_length=200, blank=True, help_text="Why the last try failed")
    created = models.DateTimeField(default=timezone.now)
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created", "-id"]
        indexes = [models.Index(fields=["state", "next_try"], name="hook_delivery_due")]


# outlives the delivery
class Told(models.Model):
    channel = models.ForeignKey(Channel, on_delete=models.CASCADE, related_name="told")
    ref = models.CharField(max_length=80, help_text="drop:<id>, page:<id> or week:<monday>:<site id>")
    created = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["channel", "ref"], name="hook_told_once")]
