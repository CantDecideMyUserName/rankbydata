from datetime import date
from urllib.parse import quote, urlencode

from django.urls import get_script_prefix


def _day(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _spoken(start, end):
    if start == end:
        return f"{end.day} {end:%b %Y}"
    first = f"{start.day} {start:%b}" + ("" if start.year == end.year else f" {start.year}")
    return f"{first} to {end.day} {end:%b %Y}"


def page(site, slug, label, body=None, compare=None, filters=(), kind="web"):
    rng = (body or {}).get("range") or {}
    start, end = _day(rng.get("start")), _day(rng.get("end"))
    q = []
    if start and end:
        q = [("range", "custom"), ("start", start.isoformat()), ("end", end.isoformat())]
        label = f"{label}, {_spoken(start, end)}"
        if compare:
            q.append(("cmp", compare))
    if kind != "web":
        q.append(("type", kind))
    q += [("f", f) for f in filters]
    href = f"{get_script_prefix()}{quote(site.domain)}/{slug}/"
    return {"label": label, "href": f"{href}?{urlencode(q)}" if q else href}
