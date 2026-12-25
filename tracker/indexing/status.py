from urllib.parse import quote

STATUSES = [
    {"id": "indexed", "label": "Indexed", "color": "#7fd19a"},
    {"id": "crawled", "label": "Crawled - currently not indexed", "color": "#f5c977"},
    {"id": "discovered", "label": "Discovered - currently not indexed", "color": "#ef9c9c"},
    {"id": "unknown", "label": "URL is unknown to Google", "color": "#8fd3ec"},
    {"id": "excluded", "label": "Excluded", "color": "#c4c9d0"},
    {"id": "error", "label": "Error", "color": "#d93025"},
]
PENDING = {"id": "pending", "label": "Pending inspection", "color": "#e5e7eb"}
IDS = [s["id"] for s in STATUSES]
LABELS = {s["id"]: s["label"] for s in STATUSES + [PENDING]}
# problems worth fixing; excluded is often deliberate
NOT_INDEXED = ("crawled", "discovered", "unknown", "error")
ERROR_FETCH = {"SOFT_404", "NOT_FOUND", "SERVER_ERROR", "ACCESS_DENIED", "ACCESS_FORBIDDEN", "REDIRECT_ERROR",
               "BLOCKED_4XX", "INTERNAL_CRAWL_ERROR", "INVALID_URL"}


def plain(text):
    return (text or "").replace("\u2013", "-").replace("\u2014", "-")


def _norm(text):
    return " ".join(plain(text).lower().split())


def status_of(result):
    cov = _norm(result.get("coverage_state"))
    if (result.get("verdict") or "").upper() == "PASS" or cov.startswith(("submitted and indexed", "indexed")):
        return "indexed"
    fetch = (result.get("page_fetch_state") or "").upper()
    if fetch in ERROR_FETCH or any(k in cov for k in ("404", "5xx", "server error", "soft 404")):
        return "error"
    if cov.startswith("crawled - currently not indexed"):
        return "crawled"
    if cov.startswith("discovered - currently not indexed"):
        return "discovered"
    if cov.startswith("url is unknown to google"):
        return "unknown"
    return "excluded"


def inspect_link(prop, url):
    if not prop:
        return ""
    return ("https://search.google.com/search-console/inspect?resource_id="
            f"{quote(prop, safe='')}&id={quote(url, safe='')}")
