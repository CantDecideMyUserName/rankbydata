from django.db import models
from django.utils import timezone


class Redirect(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, db_index=False, related_name="redirects")
    old = models.CharField(max_length=600)
    new = models.CharField(max_length=600)
    added = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-id"]
        constraints = [models.UniqueConstraint(fields=["site", "old"], name="moved_old_once")]

    def __str__(self):
        return f"{self.old} to {self.new}"
