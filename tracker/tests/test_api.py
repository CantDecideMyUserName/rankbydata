import json
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote, urlencode

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from tracker.models import (ContentGroup, GscCountryDay, GscDeviceDay, GscPageDay, GscQueryDay, GscSiteDay, Keyword,
                            SavedFilter, Site, SyncRun, TopicCluster)

DOMAIN = "mypassdesk.example"
METRICS = ("clicks", "impressions", "ctr", "position")
EXPAND = ("clusters", "groups", "queries", "pages", "countries", "devices", "new_queries", "new_pages", "tracked")
DIMS = ("query", "page", "country", "device", "brand", "pos", "cluster", "group", "priority", "preset", "saved")
RANGE = {"start": "2026-11-07", "end": "2026-11-13", "days": 7, "granularity": "day"}
COMPARE = {"mode": "prev", "start": "2026-10-31", "end": "2026-11-06", "days": 7}
COMMON = ("ok", "section", "live", "source", "range", "compare", "notice", "unavailable", "warnings")


class FakeStateError(ValueError):
    def __init__(self, message, raw=None):
        super().__init__(message)
        self.raw = raw


def _base(section, **extra):
    return {"section": section, "live": False, "source": "query_day", "range": RANGE, "compare": COMPARE,
            "notice": None, "unavailable": None, "warnings": [], **extra}


def _row(key):
    return {"key": key, "label": key, "cur": {"clicks": 20, "impressions": 50, "ctr": 0.4, "position": 1.5},
            "prev": {"clicks": 10, "impressions": 40, "ctr": 0.25, "position": 2.0},
            "change": {"abs": 10, "pct": 100.0, "better": True, "new": False},
            "filter": f"query:equals:{key}", "priority": False}


def _parse_filter(raw):
    parts = raw.split(":", 2)
    if parts[0] not in DIMS or (parts[0] in ("query", "page") and len(parts) < 3):
        return None
    return SimpleNamespace(dim=parts[0], op=parts[1] if len(parts) > 1 else "",
                           value=parts[2] if len(parts) > 2 else "", raw=raw)


def _validate_rules(rules):
    errors = []
    for i, r in enumerate(rules, 1):
        if r["op"] in ("regex", "not_regex"):
            try:
                re.compile(r["value"])
            except re.error as e:
                errors.append(f"Rule {i}: regex is not valid ({e})")
    return errors


def _build_context(site, state, user=None):
    for raw in state.filters:
        if raw.startswith("query:regex:"):
            try:
                re.compile(raw[12:])
            except re.error as e:
                raise FakeStateError(f"Query matches regex: {e}", raw=raw)
    return SimpleNamespace(site=site, state=state, range=SimpleNamespace(start=date(2026, 11, 7), end=date(2026, 11, 13)))


def _list_section(name):
    def fn(ctx, tab="all", metric="clicks", limit=10):
        return _base(name, tab=tab, metric=metric, total_rows=2, rows=[_row("a"), _row("b")])
    return mock.Mock(side_effect=fn)


def _preview(site, kind, rules, days=486):
    if kind == "brand":
        return {"matches": 2, "unit": "queries", "sample": ["mpd", "mpd login"], "warnings": []}
    if any(r["value"] == "nomatch" for r in rules):
        return {"matches": 0, "unit": "queries" if kind == "cluster" else "pages", "sample": [], "warnings": []}
    return {"matches": 3, "unit": "queries" if kind == "cluster" else "pages", "sample": ["x", "y", "z"], "warnings": []}


def _expand(ctx, section, tab="all", metric="clicks", sort=None, desc=None, search="", page=1, per=100):
    return _base(section, tab=tab, metric=metric, sort=sort, dir=None if desc is None else ("desc" if desc else "asc"),
                 search=search, page=page, per=per, pages=1, total_rows=1, capped=False,
                 columns=["label", "clicks", "impressions", "ctr", "position", "change"], rows=[_row("a")])


HEADER = ["Query", "Clicks", "Impressions", "CTR", "Position", "Previous clicks", "Previous impressions",
          "Previous CTR", "Previous position"]


def _export(ctx, section, tab="all", metric="clicks", sort=None, desc=None, search=""):
    return HEADER, iter([["trail pass calculator for limited edition", 20, 50, 0.4, 1.5, 10, 40, 0.25, 2.0],
                         ["=HYPERLINK(1)", 0, 2, 0.0, 12.25, None, None, None, None]])


def fake_engine():
    sections = SimpleNamespace(
        EXPAND_SECTIONS=EXPAND, EXPORT_SECTIONS=EXPAND + ("chart", "branded", "counting"), MAX_ROWS=50000,
        meta=mock.Mock(side_effect=lambda ctx: {"site": {"domain": ctx.site.domain}, "query": ctx.state.query,
                                                 "chips": [], "warnings": []}),
        chart=mock.Mock(side_effect=lambda ctx: _base("chart", totals={}, buckets=[], prev_buckets=[], series={})),
        clusters=_list_section("clusters"), groups=_list_section("groups"), queries=_list_section("queries"),
        pages=_list_section("pages"), countries=_list_section("countries"), devices=_list_section("devices"),
        tracked=_list_section("tracked"),
        branded=mock.Mock(side_effect=lambda ctx, metric="clicks": _base("branded", metric=metric, series={})),
        query_counting=mock.Mock(side_effect=lambda ctx: _base("counting", series={}, avg={}, change={})),
        new_rankings=mock.Mock(side_effect=lambda ctx, kind="queries", metric="clicks", limit=10: _base(
            "new", kind=kind, metric=metric, total_rows=0, rows=[])),
        expand=mock.Mock(side_effect=_expand), export_rows=mock.Mock(side_effect=_export),
        preview_rules=mock.Mock(side_effect=_preview),
    )

    def parse_state(qd):
        skip = ("tab", "sm", "limit", "kind", "sort", "dir", "search", "page", "per")
        items = [(k, v) for k in sorted(qd) if k not in skip for v in qd.getlist(k)]
        return SimpleNamespace(query=urlencode(items), filters=tuple(qd.getlist("f")))

    return SimpleNamespace(
        errors=SimpleNamespace(StateError=FakeStateError),
        state=SimpleNamespace(METRICS=METRICS, parse_state=parse_state, state_to_query=lambda s: s.query,
                              parse_filter=_parse_filter,
                              filters_to_query=lambda fs: "&".join("f=" + quote(f.raw, safe="") for f in fs)),
        context=SimpleNamespace(build_context=mock.Mock(side_effect=_build_context)),
        sections=sections,
        filters=SimpleNamespace(validate_rules=_validate_rules,
                                filter_label=lambda site, f, user=None: f"{f.dim.title()} {f.op} {f.value}".strip()),
    )


def api(name, *args, domain=DOMAIN):
    return reverse(f"rt:api:{name}", args=(domain, *args))


SECTION_NAMES = ("meta", "chart", "clusters", "groups", "queries", "pages", "branded", "counting", "countries",
                 "devices", "new", "tracked")


class ApiBase(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="My Pass Desk", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        brand_keywords="mypassdesk")
        self.other = Site.objects.create(name="Tents", domain="tentdesk.example")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        self.eng = fake_engine()
        patcher = mock.patch("tracker.api.engine.load", return_value=self.eng)
        patcher.start()
        self.addCleanup(patcher.stop)

    def send(self, method, url, data=None):
        fn = getattr(self.client, method.lower())
        return fn(url, data=json.dumps(data) if data is not None else None, content_type="application/json")


class AuthTests(ApiBase):
    def test_every_endpoint_needs_login(self):
        self.client.logout()
        urls = [api(n) for n in SECTION_NAMES] + [
            api("expand", "queries"), api("export", "queries"), api("settings_clusters"),
            api("settings_cluster", 1), api("settings_clusters_order"), api("settings_groups"),
            api("settings_group", 1), api("settings_groups_order"), api("settings_brand"), api("settings_preview"),
            reverse("rt:api:saved_filters"), reverse("rt:api:saved_filter", args=(1,)),
        ]
        for url in urls:
            for method in ("get", "post"):
                resp = getattr(self.client, method)(url)
                self.assertEqual(resp.status_code, 401, url)
                self.assertEqual(resp.json(), {"ok": False, "error": {"code": "auth", "message": "Log in again."}})

    def test_unknown_site_is_404(self):
        for url in (api("queries", domain="nope.example"), api("settings_clusters", domain="nope.example"),
                    api("expand", "queries", domain="nope.example")):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 404)
            self.assertEqual(resp.json()["error"]["code"], "not_found")

    def test_wrong_method_is_405(self):
        resp = self.client.post(api("queries"))
        self.assertEqual(resp.status_code, 405)
        self.assertEqual(resp.json()["error"]["code"], "method")
        self.assertEqual(self.send("PUT", api("settings_clusters"), {}).status_code, 405)

    def test_half_an_emoji_does_not_crash(self):
        # a browser sends this for cut text
        data = '{"name": "Tea \\ud83d\\u0000", "rules": [{"field": "query", "op": "contains", "value": "tea"}]}'
        resp = self.client.post(api("settings_clusters"), data=data, content_type="application/json")
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(self.client.get(api("settings_clusters")).json()["items"][-1]["name"], "Tea")

    def test_csrf_enforced_with_json_error(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        url = api("settings_clusters")
        data = json.dumps({"name": "A", "rules": [{"field": "query", "op": "contains", "value": "a"}]})
        resp = client.post(url, data=data, content_type="application/json")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["error"]["code"], "csrf")
        client.get(reverse("dash:topics", args=(DOMAIN,)))
        token = client.cookies["csrftoken"].value
        resp = client.post(url, data=data, content_type="application/json", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(resp.status_code, 201)


class SectionTests(ApiBase):
    def test_every_section_returns_ok_json(self):
        for name in SECTION_NAMES:
            resp = self.client.get(api(name), {"range": "7d"})
            self.assertEqual(resp.status_code, 200, name)
            body = resp.json()
            self.assertIs(body["ok"], True)
            if name != "meta":
                for key in COMMON:
                    self.assertIn(key, body, f"{name} {key}")
                self.assertEqual(body["section"], name)

    def test_list_defaults_and_params(self):
        self.client.get(api("queries"))
        _, kwargs = self.eng.sections.queries.call_args
        self.assertEqual(kwargs, {"tab": "all", "metric": "clicks", "limit": 10})
        body = self.client.get(api("pages"), {"tab": "decaying", "sm": "position", "limit": "500"}).json()
        self.assertEqual((body["tab"], body["metric"]), ("decaying", "position"))
        _, kwargs = self.eng.sections.pages.call_args
        self.assertEqual(kwargs["limit"], 100)

    def test_engine_function_names(self):
        self.client.get(api("counting"))
        self.client.get(api("new"), {"kind": "pages", "sm": "impressions", "limit": "5"})
        self.client.get(api("branded"), {"sm": "impressions"})
        self.assertEqual(self.eng.sections.query_counting.call_count, 1)
        self.assertEqual(self.eng.sections.new_rankings.call_args.kwargs,
                         {"kind": "pages", "metric": "impressions", "limit": 5})
        self.assertEqual(self.eng.sections.branded.call_args.kwargs, {"metric": "impressions"})

    def test_bad_params_are_400(self):
        cases = [("queries", {"tab": "popular"}), ("queries", {"sm": "sessions"}), ("queries", {"limit": "ten"}),
                 ("branded", {"sm": "ctr"}), ("new", {"kind": "countries"})]
        for name, params in cases:
            resp = self.client.get(api(name), params)
            self.assertEqual(resp.status_code, 400, params)
            self.assertEqual(resp.json()["error"]["code"], "bad_input")

    def test_state_error_is_400_bad_state(self):
        resp = self.client.get(api("queries"), {"f": "query:regex:(abc"})
        self.assertEqual(resp.status_code, 400)
        err = resp.json()["error"]
        self.assertEqual(err["code"], "bad_state")
        self.assertIn("Query matches regex", err["message"])
        self.assertEqual(err["filter"], "query:regex:(abc")

    def test_user_passed_to_context(self):
        self.client.get(api("chart"))
        _, kwargs = self.eng.context.build_context.call_args
        self.assertEqual(kwargs["user"], self.user)


class CacheTests(ApiBase):
    def test_same_view_is_cached(self):
        self.client.get(api("queries"), {"range": "7d"})
        self.client.get(api("queries"), {"range": "7d"})
        self.assertEqual(self.eng.sections.queries.call_count, 1)
        self.client.get(api("queries"), {"range": "28d"})
        self.client.get(api("queries"), {"range": "7d", "tab": "growing"})
        self.assertEqual(self.eng.sections.queries.call_count, 3)

    def test_sync_and_settings_changes_bust_cache(self):
        self.client.get(api("queries"))
        SyncRun.objects.create(site=self.site, source="gsc", ok=True, finished=datetime.now(timezone.utc))
        self.client.get(api("queries"))
        self.assertEqual(self.eng.sections.queries.call_count, 2)
        TopicCluster.objects.create(site=self.site, name="Ltd", rules=[])
        self.client.get(api("queries"))
        Keyword.objects.create(site=self.site, text="trail pass")
        self.client.get(api("queries"))
        self.site.brand_keywords = "mpd"
        self.site.save()
        self.client.get(api("queries"))
        SavedFilter.objects.create(user=self.user, name="X", params="f=query%3Acontains%3Ax")
        self.client.get(api("queries"))
        self.assertEqual(self.eng.sections.queries.call_count, 6)

    def test_cache_is_per_user(self):
        self.client.get(api("meta"))
        other = User.objects.create_user("other", password="pw-test-123", is_staff=True)
        self.client.force_login(other)
        self.client.get(api("meta"))
        self.assertEqual(self.eng.sections.meta.call_count, 2)

    def test_live_errors_are_not_cached(self):
        self.eng.sections.countries.side_effect = lambda ctx, **kw: _base(
            "countries", live=True, unavailable={"code": "live_error", "message": "Google said no."})
        self.client.get(api("countries"))
        body = self.client.get(api("countries")).json()
        self.assertEqual(body["unavailable"]["code"], "live_error")
        self.assertEqual(self.eng.sections.countries.call_count, 2)


class ExpandExportTests(ApiBase):
    def test_expand_params(self):
        resp = self.client.get(api("expand", "queries"), {"range": "7d", "sort": "clicks", "dir": "desc",
                                                          "search": " ltd ", "page": "2", "per": "900"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual((body["section"], body["sort"], body["dir"], body["search"]), ("queries", "clicks", "desc", "ltd"))
        args, kwargs = self.eng.sections.expand.call_args
        self.assertEqual(len(args), 1)
        self.assertEqual(kwargs, {"section": "queries", "tab": "all", "metric": "clicks", "sort": "clicks", "desc": True,
                                  "search": "ltd", "page": 2, "per": 500})
        self.client.get(api("expand", "new_pages"), {"dir": "asc"})
        self.assertIs(self.eng.sections.expand.call_args.kwargs["desc"], False)
        self.client.get(api("expand", "tracked"))
        self.assertIsNone(self.eng.sections.expand.call_args.kwargs["desc"])

    def test_expand_unknown_section_and_bad_sort(self):
        self.assertEqual(self.client.get(api("expand", "chart")).status_code, 404)
        self.assertEqual(self.client.get(api("expand", "queries"), {"sort": "volume"}).status_code, 400)
        self.assertEqual(self.client.get(api("expand", "queries"), {"dir": "up"}).status_code, 400)

    def test_export_csv(self):
        resp = self.client.get(api("export", "queries"), {"range": "7d", "sort": "ctr", "dir": "asc"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv; charset=utf-8")
        self.assertEqual(resp["Content-Disposition"],
                         f'attachment; filename="{DOMAIN}-queries-2026-11-07-2026-11-13.csv"')
        lines = resp.content.decode().splitlines()
        self.assertEqual(lines[0], ",".join(HEADER))
        self.assertEqual(lines[1], "trail pass calculator for limited edition,20,50,40.00%,1.5,10,40,25.00%,2.0")
        self.assertEqual(lines[2], "'=HYPERLINK(1),0,2,0.00%,12.2,,,,")
        _, kwargs = self.eng.sections.export_rows.call_args
        self.assertEqual((kwargs["sort"], kwargs["desc"]), ("ctr", False))

    def test_export_sections(self):
        for section in ("chart", "branded", "counting", "new_queries"):
            self.assertEqual(self.client.get(api("export", section)).status_code, 200, section)
        self.assertEqual(self.client.get(api("export", "nope")).status_code, 404)

    def test_export_state_error(self):
        resp = self.client.get(api("export", "queries"), {"f": "query:regex:(x"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "bad_state")


class RuleSetTests(ApiBase):
    url = "settings_clusters"

    def create(self, name="Limited edition", rules=None, **extra):
        rules = rules or [{"field": "query", "op": "contains", "value": "limited edition"}]
        return self.send("POST", api(self.url), {"name": name, "rules": rules, **extra})

    def test_create_list_update_delete(self):
        resp = self.create(priority=True)
        self.assertEqual(resp.status_code, 201)
        item = resp.json()["item"]
        self.assertEqual((item["name"], item["priority"], item["order"]), ("Limited edition", True, 0))
        second = self.create("Refunds", [{"op": "contains", "value": " refund "}]).json()["item"]
        self.assertEqual(second["order"], 1)
        self.assertEqual(second["rules"], [{"field": "query", "op": "contains", "value": "refund"}])

        items = self.client.get(api(self.url)).json()["items"]
        self.assertEqual([i["name"] for i in items], ["Limited edition", "Refunds"])
        self.assertNotIn("matches", items[0])

        resp = self.send("PATCH", api("settings_cluster", second["id"]), {"name": "Refund", "priority": True})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual((resp.json()["item"]["name"], resp.json()["item"]["priority"]), ("Refund", True))

        resp = self.send("DELETE", api("settings_cluster", second["id"]))
        self.assertEqual(resp.json(), {"ok": True})
        self.assertFalse(TopicCluster.objects.filter(pk=second["id"]).exists())

    def test_counts(self):
        self.create()
        self.create("Nothing", [{"field": "query", "op": "contains", "value": "nomatch"}])
        items = self.client.get(api(self.url), {"counts": "1"}).json()["items"]
        self.assertEqual([i["matches"] for i in items], [3, 0])

    def test_any_value_is_normalised(self):
        rules = [{"field": "query", "op": "any", "value": "ltd edition\nLimited Edition, special run | ltd edition\n\n"}]
        item = self.create(rules=rules).json()["item"]
        self.assertEqual(item["rules"][0]["value"], ["ltd edition", "Limited Edition", "special run"])
        rules = [{"field": "query", "op": "not_any", "value": [" a ", "b", "a"]}]
        item = self.create("Other", rules=rules).json()["item"]
        self.assertEqual(item["rules"][0]["value"], ["a", "b"])

    def test_validation(self):
        cases = [
            ({"name": "", "rules": [{"op": "contains", "value": "x"}]}, "Add a name."),
            ({"name": "A", "rules": []}, "Add at least one rule."),
            ({"name": "A", "rules": "x"}, "Rules must be a list."),
            ({"name": "A", "rules": [{"op": "starts", "value": "x"}]}, "Rule 1: unknown condition."),
            ({"name": "A", "rules": [{"field": "country", "op": "contains", "value": "x"}]},
             "Rule 1: field must be query or page."),
            ({"name": "A", "rules": [{"op": "contains", "value": "x"}, {"op": "contains", "value": "  "}]},
             "Rule 2: add a value."),
            ({"name": "A", "rules": [{"op": "any", "value": " , |"}]}, "Rule 1: add at least one value."),
            ({"name": "A", "rules": [{"op": "contains", "value": ["x"]}]}, "Rule 1: value must be text."),
            ({"name": "A", "priority": "yes", "rules": [{"op": "contains", "value": "x"}]}, "priority must be true or false."),
            ({"name": "x" * 121, "rules": [{"op": "contains", "value": "x"}]}, "Names can be 120 characters at most."),
        ]
        for data, message in cases:
            resp = self.send("POST", api(self.url), data)
            self.assertEqual(resp.status_code, 400, data)
            self.assertEqual(resp.json()["error"], {"code": "bad_input", "message": message})
        resp = self.create(rules=[{"field": "query", "op": "regex", "value": "(ltd"}])
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(resp.json()["error"]["message"].startswith("Rule 1: regex is not valid"))
        resp = self.send("POST", api(self.url), "not an object")
        self.assertEqual(resp.json()["error"]["message"], "Send a JSON object.")

    def test_duplicate_names(self):
        self.create()
        resp = self.create("limited edition")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "duplicate")
        other = self.create("Other").json()["item"]
        resp = self.send("PATCH", api("settings_cluster", other["id"]), {"name": "Limited edition"})
        self.assertEqual(resp.json()["error"]["code"], "duplicate")

    def test_other_site_items_are_404(self):
        foreign = TopicCluster.objects.create(site=self.other, name="X", rules=[])
        for method in ("GET", "PATCH", "DELETE"):
            resp = self.send(method, api("settings_cluster", foreign.pk), {} if method == "PATCH" else None)
            self.assertEqual(resp.status_code, 404)
        self.assertTrue(TopicCluster.objects.filter(pk=foreign.pk).exists())

    def test_order(self):
        a = self.create("A").json()["item"]
        b = self.create("B").json()["item"]
        c = self.create("C").json()["item"]
        resp = self.send("POST", api("settings_clusters_order"), {"ids": [c["id"], a["id"]]})
        self.assertEqual(resp.json(), {"ok": True})
        self.assertEqual([i["name"] for i in self.client.get(api(self.url)).json()["items"]], ["C", "A", "B"])
        foreign = TopicCluster.objects.create(site=self.other, name="X", rules=[])
        resp = self.send("POST", api("settings_clusters_order"), {"ids": [foreign.pk]})
        self.assertEqual(resp.status_code, 400)
        resp = self.send("POST", api("settings_clusters_order"), {"ids": "1,2"})
        self.assertEqual(resp.status_code, 400)
        self.assertIsNotNone(b)


class GroupTests(ApiBase):
    def test_groups_crud_defaults_to_page_field(self):
        resp = self.send("POST", api("settings_groups"), {"name": "Calculators", "priority": False,
                                                          "rules": [{"op": "contains", "value": "/calculators/"}]})
        self.assertEqual(resp.status_code, 201)
        item = resp.json()["item"]
        self.assertEqual(item["rules"][0]["field"], "page")
        self.assertTrue(ContentGroup.objects.filter(site=self.site, name="Calculators").exists())
        resp = self.send("PATCH", api("settings_group", item["id"]),
                         {"rules": [{"field": "page", "op": "regex", "value": "^https://[^/]+/news/"}]})
        self.assertEqual(resp.json()["item"]["rules"][0]["op"], "regex")
        self.assertEqual(self.send("POST", api("settings_groups_order"), {"ids": [item["id"]]}).status_code, 200)
        self.assertEqual(self.send("DELETE", api("settings_group", item["id"])).json(), {"ok": True})


class BrandTests(ApiBase):
    def test_get_and_put(self):
        body = self.client.get(api("settings_brand")).json()
        self.assertEqual(body, {"ok": True, "brand_keywords": ["mypassdesk"], "brand_regex": ""})
        resp = self.send("PUT", api("settings_brand"), {
            "brand_keywords": "MyPassDesk, my  pass desk,mpd,,mpd", "brand_regex": " mpd ?app "})
        self.assertEqual(resp.json(), {"ok": True, "brand_keywords": ["mypassdesk", "my pass desk",
                                                                      "mpd"], "brand_regex": "mpd ?app"})
        self.site.refresh_from_db()
        self.assertEqual(self.site.brand_keywords, "mypassdesk,my pass desk,mpd")
        resp = self.send("PUT", api("settings_brand"), {"brand_keywords": ["A", "b "]})
        self.assertEqual(resp.json()["brand_keywords"], ["a", "b"])
        self.assertEqual(resp.json()["brand_regex"], "mpd ?app")

    def test_bad_regex(self):
        resp = self.send("PUT", api("settings_brand"), {"brand_regex": "(mpd"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "bad_input")
        resp = self.send("PUT", api("settings_brand"), {"brand_regex": "a{90000}"})
        self.assertEqual((resp.status_code, resp.json()["error"]["message"]), (
            400, "The brand pattern is not a valid regular expression (too complex, make it simpler)."))
        resp = self.send("PUT", api("settings_brand"), {"brand_keywords": 5})
        self.assertEqual(resp.status_code, 400)


class PreviewTests(ApiBase):
    def test_cluster_and_group_preview(self):
        resp = self.send("POST", api("settings_preview"), {
            "kind": "cluster", "rules": [{"field": "query", "op": "contains", "value": "limited"}]})
        self.assertEqual(resp.json(), {"ok": True, "matches": 3, "unit": "queries", "sample": ["x", "y", "z"],
                                       "warnings": []})
        resp = self.send("POST", api("settings_preview"), {
            "kind": "group", "rules": [{"op": "contains", "value": "nomatch"}]})
        self.assertEqual(resp.json()["warnings"], ["These expressions do not match any pages"])
        args = self.eng.sections.preview_rules.call_args.args
        self.assertEqual((args[1], args[2]), ("group", [{"field": "page", "op": "contains", "value": "nomatch"}]))

    def test_brand_preview(self):
        resp = self.send("POST", api("settings_preview"), {"kind": "brand", "brand_keywords": "mpd,trail.pass",
                                                           "brand_regex": "(?i)my ?pass"})
        self.assertEqual(resp.json()["matches"], 2)
        args = self.eng.sections.preview_rules.call_args.args
        self.assertEqual(args[1:], ("brand", {"brand_keywords": ["mpd", "trail.pass"], "brand_regex": "(?i)my ?pass"}))
        resp = self.send("POST", api("settings_preview"), {"kind": "brand", "brand_keywords": "x", "brand_regex": "(x"})
        self.assertEqual(resp.status_code, 400)
        resp = self.send("POST", api("settings_preview"), {"kind": "brand", "brand_keywords": ""})
        self.assertEqual(resp.json()["matches"], 0)

    def test_preview_validation(self):
        self.assertEqual(self.send("POST", api("settings_preview"), {"kind": "page", "rules": []}).status_code, 400)
        resp = self.send("POST", api("settings_preview"), {"kind": "cluster", "rules": [{"op": "regex", "value": "("}]})
        self.assertEqual(resp.status_code, 400)

    def test_preview_is_cached(self):
        data = {"kind": "cluster", "rules": [{"field": "query", "op": "contains", "value": "limited"}]}
        self.send("POST", api("settings_preview"), data)
        self.send("POST", api("settings_preview"), data)
        self.assertEqual(self.eng.sections.preview_rules.call_count, 1)


class SavedFilterTests(ApiBase):
    url = reverse("rt:api:saved_filters")

    def create(self, name="LTD mobile", site=DOMAIN, params="f=query%3Acontains%3Altd&f=device%3Ainclude%3AMOBILE"):
        return self.send("POST", self.url, {"name": name, "site": site, "params": params})

    def test_create_and_list(self):
        resp = self.create()
        self.assertEqual(resp.status_code, 201)
        item = resp.json()["item"]
        self.assertEqual(item["site"], DOMAIN)
        self.assertEqual(item["filters"], ["query:contains:ltd", "device:include:MOBILE"])
        self.assertEqual(item["params"], "f=query%3Acontains%3Altd&f=device%3Ainclude%3AMOBILE")
        self.assertEqual(len(item["labels"]), 2)
        self.create("No URL params", None, "f=page%3Anot_contains%3A%3F")
        self.create("Elsewhere", "tentdesk.example", "f=query%3Acontains%3Aleave")
        other = User.objects.create_user("other", password="pw-test-123")
        SavedFilter.objects.create(user=other, site=None, name="Theirs", params="f=query%3Acontains%3Ax")

        items = self.client.get(self.url, {"site": DOMAIN}).json()["items"]
        self.assertEqual(sorted(i["name"] for i in items), ["LTD mobile", "No URL params"])
        self.assertEqual(len(self.client.get(self.url).json()["items"]), 3)
        self.assertEqual(self.client.get(self.url, {"site": "nope.example"}).status_code, 404)

    def test_keeps_only_valid_filters(self):
        resp = self.create(params="f=saved%3A3&f=bogus%3Ax&f=query%3Acontains%3Altd&f=query%3Acontains%3Altd")
        self.assertEqual(resp.json()["item"]["filters"], ["query:contains:ltd"])
        resp = self.create("Empty", params="f=saved%3A3&f=bogus")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["message"], "Add at least one filter to save.")
        resp = self.create("Big regex", params="f=query%3Aregex%3Aa%7B90000%7D")
        self.assertEqual(resp.status_code, 400)
        resp = self.create("Bad regex", params="f=query%3Aregex%3A%28x")
        self.assertEqual(resp.status_code, 400)
        resp = self.send("POST", self.url, {"name": "List", "site": None, "filters": ["page:contains:/blog/"]})
        self.assertEqual(resp.json()["item"]["params"], "f=page%3Acontains%3A%2Fblog%2F")

    def test_duplicates_including_all_sites(self):
        self.create("Same", None)
        resp = self.create("same", None)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "duplicate")
        self.assertEqual(self.create("Same", DOMAIN).status_code, 201)
        self.assertEqual(self.create("X", "nope.example").status_code, 400)

    def test_patch_and_delete(self):
        item = self.create().json()["item"]
        url = reverse("rt:api:saved_filter", args=(item["id"],))
        resp = self.send("PATCH", url, {"name": "Renamed", "site": None})
        self.assertEqual((resp.json()["item"]["name"], resp.json()["item"]["site"]), ("Renamed", None))
        resp = self.send("PATCH", url, {"filters": ["query:contains:ltd"]})
        self.assertEqual(resp.json()["item"]["filters"], ["query:contains:ltd"])
        resp = self.send("PATCH", url, {"filters": []})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.send("DELETE", url).json(), {"ok": True})
        self.assertFalse(SavedFilter.objects.filter(pk=item["id"]).exists())

    def test_other_users_filters_are_404(self):
        other = User.objects.create_user("other", password="pw-test-123")
        sf = SavedFilter.objects.create(user=other, site=None, name="Theirs", params="f=query%3Acontains%3Ax")
        url = reverse("rt:api:saved_filter", args=(sf.pk,))
        self.assertEqual(self.send("PATCH", url, {"name": "Mine"}).status_code, 404)
        self.assertEqual(self.send("DELETE", url).status_code, 404)
        self.assertTrue(SavedFilter.objects.filter(pk=sf.pk, name="Theirs").exists())


class RealEngineTests(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        brand_keywords="mypassdesk")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        end = date(2026, 11, 13)
        queries = ["trail pass calculator", "mypassdesk", "ltd edition trail pass", "how much trail pass"]
        page = f"https://{DOMAIN}/calculators/trail-pass"
        for n in range(60):
            day = end - timedelta(days=n)
            GscSiteDay.objects.create(site=self.site, date=day, clicks=50 + n % 7, impressions=900, position=8.5)
            GscPageDay.objects.create(site=self.site, date=day, page=page, clicks=40, impressions=700, position=7.0)
            for i, q in enumerate(queries):
                GscQueryDay.objects.create(site=self.site, date=day, query=q, clicks=10 - i, impressions=100 + i,
                                           position=2.0 + i * 4)
            for code in ("gbr", "usa"):
                GscCountryDay.objects.create(site=self.site, date=day, country=code, clicks=20, impressions=400,
                                             position=8.0)
            for code in ("MOBILE", "DESKTOP"):
                GscDeviceDay.objects.create(site=self.site, date=day, device=code, clicks=20, impressions=400,
                                            position=8.0)
        Keyword.objects.create(site=self.site, text="trail pass calculator")
        SyncRun.objects.create(site=self.site, source="gsc", ok=True, finished=datetime.now(timezone.utc))
        # no Google calls from tests
        patcher = mock.patch("tracker.sources.google.session", side_effect=RuntimeError("no network in tests"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sections_answer(self):
        for name in SECTION_NAMES:
            resp = self.client.get(api(name), {"range": "7d"})
            self.assertEqual(resp.status_code, 200, (name, resp.content[:300]))
            body = resp.json()
            self.assertIs(body["ok"], True)
            if name == "meta":
                self.assertEqual(body["through"], "2026-11-13")
                continue
            for key in COMMON:
                self.assertIn(key, body, f"{name} {key}")
        body = self.client.get(api("queries"), {"range": "7d"}).json()
        self.assertEqual(body["rows"][0]["key"], "trail pass calculator")

    def test_expand_export_and_errors(self):
        body = self.client.get(api("expand", "queries"), {"range": "7d", "search": "trail", "sort": "clicks"}).json()
        self.assertTrue(body["ok"])
        self.assertTrue(all("trail" in r["label"] for r in body["rows"]))
        resp = self.client.get(api("export", "queries"), {"range": "7d"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.decode().startswith("Query,"))
        resp = self.client.get(api("queries"), {"f": "query:regex:(abc"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "bad_state")

    def test_meta_marks_bad_filter_chip(self):
        bad = ["query:contains:ltd", "query:regex:(abc", "cluster:999"]
        resp = self.client.get(api("meta"), {"range": "7d", "f": bad})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        chips = {c["f"]: c for c in body["chips"]}
        self.assertIsNone(chips["query:contains:ltd"]["error"])
        self.assertIn("Query matches regex", chips["query:regex:(abc"]["error"])
        self.assertTrue(chips["cluster:999"]["error"])
        self.assertEqual(body["state"]["f"], bad)
        self.assertEqual(body["query"], "range=7d&f=query%3Acontains%3Altd&f=query%3Aregex%3A%28abc&f=cluster%3A999")

    def test_bad_saved_chip_hides_other_users_name(self):
        other = User.objects.create_user("other", password="pw-test-456")
        sf = SavedFilter.objects.create(user=other, site=self.site, name="Secret client list",
                                        params="f=query%3Acontains%3Altd")
        body = self.client.get(api("meta"), {"range": "7d", "f": f"saved:{sf.pk}"}).json()
        self.assertEqual(body["chips"][0]["label"], f"Saved filter {sf.pk}")
        self.assertEqual(body["chips"][0]["error"], "Saved filter not found.")

    def test_settings_with_real_engine(self):
        resp = self.client.post(api("settings_preview"), data=json.dumps({
            "kind": "cluster", "rules": [{"field": "query", "op": "contains", "value": "trail pass"}]}),
            content_type="application/json")
        self.assertEqual(resp.json()["matches"], 3)
        resp = self.client.post(api("settings_preview"), data=json.dumps({
            "kind": "brand", "brand_keywords": "mypassdesk"}), content_type="application/json")
        self.assertEqual(resp.json()["matches"], 1)
        resp = self.client.post(api("settings_clusters"), data=json.dumps({
            "name": "Bad", "rules": [{"field": "query", "op": "regex", "value": "(x"}]}), content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(reverse("rt:api:saved_filters"), data=json.dumps({
            "name": "Ltd", "site": DOMAIN, "params": "f=query%3Acontains%3Altd"}), content_type="application/json")
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["item"]["labels"], ["Query contains ltd"])
