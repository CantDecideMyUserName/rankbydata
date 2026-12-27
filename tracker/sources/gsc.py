from urllib.parse import quote

from tracker import profiles

from .google import get, post

PAGE = 25000
API_TYPE = {"web": "web", "discover": "discover", "news": "googleNews", "image": "image", "video": "video", "ai": "web",
            "ai_disc": "discover"}
AI_TYPES = ("ai", "ai_disc")


def list_properties():
    data = get("https://www.googleapis.com/webmasters/v3/sites")
    # unverified: anyone can add any domain
    return [profiles.read(e) for e in data.get("siteEntry", [])
            if e.get("permissionLevel") != "siteUnverifiedUser"
            and e["siteUrl"].startswith(("sc-domain:", "http://", "https://", profiles.PREFIX))]


# profiles may lack some tables
def ask(site, *args, **kwargs):
    try:
        return list(fetch(site.gsc_property, *args, **kwargs))
    except RuntimeError as e:
        if site.platform and str(e).startswith("400"):
            return []
        raise


def query_url(prop):
    return f"https://www.googleapis.com/webmasters/v3/sites/{quote(prop, safe='')}/searchAnalytics/query"


# "all" adds fresh, unfinished days
def fetch(prop, start, end, dims, search_type="web", filters=None, row_limit=None, data_state="all", retry=None):
    url = query_url(prop)
    row = 0
    while True:
        size = PAGE if row_limit is None else min(PAGE, row_limit - row)
        if size <= 0:
            return
        body = {
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "dimensions": list(dims),
            "type": API_TYPE.get(search_type, search_type),
            "rowLimit": size,
            "startRow": row,
        }
        if search_type in AI_TYPES:
            body["scope"] = "generativeAi"
        if filters:
            body["dimensionFilterGroups"] = [{"groupType": "and", "filters": [dict(f) for f in filters]}]
        if data_state:
            body["dataState"] = data_state
        rows = post(url, body, **(retry or {})).get("rows", [])
        yield from rows
        if len(rows) < size:
            return
        row += len(rows)
