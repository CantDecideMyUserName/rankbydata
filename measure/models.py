from django.conf import settings
from django.db import models
from django.utils import timezone

from competitors.packed import PackedJSONField
from tracker.models import Site


class SpeedSite(models.Model):
    site = models.OneToOneField(Site, on_delete=models.CASCADE, related_name="speed")
    origin = models.CharField(max_length=300, blank=True)
    # visits per device, parts of 1
    split = models.JSONField(default=dict, blank=True)
    asked = models.DateTimeField(null=True, blank=True)
    checked = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=200, blank=True)


class SpeedRecord(models.Model):
    PHONE, DESKTOP = "PHONE", "DESKTOP"
    DEVICES = [(PHONE, "Phone"), (DESKTOP, "Desktop")]

    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="speed_records")
    # empty: the whole site
    url = models.CharField(max_length=600, blank=True)
    device = models.CharField(max_length=7, choices=DEVICES)
    # oldest first, {"end", "lcp": [p75, good, middling, slow]}
    weeks = models.JSONField(default=list, blank=True)
    has_data = models.BooleanField(default=False)
    checked = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = [("site", "url", "device")]


class AnswerKey(models.Model):
    # besides the Ask AI key
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="answer_keys")
    company = models.CharField(max_length=20)
    secret = models.TextField(help_text="Encrypted key, never sent to the browser")
    hint = models.CharField(max_length=8, blank=True, help_text="Last characters of the key")
    added = models.DateTimeField(default=timezone.now)
    last_ok = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        unique_together = [("user", "company")]


class AnswerSite(models.Model):
    site = models.OneToOneField(Site, on_delete=models.CASCADE, related_name="answer_setup")
    # pays when the site has no owner
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                           related_name="+")
    on = models.BooleanField(default=False)
    # {"claude": "claude-opus-5-6"}
    companies = models.JSONField(default=dict, blank=True)
    every = models.PositiveSmallIntegerField(default=7, help_text="Days between two answers")
    limit = models.PositiveIntegerField(default=100, help_text="Calls in one month")
    country = models.CharField(max_length=2, blank=True)
    names = models.JSONField(default=list, blank=True)
    tone = models.BooleanField(default=False, help_text="Read how the answers speak about the site")
    # {"claude": "ai_no_credit"}
    problems = models.JSONField(default=dict, blank=True)
    month = models.CharField(max_length=7, blank=True)
    used = models.PositiveIntegerField(default=0, help_text="Calls made in that month")
    asked = models.DateTimeField(null=True, blank=True)
    checked = models.DateTimeField(null=True, blank=True)


class AnswerPrompt(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="answer_prompts")
    text = models.CharField(max_length=300)
    added = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["pk"]
        unique_together = [("site", "text")]


class Answer(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False, related_name="answers")
    prompt = models.ForeignKey(AnswerPrompt, on_delete=models.CASCADE, db_index=False, related_name="answers")
    company = models.CharField(max_length=20)
    model = models.CharField(max_length=100, blank=True)
    at = models.DateTimeField(default=timezone.now)
    text = models.TextField(blank=True)
    # declined or cut short
    error = models.CharField(max_length=30, blank=True)
    named = models.BooleanField(default=False)
    cited = models.BooleanField(default=False)
    place = models.PositiveSmallIntegerField(null=True, blank=True)
    places = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Length of that list")
    searched = models.BooleanField(default=False)
    # [{"url", "title", "own"}]
    sources = PackedJSONField(default=list, blank=True)
    # good, neutral, bad, or unclear
    tone = models.CharField(max_length=8, blank=True)
    tone_text = models.CharField(max_length=600, blank=True)

    class Meta:
        indexes = [models.Index(fields=["site", "at"], name="answer_site_at"),
                   models.Index(fields=["prompt", "company", "at"], name="answer_prompt_at")]
