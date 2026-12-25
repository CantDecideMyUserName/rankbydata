from django.conf import settings
from django.db import models
from django.utils import timezone


class Removal(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="removal")
    closed = models.BooleanField(default=False, help_text="Login closed, data being deleted")
    asked = models.DateTimeField(auto_now_add=True)


class DataExport(models.Model):
    STATES = [("working", "Working"), ("ready", "Ready"), ("failed", "Failed")]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="data_export")
    state = models.CharField(max_length=8, choices=STATES, default="working")
    file = models.CharField(max_length=80, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    created = models.DateTimeField(default=timezone.now)
    finished = models.DateTimeField(null=True, blank=True)


class RateCounter(models.Model):
    key = models.CharField(max_length=64, unique=True)
    count = models.PositiveIntegerField(default=0)
    expires = models.DateTimeField(db_index=True)
