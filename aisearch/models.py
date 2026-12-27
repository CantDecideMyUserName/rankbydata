from django.db import models

from tracker.history import HistoryManager
from tracker.models import Site


# totals and pages: GscType tables, search_type "ai" or "ai_disc"
class AiCountryDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    country = models.CharField(max_length=3)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "country")]


class AiDeviceDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    device = models.CharField(max_length=10)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "device")]


# the AI features inside Discover
class AiDiscoverCountryDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    country = models.CharField(max_length=3)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "country")]
