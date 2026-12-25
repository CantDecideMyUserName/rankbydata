import csv
import io

from django.db import IntegrityError
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from google.auth.exceptions import GoogleAuthError

from accounts.ratelimit import too_many

from ..access import is_admin
from ..analytics import indexing as idx
from ..crypto import CryptoError
from ..indexing import discovery, rotation
from ..models import IndexPage, IndexSetting, IndexSitemap
from ..sources import creds, inspection
from .common import BadInput, api, body, error, get_site
from .views import _custom_cell

MAX_SITEMAPS = 50
# calls, seconds, wait
SITEMAP_LIMITS = ((10, 60, "a minute"), (100, 3600, "an hour"))
CSV_HEAD = ["URL", "Status", "Last crawl", "Rich results", "Last inspection", "Clicks", "Impressions"]


def _ok(data, status=200):
    return JsonResponse({"ok": True, **data}, status=status)


def _site(request, domain):
    return get_site(request.user, domain)


def _shown(request, text):
    return text if is_admin(request.user) else creds.public_error(text)


def _params(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except idx.ParamError as e:
        raise BadInput(str(e)) from None


def _range(site, request):
    return _params(idx.range_of, site, request.GET.get("range") or "28d")


def _page_num(request, name="page", default=1):
    try:
        return max(1, int(request.GET.get(name) or default))
    except ValueError:
        raise BadInput(f"{name} must be a whole number.") from None


@api(("GET",))
def summary(request, domain):
    data = idx.summary(_site(request, domain))
    return _ok({**data, "last_error": _shown(request, data["last_error"])})


@api(("GET",))
def chart(request, domain):
    site = _site(request, domain)
    start, end = _range(site, request)
    return _ok(idx.chart(site, start, end))


@api(("GET",))
def pages(request, domain):
    site = _site(request, domain)
    return _ok(_params(idx.pages, site, request.GET))


def _rich_text(rich):
    if not rich:
        return ""
    types = ", ".join(rich.get("types") or [])
    return f"{rich.get('verdict') or ''}{': ' + types if types else ''}"


@api(("GET",))
def export(request, domain):
    site = _site(request, domain)
    _, _, rows, _ = _params(idx.filter_pages, site, request.GET)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(CSV_HEAD)
    for r in rows:
        status = r["coverage_state"] or idx.LABELS.get(r["status"], r["status"])
        vals = [r["url"], status, r["last_crawl"] or "", _rich_text(r["rich_results"]), r["last_inspected"] or "",
                r["clicks"], r["impressions"]]
        w.writerow([_custom_cell(None, h, v) for h, v in zip(CSV_HEAD, vals)])
    resp = HttpResponse(out.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{site.domain}-indexing-{timezone.localdate()}.csv"'
    return resp


@api(("GET",))
def movements(request, domain):
    site = _site(request, domain)
    start, end = _range(site, request)
    critical = (request.GET.get("critical") or "1") not in ("0", "false", "no", "off")
    data = idx.movements(site, start, end, critical_only=critical, page=_page_num(request),
                         per=min(500, _page_num(request, "per", 100)))
    return _ok({"range": {"start": start.isoformat(), "end": end.isoformat()}, "critical": critical, **data})


@api(("GET",))
def history(request, domain):
    site = _site(request, domain)
    url = (request.GET.get("url") or "").strip()
    if not url:
        raise BadInput("Add a url.")
    data = idx.history(site, url)
    if data is None:
        raise BadInput("This page is not tracked.", code="not_found", status=404)
    return _ok(data)


def _history_row(site, url):
    rows = idx.history(site, url)["rows"]
    return rows[0] if rows else None


@api(("POST",))
def inspect_now(request, domain):
    site = _site(request, domain)
    url = str(body(request).get("url") or "").strip()
    if not url:
        raise BadInput("Add a url.")
    if not site.gsc_property:
        raise BadInput(idx.NOT_CONNECTED["message"], code="not_connected")
    setting = idx.get_setting(site)
    if not idx.is_on(site, setting):
        raise BadInput("Turn on index checks first.", code="not_enabled")
    page = IndexPage.objects.filter(site=site, url=url).first()
    if page is None:
        raise BadInput("This page is not tracked.", code="not_found", status=404)
    try:
        rotation.inspect_one(site, setting, page)
    except (rotation.NoQuota, inspection.QuotaError):
        return error(429, "quota", "Today's Google checks are used up. More tomorrow.")
    except RuntimeError as e:
        return error(502, "google", _shown(request, str(e)[:300]))
    except (CryptoError, GoogleAuthError, OSError, ValueError) as e:
        # revoked sign-in, key or network trouble
        return error(502, "google", creds.public_error(creds.short_error(e)))
    rotation.snapshot_day(site)
    return _ok({"row": _history_row(site, url)})


def _setting_json(request, site, setting):
    now = timezone.now()
    return {"enabled": setting.enabled, "daily_limit": setting.daily_limit, "max_pages": setting.max_pages,
            "connected": bool(site.gsc_property),
            "quota": {"limit": rotation.daily_cap(setting), "used": rotation.quota_used(setting, now),
                      "left": rotation.quota_left(setting, now), "day": rotation.quota_day(now).isoformat()},
            "last_run": idx._stamp(setting.last_run), "last_error": _shown(request, setting.last_error),
            "discovered_at": idx._stamp(setting.discovered_at)}


FIELD_LABELS = {"daily_limit": "Google checks a day", "max_pages": "Pages to track"}


def _bounded(data, name, lo, hi, current):
    if name not in data:
        return current
    v = data[name]
    msg = f"{FIELD_LABELS.get(name, name)} must be a number from {lo:,} to {hi:,}."
    if isinstance(v, bool) or not isinstance(v, (int, str)):
        raise BadInput(msg)
    try:
        n = int(v)
    except ValueError:
        raise BadInput(msg) from None
    if not lo <= n <= hi:
        raise BadInput(msg)
    return n


@api(("GET", "PUT"))
def settings_view(request, domain):
    site = _site(request, domain)
    setting, _ = IndexSetting.objects.get_or_create(site=site)
    if request.method == "PUT":
        data = body(request)
        if "enabled" in data:
            if not isinstance(data["enabled"], bool):
                raise BadInput("enabled must be true or false.")
            if data["enabled"] and not site.gsc_property:
                raise BadInput(idx.NOT_CONNECTED["message"], code="not_connected")
            setting.enabled = data["enabled"]
        setting.daily_limit = _bounded(data, "daily_limit", 1, rotation.QUOTA_CAP, setting.daily_limit)
        setting.max_pages = _bounded(data, "max_pages", 1, 5000, setting.max_pages)
        setting.save()
    return _ok(_setting_json(request, site, setting))


def _sitemap_json(s):
    return {"id": s.id, "url": s.url, "origin": s.origin, "origin_label": s.get_origin_display(),
            "selected": s.selected, "is_index": s.is_index, "url_count": s.url_count,
            "last_fetched": idx._stamp(s.last_fetched), "last_status": s.last_status, "last_error": s.last_error}


def _list(site):
    rows = list(IndexSitemap.objects.filter(site=site))
    custom = any(r.origin == "custom" for r in rows)
    rows.sort(key=lambda r: (r.origin != "custom", r.origin, r.url))
    return {"mode": "custom" if custom else "auto", "items": [_sitemap_json(r) for r in rows]}


def _urls(site, data):
    raw = data.get("urls")
    if isinstance(raw, str):
        raw = raw.replace(",", "\n").split()
    if not isinstance(raw, list):
        raise BadInput("Send urls as a list.")
    urls, errors = [], []
    hosts = discovery.hosts_of(site.domain)
    for u in raw:
        u = str(u or "").strip()
        if not u or u in urls:
            continue
        clean = discovery.clean_url(u, hosts)
        if clean is None:
            errors.append({"url": u, "error": f"Use a full sitemap address on {site.domain}."})
        else:
            urls.append(clean)
    if not urls and not errors:
        raise BadInput("Paste at least one sitemap address.")
    if len(urls) + len(errors) > MAX_SITEMAPS:
        raise BadInput(f"Add at most {MAX_SITEMAPS} sitemaps at a time.")
    return urls, errors


def _slow_down(user):
    for limit, seconds, wait in SITEMAP_LIMITS:
        if too_many(f"sitemaps-{seconds}", user.pk, limit, seconds):
            raise BadInput(f"Too many sitemap checks. Try again in {wait}.", code="rate_limited", status=429)


@api(("GET", "POST"))
def sitemaps(request, domain):
    site = _site(request, domain)
    if request.method == "POST":
        urls, errors = _urls(site, body(request))
        if not errors:
            _slow_down(request.user)
            errors = [{"url": r["url"], "error": r["error"]} for r in discovery.validate(urls) if not r["ok"]]
        if errors:
            raise BadInput("Fix or remove the sitemaps that failed.", extra={"errors": errors})
        for u in urls:
            try:
                row, made = IndexSitemap.objects.get_or_create(site=site, url=u, defaults={"origin": "custom"})
            except IntegrityError:
                continue
            if not made and row.origin != "custom":
                row.origin = "custom"
                row.selected = True
                row.save(update_fields=["origin", "selected"])
        return _ok(_list(site), status=201)
    return _ok(_list(site))


@api(("POST",))
def validate(request, domain):
    site = _site(request, domain)
    urls, errors = _urls(site, body(request))
    _slow_down(request.user)
    results = [{"url": e["url"], "ok": False, "status": None, "count": 0, "is_index": False, "error": e["error"]}
               for e in errors]
    return _ok({"results": results + discovery.validate(urls)})


@api(("POST",))
def refresh(request, domain):
    site = _site(request, domain)
    _slow_down(request.user)
    out = discovery.refresh(site)
    return _ok({**out, "summary": idx.summary(site)})


@api(("PATCH", "DELETE"))
def sitemap(request, domain, pk):
    site = _site(request, domain)
    row = IndexSitemap.objects.filter(site=site, pk=pk).first()
    if row is None:
        raise BadInput("Sitemap not found.", code="not_found", status=404)
    if request.method == "DELETE":
        if row.origin != "custom":
            raise BadInput("Only sitemaps you added can be removed. Untick it instead.")
        row.delete()
        return _ok(_list(site))
    data = body(request)
    if not isinstance(data.get("selected"), bool):
        raise BadInput("selected must be true or false.")
    row.selected = data["selected"]
    row.save(update_fields=["selected"])
    return _ok({"item": _sitemap_json(row), **_list(site)})
