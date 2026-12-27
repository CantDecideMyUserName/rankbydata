import hashlib
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from .packed import PackedJSONField, PackedTextField


def normalize_domain(value):
    value = (value or "").strip().lower()
    if "://" not in value:
        value = "//" + value
    try:
        host = (urlsplit(value).hostname or "").rstrip(".")
        return host.encode("idna").decode("ascii")
    except ValueError:
        return ""


def site_hosts(domain):
    bare = domain[4:] if domain.startswith("www.") else domain
    return {bare, "www." + bare}


def url_hash(url):
    return hashlib.sha1(url.encode("utf-8")).hexdigest()


def _path_and_query(url):
    parts = urlsplit(url)
    return (parts.path or "/") + ("?" + parts.query if parts.query else "")


def normalize_prefix(value):
    value = (value or "").strip()
    if "://" in value:
        value = urlsplit(value).path
    if not value.startswith("/"):
        value = "/" + value
    return value


def _fits(text, pattern):
    first, *middle, last = pattern.split("*")
    at, end = len(first), len(text) - len(last)
    if at > end or not text.startswith(first) or not text.endswith(last):
        return False
    for part in middle:
        at = text.find(part, at, end)
        if at < 0:
            return False
        at += len(part)
    return True


def url_matches_pattern(url, pattern):
    pattern = pattern.strip()
    if not pattern:
        return False
    if "://" in pattern:
        pattern = _path_and_query(pattern)
    target = _path_and_query(url)
    # only * is a wildcard
    if "*" in pattern:
        return _fits(target, pattern)
    # leading slash means path prefix
    if pattern.startswith("/"):
        return target.startswith(pattern)
    return pattern in target


def matches_scope(url, rules):
    prefixes = rules.get("prefixes") or []
    if prefixes:
        path = urlsplit(url).path or "/"
        if not any(path.startswith(p) for p in prefixes):
            return False
    return not any(url_matches_pattern(url, p) for p in rules.get("patterns") or [])


class Competitor(models.Model):
    SCOPE_ALL = "all"
    SCOPE_PREFIXES = "prefixes"
    SCOPE_CHOICES = [(SCOPE_ALL, "Entire website"), (SCOPE_PREFIXES, "Chosen sections")]

    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="competitors")
    name = models.CharField(max_length=120)
    domain = models.CharField(max_length=190)
    is_own_site = models.BooleanField(default=False)
    scope = models.CharField(max_length=10, choices=SCOPE_CHOICES, default=SCOPE_ALL)
    scope_prefixes = models.JSONField(default=list, blank=True)
    max_pages = models.PositiveIntegerField(null=True, blank=True)
    active = models.BooleanField(default=True)
    # first check asked, no place free
    waiting = models.DateTimeField(null=True, blank=True, editable=False)
    links_compared = models.DateTimeField(null=True, editable=False, help_text="Links between its pages were last compared")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_own_site", "name"]
        constraints = [
            models.UniqueConstraint(fields=["site", "domain"], name="competitor_site_domain"),
            models.UniqueConstraint(
                fields=["site"], condition=Q(is_own_site=True), name="competitor_one_own_site"
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        self.domain = normalize_domain(self.domain)
        if "." not in self.domain:
            raise ValidationError({"domain": "Enter a domain like example.com"})

    def save(self, *args, **kwargs):
        self.domain = normalize_domain(self.domain)
        self.scope_prefixes = [normalize_prefix(p) for p in self.scope_prefixes or [] if p.strip()]
        super().save(*args, **kwargs)

    @classmethod
    def monitor_own_site(cls, site):
        obj, _ = cls.objects.get_or_create(
            site=site,
            is_own_site=True,
            defaults={"name": site.name, "domain": site.domain},
        )
        return obj

    @property
    def hosts(self):
        return site_hosts(self.domain)

    @property
    def home_url(self):
        return "https://%s/" % self.domain

    def live_pages(self):
        return self.pages.filter(is_file=False, removed_at__isnull=True, last_checked__isnull=False)

    def rules(self):
        return ExclusionRule.objects.filter(site_id=self.site_id).filter(
            Q(competitor__isnull=True) | Q(competitor=self)
        )

    def url_patterns(self):
        return [r.value for r in self.rules() if r.kind == ExclusionRule.URL]

    def css_selectors(self):
        return [r.value for r in self.rules() if r.kind == ExclusionRule.SELECTOR]

    def scope_rules(self, patterns=None):
        prefixes = self.scope_prefixes if self.scope == self.SCOPE_PREFIXES else []
        if patterns is None:
            patterns = self.url_patterns()
        return {"prefixes": list(prefixes or []), "patterns": sorted(patterns)}

    def in_scope(self, url, patterns=None):
        return matches_scope(url, self.scope_rules(patterns))


class ExclusionRule(models.Model):
    URL = "url"
    SELECTOR = "selector"
    KIND_CHOICES = [(URL, "URL pattern"), (SELECTOR, "CSS selector")]

    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="competitor_exclusions")
    competitor = models.ForeignKey(
        Competitor, null=True, blank=True, on_delete=models.CASCADE, related_name="exclusions"
    )
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    value = models.CharField(max_length=500)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "value"]

    def __str__(self):
        return "%s: %s" % (self.kind, self.value)


class MonitoredPage(models.Model):
    competitor = models.ForeignKey(Competitor, on_delete=models.CASCADE, db_index=False, related_name="pages")
    url = models.TextField()
    url_hash = models.CharField(max_length=40)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField(null=True, blank=True)
    last_checked = models.DateTimeField(null=True, blank=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    last_status = models.PositiveSmallIntegerField(null=True, blank=True)
    last_redirect_to = models.TextField(blank=True)
    last_hash = models.CharField(max_length=64, blank=True)
    etag = models.CharField(max_length=300, blank=True)
    last_modified = models.CharField(max_length=100, blank=True)
    pending_new = models.BooleanField(default=False)
    is_file = models.BooleanField(default=False, help_text="robots.txt, not a page")
    tried_at = models.DateTimeField(null=True, blank=True, help_text="Last request, answered or not")
    trouble = models.CharField(max_length=20, blank=True, help_text="What is wrong since the last request")
    trouble_checks = models.PositiveSmallIntegerField(default=0, help_text="Checks in a row with this trouble")
    trouble_told = models.BooleanField(default=False)
    in_sitemap = models.BooleanField(null=True, help_text="Listed there at the last check")
    links_read = models.BooleanField(default=False, help_text="Its links were read at least once")
    links_gone = models.BooleanField(default=False, db_default=False, help_text="Removed or redirected when links were last compared")

    class Meta:
        ordering = ["url"]
        constraints = [
            models.UniqueConstraint(fields=["competitor", "url_hash"], name="page_competitor_url"),
        ]

    def __str__(self):
        return self.url

    def save(self, *args, **kwargs):
        self.url_hash = url_hash(self.url)
        super().save(*args, **kwargs)

    def latest_snapshot(self):
        return self.snapshots.order_by("-fetched_at", "-id").first()


class Snapshot(models.Model):
    page = models.ForeignKey(MonitoredPage, on_delete=models.CASCADE, db_index=False, related_name="snapshots")
    fetched_at = models.DateTimeField()
    http_status = models.PositiveSmallIntegerField()
    redirect_to = models.TextField(blank=True)
    title = models.TextField(blank=True)
    meta_description = models.TextField(blank=True)
    canonical = models.TextField(blank=True)
    headings = models.JSONField(default=list, blank=True)
    main_text = PackedTextField(blank=True)
    robots = models.CharField(max_length=300, blank=True, help_text="Meta robots and X-Robots-Tag")
    hreflang = PackedJSONField(default=list, blank=True, help_text="[language, address]")
    schema = PackedJSONField(default=list, blank=True, help_text="Structured data, one line per value")
    social = PackedJSONField(default=list, blank=True, help_text="[og or twitter name, value]")
    images = PackedJSONField(default=list, blank=True, help_text="[address, alt text, place]")
    links = PackedJSONField(default=list, blank=True, help_text="[address, link text, place]")
    word_count = models.PositiveIntegerField(null=True, blank=True)
    rest = PackedJSONField(default=dict, blank=True, help_text="Marks of the rows cut from a long list")
    version = models.PositiveSmallIntegerField(default=1, help_text="Which fields were read")
    content_hash = models.CharField(max_length=64)

    class Meta:
        ordering = ["-fetched_at", "-id"]
        indexes = [models.Index(fields=["page", "-fetched_at"], name="snapshot_page_time")]


class CheckRun(models.Model):
    SOURCE_CHOICES = [("sitemap", "Sitemap"), ("crawl", "Link crawl")]

    competitor = models.ForeignKey(Competitor, on_delete=models.CASCADE, db_index=False, related_name="runs")
    started = models.DateTimeField()
    finished = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, blank=True)
    baseline = models.BooleanField(default=False)
    pages_found = models.PositiveIntegerField(default=0)
    pages_checked = models.PositiveIntegerField(default=0)
    pages_failed = models.PositiveIntegerField(default=0)
    partial = models.BooleanField(default=False)
    capped = models.BooleanField(default=False)
    failures = models.JSONField(default=list, blank=True)
    note = models.CharField(max_length=300, blank=True)
    discovery = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-started"]
        indexes = [models.Index(fields=["competitor", "-started"], name="run_competitor_time")]


class Change(models.Model):
    NEW_PAGE = "new_page"
    UPDATED = "updated"
    REMOVED = "removed"
    STATUS_CHANGE = "status_change"
    LINKS = "links"
    KIND_CHOICES = [
        (NEW_PAGE, "New page"),
        (UPDATED, "Updated"),
        (REMOVED, "Removed"),
        (STATUS_CHANGE, "Status change"),
        (LINKS, "Internal links"),
    ]
    MEANINGFUL = "meaningful"
    AUTOMATED = "automated"
    UNKNOWN = "unknown"
    LABEL_CHOICES = [(MEANINGFUL, "Meaningful"), (AUTOMATED, "Automated"), (UNKNOWN, "Unknown")]
    CRITICAL = "critical"
    IMPORTANT = "important"
    MINOR = "minor"
    SEVERITY_CHOICES = [(CRITICAL, "Critical"), (IMPORTANT, "Important"), (MINOR, "Minor")]

    competitor = models.ForeignKey(Competitor, on_delete=models.CASCADE, db_index=False, related_name="changes")
    page = models.ForeignKey(MonitoredPage, on_delete=models.CASCADE, related_name="changes")
    check_run = models.ForeignKey(CheckRun, on_delete=models.CASCADE, related_name="changes")
    kind = models.CharField(max_length=15, choices=KIND_CHOICES)
    detected_at = models.DateTimeField()
    field_stats = models.JSONField(default=dict, blank=True)
    diff = PackedJSONField(default=dict, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    before = models.ForeignKey(Snapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    after = models.ForeignKey(Snapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    diff_hash = models.CharField(max_length=64, blank=True, db_index=True)
    sitewide_group = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    triage_label = models.CharField(max_length=12, choices=LABEL_CHOICES, default=UNKNOWN)
    triage_summary = models.CharField(max_length=300, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default=MINOR)
    broken_links = models.PositiveIntegerField(default=0, help_text="Links this change broke")
    pages = models.PositiveIntegerField(default=1, help_text="Pages with this change, when one row stands for many")
    page_ids = PackedJSONField(default=list, blank=True, help_text="Those pages, empty for the whole site")

    class Meta:
        ordering = ["-detected_at", "-id"]
        indexes = [
            models.Index(fields=["competitor", "-detected_at"], name="change_competitor_time"),
            models.Index(fields=["competitor", "reviewed_at"], name="change_competitor_review"),
        ]


class TriageCache(models.Model):
    diff_hash = models.CharField(max_length=64, unique=True)
    label = models.CharField(max_length=12, choices=Change.LABEL_CHOICES)
    summary = models.CharField(max_length=300, blank=True)
    model = models.CharField(max_length=60)
    created = models.DateTimeField(auto_now_add=True)


class LinkTarget(models.Model):
    UNCHECKED = "unchecked"
    OK = "ok"
    BROKEN = "broken"
    REDIRECT = "redirect"
    UNSURE = "unsure"
    STATE_CHOICES = [
        (UNCHECKED, "Not checked yet"),
        (OK, "Works"),
        (BROKEN, "Broken"),
        (REDIRECT, "Redirects"),
        (UNSURE, "Could not check"),
    ]

    competitor = models.ForeignKey(Competitor, on_delete=models.CASCADE, db_index=False, related_name="link_targets")
    url = models.TextField()
    url_hash = models.CharField(max_length=40)
    internal = models.BooleanField(default=False)
    page = models.ForeignKey(
        MonitoredPage, null=True, blank=True, on_delete=models.SET_NULL, related_name="link_targets"
    )
    state = models.CharField(max_length=10, choices=STATE_CHOICES, default=UNCHECKED)
    status = models.PositiveSmallIntegerField(null=True, blank=True)
    reason = models.CharField(max_length=60, blank=True)
    redirect_to = models.TextField(blank=True)
    hops = models.PositiveSmallIntegerField(default=0)
    checked_at = models.DateTimeField(null=True, blank=True)
    state_since = models.DateTimeField(null=True, blank=True)
    broken_by = models.ForeignKey(Change, null=True, blank=True, on_delete=models.SET_NULL, related_name="broke")
    ignored = models.BooleanField(default=False)
    pages = models.PositiveIntegerField(default=0, help_text="Pages linking to it, counted by each check")
    missing_since = models.DateTimeField(null=True, help_text="No such website since")

    class Meta:
        ordering = ["url"]
        constraints = [models.UniqueConstraint(fields=["competitor", "url_hash"], name="link_target_url")]
        indexes = [models.Index(fields=["competitor", "state"], name="link_target_state")]

    def save(self, *args, **kwargs):
        self.url_hash = url_hash(self.url)
        super().save(*args, **kwargs)


class PageLink(models.Model):
    MAIN = "main"
    NAV = "nav"
    PLACE_CHOICES = [(MAIN, "In the content"), (NAV, "Menu or footer")]

    page = models.ForeignKey(MonitoredPage, on_delete=models.CASCADE, db_index=False, related_name="links_out")
    target = models.ForeignKey(LinkTarget, on_delete=models.CASCADE, db_index=False, related_name="links_in")
    anchor = models.CharField(max_length=300, blank=True)
    place = models.CharField(max_length=5, choices=PLACE_CHOICES, default=MAIN)
    nofollow = models.BooleanField(default=False)
    first_seen = models.DateTimeField()
    removed_at = models.DateTimeField(null=True, blank=True)
    pending = models.SmallIntegerField(default=0, db_default=0, help_text="1 new, -1 gone since links were last compared")
    added_by = models.ForeignKey(Change, null=True, blank=True, on_delete=models.SET_NULL, related_name="links_added")
    removed_by = models.ForeignKey(
        Change, null=True, blank=True, on_delete=models.SET_NULL, related_name="links_removed"
    )

    class Meta:
        ordering = ["page", "target"]
        constraints = [models.UniqueConstraint(fields=["page", "target"], name="page_link_target")]
        indexes = [models.Index(fields=["target", "removed_at"], name="page_link_in")]
