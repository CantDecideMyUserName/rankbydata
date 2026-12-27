from django.http import JsonResponse
from django.urls import path

from moved import pairs
from tracker import access
from tracker.api.common import BadInput, api, body, get_site

LINES = 1000


def _json(request, site, **more):
    rows = pairs.listed(site)
    return JsonResponse({"ok": True, "rows": rows, "total": len(rows), "limit": pairs.LIMIT,
                         "can_edit": access.can_edit(request.user, site), **more})


def _lines(data):
    text = data.get("text")
    if text is None and "old" in data:
        old, new = data["old"], data.get("new")
        text = f"{old}\t{new}" if isinstance(old, str) and isinstance(new, str) else None
    if not isinstance(text, str) or not text.strip():
        raise BadInput("Add an old and a new address.")
    lines = [(n, line) for n, line in enumerate(text.splitlines(), 1) if line.strip()]
    if len(lines) > LINES:
        raise BadInput(f"Add up to {LINES:,} redirects at a time.")
    return lines


def _ids(data):
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
        raise BadInput("Pick at least one redirect.")
    return ids[:pairs.LIMIT]


@api(("GET", "POST", "DELETE"))
def redirects(request, domain):
    site = get_site(request.user, domain)
    if request.method == "GET":
        return _json(request, site)
    if not access.can_edit(request.user, site):
        raise BadInput("You can look at this site, but not change it.", code="read_only", status=403)
    data = body(request)
    if request.method == "DELETE":
        return _json(request, site, removed=pairs.remove(site, _ids(data)))
    lines = _lines(data)
    result = pairs.add(site, lines)
    if len(lines) == 1 and result["problems"]:
        raise BadInput(result["problems"][0]["message"], code="bad_redirect")
    return _json(request, site, **result)


urlpatterns = [path("s/<str:domain>/redirects/", redirects, name="redirects")]
