from django.conf import settings
from django.db import models


class Draft(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="drafts")
    page = models.TextField(blank=True, help_text="Address of the live page, empty for a new one")
    query = models.CharField(max_length=300, blank=True, help_text="What a new page is written for")
    title = models.CharField(max_length=300, blank=True)
    description = models.CharField(max_length=600, blank=True)
    html = models.TextField(blank=True, help_text="Cleaned by editor/clean.py")
    rev = models.PositiveIntegerField(default=1)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                           related_name="+")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated", "-id"]


class Version(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="draft_versions")
    draft = models.ForeignKey(Draft, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=300, blank=True)
    description = models.CharField(max_length=600, blank=True)
    html = models.TextField(blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                           related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number"]
        constraints = [models.UniqueConstraint(fields=["draft", "number"], name="editor_version_number")]
