from django.http import JsonResponse
from django.urls import path
from django.views.decorators.debug import sensitive_variables

from accounts.ratelimit import too_many
from datakeys import account, asks, jobs, keys, linkboard, live, places, research, site
from datakeys.models import DataJob, LiveSetting
from tracker.api.common import BadInput, api, body, get_site

SAVES = (10, 600)


def _answer(data, status=200):
    res = JsonResponse(data, status=status)
    res["Cache-Control"] = "no-store"
    return res


def _slow(user):
    if too_many("data-key", user.pk, *SAVES):
        raise BadInput("You have tried this many times. Wait 10 minutes, then try again.", code="too_many", status=429)


@sensitive_variables("data")
@api(("GET", "PUT", "PATCH", "DELETE"))
def account_keys(request):
    user = request.user
    if request.method != "GET":
        data = body(request)
        tool = data.get("tool") if isinstance(data.get("tool"), str) else ""
        if request.method == "PUT":
            _slow(user)
            keys.save(user, tool, data.get("fields"), data.get("limit"))
        elif request.method == "DELETE":
            keys.remove(user, tool)
        elif "job" in data:
            keys.choose(user, data["job"] if isinstance(data["job"], str) else "", tool)
        else:
            keys.set_limit(user, tool, data.get("limit"))
    return _answer(account.page(user))


@api(("POST",))
def account_check(request):
    data = body(request)
    _slow(request.user)
    try:
        keys.check(request.user, data.get("tool") if isinstance(data.get("tool"), str) else "")
    except BadInput as e:
        # the page shows the new state
        return _answer({**account.page(request.user), "problem": str(e)})
    return _answer(account.page(request.user))


def _asked(where, data):
    job = data.get("job")
    return job, asks.read(where, job if isinstance(job, str) else "", data, live.setting(where))


@api(("POST",))
def quote(request, domain):
    where, data = get_site(request.user, domain), body(request)
    out = jobs.quote(request.user, where, *_asked(where, data), again=data.get("again") is True)[0]
    return _answer({"ok": True, **out})


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


@api(("POST",))
def start(request, domain):
    where, data = get_site(request.user, domain), body(request)
    row, out = jobs.start(request.user, where, *_asked(where, data), again=data.get("again") is True,
                          seen=_number(data.get("price")))
    return _answer({"ok": True, "job": jobs.as_json(row) if row else None, "quote": out}, 201 if row else 200)


@api(("GET", "DELETE"))
def one_job(request, domain, pk):
    where = get_site(request.user, domain)
    row = DataJob.objects.filter(site=where, pk=pk).first()
    if row is None:
        raise BadInput("Not found.", code="not_found", status=404)
    if request.method == "DELETE":
        if not keys.may_spend(request.user, where):
            raise BadInput("Only people who can change this site can stop this.", code="not_allowed", status=403)
        jobs.stop(row)
        row.refresh_from_db()
    return _answer({"ok": True, "job": jobs.as_json(row)})


def _setting(row):
    return {"country": row.country, "language": row.language, "device": row.device, "depth": row.depth, "every": row.every,
            "country_name": places.ALL[row.country].name, "language_name": places.LANGUAGES[row.language],
            "next": row.next_run.isoformat() if row.next_run else None, "last": row.last_run.isoformat() if row.last_run else None,
            "error": row.error}


def _places():
    return {"countries": [[p.code, p.name] for p in places.ALL.values()], "languages": sorted(places.LANGUAGES.items(), key=lambda x: x[1])}


@api(("GET", "PUT"))
def positions(request, domain):
    where = get_site(request.user, domain)
    if request.method == "PUT":
        jobs.may_start(request.user, where)
        live.change(request.user, where, body(request))
    row, owner = live.setting(where), keys.holder(request.user, where)
    return _answer({
        "ok": True, "keys": site.state(request.user, where, "positions", "volume"), "setting": _setting(row),
        "uses": live.per_month(where, owner, row), "rows": live.board(where, row), "numbers": live.numbers(where, owner, row),
        "jobs": [jobs.as_json(j) for j in site.shown_jobs(where, "positions", "volume")], **_places(),
        "every": list(LiveSetting.EVERY.items()), "devices": list(LiveSetting.DEVICES.items()), "depths": list(LiveSetting.DEPTHS)})


@api(("GET",))
def position(request, domain, pk):
    return _answer({"ok": True, **live.one(get_site(request.user, domain), pk)})


@api(("GET",))
def keyword_research(request, domain):
    where = get_site(request.user, domain)
    names = {"questions": "ideas", "site": "site_keywords", "gap": "compare"}
    return _answer({"ok": True, **research.board(request.user, where, live.setting(where), request.GET), **_places(),
                    "limits": list(asks.LIMITS),
                    "jobs": [jobs.as_json(j) for j in site.shown_jobs(where, names.get(request.GET.get("show"), "ideas"))]})


@api(("GET",))
def backlinks(request, domain):
    where, part = get_site(request.user, domain), request.GET.get("part")
    if part:
        return _answer({"ok": True, **linkboard.rows(request.user, where, part)})
    return _answer({"ok": True, **linkboard.board(request.user, where), "limits": list(asks.LIMITS),
                    "jobs": [jobs.as_json(j) for j in site.shown_jobs(where, "backlinks", "authority")]})


urlpatterns = [
    path("account/data-keys/", account_keys, name="data_keys"),
    path("account/data-keys/check/", account_check, name="data_keys_check"),
    path("s/<str:domain>/data-quote/", quote, name="data_quote"),
    path("s/<str:domain>/data-jobs/", start, name="data_jobs"),
    path("s/<str:domain>/data-jobs/<int:pk>/", one_job, name="data_job"),
    path("s/<str:domain>/live-positions/", positions, name="live_positions"),
    path("s/<str:domain>/live-positions/<int:pk>/", position, name="live_position"),
    path("s/<str:domain>/keyword-research/", keyword_research, name="keyword_research"),
    path("s/<str:domain>/backlink-data/", backlinks, name="backlink_data"),
]
