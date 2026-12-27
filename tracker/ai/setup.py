import json
import logging
import math
import queue
import re
import threading
import time
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Max, Sum
from django.utils import timezone

from ask.scrub import hide_all

from ..analytics.dates import data_bounds
from ..analytics.filters import url_path
from ..analytics.rx import MAX_LEN
from ..api import crud, engine
from ..api.common import BadInput
from ..models import AiSetupRun, ContentGroup, GscPageDay, GscQueryDay, Site, TopicCluster
from . import client, gate, prompts

log = logging.getLogger(__name__)

QUERY_CAP = 300
PAGE_CAP = 200
CHAR_CAP = 60000
DAYS = 90
MAX_ITEMS = 20
MAX_TERMS = 20
SUMMARY_MAX = 600
STALE = timedelta(minutes=10)
BULK_WORKERS = 3
ACTIVE = ("queued", "running")
KIND_LABELS = dict(AiSetupRun.KINDS)
PARTS = {
    "full": ("brand_summary", "clusters", "groups"),
    "brand": ("brand",),
    "summary": ("summary",),
    "clusters": ("clusters",),
    "groups": ("groups",),
    "priorities": ("priorities",),
}
MODELS = {"cluster": TopicCluster, "group": ContentGroup}
PLURAL = {"cluster": "clusters", "group": "groups"}
PRIVACY = (f"We send {{name}} your site name, your top {QUERY_CAP} queries and top {PAGE_CAP} pages from the "
           f"last {DAYS} days with their clicks and impressions, and your current brand words, topics "
           "and sections. Nothing else.")
TIMED_OUT = "Timed out. Try again."
SCOPE = "ai-setup"
HUB_NAME = "Hub pages"
_PATH_SAFE = re.compile(r"[^A-Za-z0-9_/-]")


def _rows(model, field, site, start, end, cap):
    return list(model.objects.filter(site=site, date__gte=start, date__lte=end).values(field)
                .annotate(c=Sum("clicks"), i=Sum("impressions")).order_by("-c", "-i", field)[:cap])


def _rule_text(rules):
    out = []
    for r in rules or []:
        if not isinstance(r, dict):
            continue
        value = r.get("value")
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value[:15])
        out.append(f"{r.get('field')} {r.get('op')} {value}")
    return " and ".join(out)[:300]


def _size(payload):
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _fit(payload):
    while _size(payload) > CHAR_CAP and (payload["queries"] or payload["pages"]):
        for key in ("queries", "pages"):
            rows = payload[key]
            del rows[len(rows) - max(1, len(rows) // 10):]


def gather(site, kind):
    _, through = data_bounds(site)
    start = through - timedelta(days=DAYS - 1)
    queries = [[r["query"], r["c"], r["i"]] for r in _rows(GscQueryDay, "query", site, start, through, QUERY_CAP)]
    pages, seen = [], set()
    for r in _rows(GscPageDay, "page", site, start, through, PAGE_CAP):
        path = url_path(r["page"])
        if path not in seen:
            seen.add(path)
            pages.append([path, r["c"], r["i"]])
    clusters = list(TopicCluster.objects.filter(site=site).values("id", "name", "rules"))
    groups = list(ContentGroup.objects.filter(site=site).values("id", "name", "rules"))
    payload = {
        "site": {"name": site.name, "domain": site.page_host, **({"social_profile": True} if site.platform else {})},
        "brand": {"keywords": site.brand_terms(), "regex": site.brand_regex},
        "queries": queries,
        "pages": pages,
        "existing_clusters": [c["name"] for c in clusters],
        "existing_groups": [{"name": g["name"], "rules": _rule_text(g["rules"])} for g in groups],
    }
    if kind == "priorities":
        payload["clusters"] = [{"id": c["id"], "name": c["name"], "rules": _rule_text(c["rules"])} for c in clusters]
        payload["groups"] = [{"id": g["id"], "name": g["name"], "rules": _rule_text(g["rules"])} for g in groups]
    _fit(payload)
    stats = {"queries": len(payload["queries"]), "pages": len(payload["pages"]), "chars": _size(payload),
             "start": start.isoformat(), "end": through.isoformat()}
    return payload, stats


def precheck(site, kind):
    if not isinstance(kind, str) or kind not in PARTS:
        raise BadInput("kind must be full, brand, clusters, groups, summary or priorities.")
    if not (GscQueryDay.objects.filter(site=site).exists() or GscPageDay.objects.filter(site=site).exists()):
        raise BadInput("There is no Google data for this site yet. Sync it first.", code="no_data")
    if kind == "priorities" and not (TopicCluster.objects.filter(site=site).exists()
                                     or ContentGroup.objects.filter(site=site).exists()):
        raise BadInput("Add topic clusters or content groups first.", code="no_items")


def off(status):
    if status.get("code"):
        return BadInput(status["body"], code=status["code"], status=409, extra={"setup": status})
    return BadInput(status["title"], code="not_configured", status=503, extra={"setup": status})


def privacy(user, site=None):
    return PRIVACY.format(name=gate.who(user, site))


def expire(site=None):
    qs = AiSetupRun.objects.filter(status__in=ACTIVE, created__lt=timezone.now() - STALE)
    if site is not None:
        qs = qs.filter(site=site)
    return qs.update(status="failed", error=TIMED_OUT, finished=timezone.now())


def _work(pk, auto=False):
    try:
        execute(pk, auto)
    except Exception:
        log.exception("AI setup run %s crashed", pk)
    finally:
        connection.close()


def _launch(pk, auto=False):
    threading.Thread(target=_work, args=(pk, auto), name=f"ai-setup-{pk}", daemon=True).start()


def limit_reached():
    hours = math.ceil((gate.DAY - time.time() % gate.DAY) / 3600)
    when = "an hour" if hours == 1 else f"{hours} hours"
    return BadInput(f"Daily AI setup limit reached. Try again in {when}, or add your own AI key to remove the limit.",
                    code="too_many", status=429)


def left(user, site):
    return gate.left(user, site, SCOPE, settings.AI_SETUP_DAILY)


def _spend(user, site):
    if not gate.spend(user, site, SCOPE, settings.AI_SETUP_DAILY):
        raise limit_reached()


def start(site, user, kind, launch=True, auto=False):
    if not isinstance(kind, str) or kind not in PARTS:
        raise BadInput("kind must be full, brand, clusters, groups, summary or priorities.")
    if auto and kind not in PLURAL.values():
        raise BadInput("auto works for clusters and groups only.")
    precheck(site, kind)
    status = gate.status(user, site)
    if not status["ready"]:
        raise off(status)
    expire(site)
    key = gate.pick(user, site)
    with transaction.atomic():
        # a failed start rolls this back
        if key is None:
            _spend(user, site)
        Site.objects.select_for_update().filter(pk=site.pk).first()
        if AiSetupRun.objects.filter(site=site, status__in=ACTIVE).exists():
            raise BadInput("A setup is already running for this site. Wait for it to finish.", code="busy",
                           status=409)
        owner = user if user is not None and user.is_authenticated else None
        run = AiSetupRun.objects.create(site=site, user=owner, kind=kind, input_stats={"own_key": True} if key else {},
                                        model=key.model if key else settings.DEEPSEEK_MODEL)
    if launch:
        transaction.on_commit(lambda: _launch(run.pk, auto))
    return run


def _drain(jobs, user, kind):
    while True:
        try:
            site = jobs.get_nowait()
        except queue.Empty:
            return
        try:
            # run created at its turn
            run = start(site, user, kind, launch=False)
        except BadInput as e:
            log.info("AI setup skipped for %s: %s", site.domain, e)
            continue
        except Exception:
            log.exception("AI setup for %s failed to start", site.domain)
            continue
        finally:
            connection.close()
        _work(run.pk)


def start_many(sites, user, kind="full"):
    jobs = queue.Queue()
    for site in sites:
        jobs.put(site)
    for n in range(min(BULK_WORKERS, len(sites))):
        threading.Thread(target=_drain, args=(jobs, user, kind), name=f"ai-setup-bulk-{n}", daemon=True).start()


def _flag(value):
    return value is True or (isinstance(value, str) and value.strip().lower() in ("true", "yes"))


def _raw_name(value):
    return " ".join(value.split())[:120] if isinstance(value, str) else ""


def _brand(site, eng, content, dropped):
    raw = content.get("brand_keywords", content.get("keywords"))
    regex_raw = content.get("brand_regex", "")
    if raw is None and not regex_raw:
        return None
    if isinstance(raw, str):
        raw = [raw]
    terms = crud.clean_brand_terms([t for t in raw or [] if isinstance(t, str)])
    for t in [t for t in terms if len(t) > 80]:
        dropped.append({"kind": "brand", "name": t[:80], "reason": "Too long for a brand keyword."})
    terms = [t for t in terms if len(t) <= 80][:MAX_TERMS]
    regex = ""
    if isinstance(regex_raw, str) and regex_raw.strip():
        try:
            regex = crud.clean_brand_regex(regex_raw)
        except BadInput as e:
            dropped.append({"kind": "brand_regex", "name": regex_raw.strip()[:80], "reason": str(e)})
    have = site.brand_terms()
    matches = 0
    if terms or regex:
        try:
            matches = crud.preview(eng, site, "brand", {"brand_keywords": terms, "brand_regex": regex})["matches"]
        except eng.errors.StateError as e:
            dropped.append({"kind": "brand_regex", "name": regex[:80], "reason": str(e)})
            regex = ""
            matches = crud.preview(eng, site, "brand", {"brand_keywords": terms, "brand_regex": ""})["matches"]
    return {"keywords": terms, "regex": regex, "have": [t for t in terms if t in have], "matches": matches,
            "keep_regex": bool(site.brand_regex)}


def _summary(content):
    value = content.get("summary")
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:SUMMARY_MAX]


def _items(site, eng, kind, raw, partial, dropped):
    if raw is None:
        return []
    if not isinstance(raw, list):
        dropped.append({"kind": kind, "name": "", "reason": f"The {PLURAL[kind]} were not a list."})
        return []
    raw = list(raw)
    if partial and raw:
        cut = raw.pop()
        dropped.append({"kind": kind, "name": _raw_name(cut.get("name") if isinstance(cut, dict) else ""),
                        "reason": "The answer was cut short here."})
    existing, rule_sets = existing_items(MODELS[kind], site)
    out, seen = [], set()
    for entry in raw:
        if not isinstance(entry, dict):
            dropped.append({"kind": kind, "name": "", "reason": "Not a suggestion."})
            continue
        name_raw = entry.get("name")
        if len(out) >= MAX_ITEMS:
            dropped.append({"kind": kind, "name": _raw_name(name_raw), "reason": f"Only the first {MAX_ITEMS} are kept."})
            continue
        rules = entry.get("rules")
        if isinstance(rules, dict):
            rules = [rules]
        try:
            name = crud.clean_name({"name": name_raw}, PLURAL[kind])
            rules = crud.clean_rules(eng, rules, kind)
            matches = crud.preview(eng, site, kind, rules)["matches"]
        except (BadInput, eng.errors.StateError) as e:
            dropped.append({"kind": kind, "name": _raw_name(name_raw), "reason": str(e)})
            continue
        if name.lower() in seen:
            dropped.append({"kind": kind, "name": name, "reason": "Same name as another suggestion."})
            continue
        seen.add(name.lower())
        out.append({"name": name, "priority": _flag(entry.get("priority")), "matches": matches,
                    "exists": name.lower() in existing or rules_key(rules) in rule_sets, "rules": rules})
    return out


def _priorities(site, eng, content, partial, kind):
    raw = content.get(PLURAL[kind])
    said = {}
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        key = entry.get("id")
        if isinstance(key, str) and key.strip().isdigit():
            key = int(key)
        if not isinstance(key, int) or isinstance(key, bool):
            key = _raw_name(entry.get("name")).lower()
        said[key] = _flag(entry.get("priority"))
    out = []
    for obj in MODELS[kind].objects.filter(site=site):
        if obj.pk in said:
            wanted = said[obj.pk]
        elif obj.name.lower() in said:
            wanted = said[obj.name.lower()]
        else:
            wanted = obj.priority if partial else False
        try:
            matches = crud.preview(eng, site, kind, obj.rules)["matches"]
        except eng.errors.StateError:
            matches = None
        out.append({"id": obj.pk, "name": obj.name, "priority": wanted, "current": obj.priority,
                    "matches": matches, "exists": True, "rules": obj.rules})
    return out


def _existing_preds(site, eng):
    out = []
    for g in ContentGroup.objects.filter(site=site):
        try:
            pred = eng.filters.compile_rules(g.rules)[1]
        except (ValueError, TypeError, AttributeError):
            continue
        if pred is not None:
            out.append((g.name, pred))
    return out


def hub_urls(site):
    # pages with pages under them
    urls, prefixes = {}, set()
    rows = GscPageDay.objects.filter(site=site).values_list("page").annotate(c=Sum("clicks")).order_by()
    for page, clicks in rows.iterator(chunk_size=20000):
        parts = urlsplit(page)
        path = parts.path.rstrip("/") or "/"
        bits = path.strip("/").split("/")
        prefixes.update("/" + "/".join(bits[:n]) for n in range(1, len(bits)))
        if parts.query or parts.fragment or path == "/":
            continue
        entry = urls.setdefault(path, [0, []])
        entry[0] += clicks or 0
        entry[1].append(page)
    return {path: entry for path, entry in urls.items() if path in prefixes}


def _hub_regex(parts):
    return "^https?://[^/]+/(" + "|".join(parts) + ")/?$"


def _hub_path(path):
    return (urlsplit(path).path.rstrip("/") or "/") if path else "/"


def mark_overlaps(site, eng, items):
    existing = _existing_preds(site, eng)
    if not existing:
        return
    urls = GscPageDay.objects.filter(site=site).order_by().values_list("page", flat=True).distinct()
    taken = [u for u in urls.iterator(chunk_size=20000) if any(pred(u) for _, pred in existing)]
    for item in items:
        if not item["exists"]:
            pred = eng.filters.compile_rules(item["rules"])[1]
            item["overlap"] = sum(1 for u in taken if pred and pred(u))


def hub_group(site, eng, items, hubs=None):
    names = {i["name"].lower() for i in items} | {n.lower() for n in
                                                  ContentGroup.objects.filter(site=site).values_list("name", flat=True)}
    if HUB_NAME.lower() in names:
        return None
    hubs = hub_urls(site) if hubs is None else hubs
    preds = _existing_preds(site, eng) + [(i["name"], eng.filters.compile_rules(i["rules"])[1])
                                          for i in items if not (i["exists"] or i.get("overlap"))]
    loose = sorted(((clicks, path) for path, (clicks, urls) in hubs.items()
                    if not any(pred and pred(u) for u in urls for _, pred in preds)), key=lambda x: (-x[0], x[1]))
    picked = []
    for _, path in loose:
        part = _PATH_SAFE.sub(lambda m: "\\" + m.group(), path[1:])
        if len(_hub_regex(picked + [part])) > MAX_LEN:
            break
        picked.append(part)
    if len(picked) < 2:
        return None
    rules = crud.clean_rules(eng, [{"field": "page", "op": "regex", "value": _hub_regex(picked)}], "group")
    matches = crud.preview(eng, site, "group", rules)["matches"]
    return {"name": HUB_NAME, "priority": False, "matches": matches, "exists": False, "rules": rules}


def check_groups(site, eng, pages, raw, partial, existing=(), hubs=()):
    dropped = []
    items = _items(site, eng, "group", raw, partial, dropped)
    preds = [(i["name"], eng.filters.compile_rules(i["rules"])[1]) for i in items if not i["exists"]]
    invalid = [[d["name"], d["reason"]] for d in dropped]
    invalid += [[name, "Groups need page rules."] for name, pred in preds if pred is None]
    preds = [(name, pred) for name, pred in preds if pred is not None]
    hits = {name: 0 for name, _ in preds}
    home, ungrouped, overlaps = set(), [], []
    total = grouped = grouped_pages = 0
    for path, clicks, _ in pages:
        url = f"https://{site.page_host}{path}"
        names = [name for name, pred in preds if pred(url)] + [name for name, pred in existing if pred(url)]
        if not names and _hub_path(path) in hubs:
            names = [HUB_NAME]
        total += clicks
        for name in names:
            if name in hits:
                hits[name] += 1
            if path == "/":
                home.add(name)
        if names:
            grouped += clicks
            grouped_pages += 1
        else:
            ungrouped.append([path, clicks])
        if len(names) > 1:
            overlaps.append([path, names])
    n = len(pages) or 1
    check = {"ungrouped": ungrouped[:25], "overlaps": overlaps[:15], "invalid": invalid,
             "thin": [name for name, count in hits.items() if count < 2 and name not in home]}
    clicks_share = grouped / total if total else grouped_pages / n
    score = (clicks_share + grouped_pages / n) / 2 - len(overlaps) / n - 0.02 * (len(check["thin"]) + len(invalid))
    ok = clicks_share >= 0.95 and grouped_pages / n >= 0.9 and not (overlaps or check["thin"] or invalid)
    return check, score, ok


def review_groups(site, payload, res, chat=None):
    raw = res["content"].get("groups")
    if res.get("partial") or not isinstance(raw, list):
        return res, 0
    eng = engine.load()
    existing = _existing_preds(site, eng)
    hubs = hub_urls(site)
    check, score, ok = check_groups(site, eng, payload["pages"], raw, False, existing, hubs)
    if ok:
        return res, 0
    system, user = prompts.build("groups_fix", {**payload, "your_groups": raw, "check": check})
    try:
        fixed = (chat or client.chat)(system, user, max_tokens=prompts.MAX_TOKENS["groups_fix"])
    except client.AiError as e:
        log.info("Group review for %s failed: %s", site.domain, e)
        return res, 1
    merged = {**res, "tokens_in": res["tokens_in"] + fixed["tokens_in"],
              "tokens_out": res["tokens_out"] + fixed["tokens_out"]}
    new = fixed["content"].get("groups")
    if not fixed.get("partial") and isinstance(new, list) and new:
        if check_groups(site, eng, payload["pages"], new, False, existing, hubs)[1] >= score:
            merged["content"] = fixed["content"]
    return merged, 1


def build_output(site, results):
    eng = engine.load()
    out = {"dropped": []}
    dropped = out["dropped"]
    for part, res in results.items():
        content = res["content"]
        partial = bool(res.get("partial"))
        if part in ("brand", "brand_summary"):
            brand = _brand(site, eng, content, dropped)
            if brand is not None:
                out["brand"] = brand
        if part in ("summary", "brand_summary"):
            summary = _summary(content)
            if summary:
                out["summary"] = summary
        if part in ("clusters", "groups"):
            kind = part[:-1]
            out[part] = _items(site, eng, kind, content.get(part), partial, dropped)
        if part == "groups":
            mark_overlaps(site, eng, out["groups"])
            hub = hub_group(site, eng, out["groups"])
            if hub:
                out["groups"].append(hub)
        if part == "priorities":
            out["clusters"] = _priorities(site, eng, content, partial, "cluster")
            out["groups"] = _priorities(site, eng, content, partial, "group")
        if partial:
            out["partial"] = True
    return out


def _worth_adding(item):
    if item.get("exists") or item.get("overlap"):
        return False
    home = any(r.get("op") == "equals" and r.get("value") == "/" for r in item.get("rules") or [])
    return (item.get("matches") or 0) >= (1 if home else 2)


def _auto_apply(run):
    out = run.output or {}
    picks = {key: [i for i, item in enumerate(out.get(key) or []) if _worth_adding(item)] for key in PLURAL.values()}
    if not any(picks.values()):
        return
    try:
        apply(run, picks, run.user)
    except BadInput as e:
        log.info("AI setup run %s not applied: %s", run.pk, e)


def execute(run_or_id, auto=False):
    if isinstance(run_or_id, AiSetupRun):
        run = run_or_id
    else:
        run = AiSetupRun.objects.select_related("site").get(pk=run_or_id)
    if run.status not in ACTIVE:
        return run
    run.status = "running"
    run.save(update_fields=["status"])
    site = run.site
    model = ""
    try:
        precheck(site, run.kind)
        # both can change while queued
        key = gate.pick(run.user, site)
        if key is None and run.input_stats.get("own_key"):
            _spend(run.user, site)
        chat = gate.chatter(key, run.user)
        payload, run.input_stats = gather(site, run.kind)
        payload = hide_all(payload)
        run.save(update_fields=["input_stats"])
        results, missing, extra = {}, [], 0
        for part in PARTS[run.kind]:
            system, user = prompts.build(part, payload)
            try:
                res = chat(system, user, max_tokens=prompts.MAX_TOKENS[part])
            except client.AiError as e:
                missing.append({"part": part, "error": str(e)})
                continue
            if part == "groups":
                res, more = review_groups(site, payload, res, chat)
                extra += more
            run.tokens_in += res.get("tokens_in") or 0
            run.tokens_out += res.get("tokens_out") or 0
            model = res.get("model") or model
            results[part] = res
        run.input_stats["calls"] = len(results) + len(missing) + extra
        if not results:
            raise client.AiError(missing[0]["error"])
        run.output = build_output(site, results)
        if missing:
            run.output["missing"] = missing
        run.status, run.error = "done", ""
        if auto:
            _auto_apply(run)
    except client.NotConfigured:
        run.status, run.error = "failed", "AI is not set up."
    except (client.AiError, BadInput) as e:
        run.status, run.error = "failed", str(e)
    except Exception:
        log.exception("AI setup run %s failed", run.pk)
        run.status, run.error = "failed", "Something went wrong. Try again."
    run.model = (model or run.model or settings.DEEPSEEK_MODEL)[:60]
    run.finished = timezone.now()
    run.save()
    return run


def _indices(picks, key, size):
    value = picks.get(key)
    if value in (None, False):
        return []
    if value is True:
        return list(range(size))
    if not isinstance(value, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in value):
        raise BadInput(f"{key} must be true, false or a list of numbers.")
    for i in value:
        if not 0 <= i < size:
            raise BadInput(f"{key}: there is no suggestion {i}.")
    return list(dict.fromkeys(value))


def rules_key(rules):
    out = []
    for r in rules or []:
        if not isinstance(r, dict):
            continue
        v = r.get("value")
        v = [str(x).strip().lower() for x in v] if isinstance(v, list) else str(v or "").strip().lower()
        out.append(json.dumps([r.get("field"), r.get("op"), v]))
    return tuple(sorted(out))


def existing_items(model, site):
    rows = list(model.objects.filter(site=site).values_list("name", "rules"))
    return {n.lower() for n, _ in rows}, {rules_key(r) for _, r in rows}


def _create(site, eng, kind, item, existing, applied):
    model = MODELS[kind]
    names, rule_sets = existing
    if item["name"].lower() in names:
        applied["skipped"].append({"kind": kind, "name": item["name"], "reason": "Already exists."})
        return
    try:
        rules = crud.clean_rules(eng, item["rules"], kind)
    except (BadInput, eng.errors.StateError) as e:
        applied["skipped"].append({"kind": kind, "name": item["name"], "reason": str(e)})
        return
    if rules_key(rules) in rule_sets:
        applied["skipped"].append({"kind": kind, "name": item["name"], "reason": "Same rules as one you have."})
        return
    last = model.objects.filter(site=site).aggregate(m=Max("order"))["m"]
    try:
        with transaction.atomic():
            obj = model.objects.create(site=site, name=item["name"], priority=bool(item.get("priority")),
                                       rules=rules, order=0 if last is None else last + 1)
    except IntegrityError:
        applied["skipped"].append({"kind": kind, "name": item["name"], "reason": "Already exists."})
        return
    names.add(obj.name.lower())
    rule_sets.add(rules_key(rules))
    applied[PLURAL[kind]].append({"id": obj.pk, "name": obj.name})


def _set_priority(site, kind, item, applied):
    obj = MODELS[kind].objects.filter(site=site, pk=item.get("id")).first()
    if obj is None:
        applied["skipped"].append({"kind": kind, "name": item.get("name", ""), "reason": "No longer exists."})
        return
    obj.priority = bool(item.get("priority"))
    obj.save(update_fields=["priority"])
    applied["priorities"].append({"kind": kind, "id": obj.pk, "name": obj.name, "priority": obj.priority})


def apply(run, picks, user):
    if run.status != "done":
        raise BadInput("This setup has not finished yet.", code="not_ready", status=409)
    if run.applied:
        raise BadInput("This setup was applied already.", code="applied", status=409)
    if not isinstance(picks, dict):
        raise BadInput("Send the picks as a JSON object.")
    out = run.output or {}
    brand = out.get("brand") or {}
    keywords = brand.get("keywords") or []
    brand_idx = _indices(picks, "brand", len(keywords))
    want_regex = picks.get("regex", picks.get("brand") is True)
    if not isinstance(want_regex, bool):
        raise BadInput("regex must be true or false.")
    want_regex = want_regex and bool(brand.get("regex"))
    want_summary = picks.get("summary", False)
    if not isinstance(want_summary, bool):
        raise BadInput("summary must be true or false.")
    want_summary = want_summary and bool(out.get("summary"))
    lists = {key: _indices(picks, key, len(out.get(key) or [])) for key in ("clusters", "groups")}
    if not (brand_idx or want_regex or want_summary or lists["clusters"] or lists["groups"]):
        raise BadInput("Tick at least one suggestion.")
    applied = {"brand_added": [], "regex": False, "summary": False, "clusters": [], "groups": [],
               "priorities": [], "skipped": []}
    eng = engine.load()
    with transaction.atomic():
        locked = AiSetupRun.objects.select_for_update().get(pk=run.pk)
        if locked.applied:
            raise BadInput("This setup was applied already.", code="applied", status=409)
        site = Site.objects.select_for_update().get(pk=run.site_id)
        fields = []
        if brand_idx:
            have = site.brand_terms()
            add = [t for t in crud.clean_brand_terms([keywords[i] for i in brand_idx]) if t not in have]
            if add:
                site.brand_keywords = ",".join(have + add)
                fields.append("brand_keywords")
            applied["brand_added"] = add
        if want_regex:
            if site.brand_regex:
                applied["skipped"].append({"kind": "brand_regex", "name": brand["regex"],
                                           "reason": "You already have a brand pattern."})
            else:
                site.brand_regex = crud.clean_brand_regex(brand["regex"])
                fields.append("brand_regex")
                applied["regex"] = True
        if want_summary:
            site.brand_summary = out["summary"]
            fields.append("brand_summary")
            applied["summary"] = True
        if fields:
            site.save(update_fields=fields)
        for key in ("clusters", "groups"):
            kind = key[:-1]
            items = out.get(key) or []
            if run.kind == "priorities":
                for i in lists[key]:
                    _set_priority(site, kind, items[i], applied)
                continue
            existing = existing_items(MODELS[kind], site)
            for i in lists[key]:
                _create(site, eng, kind, items[i], existing, applied)
        locked.applied = timezone.now()
        locked.applied_items = applied
        locked.save(update_fields=["applied", "applied_items"])
    run.applied, run.applied_items = locked.applied, locked.applied_items
    return applied


def property_setup(site):
    def items(model):
        return [{"id": o.pk, "name": o.name, "priority": o.priority} for o in model.objects.filter(site=site)]

    clusters, groups = items(TopicCluster), items(ContentGroup)
    return {"brand_summary": site.brand_summary, "branded_keywords": site.brand_terms(),
            "brand_regex": site.brand_regex, "content_groups": groups, "topic_clusters": clusters,
            "priorities_present": any(x["priority"] for x in clusters + groups)}
