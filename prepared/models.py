from django.db import models


class Report(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=40, help_text="sha1 of what was asked")
    version = models.CharField(max_length=40, help_text="sha1 of the data, settings and code behind it")
    ask = models.JSONField()
    body = models.BinaryField(help_text="Zipped JSON answer")
    ms = models.PositiveIntegerField(help_text="Time the live calculation took")
    made = models.DateTimeField(auto_now=True)
    used = models.DateField(help_text="Last day a page asked for it")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "key"], name="prepared_report_unique")]

    def __str__(self):
        return f"{self.site_id}: {self.ask.get('name')}"
