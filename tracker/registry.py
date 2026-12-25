SOURCES = ("google", "bing", "ga4")
LABELS = {"google": "Google", "bing": "Bing", "ga4": "GA4"}
ENGINES = {"google": "tracker.analytics", "bing": "tracker.analytics.bing", "ga4": "tracker.analytics.ga4"}
PAGE_URL = {"google": "rt:board", "bing": "rt:board_bing", "ga4": "rt:board_ga4"}


def connected(site, source):
    return bool({"google": site.gsc_property, "bing": site.bing_site_url, "ga4": site.ga4_property}[source])
