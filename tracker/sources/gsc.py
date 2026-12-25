from urllib.parse import quote

from .google import get, post

PAGE = 25000
API_TYPE = {"web": "web", "discover": "discover", "news": "googleNews", "image": "image", "video": "video", "ai": "web"}


def list_properties():
    data = get("https://www.googleapis.com/webmasters/v3/sites")
    # unverified: anyone can add any domain
    return [e["siteUrl"] for e in data.get("siteEntry", [])
            if e.get("permissionLevel") != "siteUnverifiedUser"
            and e["siteUrl"].startswith(("sc-domain:", "http://", "https://"))]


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
        if search_type == "ai":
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
