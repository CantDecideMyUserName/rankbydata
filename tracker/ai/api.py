from django.db import transaction
from django.http import JsonResponse
from django.urls import reverse

from ask import keys
from teams.rules import TOO_LOW

from ..api.common import BadInput, api, body, get_site
from ..access import MEMBER, RANK, can_edit, roles_on, sites_for
from ..models import AiSetupRun, GscPageDay, GscQueryDay
from . import gate, quick, setup

MAX_SITES = 200


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def run_brief(run):
    return {"id": run.pk, "kind": run.kind, "kind_label": setup.KIND_LABELS.get(run.kind, run.kind),
            "status": run.status, "created": _iso(run.created), "finished": _iso(run.finished),
            "applied": _iso(run.applied), "quick": run.model == quick.MODEL}


def run_json(run):
    return {**run_brief(run), "error": run.error, "model": run.model, "input_stats": run.input_stats,
            "tokens_in": run.tokens_in, "tokens_out": run.tokens_out, "output": run.output,
            "applied_items": run.applied_items}


def status_json(site, user, limit=20):
    setup.expire(site)
    runs = list(AiSetupRun.objects.filter(site=site)[:limit])
    return {
        "ok": True,
        "setup": gate.status(user, site),
        "privacy": setup.privacy(user, site),
        "kinds": [list(k) for k in AiSetupRun.KINDS],
        "busy": AiSetupRun.objects.filter(site=site, status__in=setup.ACTIVE).exists(),
        "runs": [run_brief(r) for r in runs],
    }


def _run(site, pk):
    run = AiSetupRun.objects.filter(site=site, pk=pk).first()
    if run is None:
        raise BadInput("Not found.", code="not_found", status=404)
    return run


@api(("GET",))
def status(request, domain):
    return JsonResponse(status_json(get_site(request.user, domain), request.user))


@api(("GET", "POST"))
def runs(request, domain):
    site = get_site(request.user, domain)
    if request.method == "GET":
        data = status_json(site, request.user)
        return JsonResponse({"ok": True, "busy": data["busy"], "runs": data["runs"]})
    data = body(request)
    auto = data.get("auto", False)
    if not isinstance(auto, bool):
        raise BadInput("auto must be true or false.")
    run = setup.start(site, request.user, data.get("kind", "full"), auto=auto)
    return JsonResponse({"ok": True, "run": run_json(run)}, status=202)


@api(("GET",))
def run(request, domain, pk):
    site = get_site(request.user, domain)
    setup.expire(site)
    return JsonResponse({"ok": True, "run": run_json(_run(site, pk))})


@api(("POST",))
def apply(request, domain, pk):
    site = get_site(request.user, domain)
    setup.expire(site)
    target = _run(site, pk)
    applied = setup.apply(target, body(request), request.user)
    return JsonResponse({"ok": True, "applied": applied, "run": run_json(target)})


@api(("GET", "POST"))
def quick_setup(request, domain):
    site = get_site(request.user, domain)
    if request.method == "GET":
        return JsonResponse({"ok": True, "output": quick.suggest(site)})
    return JsonResponse({"ok": True, "run": run_json(quick.create_run(site, request.user))}, status=201)


def has_data(site):
    return GscQueryDay.objects.filter(site=site).exists() or GscPageDay.objects.filter(site=site).exists()


def all_sites(user):
    rows, empty = [], []
    sites = list(sites_for(user).filter(active=True).select_related("google_conn", "bing_conn").order_by("domain"))
    roles = roles_on(user, sites)
    for site in sites:
        if RANK[roles[site.pk]] < RANK[MEMBER]:
            continue
        if not has_data(site):
            empty.append(site.domain)
            continue
        rows.append({"domain": site.domain, "name": site.name,
                     "quick": reverse("rt:api:ai_quick", args=[site.domain]),
                     "ai_page": reverse("rt:settings_ai", args=[site.domain]),
                     "brand": reverse("rt:settings_brand", args=[site.domain]),
                     "clusters": reverse("rt:settings_clusters", args=[site.domain]),
                     "groups": reverse("rt:settings_groups", args=[site.domain])})
    return {"sites": rows, "empty": empty, "setup": gate.status(user), "privacy": setup.privacy(user),
            "urls": {"apply": reverse("rt:api:setup_apply"), "ai": reverse("rt:api:setup_ai")}}


@api(("GET",))
def setup_sites(request):
    return JsonResponse({"ok": True, **all_sites(request.user)})


def _domains(user, value, label):
    if not isinstance(value, (dict, list)) or len(value) > MAX_SITES:
        raise BadInput(f"{label} must list at most {MAX_SITES} sites.")
    if not all(isinstance(d, str) for d in value):
        raise BadInput(f"{label} must list site domains.")
    if not value:
        raise BadInput("Tick at least one site.")
    found = {s.domain: s for s in sites_for(user).filter(domain__in=list(value), active=True)}
    missing = [d for d in value if d not in found]
    if missing:
        raise BadInput(f"Site not found: {missing[0]}.", code="not_found", status=404)
    if not all(can_edit(user, s) for s in found.values()):
        raise BadInput(TOO_LOW, code="forbidden", status=403)
    return found


@api(("POST",))
def setup_apply(request):
    picks = body(request).get("sites")
    found = _domains(request.user, picks, "sites")
    results = {}
    for domain, site in found.items():
        try:
            results[domain] = {"ok": True, "applied": quick.apply_named(site, request.user, picks[domain])}
        except BadInput as e:
            results[domain] = {"ok": False, "error": str(e)}
    return JsonResponse({"ok": True, "results": results})


@api(("POST",))
def setup_ai(request):
    status = gate.status(request.user)
    if not status["ready"]:
        raise setup.off(status)
    found = _domains(request.user, body(request).get("domains"), "domains")
    # a team shares its owner's runs
    holders = {domain: keys.holder(request.user, site).pk for domain, site in found.items()}
    left = {holders[domain]: setup.left(request.user, site) for domain, site in found.items()}
    if left and all(n == 0 for n in left.values()):
        raise setup.limit_reached()
    results, ready = {}, []
    for domain, site in found.items():
        url = reverse("rt:settings_ai", args=[domain])
        try:
            mine = gate.status(request.user, site)
            if not mine["ready"]:
                raise setup.off(mine)
            setup.precheck(site, "full")
            setup.expire(site)
            if AiSetupRun.objects.filter(site=site, status__in=setup.ACTIVE).exists():
                raise BadInput("A setup is already running for this site. Wait for it to finish.")
            holder = holders[domain]
            if left[holder] == 0:
                raise setup.limit_reached()
            if left[holder]:
                left[holder] -= 1
            ready.append(site)
            results[domain] = {"ok": True, "queued": True, "url": url}
        except BadInput as e:
            results[domain] = {"ok": False, "error": str(e), "url": url}
    if ready:
        # 3 at a time
        transaction.on_commit(lambda: setup.start_many(ready, request.user))
    return JsonResponse({"ok": True, "results": results})
