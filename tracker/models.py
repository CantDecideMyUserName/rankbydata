import hashlib
import re

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from . import profiles
from .analytics.rx import check
from .history import HistoryManager
from .zipped import ZippedJSONField


class LiveSites(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(trashed_at__isnull=True)


# sites a job may check
class Websites(LiveSites):
    def get_queryset(self):
        return super().get_queryset().filter(platform="")


class Site(models.Model):
    name = models.CharField(max_length=120)
    domain = models.CharField(max_length=190, unique=True)
    platform = models.CharField(max_length=20, blank=True, default="", db_default="",
                                help_text="Social profiles only, for example tiktok")
    gsc_property = models.CharField(max_length=190, blank=True)
    bing_site_url = models.CharField(max_length=190, blank=True)
    ga4_property = models.CharField(max_length=40, blank=True, help_text="properties/123")
    brand_regex = models.CharField(max_length=300, blank=True)
    brand_keywords = models.TextField(blank=True, help_text="Comma separated, contains match")
    active = models.BooleanField(default=True)
    tracking_window = models.PositiveSmallIntegerField(default=56, help_text="SEO test days before and after")
    brand_summary = models.TextField(blank=True, help_text="Short brand description, AI setup")
    google_conn = models.ForeignKey("GoogleConnection", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="sites", help_text="Empty: server bot file")
    bing_conn = models.ForeignKey("BingConnection", null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="sites", help_text="Empty: server key file")
    backfill_pending = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)
    trashed_at = models.DateTimeField(null=True, blank=True)
    trashed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    # trashed sites hidden everywhere
    objects = LiveSites()
    websites = Websites()
    all_objects = models.Manager()

    class Meta:
        ordering = ["name"]
        base_manager_name = "all_objects"

    def __str__(self):
        return self.name

    # a profile's domain is made up
    @property
    def label(self):
        return self.name if self.platform else self.domain

    @property
    def page_host(self):
        return profiles.page_host(self)

    @property
    def file_name(self):
        return profiles.file_name(self)

    def brand_pattern(self):
        if not self.brand_regex:
            return None
        try:
            return check(self.brand_regex, re.I)
        except re.error:
            return None

    def brand_terms(self):
        seen = []
        for t in self.brand_keywords.lower().split(","):
            t = " ".join(t.split())
            if t and t not in seen:
                seen.append(t)
        return seen


class KeywordGroup(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="groups")
    name = models.CharField(max_length=80)
    priority = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-priority", "order", "name"]
        unique_together = [("site", "name")]

    def __str__(self):
        return self.name


class Keyword(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="keywords")
    text = models.CharField(max_length=300)
    group = models.ForeignKey(KeywordGroup, null=True, blank=True, on_delete=models.SET_NULL, related_name="keywords")
    volume = models.PositiveIntegerField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["text"]
        unique_together = [("site", "text")]

    def save(self, *args, **kwargs):
        self.text = " ".join(self.text.lower().split())
        super().save(*args, **kwargs)


class DismissedSuggestion(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE)
    query = models.CharField(max_length=300)

    class Meta:
        unique_together = [("site", "query")]


class GscQueryDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    query = models.CharField(max_length=300)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager()

    class Meta:
        unique_together = [("site", "date", "query")]
        indexes = [models.Index(fields=["site", "query", "date"])]


class GscPageDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    page = models.CharField(max_length=600)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager()

    class Meta:
        unique_together = [("site", "date", "page")]


class GscSiteDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date")]


class GscQueryPageDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    query = models.CharField(max_length=300)
    page = models.CharField(max_length=600)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager()

    class Meta:
        unique_together = [("site", "date", "query", "page")]


class GscCountryDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    country = models.CharField(max_length=3, help_text="Lowercase ISO alpha-3, as GSC returns it")
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "country")]


class GscDeviceDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    device = models.CharField(max_length=10, help_text="DESKTOP, MOBILE or TABLET")
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "device")]


SEARCH_TYPES = [("discover", "Discover"), ("news", "News"), ("image", "Image"), ("video", "Video")]


class GscTypeSiteDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    search_type = models.CharField(max_length=8, choices=SEARCH_TYPES)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField(null=True, help_text="Discover has none")

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "search_type")]


class GscTypePageDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    search_type = models.CharField(max_length=8, choices=SEARCH_TYPES)
    page = models.CharField(max_length=600)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField(null=True, help_text="Discover has none")

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "search_type", "page")]


class TopicCluster(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="clusters")
    name = models.CharField(max_length=120)
    priority = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)
    rules = models.JSONField(default=list, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-priority", "order", "name"]
        unique_together = [("site", "name")]

    def __str__(self):
        return self.name


class ContentGroup(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="content_groups")
    name = models.CharField(max_length=120)
    priority = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)
    rules = models.JSONField(default=list, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-priority", "order", "name"]
        unique_together = [("site", "name")]

    def __str__(self):
        return self.name


class SavedFilter(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_filters")
    site = models.ForeignKey(Site, null=True, blank=True, on_delete=models.CASCADE, help_text="Empty = all sites")
    name = models.CharField(max_length=80)
    params = models.TextField(help_text="Filter part of the querystring, f= params only")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        unique_together = [("user", "site", "name")]

    def __str__(self):
        return self.name


class LiveCache(models.Model):
    key = models.CharField(max_length=64, unique=True, help_text="sha256 of the site and request")
    site = models.ForeignKey(Site, null=True, on_delete=models.CASCADE, related_name="+")
    created = models.DateTimeField(auto_now=True)
    expires = models.DateTimeField(default=timezone.now, db_index=True, help_text="Never read after this")
    payload = ZippedJSONField()


class BingQueryWeek(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    week = models.DateField(help_text="Date Bing gives the bucket")
    query = models.CharField(max_length=300)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "week", "query")]
        indexes = [models.Index(fields=["site", "query", "week"])]


class BingSiteDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date")]


class BingPageWeek(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    week = models.DateField(help_text="Date Bing gives the bucket")
    page = models.CharField(max_length=600)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "week", "page")]


class BingQueryPageWeek(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    week = models.DateField(help_text="Date Bing gives the bucket")
    query = models.CharField(max_length=300)
    page = models.CharField(max_length=600)
    clicks = models.PositiveIntegerField()
    impressions = models.PositiveIntegerField()
    position = models.FloatField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "week", "query", "page")]


class Ga4PageDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    page = models.CharField(max_length=600)
    channel = models.CharField(max_length=60)
    sessions = models.PositiveIntegerField()
    engaged = models.PositiveIntegerField()
    key_events = models.FloatField()
    views = models.PositiveIntegerField()
    revenue = models.FloatField(default=0)
    users = models.PositiveIntegerField(default=0, help_text="Daily active users, not additive")

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "page", "channel")]


class Ga4SourceDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    source = models.CharField(max_length=190)
    medium = models.CharField(max_length=60)
    sessions = models.PositiveIntegerField()
    engaged = models.PositiveIntegerField()
    key_events = models.FloatField()
    revenue = models.FloatField(default=0)
    users = models.PositiveIntegerField(default=0, help_text="Daily active users, not additive")

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "source", "medium")]


class Ga4SiteDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    sessions = models.PositiveIntegerField()
    engaged = models.PositiveIntegerField()
    key_events = models.FloatField()
    revenue = models.FloatField()
    users = models.PositiveIntegerField(help_text="Exact daily active users")
    views = models.PositiveIntegerField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date")]


class Ga4CountryDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    country = models.CharField(max_length=3, help_text="GA4 countryId, ISO alpha-2 upper; ZZ unknown")
    sessions = models.PositiveIntegerField()
    engaged = models.PositiveIntegerField()
    key_events = models.FloatField()
    revenue = models.FloatField()
    users = models.PositiveIntegerField(help_text="Daily active users, not additive")

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "country")]


class Ga4DeviceDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    device = models.CharField(max_length=20, help_text="GA4 deviceCategory, lowercase")
    sessions = models.PositiveIntegerField()
    engaged = models.PositiveIntegerField()
    key_events = models.FloatField()
    revenue = models.FloatField()
    users = models.PositiveIntegerField(help_text="Daily active users, not additive")

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "device")]


class Ga4EventDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    event_name = models.CharField(max_length=100)
    is_key_event = models.BooleanField(default=False)
    event_count = models.PositiveIntegerField()
    users = models.PositiveIntegerField(help_text="Daily active users, not additive")

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "event_name")]


class Ga4NotFoundDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False)
    date = models.DateField()
    page_path = models.CharField(max_length=600)
    page_title = models.CharField(max_length=300)
    source_medium = models.CharField(max_length=250)
    sessions = models.PositiveIntegerField()
    views = models.PositiveIntegerField()

    objects = HistoryManager(by="year")

    class Meta:
        unique_together = [("site", "date", "page_path", "page_title", "source_medium")]


class SyncRun(models.Model):
    SOURCES = [("gsc", "Google"), ("bing", "Bing"), ("ga4", "GA4"), ("clarity", "Clarity")]
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="runs")
    source = models.CharField(max_length=8, choices=SOURCES)
    started = models.DateTimeField(auto_now_add=True)
    finished = models.DateTimeField(null=True)
    start_date = models.DateField(null=True)
    end_date = models.DateField(null=True)
    rows = models.PositiveIntegerField(default=0)
    ok = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    dataset = models.CharField(max_length=20, blank=True, default="", help_text="Empty = core sync")
    done = models.PositiveSmallIntegerField(default=0, help_text="Percent, while it runs")

    class Meta:
        ordering = ["-started"]


class UserSitePref(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="site_prefs")
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="user_prefs")
    favourite = models.BooleanField(default=False)
    hidden = models.BooleanField(default=False)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("user", "site")]


PORTFOLIO_COLORS = ("#3b6fe8", "#0f9d76", "#e8710a", "#c0399e", "#7b61ff", "#d93025", "#00a3bf", "#5f6368")


class Portfolio(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="portfolios")
    name = models.CharField(max_length=60)
    color = models.CharField(max_length=7, default=PORTFOLIO_COLORS[0], help_text="#rrggbb")
    shared = models.BooleanField(default=False)
    shared_with = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="shared_portfolios")
    sites = models.ManyToManyField(Site, blank=True, related_name="portfolios")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "id"]
        unique_together = [("owner", "name")]

    def __str__(self):
        return self.name


class SiteMigration(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="site_migrations")
    name = models.CharField(max_length=60)
    from_site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="migrations_from")
    to_site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="migrations_to")
    shared = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "id"]
        unique_together = [("owner", "name")]
        constraints = [models.CheckConstraint(condition=~Q(from_site=F("to_site")), name="migration_two_sites")]

    def __str__(self):
        return self.name


class GoogleUpdate(models.Model):
    KINDS = [("core", "Core update"), ("spam", "Spam update"), ("other", "Other update")]
    external_id = models.CharField(max_length=64, unique=True, help_text="Status dashboard incident id")
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=8, choices=KINDS, default="other")
    start = models.DateField()
    end = models.DateField(null=True, blank=True, help_text="Empty while rolling out")
    url = models.URLField(max_length=300, blank=True)
    description = models.TextField(blank=True, help_text="Latest status text")
    fetched = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start", "name"]
        indexes = [models.Index(fields=["start"])]

    def __str__(self):
        return self.name


class Note(models.Model):
    SCOPES = [("site", "All pages"), ("pages", "Pages"), ("group", "Content group")]
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="notes")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="+")
    date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    scope = models.CharField(max_length=8, choices=SCOPES, default="site")
    pages = models.TextField(blank=True, help_text="One full URL or /path per line")
    content_group = models.ForeignKey(ContentGroup, null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="notes")
    read = models.JSONField(default=dict, blank=True, help_text="When Google first read each page after the note")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["site", "date"])]

    def __str__(self):
        return self.title

    def page_list(self):
        return [p.strip() for p in self.pages.splitlines() if p.strip()]


class OppAction(models.Model):
    KINDS = [("striking", "Striking distance"), ("cannibal", "Cannibalization"), ("decay", "Decaying page"),
             ("ctr", "CTR below benchmark"), ("lowvalue", "Low-value page")]
    STATUSES = [("done", "Done"), ("dismissed", "Dismissed")]
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="opp_actions")
    kind = models.CharField(max_length=10, choices=KINDS)
    key = models.TextField(help_text="Query or full page URL")
    key_hash = models.CharField(max_length=40, help_text="sha1 of key")
    status = models.CharField(max_length=10, choices=STATUSES)
    done_on = models.DateField(null=True, blank=True, help_text="Finish date, only when done")
    note = models.TextField(blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated", "-id"]
        constraints = [models.UniqueConstraint(fields=["site", "kind", "key_hash"], name="opp_action_unique")]

    def __str__(self):
        return f"{self.kind}: {self.key[:60]}"

    @staticmethod
    def hash_key(key):
        return hashlib.sha1(key.encode()).hexdigest()

    def save(self, *args, **kwargs):
        self.key_hash = self.hash_key(self.key)
        self.done_on = (self.done_on or timezone.localdate()) if self.status == "done" else None
        fields = kwargs.get("update_fields")
        if fields is not None:
            kwargs["update_fields"] = {*fields, "key_hash", "done_on"}
        super().save(*args, **kwargs)


def hash_secret(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


INDEX_STATUSES = [
    ("indexed", "Indexed"),
    ("crawled", "Crawled, not indexed"),
    ("discovered", "Discovered, not indexed"),
    ("unknown", "Unknown to Google"),
    ("excluded", "Excluded"),
    ("error", "Error"),
]


class IndexSetting(models.Model):
    site = models.OneToOneField(Site, on_delete=models.CASCADE, related_name="index_setting")
    enabled = models.BooleanField(default=False)
    daily_limit = models.PositiveIntegerField(default=500, help_text="Inspections a day, at most 2,000")
    max_pages = models.PositiveIntegerField(default=5000)
    quota_day = models.DateField(null=True, blank=True, help_text="Pacific date quota_used counts")
    quota_used = models.PositiveIntegerField(default=0, help_text="API calls on quota_day, failures too")
    discovered_at = models.DateTimeField(null=True, blank=True, help_text="Last sitemap refresh")
    last_run = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    updated = models.DateTimeField(auto_now=True)


class IndexSitemap(models.Model):
    ORIGINS = [("custom", "Added by you"), ("gsc", "Search Console"), ("robots", "robots.txt"),
               ("default", "/sitemap.xml")]
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="index_sitemaps")
    url = models.CharField(max_length=600)
    origin = models.CharField(max_length=8, choices=ORIGINS)
    selected = models.BooleanField(default=True)
    is_index = models.BooleanField(default=False, help_text="Sitemap index file")
    url_count = models.PositiveIntegerField(default=0)
    last_fetched = models.DateTimeField(null=True, blank=True)
    last_status = models.PositiveSmallIntegerField(null=True, blank=True, help_text="HTTP status")
    last_error = models.CharField(max_length=300, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["origin", "url"]
        unique_together = [("site", "url")]


class IndexPage(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False, related_name="index_pages")
    url = models.CharField(max_length=600)
    sitemap = models.ForeignKey(IndexSitemap, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="pages")
    first_seen = models.DateTimeField()
    last_seen_in_sitemap = models.DateTimeField(null=True, blank=True)
    sitemap_lastmod = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True, help_text="In a selected sitemap and inside max_pages")
    latest = models.ForeignKey("IndexInspection", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="+")
    last_attempt = models.DateTimeField(null=True, blank=True, help_text="Last Google check, failed ones too")

    class Meta:
        ordering = ["url"]
        unique_together = [("site", "url")]
        indexes = [models.Index(fields=["site", "active"])]

    def __str__(self):
        return self.url


class IndexInspection(models.Model):
    page = models.ForeignKey(IndexPage, on_delete=models.CASCADE, db_index=False, related_name="inspections")
    inspected_at = models.DateTimeField(help_text="First check that saw this state")
    checked_at = models.DateTimeField(help_text="Last check that saw this state")
    checks = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=10, choices=INDEX_STATUSES)
    previous_status = models.CharField(max_length=10, blank=True, help_text="Empty on a page's first row")
    verdict = models.CharField(max_length=24, blank=True)
    coverage_state = models.CharField(max_length=200, blank=True)
    indexing_state = models.CharField(max_length=40, blank=True)
    robots_state = models.CharField(max_length=40, blank=True)
    page_fetch_state = models.CharField(max_length=40, blank=True)
    last_crawl = models.DateTimeField(null=True, blank=True)
    google_canonical = models.CharField(max_length=600, blank=True)
    user_canonical = models.CharField(max_length=600, blank=True)
    rich_results = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-inspected_at", "-id"]
        indexes = [models.Index(fields=["page", "inspected_at"]), models.Index(fields=["inspected_at"])]


class IndexDay(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False, related_name="index_days")
    date = models.DateField()
    total = models.PositiveIntegerField(default=0)
    counts = models.JSONField(default=dict, help_text="status key to page count, plus pending")

    class Meta:
        ordering = ["date"]
        unique_together = [("site", "date")]


class AlertSetting(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alert_settings")
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="alert_settings")
    enabled = models.BooleanField(default=False)
    site_clicks = models.BooleanField(default=True)
    priority_groups = models.BooleanField(default=True)
    priority_clusters = models.BooleanField(default=True)
    tracked_keywords = models.BooleanField(default=True)
    drop_pct = models.PositiveSmallIntegerField(default=30)
    min_clicks = models.PositiveIntegerField(default=20, help_text="Smallest previous week that can fire")
    position_drop = models.PositiveSmallIntegerField(default=3)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("user", "site")]


class AlertEvent(models.Model):
    KINDS = [("site", "Whole site"), ("group", "Content group"), ("cluster", "Topic cluster"),
             ("keyword", "Tracked keyword")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alert_events")
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="alert_events")
    kind = models.CharField(max_length=8, choices=KINDS)
    key = models.TextField(blank=True, help_text="Group or cluster id, keyword text, empty for site")
    key_hash = models.CharField(max_length=40)
    label = models.CharField(max_length=300)
    metric = models.CharField(max_length=12, help_text="clicks or position")
    before = models.FloatField()
    after = models.FloatField()
    change_pct = models.FloatField(null=True, blank=True)
    window_start = models.DateField()
    window_end = models.DateField()
    fired_at = models.DateTimeField(auto_now_add=True)
    emailed_at = models.DateTimeField(null=True, blank=True)
    email_note = models.CharField(max_length=200, blank=True, help_text="Why not emailed")

    class Meta:
        ordering = ["-fired_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["user", "site", "kind", "key_hash", "metric", "window_end"],
                                               name="alert_event_unique")]

    def save(self, *args, **kwargs):
        self.key_hash = hashlib.sha1(self.key.encode()).hexdigest()
        super().save(*args, **kwargs)


class EmailPref(models.Model):
    MODES = [("all", "All emails"), ("custom", "Custom"), ("none", "None")]
    KINDS = ("weekly_indexing", "drop_alerts")
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="email_pref")
    mode = models.CharField(max_length=8, choices=MODES, default="all")
    weekly_indexing = models.BooleanField(default=True)
    drop_alerts = models.BooleanField(default=True)
    weekly_sent_for = models.DateField(null=True, blank=True, help_text="Monday of the last weekly email")
    updated = models.DateTimeField(auto_now=True)

    def wants(self, kind):
        if self.mode == "none":
            return False
        return self.mode == "all" or bool(getattr(self, kind))


class ShareLink(models.Model):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="share_links")
    token_hash = models.CharField(max_length=64, unique=True)
    prefix = models.CharField(max_length=8, help_text="Start of the token, to tell links apart")
    params = models.TextField(blank=True, help_text="Google tab querystring the link opens with")
    password = models.CharField(max_length=128, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created = models.DateTimeField(auto_now_add=True)
    revoked = models.DateTimeField(null=True, blank=True)
    last_viewed = models.DateTimeField(null=True, blank=True)
    views = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created", "-id"]
        constraints = [models.UniqueConstraint(fields=["site"], condition=Q(revoked__isnull=True),
                                               name="share_one_live_per_site")]

    hash_token = staticmethod(hash_secret)


class ApiKey(models.Model):
    LEVELS = [("read", "Read only"), ("change", "Read and change"), ("full", "Full admin")]
    RANK = {"read": 0, "change": 1, "full": 2}
    VIA = [("key", "Key made by hand"), ("app", "Signed in from an app")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=80)
    prefix = models.CharField(max_length=16, help_text="Shown in lists, e.g. rtk_a1b2c3d4")
    key_hash = models.CharField(max_length=64, unique=True)
    level = models.CharField(max_length=8, choices=LEVELS, default="read")
    limited = models.BooleanField(default=False, help_text="Only the sites below, even when none are left")
    sites = models.ManyToManyField(Site, blank=True, related_name="+")
    via = models.CharField(max_length=3, choices=VIA, default="key", db_default="key")
    client = models.ForeignKey("OAuthClient", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    app_name = models.CharField(max_length=80, blank=True, default="", db_default="", help_text="What the app calls itself")
    app_host = models.CharField(max_length=253, blank=True, default="", db_default="",
                                help_text="Where the app took the user back")
    created = models.DateTimeField(auto_now_add=True)
    last_used = models.DateTimeField(null=True, blank=True)
    revoked = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created", "-id"]

    hash_key = staticmethod(hash_secret)

    @property
    def can_write(self):
        return self.level != "read"

    def allows(self, level):
        return self.RANK[self.level] >= self.RANK[level]


class OAuthClient(models.Model):
    KINDS = [("registered", "Registered itself"), ("document", "Its client id is a web address")]
    client_id = models.CharField(max_length=300, unique=True)
    kind = models.CharField(max_length=10, choices=KINDS)
    name = models.CharField(max_length=80)
    redirect_uris = models.JSONField(default=list)
    created = models.DateTimeField(auto_now_add=True)
    fresh_until = models.DateTimeField(null=True, blank=True, help_text="Read the document again after this")
    last_used = models.DateTimeField(null=True, blank=True)


class OAuthCode(models.Model):
    code_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name="codes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    key = models.ForeignKey(ApiKey, null=True, on_delete=models.CASCADE, related_name="+",
                            help_text="The connection this code opened")
    redirect_uri = models.CharField(max_length=500)
    challenge = models.CharField(max_length=43)
    level = models.CharField(max_length=8, choices=ApiKey.LEVELS)
    limited = models.BooleanField(default=False)
    site_ids = models.JSONField(default=list)
    offline = models.BooleanField(default=False, help_text="The app asked for offline_access")
    expires = models.DateTimeField()
    used = models.DateTimeField(null=True)


class OAuthToken(models.Model):
    # one access and refresh pair
    key = models.ForeignKey(ApiKey, on_delete=models.CASCADE, related_name="tokens")
    access_hash = models.CharField(max_length=64, unique=True)
    access_until = models.DateTimeField()
    refresh_hash = models.CharField(max_length=64, unique=True)
    refresh_until = models.DateTimeField()
    offline = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)
    used = models.DateTimeField(null=True, help_text="When the refresh token was swapped")


class McpCall(models.Model):
    STATUSES = [("done", "Done"), ("preview", "Asked to confirm"), ("error", "Error")]
    key = models.ForeignKey(ApiKey, null=True, on_delete=models.SET_NULL, related_name="calls")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    tool = models.CharField(max_length=80)
    args = models.JSONField(default=dict, help_text="Secrets replaced with [hidden]")
    status = models.CharField(max_length=8, choices=STATUSES)
    level = models.CharField(max_length=8, choices=ApiKey.LEVELS, default="full")
    error = models.CharField(max_length=300, blank=True)
    created = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created", "-id"]


class AiSetupRun(models.Model):
    KINDS = [("full", "Full setup"), ("brand", "Branded keywords"), ("clusters", "Topic clusters"),
             ("groups", "Content groups"), ("summary", "Brand summary"), ("priorities", "Priorities")]
    STATUSES = [("queued", "Queued"), ("running", "Running"), ("done", "Done"), ("failed", "Failed")]
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="ai_runs")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    kind = models.CharField(max_length=10, choices=KINDS, default="full")
    status = models.CharField(max_length=8, choices=STATUSES, default="queued")
    created = models.DateTimeField(auto_now_add=True)
    finished = models.DateTimeField(null=True, blank=True)
    model = models.CharField(max_length=60, blank=True)
    input_stats = models.JSONField(default=dict, blank=True, help_text="queries, pages, chars sent")
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    output = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    applied = models.DateTimeField(null=True, blank=True)
    applied_items = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created", "-id"]


class GoogleConnection(models.Model):
    KEY, OAUTH = "key", "oauth"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="google_connections")
    name = models.CharField(max_length=80, blank=True)
    client_email = models.CharField(max_length=254)
    secret = models.TextField(help_text="Encrypted service account JSON, never sent to the browser")
    kind = models.CharField(max_length=10, choices=[(KEY, "Key file"), (OAUTH, "Google account")], default=KEY,
                            help_text="oauth: secret holds the refresh token")
    account_id = models.CharField(max_length=255, blank=True, help_text="Google account id, the sub claim")
    scopes = models.TextField(blank=True, help_text="Granted scopes, space separated")
    needs_reconnect = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    last_ok = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["created", "id"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "account_id"], condition=Q(kind="oauth"),
                                    name="one_google_account_per_owner"),
        ]

    def __str__(self):
        return self.client_email

    @property
    def live(self):
        return bool(self.secret) and not self.needs_reconnect

    def has_scope(self, scope):
        return self.kind == self.KEY or scope in self.scopes.split()


class BingConnection(models.Model):
    KEY, OAUTH = "key", "oauth"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bing_connections")
    name = models.CharField(max_length=80, blank=True)
    secret = models.TextField(help_text="Encrypted API key, never sent to the browser")
    kind = models.CharField(max_length=10, choices=[(KEY, "API key"), (OAUTH, "Bing account")], default=KEY, db_default=KEY,
                            help_text="oauth: secret holds the refresh token")
    needs_reconnect = models.BooleanField(default=False, db_default=False)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    last_ok = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["created", "id"]

    def __str__(self):
        return self.name or f"Bing {'account' if self.kind == self.OAUTH else 'key'} {self.pk}"

    @property
    def live(self):
        return bool(self.secret) and not self.needs_reconnect


class ClarityConnection(models.Model):
    site = models.OneToOneField(Site, on_delete=models.CASCADE, related_name="clarity")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="clarity_connections")
    project_id = models.CharField(max_length=40)
    secret = models.TextField(help_text="Encrypted API token, never sent to the browser")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    last_ok = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    calls_day = models.DateField(null=True, blank=True, help_text="UTC day that calls counts")
    calls = models.PositiveSmallIntegerField(default=0, help_text="Clarity allows 10 a day")

    class Meta:
        ordering = ["created", "id"]

    def __str__(self):
        return self.project_id


class AnalyticsPlace(models.Model):
    # Google counts for life, no name kept
    at = models.DateTimeField(auto_now_add=True)


class ClarityDay(models.Model):
    DIMS = [("site", "Site"), ("url", "Page"), ("device", "Device"), ("country", "Country"), ("source", "Source")]
    site = models.ForeignKey(Site, on_delete=models.CASCADE, db_index=False, related_name="clarity_days")
    project_id = models.CharField(max_length=40)
    date = models.DateField(help_text="UTC day holding most of the 24 hours")
    dim = models.CharField(max_length=8, choices=DIMS)
    key = models.CharField(max_length=600, blank=True)
    sessions = models.PositiveIntegerField(default=0)
    bots = models.PositiveIntegerField(default=0, help_text="Included in sessions")
    users = models.PositiveIntegerField(default=0)
    pages_per_session = models.FloatField(default=0)
    scroll = models.FloatField(null=True, help_text="Average depth, 0 to 100")
    total_time = models.PositiveIntegerField(default=0, help_text="Seconds, all sessions")
    active_time = models.PositiveIntegerField(default=0, help_text="Seconds, all sessions")
    friction = models.JSONField(default=dict, help_text="metric: [percent of sessions, count, sessions]")

    objects = HistoryManager(by="year")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "project_id", "date", "dim", "key"],
                                    name="one_clarity_row_per_day"),
        ]
