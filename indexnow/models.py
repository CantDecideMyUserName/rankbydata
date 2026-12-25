from django.db import models
from django.db.models import Q


class IndexNow(models.Model):
    site = models.OneToOneField("tracker.Site", on_delete=models.CASCADE, related_name="indexnow")
    key = models.CharField(max_length=64, help_text="Public, it is in a file on the site")
    host = models.CharField(max_length=190, blank=True, help_text="Where the key file is")
    on = models.BooleanField(default=False)
    since = models.DateTimeField(null=True, blank=True, help_text="Older changes are not sent")
    checked_at = models.DateTimeField(null=True, blank=True, help_text="Key file last looked at")
    problem = models.CharField(max_length=300, blank=True)
    next_at = models.DateTimeField(null=True, blank=True, help_text="Nothing is sent before")

    def __str__(self):
        return f"{self.site_id}: {'on' if self.on else 'off'}"


class IndexNowPage(models.Model):
    NEW, CHANGED, MOVED, REMOVED, HAND = "new", "changed", "moved", "removed", "hand"
    WHY = [(NEW, "New page"), (CHANGED, "Changed"), (MOVED, "Moved"), (REMOVED, "Removed"), (HAND, "Added by you")]
    WAITING, SENT, REFUSED, DROPPED = "waiting", "sent", "refused", "dropped"
    STATES = [(WAITING, "Waiting"), (SENT, "Sent"), (REFUSED, "Refused"), (DROPPED, "Not sent")]

    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, db_index=False, related_name="indexnow_pages")
    url = models.TextField()
    url_hash = models.CharField(max_length=40)
    why = models.CharField(max_length=8, choices=WHY)
    found_at = models.DateTimeField()
    state = models.CharField(max_length=8, choices=STATES, default=WAITING)
    sent_at = models.DateTimeField(null=True, blank=True, help_text="Last try")
    code = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Their answer, empty: none")
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-found_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["site", "url_hash"], condition=Q(state="waiting"),
                                               name="indexnow_waits_once")]
        indexes = [models.Index(fields=["site", "state"], name="indexnow_site_state"),
                   models.Index(fields=["site", "sent_at"], name="indexnow_site_sent")]
