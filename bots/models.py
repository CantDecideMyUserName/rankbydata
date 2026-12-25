from django.db import models

CLOUDFLARE, LOG = "cloudflare", "log"
SOURCES = [(CLOUDFLARE, "Cloudflare"), (LOG, "Server log")]
REAL, SAYS, FAKE = "real", "says", "fake"
PROOFS = [(REAL, "Address checked"), (SAYS, "Says it is"), (FAKE, "Another address")]


class BotCloudflare(models.Model):
    site = models.OneToOneField("tracker.Site", on_delete=models.CASCADE, related_name="bot_cloudflare")
    zone = models.CharField(max_length=40)
    zone_name = models.CharField(max_length=253)
    plan = models.CharField(max_length=80, blank=True)
    secret = models.TextField(help_text="Encrypted token, never sent to the browser")
    login = models.BooleanField(default=False, help_text="Connected by logging in, not with a token")
    until = models.DateTimeField(null=True, blank=True, help_text="A login is renewed before this")
    created = models.DateTimeField(auto_now_add=True)
    read_to = models.DateField(null=True, blank=True, help_text="Last whole day counted, UTC")
    last_ok = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)

    def __str__(self):
        return self.zone_name


class BotLog(models.Model):
    # the file itself is never kept
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="bot_logs")
    added = models.DateTimeField()
    first_at = models.DateTimeField()
    last_at = models.DateTimeField()
    lines = models.PositiveIntegerField(default=0)
    visits = models.PositiveIntegerField(default=0, help_text="Lines of known bots")
    skipped = models.PositiveIntegerField(default=0, help_text="Bot lines counted before")

    class Meta:
        ordering = ["-added", "-id"]


class BotCount(models.Model):
    source = models.CharField(max_length=10, choices=SOURCES)
    date = models.DateField()
    bot = models.CharField(max_length=30)
    proof = models.CharField(max_length=4, choices=PROOFS, default=SAYS)
    status = models.PositiveSmallIntegerField(help_text="The answer the bot got")
    visits = models.PositiveIntegerField(default=0)

    class Meta:
        abstract = True


class BotDay(BotCount):
    # kept for good
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="bot_days")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "source", "date", "bot", "proof", "status"], name="one_bot_day")]


class BotPage(BotCount):
    # the busiest pages of a day
    site = models.ForeignKey("tracker.Site", on_delete=models.CASCADE, related_name="bot_pages")
    path = models.TextField()
    path_hash = models.CharField(max_length=40)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "source", "date", "bot", "proof", "status", "path_hash"],
                                               name="one_bot_page")]


class BotRange(models.Model):
    # public address lists of the bots
    key = models.CharField(max_length=30, unique=True)
    nets = models.JSONField(default=list)
    fetched = models.DateTimeField()

    def __str__(self):
        return self.key
