from django.conf import settings
from django.db import models
from django.db.models import Q

from competitors.packed import PackedJSONField
from tracker.models import Site

MICRO = 1_000_000


class DataKey(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="data_keys")
    tool = models.CharField(max_length=40)
    secret = models.TextField(help_text="Encrypted fields, never sent to the browser")
    hint = models.CharField(max_length=8, blank=True, help_text="Last characters of the key")
    limit = models.PositiveBigIntegerField(null=True, blank=True, help_text="Per month, millionths of the tool's unit")
    added = models.DateTimeField()
    checked = models.BooleanField(default=False, help_text="The tool accepted it")
    last_ok = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    balance = models.JSONField(null=True, blank=True)
    balance_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "tool"], name="one_key_per_tool")]

    def __str__(self):
        return self.tool


class DataChoice(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="data_choices")
    job = models.CharField(max_length=20)
    tool = models.CharField(max_length=40)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "job"], name="one_tool_per_job")]

    def __str__(self):
        return f"{self.job}: {self.tool}"


class DataMonth(models.Model):
    # outlives the key and the site
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="data_months")
    tool = models.CharField(max_length=40)
    month = models.CharField(max_length=7)
    used = models.BigIntegerField(default=0, help_text="Millionths of the tool's unit")
    held = models.BigIntegerField(default=0, help_text="Kept for running jobs")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "tool", "month"], name="one_total_per_month")]

    def __str__(self):
        return f"{self.tool} {self.month}"


class DataJob(models.Model):
    WAITING, RUNNING, DONE, FAILED, STOPPED = "waiting", "running", "done", "failed", "stopped"
    OPEN = (WAITING, RUNNING)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="data_jobs",
                             help_text="Whose key pays")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="data_jobs")
    tool = models.CharField(max_length=40)
    job = models.CharField(max_length=20)
    ask = models.JSONField(default=dict)
    ask_hash = models.CharField(max_length=64)
    planned = models.BooleanField(default=False, help_text="Started by the schedule")
    state = models.CharField(max_length=10, default=WAITING)
    stop = models.BooleanField(default=False)
    error_code = models.CharField(max_length=30, blank=True)
    error = models.CharField(max_length=300, blank=True)
    total = models.PositiveIntegerField(default=0, help_text="Questions to ask")
    done = models.PositiveIntegerField(default=0)
    month = models.CharField(max_length=7)
    estimate = models.BigIntegerField(default=0)
    held = models.BigIntegerField(default=0)
    used = models.BigIntegerField(default=0)
    created = models.DateTimeField()
    beat = models.DateTimeField()
    finished = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created", "-pk"]
        indexes = [models.Index(fields=["user", "-created"], name="data_job_user"),
                   models.Index(fields=["state"], name="data_job_state")]
        # a double click pays once
        constraints = [models.UniqueConstraint(fields=["site", "job", "ask_hash"], name="one_open_job",
                                               condition=Q(state__in=("waiting", "running")))]

    def __str__(self):
        return f"{self.tool} {self.job}"


class Saved(models.Model):
    # a hidden relation is not exported
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False, related_name="%(class)s_rows")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+",
                             help_text="Whose key paid")
    tool = models.CharField(max_length=40)
    got = models.DateTimeField()
    expires = models.DateTimeField(null=True, blank=True, db_index=True, help_text="From the tool's terms")

    class Meta:
        abstract = True


class DataResult(Saved):
    job = models.CharField(max_length=20)
    ask = models.JSONField(default=dict)
    ask_hash = models.CharField(max_length=64)
    data = PackedJSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "tool", "job", "ask_hash"], name="one_saved_answer")]
        indexes = [models.Index(fields=["user", "tool", "job", "ask_hash"], name="data_result_ask")]

    def __str__(self):
        return self.job


class KeywordNumbers(Saved):
    text = models.CharField(max_length=300)
    country = models.CharField(max_length=2)
    language = models.CharField(max_length=5)
    volume = models.PositiveBigIntegerField(null=True, blank=True)
    difficulty = models.PositiveSmallIntegerField(null=True, blank=True)
    cpc = models.FloatField(null=True, blank=True, help_text="US dollars")
    more = models.JSONField(default=dict, help_text="Months, trend, intent, competition, features")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "tool", "country", "language", "text"],
                                               name="one_number_per_word")]
        indexes = [models.Index(fields=["user", "tool", "country", "language", "text"], name="data_numbers_word")]

    def __str__(self):
        return self.text


class LivePosition(Saved):
    text = models.CharField(max_length=300)
    country = models.CharField(max_length=2)
    language = models.CharField(max_length=5)
    device = models.CharField(max_length=7)
    day = models.DateField()
    depth = models.PositiveSmallIntegerField()
    position = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Empty: not in the results checked")
    url = models.CharField(max_length=2000, blank=True)
    live = models.BooleanField(default=True, help_text="False: from the tool's own saved results")
    results = PackedJSONField(default=list)
    features = models.JSONField(default=list)

    class Meta:
        ordering = ["-got", "-pk"]
        indexes = [models.Index(fields=["site", "text", "-got"], name="data_live_word")]

    def __str__(self):
        return self.text


class LiveSetting(models.Model):
    HAND, WEEKLY, DAILY = "hand", "weekly", "daily"
    EVERY = {HAND: "By hand", WEEKLY: "Weekly", DAILY: "Daily"}
    DEVICES = {"desktop": "Computer", "mobile": "Phone"}
    DEPTHS = (10, 20, 50, 100)

    site = models.OneToOneField(Site, on_delete=models.CASCADE, related_name="live_setting")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    country = models.CharField(max_length=2)
    language = models.CharField(max_length=5)
    device = models.CharField(max_length=7, default="desktop")
    depth = models.PositiveSmallIntegerField(default=20)
    every = models.CharField(max_length=6, default=HAND)
    next_run = models.DateTimeField(null=True, blank=True, db_index=True)
    last_run = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)

    def __str__(self):
        return self.every
