from django.conf import settings

DEFAULTS = {
    "USER_AGENT": "RankByDataBot/1.0",
    "ICONS": True,
    "MAX_PAGES": 5000,
    "MAX_TRACKED_PAGES": 20000,
    "DELAY": 1.5,
    "MAX_DELAY": 60.0,
    "TIMEOUT": 20,
    "REQUEST_SECONDS": 30,
    "MAX_BYTES": 5 * 1024 * 1024,
    "SITEMAP_MAX_BYTES": 20 * 1024 * 1024,
    "MAX_SITEMAPS": 50,
    "MAX_REDIRECTS": 5,
    "RETRIES": 2,
    "MAX_CONSECUTIVE_ERRORS": 10,
    "MAX_RUN_SECONDS": 3 * 3600,
    # all at once fit JOB_MEMORY
    "CHECK_MEMORY": 450 * 1024 * 1024,
    "KILL_MARGIN": 30 * 60,
    # under TimeoutStartSec
    "JOB_SECONDS": 11 * 3600 + 30 * 60,
    "JOB_CHECKS": 4,
    "MAX_RUNNING": 4,
    "MAX_RUNNING_ACCOUNT": 2,
    "MAX_COMPETITORS": 50,
    "SITEWIDE_PAGES": 10,
    "SITEWIDE_RATIO": 0.2,
    "SITEWIDE_FLOOR": 3,
    "SNAPSHOT_KEEP": 5,
    "MAX_TEXT_CHARS": 200_000,
    "MAX_FIELD_CHARS": 10_000,
    "MAX_HEADINGS": 20_000,
    "MAX_HEADING_CHARS": 200_000,
    "MAX_NODES": 300_000,
    "MAX_STEPS": 100_000_000,
    "TRIAGE_URL": "https://api.deepseek.com/chat/completions",
    "TRIAGE_MODEL": "deepseek-flash",
    "TRIAGE_BATCH": 10,
    "TRIAGE_LINE_CHARS": 200,
    "TRIAGE_LINES_PER_FIELD": 20,
    "TRIAGE_MAX_ITEMS": 200,
    "TRIAGE_MAX_CHARS": 60_000,
}


def get(name):
    return getattr(settings, "COMPETITORS_" + name, DEFAULTS[name])
