from django.db import models

GROWING, STEADY, FALLING = "growing", "steady", "falling"
TRENDS = [(GROWING, "Growing"), (STEADY, "Steady"), (FALLING, "Falling")]


class SiteScore(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="scores", db_index=False)
    day = models.DateField(help_text="Last day counted")
    now = models.PositiveSmallIntegerField(null=True, blank=True)
    trend = models.CharField(max_length=8, blank=True, choices=TRENDS)
    reason = models.CharField(max_length=200, blank=True, help_text="Why there is no score")
    parts = models.JSONField(default=dict, blank=True, help_text="The four lengths of time behind it")
    starred = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Starred page groups only")
    starred_trend = models.CharField(max_length=8, blank=True, choices=TRENDS)
    starred_reason = models.CharField(max_length=200, blank=True)
    rules = models.CharField(max_length=40, blank=True, help_text="Starred groups it was counted with")
    version = models.PositiveSmallIntegerField(default=0, help_text="Formulas it was counted with")
    made = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-day"]
        unique_together = [("site", "day")]

    def __str__(self):
        return f"{self.site} {self.day}: {self.now if self.now is not None else self.reason}"
