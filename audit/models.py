from django.conf import settings
from django.db import models

CRITICAL, IMPORTANT, MINOR = "critical", "important", "minor"
LEVELS = [(CRITICAL, "Critical"), (IMPORTANT, "Important"), (MINOR, "Minor")]


class Audit(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="audits")
    check_run = models.PositiveBigIntegerField(help_text="Page check it reads, one audit for each")
    pages_read = models.DateTimeField(help_text="When that page check ended")
    finished = models.DateTimeField()
    pages = models.PositiveIntegerField(default=0)
    ran = models.JSONField(default=list, help_text="Kinds of problem looked for")
    first = models.JSONField(default=list, help_text="Kinds looked for the first time, never new")
    skipped = models.JSONField(default=dict, help_text="Kind to reason")
    notes = models.JSONField(default=dict, blank=True)
    start = models.DateField(null=True, blank=True, help_text="First day of the clicks used")
    end = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-check_run"]
        constraints = [models.UniqueConstraint(fields=["site", "check_run"], name="audit_site_run")]


class Problem(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, db_index=False, related_name="audit_problems")
    kind = models.CharField(max_length=30)
    url = models.TextField()
    url_hash = models.CharField(max_length=40)
    value = models.JSONField(default=dict, help_text="What was found on the page")
    level = models.CharField(max_length=10, choices=LEVELS)
    live = models.BooleanField(default=True, help_text="The address is one of the pages read")
    clicks = models.PositiveIntegerField(default=0)
    impressions = models.PositiveIntegerField(default=0)
    found = models.DateTimeField()
    found_in = models.ForeignKey(Audit, null=True, on_delete=models.SET_NULL, related_name="found")
    fixed = models.DateTimeField(null=True, blank=True)
    fixed_in = models.ForeignKey(Audit, null=True, blank=True, on_delete=models.SET_NULL, related_name="fixed")

    class Meta:
        ordering = ["kind", "url"]
        constraints = [models.UniqueConstraint(fields=["site", "kind", "url_hash"], name="audit_problem_page")]
        indexes = [models.Index(fields=["site", "fixed", "kind"], name="audit_problem_open")]


class Ignored(models.Model):
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="audit_ignored")
    kind = models.CharField(max_length=30)
    url = models.TextField(blank=True, help_text="Empty for the whole site")
    url_hash = models.CharField(max_length=40, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                           related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "url"]
        constraints = [models.UniqueConstraint(fields=["site", "kind", "url_hash"], name="audit_ignored_once")]
