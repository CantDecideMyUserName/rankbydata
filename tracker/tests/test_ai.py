import json
from datetime import date, datetime, timedelta, timezone as dt_tz
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from tracker.ai import client, prompts, setup
from tracker.api.common import BadInput
from tracker.models import (
    AiSetupRun, ContentGroup, GscPageDay, GscQueryDay, GscSiteDay, Site, SyncRun, TopicCluster,
)

DOMAIN = "mypassdesk.example"
OTHER = "tentdesk.example"
END = date(2026, 11, 13)
KEY = "sk-test-secret-123"
QUERIES = {
    "trail pass calculator": 50, "mypassdesk": 30, "my pass desk": 12,
    "dog walking group trail pass": 20, "dwg trail pass": 8, "group ride trail pass": 15,
    "trail pass refund": 5,
}
PAGES = {
    "/calculators/trail-pass": 60, "/calculators/ltd-edition": 25, "/rates/group-rides": 15,
    "/rates/dog-walking-groups": 12, "/news/summer-2026": 4, "/": 40,
}


def api(name, *args):
    return reverse(f"rt:api:{name}", args=(DOMAIN, *args))


def answer(content, tokens=(100, 50), finish="stop", model="deepseek-chat"):
    resp = mock.Mock(status_code=200)
    resp.json.return_value = {
        "model": model, "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]},
        "choices": [{"finish_reason": finish,
                     "message": {"content": content if isinstance(content, str) else json.dumps(content)}}],
    }
    return resp


BRAND = {"brand_keywords": ["mypassdesk", "My Pass Desk", "mpd", "mypassdesk"],
         "brand_regex": "my ?pass ?desk", "summary": "  Free trail pass calculators\nfor walkers and riders. "}
CLUSTERS = {"clusters": [
    {"name": "Dog walking groups", "priority": True,
     "rules": [{"field": "query", "op": "any", "value": ["dog walking", "dwg"]}]},
    {"name": "Group rides", "priority": "false", "rules": {"field": "query", "op": "contains", "value": "group ride"}},
    {"name": "Broken", "rules": [{"field": "query", "op": "regex", "value": "(oops"}]},
    {"name": "dog walking GROUPS", "rules": [{"field": "query", "op": "contains", "value": "group"}]},
    {"name": "Limited edition", "rules": [{"field": "query", "op": "contains", "value": "ltd"}]},
    {"name": "", "rules": [{"field": "query", "op": "contains", "value": "x"}]},
    "not a dict",
]}
GROUPS = {"groups": [
    {"name": "Calculators", "priority": True, "rules": [{"field": "page", "op": "contains", "value": "/calculators/"}]},
    {"name": "Rates pages", "rules": [{"field": "page", "op": "contains", "value": "/rates/"}]},
    {"name": "Home", "rules": [{"field": "page", "op": "equals", "value": "/"}]},
]}


def fake_chat(answers):
    calls = []

    def chat(system, user, max_tokens=4000, temperature=0.2):
        part = next(k for k, v in prompts.SYSTEM.items() if v == system)
        calls.append((part, json.loads(user), max_tokens))
        value = answers["groups"] if part == "groups_fix" and part not in answers else answers[part]
        if isinstance(value, Exception):
            raise value
        if isinstance(value, dict) and "content" in value:
            return value
        return {"content": value, "tokens_in": 100, "tokens_out": 40, "model": "deepseek-chat", "partial": False}

    chat.calls = calls
    return chat


@override_settings(DEEPSEEK_API_KEY=KEY)
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.site = Site.objects.create(name="Trail Pass", domain=DOMAIN, gsc_property=f"sc-domain:{DOMAIN}",
                                        brand_keywords="mypassdesk")
        self.user = User.objects.create_user("tester", password="pw-test-123", is_staff=True)
        self.client.force_login(self.user)
        rows_q, rows_p, rows_s = [], [], []
        for n in range(30):
            day = END - timedelta(days=n)
            rows_s.append(GscSiteDay(site=self.site, date=day, clicks=100, impressions=2000, position=8.0))
            for q, c in QUERIES.items():
                rows_q.append(GscQueryDay(site=self.site, date=day, query=q, clicks=c, impressions=c * 20, position=5.0))
            for p, c in PAGES.items():
                rows_p.append(GscPageDay(site=self.site, date=day, page=f"https://{DOMAIN}{p}", clicks=c,
                                         impressions=c * 30, position=6.0))
        GscSiteDay.objects.bulk_create(rows_s)
        GscQueryDay.objects.bulk_create(rows_q)
        GscPageDay.objects.bulk_create(rows_p)
        SyncRun.objects.create(site=self.site, source="gsc", ok=True, finished=datetime.now(dt_tz.utc))

    def run_with(self, kind, answers):
        run = AiSetupRun.objects.create(site=self.site, user=self.user, kind=kind)
        chat = fake_chat(answers)
        with mock.patch("tracker.ai.client.chat", side_effect=chat):
            setup.execute(run.pk)
        run.refresh_from_db()
        return run, chat.calls

    def send(self, method, url, data=None):
        return self.client.generic(method, url, json.dumps(data if data is not None else {}),
                                   content_type="application/json")


class ParseTests(TestCase):
    def test_plain_and_wrapped_json(self):
        self.assertEqual(client.parse_json('{"a": 1}'), ({"a": 1}, False))
        self.assertEqual(client.parse_json('```json\n{"a": [1, 2]}\n```'), ({"a": [1, 2]}, False))
        self.assertEqual(client.parse_json('Here you go: {"a": 1} Hope it helps.'), ({"a": 1}, False))

    def test_truncated_json_is_repaired(self):
        text = ('{"clusters": [{"name": "A", "rules": [{"field": "query", "op": "any", "value": ["x", "y"]}]}, '
                '{"name": "B", "rules": [{"field": "qu')
        value, partial = client.parse_json(text)
        self.assertTrue(partial)
        self.assertEqual(value["clusters"][0]["name"], "A")
        self.assertEqual(value["clusters"][0]["rules"][0]["value"], ["x", "y"])
        value, partial = client.parse_json('{"summary": "Free calc", "brand_keywords": ["a", "b')
        self.assertTrue(partial)
        self.assertEqual(value, {"summary": "Free calc", "brand_keywords": ["a"]})

    def test_bad_json(self):
        for text in ("", "   ", "no json here", "[1, 2]", '{"a": ', "{{{{"):
            with self.assertRaises(client.AiError, msg=text):
                client.parse_json(text)
        with self.assertRaises(client.AiError):
            client.parse_json(None)


class ClientTests(TestCase):
    @override_settings(DEEPSEEK_API_KEY="")
    def test_no_key(self):
        with mock.patch("tracker.ai.client.requests.post") as post:
            with self.assertRaises(client.NotConfigured):
                client.chat("s", "u")
        post.assert_not_called()

    @override_settings(DEEPSEEK_API_KEY=KEY, DEEPSEEK_BASE_URL="https://api.deepseek.com/",
                       DEEPSEEK_MODEL="deepseek-chat")
    def test_request_and_result(self):
        with mock.patch("tracker.ai.client.requests.post", return_value=answer({"summary": "x"}, (321, 45))) as post:
            res = client.chat("sys", "usr", max_tokens=900)
        self.assertEqual(res, {"content": {"summary": "x"}, "tokens_in": 321, "tokens_out": 45,
                               "model": "deepseek-chat", "partial": False})
        url = post.call_args.args[0]
        kw = post.call_args.kwargs
        self.assertEqual(url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(kw["headers"]["Authorization"], f"Bearer {KEY}")
        self.assertEqual(kw["json"]["model"], "deepseek-chat")
        self.assertEqual(kw["json"]["response_format"], {"type": "json_object"})
        self.assertEqual(kw["json"]["max_tokens"], 900)
        self.assertEqual(kw["json"]["chat_template_kwargs"], {"thinking": False})
        self.assertEqual([m["role"] for m in kw["json"]["messages"]], ["system", "user"])
        self.assertEqual(kw["timeout"], client.TIMEOUT)

    @override_settings(DEEPSEEK_API_KEY=KEY)
    def test_provider_that_rejects_the_thinking_switch(self):
        with mock.patch("tracker.ai.client.requests.post",
                        side_effect=[mock.Mock(status_code=400), answer({"a": 1})]) as post:
            res = client.chat("s", "u")
        self.assertEqual(res["content"], {"a": 1})
        self.assertEqual(post.call_count, 2)
        self.assertNotIn("chat_template_kwargs", post.call_args.kwargs["json"])

    @override_settings(DEEPSEEK_API_KEY=KEY)
    def test_reasoning_that_uses_up_the_room(self):
        with mock.patch("tracker.ai.client.requests.post", return_value=answer("", finish="length")):
            with self.assertRaisesMessage(client.AiError, "ran out of room"):
                client.chat("s", "u")

    @override_settings(DEEPSEEK_API_KEY=KEY)
    def test_cut_short_answer_is_partial(self):
        with mock.patch("tracker.ai.client.requests.post", return_value=answer('{"a": [1, 2', finish="length")):
            res = client.chat("s", "u")
        self.assertEqual(res["content"], {"a": [1]})
        self.assertTrue(res["partial"])

    @override_settings(DEEPSEEK_API_KEY=KEY)
    def test_errors_never_show_the_key(self):
        cases = [
            mock.Mock(status_code=401), mock.Mock(status_code=402), mock.Mock(status_code=429),
            mock.Mock(status_code=500), requests.Timeout(f"timeout {KEY}"),
            requests.ConnectionError(f"Bearer {KEY}"), answer("not json at all"),
        ]
        bad = mock.Mock(status_code=200)
        bad.json.side_effect = ValueError("bad")
        cases.append(bad)
        empty = mock.Mock(status_code=200)
        empty.json.return_value = {"choices": []}
        cases.append(empty)
        for case in cases:
            kwargs = {"side_effect": case} if isinstance(case, Exception) else {"return_value": case}
            with mock.patch("tracker.ai.client.requests.post", **kwargs):
                with self.assertRaises(client.AiError) as ctx:
                    client.chat("s", "u")
            self.assertNotIn(KEY, str(ctx.exception))
            self.assertIsNone(ctx.exception.__cause__)
            self.assertTrue(str(ctx.exception))


class GatherAndPromptTests(Base):
    def test_gather_payload(self):
        GscQueryDay.objects.create(site=self.site, date=END - timedelta(days=95), query="old query", clicks=999,
                                   impressions=999, position=1.0)
        TopicCluster.objects.create(site=self.site, name="Existing", rules=[
            {"field": "query", "op": "contains", "value": "refund"}])
        payload, stats = setup.gather(self.site, "full")
        self.assertEqual(payload["site"], {"name": "Trail Pass", "domain": DOMAIN})
        self.assertEqual(payload["queries"][0], ["trail pass calculator", 1500, 30000])
        self.assertNotIn("old query", [q[0] for q in payload["queries"]])
        self.assertEqual(payload["pages"][0][0], "/calculators/trail-pass")
        self.assertEqual(payload["existing_clusters"], ["Existing"])
        self.assertEqual(payload["brand"], {"keywords": ["mypassdesk"], "regex": ""})
        self.assertNotIn("clusters", payload)
        self.assertEqual(stats["queries"], len(QUERIES))
        self.assertEqual(stats["pages"], len(PAGES))
        self.assertEqual(stats["end"], END.isoformat())
        self.assertEqual(stats["start"], (END - timedelta(days=89)).isoformat())
        payload, _ = setup.gather(self.site, "priorities")
        self.assertEqual(payload["clusters"][0]["name"], "Existing")
        self.assertEqual(payload["clusters"][0]["rules"], "query contains refund")

    def test_caps(self):
        rows = [GscQueryDay(site=self.site, date=END, query=f"query {n} " + "x" * 280, clicks=5000 + n,
                            impressions=5, position=3.0) for n in range(320)]
        rows += [GscPageDay(site=self.site, date=END, page=f"https://{DOMAIN}/p/{n}", clicks=1000 + n, impressions=5,
                            position=3.0) for n in range(230)]
        GscQueryDay.objects.bulk_create([r for r in rows if isinstance(r, GscQueryDay)])
        GscPageDay.objects.bulk_create([r for r in rows if isinstance(r, GscPageDay)])
        payload, stats = setup.gather(self.site, "full")
        self.assertLessEqual(stats["chars"], setup.CHAR_CAP)
        self.assertLess(stats["queries"], setup.QUERY_CAP)
        self.assertLessEqual(stats["pages"], setup.PAGE_CAP)
        self.assertTrue(payload["queries"][0][0].startswith("query 319 "))
        self.assertIn("300", setup.PRIVACY)
        self.assertIn("200", setup.PRIVACY)

    def test_query_cap_without_char_limit(self):
        GscQueryDay.objects.bulk_create([GscQueryDay(site=self.site, date=END, query=f"q{n}", clicks=n, impressions=n,
                                                     position=3.0) for n in range(400)])
        _, stats = setup.gather(self.site, "clusters")
        self.assertEqual(stats["queries"], setup.QUERY_CAP)

    def test_prompts_send_only_what_each_part_needs(self):
        payload, _ = setup.gather(self.site, "full")
        system, user = prompts.build("clusters", payload)
        data = json.loads(user)
        self.assertIn('"op": "any"', system)
        self.assertIn("existing_clusters", system)
        self.assertEqual(set(data), {"site", "brand", "queries", "existing_clusters", "notes"})
        data = json.loads(prompts.build("groups", payload)[1])
        self.assertEqual(set(data), {"site", "pages", "existing_groups", "notes"})
        data = json.loads(prompts.build("summary", payload)[1])
        self.assertEqual(set(data), {"site", "queries", "pages", "notes"})
        for part, system in prompts.SYSTEM.items():
            self.assertIn("JSON only", system, part)
            self.assertNotIn("\u2014", system)
            self.assertNotIn("\u2013", system)
        self.assertEqual(set(prompts.SYSTEM), set(prompts.NEEDS))
        for parts in setup.PARTS.values():
            for part in parts:
                self.assertIn(part, prompts.SYSTEM)


class ExecuteTests(Base):
    def test_full_run(self):
        TopicCluster.objects.create(site=self.site, name="Group Rides", rules=[
            {"field": "query", "op": "contains", "value": "second"}])
        run, calls = self.run_with("full", {"brand_summary": BRAND, "clusters": CLUSTERS, "groups": GROUPS})
        self.assertEqual(run.status, "done", run.error)
        self.assertEqual([c[0] for c in calls], ["brand_summary", "clusters", "groups", "groups_fix"])
        self.assertEqual((run.tokens_in, run.tokens_out), (400, 160))
        self.assertEqual(run.input_stats["calls"], 4)
        self.assertIsNotNone(run.finished)
        out = run.output
        self.assertEqual(out["brand"]["keywords"], ["mypassdesk", "my pass desk", "mpd"])
        self.assertEqual(out["brand"]["have"], ["mypassdesk"])
        self.assertEqual(out["brand"]["regex"], "my ?pass ?desk")
        self.assertEqual(out["brand"]["matches"], 2)
        self.assertFalse(out["brand"]["keep_regex"])
        self.assertEqual(out["summary"], "Free trail pass calculators for walkers and riders.")
        names = [c["name"] for c in out["clusters"]]
        self.assertEqual(names, ["Dog walking groups", "Group rides", "Limited edition"])
        dwg, second, ltd = out["clusters"]
        self.assertEqual((dwg["matches"], dwg["priority"], dwg["exists"]), (2, True, False))
        self.assertEqual((second["matches"], second["priority"], second["exists"]), (1, False, True))
        self.assertEqual(second["rules"], [{"field": "query", "op": "contains", "value": "group ride"}])
        self.assertEqual(ltd["matches"], 0)
        reasons = {d["name"]: d["reason"] for d in out["dropped"]}
        self.assertIn("regex", reasons["Broken"])
        self.assertEqual(reasons["dog walking GROUPS"], "Same name as another suggestion.")
        self.assertIn("", reasons)
        self.assertEqual(len(out["dropped"]), 4)
        groups = {g["name"]: g for g in out["groups"]}
        self.assertEqual(groups["Calculators"]["matches"], 2)
        self.assertEqual(groups["Rates pages"]["matches"], 2)
        self.assertEqual(groups["Home"]["matches"], 1)
        self.assertTrue(groups["Calculators"]["priority"])
        self.assertNotIn("partial", out)
        self.assertNotIn("missing", out)

    def test_counts_match_the_settings_preview(self):
        run, _ = self.run_with("clusters", {"clusters": CLUSTERS})
        for item in run.output["clusters"]:
            resp = self.send("POST", api("settings_preview"), {"kind": "cluster", "rules": item["rules"]})
            self.assertEqual(resp.json()["matches"], item["matches"], item["name"])
        run, _ = self.run_with("groups", {"groups": GROUPS})
        for item in run.output["groups"]:
            resp = self.send("POST", api("settings_preview"), {"kind": "group", "rules": item["rules"]})
            self.assertEqual(resp.json()["matches"], item["matches"], item["name"])

    def test_single_kinds_call_one_part(self):
        run, calls = self.run_with("summary", {"summary": {"summary": "Short."}})
        self.assertEqual([c[0] for c in calls], ["summary"])
        self.assertEqual(run.output, {"dropped": [], "summary": "Short."})
        run, calls = self.run_with("brand", {"brand": {"brand_keywords": "mpd", "brand_regex": "(bad"}})
        self.assertEqual(run.output["brand"]["keywords"], ["mpd"])
        self.assertEqual(run.output["brand"]["regex"], "")
        self.assertEqual(run.output["dropped"][0]["kind"], "brand_regex")
        self.assertNotIn("summary", run.output)

    def test_all_calls_fail(self):
        run, _ = self.run_with("full", {"brand_summary": client.AiError("DeepSeek sent JSON that could not be read."),
                                        "clusters": client.AiError("x"), "groups": client.AiError("y")})
        self.assertEqual(run.status, "failed")
        self.assertEqual(run.error, "DeepSeek sent JSON that could not be read.")
        self.assertIsNotNone(run.finished)

    def test_one_call_fails_and_one_is_cut_short(self):
        cut = {"content": {"groups": GROUPS["groups"][:2]}, "tokens_in": 10, "tokens_out": 4000,
               "model": "deepseek-chat", "partial": True}
        run, _ = self.run_with("full", {"brand_summary": BRAND, "clusters": client.AiError("DeepSeek is busy (429)."),
                                        "groups": cut})
        self.assertEqual(run.status, "done")
        self.assertEqual(run.output["missing"], [{"part": "clusters", "error": "DeepSeek is busy (429)."}])
        self.assertTrue(run.output["partial"])
        self.assertEqual([g["name"] for g in run.output["groups"]], ["Calculators"])
        self.assertIn({"kind": "group", "name": "Rates pages", "reason": "The answer was cut short here."},
                      run.output["dropped"])
        self.assertNotIn("clusters", run.output)
        self.assertEqual(run.tokens_out, 4040)

    def test_wrong_shapes_are_dropped(self):
        run, _ = self.run_with("clusters", {"clusters": {"clusters": "not a list"}})
        self.assertEqual(run.status, "done")
        self.assertEqual(run.output["clusters"], [])
        self.assertEqual(run.output["dropped"][0]["reason"], "The clusters were not a list.")
        run, _ = self.run_with("clusters", {"clusters": {"something": "else"}})
        self.assertEqual(run.output["clusters"], [])
        many = {"clusters": [{"name": f"C{n}", "rules": [{"field": "query", "op": "contains", "value": "trail"}]}
                             for n in range(25)]}
        run, _ = self.run_with("clusters", {"clusters": many})
        self.assertEqual(len(run.output["clusters"]), setup.MAX_ITEMS)
        self.assertEqual(len(run.output["dropped"]), 5)

    def test_not_configured_and_crash(self):
        run, _ = self.run_with("summary", {"summary": client.NotConfigured("no key")})
        self.assertEqual(run.status, "failed")
        self.assertEqual(run.error, "AI is not set up.")
        with self.assertLogs("tracker.ai.setup", "ERROR"):
            run, _ = self.run_with("summary", {"summary": RuntimeError(f"boom {KEY}")})
        self.assertEqual((run.status, run.error), ("failed", "Something went wrong. Try again."))

    def test_finished_run_is_left_alone(self):
        run = AiSetupRun.objects.create(site=self.site, kind="summary", status="done", output={"summary": "x"})
        with mock.patch("tracker.ai.client.chat") as chat:
            setup.execute(run)
        chat.assert_not_called()

    def test_no_data(self):
        Site.objects.create(name="Empty", domain="empty.example")
        run = AiSetupRun.objects.create(site=Site.objects.get(domain="empty.example"), kind="full")
        with mock.patch("tracker.ai.client.chat") as chat:
            setup.execute(run)
        chat.assert_not_called()
        self.assertEqual(run.status, "failed")
        self.assertIn("Sync it first", run.error)

    def test_priorities(self):
        a = TopicCluster.objects.create(site=self.site, name="Dog walking groups", priority=False, rules=[
            {"field": "query", "op": "contains", "value": "dog walking"}])
        b = TopicCluster.objects.create(site=self.site, name="Refunds", priority=True, rules=[
            {"field": "query", "op": "contains", "value": "refund"}])
        g = ContentGroup.objects.create(site=self.site, name="Rates", rules=[
            {"field": "page", "op": "contains", "value": "/rates/"}])
        run, calls = self.run_with("priorities", {"priorities": {
            "clusters": [{"id": a.pk, "priority": True}, {"id": str(b.pk), "priority": False}],
            "groups": [{"name": "rates", "priority": "true"}]}})
        self.assertEqual({c["id"] for c in calls[0][1]["clusters"]}, {a.pk, b.pk})
        out = {c["name"]: c for c in run.output["clusters"]}
        self.assertEqual((out["Dog walking groups"]["priority"], out["Dog walking groups"]["current"]), (True, False))
        self.assertEqual((out["Refunds"]["priority"], out["Refunds"]["current"]), (False, True))
        self.assertEqual(out["Refunds"]["matches"], 1)
        self.assertEqual(run.output["groups"][0]["id"], g.pk)
        self.assertTrue(run.output["groups"][0]["priority"])
        applied = setup.apply(run, {"clusters": [0, 1], "groups": [0]}, self.user)
        self.assertEqual(len(applied["priorities"]), 3)
        a.refresh_from_db(), b.refresh_from_db(), g.refresh_from_db()
        self.assertEqual((a.priority, b.priority, g.priority), (True, False, True))
        self.assertEqual(TopicCluster.objects.filter(site=self.site).count(), 2)


FULL = {"groups": [
    {"name": "Calculators", "priority": True, "rules": [{"field": "page", "op": "contains", "value": "/calculators/"}]},
    {"name": "Rates pages", "rules": [{"field": "page", "op": "contains", "value": "/rates/"}]},
    {"name": "Home and news", "rules": [{"field": "page", "op": "regex", "value": "^https?://[^/]+/(news/[^/]+)?$"}]},
]}


class GroupReviewTests(Base):
    def test_good_groups_skip_the_review(self):
        run, calls = self.run_with("groups", {"groups": FULL})
        self.assertEqual([c[0] for c in calls], ["groups"])
        self.assertEqual(run.input_stats["calls"], 1)

    def test_review_fixes_ungrouped_pages(self):
        run, calls = self.run_with("groups", {"groups": GROUPS, "groups_fix": FULL})
        self.assertEqual([c[0] for c in calls], ["groups", "groups_fix"])
        sent = calls[1][1]
        self.assertEqual(sent["your_groups"], GROUPS["groups"])
        self.assertEqual(sent["check"]["ungrouped"], [["/news/summer-2026", 120]])
        self.assertEqual(sent["check"]["thin"], [])
        self.assertEqual([g["name"] for g in run.output["groups"]], ["Calculators", "Rates pages", "Home and news"])
        self.assertEqual((run.tokens_in, run.tokens_out, run.input_stats["calls"]), (200, 80, 2))

    def test_overlaps_and_thin_groups_are_reported(self):
        messy = {"groups": FULL["groups"] + [
            {"name": "Trail pass", "rules": [{"field": "page", "op": "contains", "value": "/calculators/trail"}]}]}
        _, calls = self.run_with("groups", {"groups": messy, "groups_fix": FULL})
        check = calls[1][1]["check"]
        self.assertEqual(check["overlaps"], [["/calculators/trail-pass", ["Calculators", "Trail pass"]]])
        self.assertEqual(check["thin"], ["Trail pass"])

    def test_a_worse_fix_is_ignored(self):
        worse = {"groups": [{"name": "Home", "rules": [{"field": "page", "op": "equals", "value": "/"}]}]}
        run, _ = self.run_with("groups", {"groups": GROUPS, "groups_fix": worse})
        self.assertEqual([g["name"] for g in run.output["groups"]], ["Calculators", "Rates pages", "Home"])

    def test_a_failed_fix_keeps_the_first_answer(self):
        run, _ = self.run_with("groups", {"groups": GROUPS, "groups_fix": client.AiError("busy")})
        self.assertEqual(run.status, "done")
        self.assertEqual(len(run.output["groups"]), 3)
        self.assertEqual(run.input_stats["calls"], 2)

    def test_existing_groups_count_as_grouped(self):
        ContentGroup.objects.create(site=self.site, name="News", rules=[
            {"field": "page", "op": "contains", "value": "/news/"}])
        run, calls = self.run_with("groups", {"groups": GROUPS})
        self.assertEqual([c[0] for c in calls], ["groups"])
        self.assertEqual(calls[0][1]["existing_groups"], [{"name": "News", "rules": "page contains /news/"}])


class HubPageTests(Base):
    def add_pages(self, *paths):
        GscPageDay.objects.bulk_create([GscPageDay(site=self.site, date=END - timedelta(days=n), page=f"https://{DOMAIN}{p}",
                                                   clicks=5, impressions=50, position=4.0)
                                        for p in paths for n in range(3)])

    def test_loose_hubs_get_their_own_group(self):
        self.add_pages("/calculators", "/rates/", "/news", "/news?page=2", "/about")
        run, _ = self.run_with("groups", {"groups": GROUPS})
        hub = run.output["groups"][-1]
        self.assertEqual(hub["name"], "Hub pages")
        self.assertEqual(hub["rules"], [{"field": "page", "op": "regex",
                                         "value": "^https?://[^/]+/(calculators|news)/?$"}])
        self.assertEqual((hub["matches"], hub["exists"], hub["priority"]), (2, False, False))

    def test_hubs_are_not_sent_back_as_ungrouped(self):
        self.add_pages("/calculators", "/news")
        _, calls = self.run_with("groups", {"groups": GROUPS, "groups_fix": FULL})
        self.assertNotIn("/calculators", [p for p, _ in calls[1][1]["check"]["ungrouped"]])

    def test_one_hub_or_name_taken_adds_nothing(self):
        self.add_pages("/calculators")
        run, _ = self.run_with("groups", {"groups": GROUPS})
        self.assertNotIn("Hub pages", [g["name"] for g in run.output["groups"]])
        self.add_pages("/news")
        ContentGroup.objects.create(site=self.site, name="Hub pages", rules=[
            {"field": "page", "op": "equals", "value": "/"}])
        run, _ = self.run_with("groups", {"groups": GROUPS})
        self.assertEqual([g["name"] for g in run.output["groups"]].count("Hub pages"), 0)


class AutoApplyTests(Base):
    def run_auto(self, answers):
        run = AiSetupRun.objects.create(site=self.site, user=self.user, kind="groups")
        with mock.patch("tracker.ai.client.chat", side_effect=fake_chat(answers)):
            setup.execute(run.pk, auto=True)
        run.refresh_from_db()
        return run

    def test_adds_new_groups_that_match_pages(self):
        ContentGroup.objects.create(site=self.site, name="Rates", rules=[
            {"field": "page", "op": "contains", "value": "/rates/"}])
        answers = {"groups": {"groups": FULL["groups"] + [
            {"name": "Blog posts", "rules": [{"field": "page", "op": "contains", "value": "/blog/"}]}]}}
        run = self.run_auto(answers)
        self.assertEqual(run.status, "done", run.error)
        self.assertIsNotNone(run.applied)
        self.assertEqual([g["name"] for g in run.applied_items["groups"]], ["Calculators", "Home and news"])
        names = set(ContentGroup.objects.filter(site=self.site).values_list("name", flat=True))
        self.assertEqual(names, {"Rates", "Calculators", "Home and news"})
        self.assertTrue(ContentGroup.objects.get(site=self.site, name="Calculators").priority)

    def test_groups_that_share_pages_with_existing_ones_are_skipped(self):
        ContentGroup.objects.create(site=self.site, name="Calculators", rules=[
            {"field": "page", "op": "contains", "value": "/calculators/"}])
        answers = {"groups": {"groups": [
            {"name": "Trail pass tools", "rules": [{"field": "page", "op": "contains", "value": "trail-pass"}]},
            {"name": "Rates pages", "rules": [{"field": "page", "op": "contains", "value": "/rates/"}]},
        ]}}
        run = self.run_auto(answers)
        tools, rates = run.output["groups"]
        self.assertEqual((tools["overlap"], rates["overlap"]), (1, 0))
        self.assertEqual([g["name"] for g in run.applied_items["groups"]], ["Rates pages"])

    def test_one_page_groups_are_skipped_except_home(self):
        answers = {"groups": {"groups": [
            {"name": "Calculators", "rules": [{"field": "page", "op": "contains", "value": "/calculators/"}]},
            {"name": "News", "rules": [{"field": "page", "op": "contains", "value": "/news/"}]},
            {"name": "Home", "rules": [{"field": "page", "op": "equals", "value": "/"}]},
        ]}}
        run = self.run_auto(answers)
        self.assertEqual([g["name"] for g in run.applied_items["groups"]], ["Calculators", "Home"])

    def test_nothing_new_leaves_the_run_unapplied(self):
        for g in FULL["groups"]:
            ContentGroup.objects.create(site=self.site, name=g["name"], rules=g["rules"])
        run = self.run_auto({"groups": FULL})
        self.assertEqual(run.status, "done")
        self.assertIsNone(run.applied)
        self.assertEqual(ContentGroup.objects.filter(site=self.site).count(), 3)

    @override_settings(DEEPSEEK_API_KEY=KEY)
    def test_api_starts_an_auto_run(self):
        with mock.patch("tracker.ai.setup._launch") as launch:
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.send("POST", api("ai_runs"), {"kind": "groups", "auto": True})
        self.assertEqual(resp.status_code, 202)
        launch.assert_called_once_with(resp.json()["run"]["id"], True)
        AiSetupRun.objects.all().delete()
        for bad in ({"kind": "full", "auto": True}, {"kind": "groups", "auto": "yes"}):
            self.assertEqual(self.send("POST", api("ai_runs"), bad).status_code, 400, bad)


class ApplyTests(Base):
    def full_run(self):
        run, _ = self.run_with("full", {"brand_summary": BRAND, "clusters": CLUSTERS, "groups": GROUPS})
        return run

    def test_apply_only_ticked(self):
        run = self.full_run()
        applied = setup.apply(run, {"brand": [1, 2], "regex": True, "summary": True, "clusters": [0],
                                    "groups": [0, 2]}, self.user)
        self.site.refresh_from_db()
        self.assertEqual(self.site.brand_terms(), ["mypassdesk", "my pass desk", "mpd"])
        self.assertEqual(self.site.brand_regex, "my ?pass ?desk")
        self.assertEqual(self.site.brand_summary, "Free trail pass calculators for walkers and riders.")
        self.assertEqual(list(TopicCluster.objects.filter(site=self.site).values_list("name", "priority")),
                         [("Dog walking groups", True)])
        self.assertEqual(set(ContentGroup.objects.filter(site=self.site).values_list("name", flat=True)),
                         {"Calculators", "Home"})
        self.assertEqual(applied["brand_added"], ["my pass desk", "mpd"])
        self.assertTrue(applied["regex"] and applied["summary"])
        self.assertEqual([c["name"] for c in applied["clusters"]], ["Dog walking groups"])
        run.refresh_from_db()
        self.assertIsNotNone(run.applied)
        self.assertEqual(run.applied_items, applied)
        with self.assertRaises(BadInput) as ctx:
            setup.apply(run, {"summary": True}, self.user)
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("applied", 409))

    def test_no_duplicates_and_no_overwrites(self):
        self.site.brand_regex = "mine"
        self.site.save()
        first = self.full_run()
        self.assertTrue(first.output["brand"]["keep_regex"])
        setup.apply(first, {"brand": True, "clusters": [0, 1], "groups": True}, self.user)
        self.site.refresh_from_db()
        self.assertEqual(self.site.brand_regex, "mine")
        clusters = TopicCluster.objects.filter(site=self.site).count()
        groups = ContentGroup.objects.filter(site=self.site).count()
        self.assertEqual((clusters, groups), (2, 3))
        cache.clear()
        second = self.full_run()
        self.assertTrue(all(c["exists"] for c in second.output["clusters"] if c["name"] != "Limited edition"))
        applied = setup.apply(second, {"brand": True, "clusters": True, "groups": True}, self.user)
        self.assertEqual(TopicCluster.objects.filter(site=self.site).count(), clusters + 1)
        self.assertEqual(ContentGroup.objects.filter(site=self.site).count(), groups)
        self.assertEqual(applied["brand_added"], [])
        self.assertIn({"kind": "brand_regex", "name": "my ?pass ?desk", "reason": "You already have a brand pattern."},
                      applied["skipped"])
        self.assertEqual(len([s for s in applied["skipped"] if s["reason"] == "Already exists."]), 5)
        self.assertEqual(self.site.brand_terms(), ["mypassdesk", "my pass desk", "mpd"])

    def test_name_taken_after_the_run(self):
        run = self.full_run()
        ContentGroup.objects.create(site=self.site, name="CALCULATORS", rules=[
            {"field": "page", "op": "contains", "value": "/x/"}])
        applied = setup.apply(run, {"groups": [0, 1]}, self.user)
        self.assertEqual([g["name"] for g in applied["groups"]], ["Rates pages"])
        self.assertEqual(applied["skipped"], [{"kind": "group", "name": "Calculators", "reason": "Already exists."}])
        self.assertEqual(ContentGroup.objects.get(name="CALCULATORS").rules[0]["value"], "/x/")

    def test_bad_picks(self):
        run = self.full_run()
        for picks in ([], {"clusters": [99]}, {"clusters": "all"}, {"clusters": [True]}, {"summary": "yes"},
                      {"regex": 1, "brand": [0]}, {}, {"clusters": [], "summary": False}):
            with self.assertRaises(BadInput, msg=picks):
                setup.apply(run, picks, self.user)
        run.refresh_from_db()
        self.assertIsNone(run.applied)

    def test_not_ready(self):
        run = AiSetupRun.objects.create(site=self.site, kind="full", status="running")
        with self.assertRaises(BadInput) as ctx:
            setup.apply(run, {"summary": True}, self.user)
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("not_ready", 409))

    def test_property_setup(self):
        TopicCluster.objects.create(site=self.site, name="A", priority=True, rules=[])
        ContentGroup.objects.create(site=self.site, name="B", rules=[])
        self.site.brand_summary = "Sum."
        self.site.save()
        out = setup.property_setup(self.site)
        self.assertEqual(out["brand_summary"], "Sum.")
        self.assertEqual(out["branded_keywords"], ["mypassdesk"])
        self.assertEqual(out["topic_clusters"][0]["name"], "A")
        self.assertEqual(out["content_groups"][0], {"id": ContentGroup.objects.get().pk, "name": "B", "priority": False})
        self.assertTrue(out["priorities_present"])


class ApiTests(Base):
    @override_settings(DEEPSEEK_API_KEY="")
    def test_status_and_not_configured(self):
        body = self.client.get(api("ai_status")).json()
        self.assertFalse(body["setup"]["ready"])
        self.assertIn("DEEPSEEK_API_KEY", body["setup"]["env"])
        self.assertIn("top 300 queries and top 200 pages", body["privacy"])
        self.assertEqual(body["kinds"][0], ["full", "Full setup"])
        self.assertFalse(body["busy"])
        resp = self.send("POST", api("ai_runs"), {"kind": "full"})
        self.assertEqual(resp.status_code, 503)
        err = resp.json()["error"]
        self.assertEqual(err["code"], "not_configured")
        self.assertEqual(err["setup"]["key"], "ai")
        self.assertFalse(AiSetupRun.objects.exists())

    @override_settings(DEEPSEEK_API_KEY=KEY)
    def test_start_run(self):
        with mock.patch("tracker.ai.setup._launch") as launch:
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.send("POST", api("ai_runs"), {"kind": "clusters"})
        self.assertEqual(resp.status_code, 202)
        run = resp.json()["run"]
        self.assertEqual((run["kind"], run["status"]), ("clusters", "queued"))
        launch.assert_called_once_with(run["id"], False)
        self.assertNotIn(KEY, resp.content.decode())
        resp = self.send("POST", api("ai_runs"), {"kind": "groups"})
        self.assertEqual((resp.status_code, resp.json()["error"]["code"]), (409, "busy"))
        body = self.client.get(api("ai_runs")).json()
        self.assertTrue(body["busy"])
        self.assertEqual(body["runs"][0]["id"], run["id"])
        for bad in ({"kind": "everything"}, {"kind": ["full"]}):
            self.assertEqual(self.send("POST", api("ai_runs"), bad).status_code, 400)

    @override_settings(DEEPSEEK_API_KEY=KEY)
    def test_start_checks(self):
        resp = self.send("POST", api("ai_runs"), {"kind": "priorities"})
        self.assertEqual((resp.status_code, resp.json()["error"]["code"]), (400, "no_items"))
        Site.objects.create(name="Empty", domain="empty.example")
        resp = self.send("POST", reverse("rt:api:ai_runs", args=["empty.example"]), {"kind": "full"})
        self.assertEqual((resp.status_code, resp.json()["error"]["code"]), (400, "no_data"))
        self.assertEqual(self.send("POST", reverse("rt:api:ai_runs", args=["nope.example"]), {}).status_code, 404)

    @override_settings(DEEPSEEK_API_KEY=KEY)
    def test_stale_run_times_out(self):
        run = AiSetupRun.objects.create(site=self.site, kind="full", status="running")
        AiSetupRun.objects.filter(pk=run.pk).update(created=timezone.now() - timedelta(minutes=11))
        body = self.client.get(api("ai_run", run.pk)).json()
        self.assertEqual((body["run"]["status"], body["run"]["error"]), ("failed", "Timed out. Try again."))
        with mock.patch("tracker.ai.setup._launch"):
            self.assertEqual(self.send("POST", api("ai_runs"), {"kind": "full"}).status_code, 202)

    def test_run_detail_and_apply(self):
        run, _ = self.run_with("full", {"brand_summary": BRAND, "clusters": CLUSTERS, "groups": FULL})
        body = self.client.get(api("ai_run", run.pk)).json()["run"]
        self.assertEqual(body["status"], "done")
        self.assertEqual(body["output"]["clusters"][0]["name"], "Dog walking groups")
        self.assertEqual(body["tokens_in"], 300)
        self.assertTrue(body["created"].endswith("Z"))
        other = Site.objects.create(name="Tents", domain=OTHER)
        self.assertEqual(self.client.get(reverse("rt:api:ai_run", args=[OTHER, run.pk])).status_code, 404)
        self.assertEqual(self.send("POST", reverse("rt:api:ai_apply", args=[OTHER, run.pk]), {}).status_code, 404)
        self.assertTrue(other.pk)
        resp = self.send("POST", api("ai_apply", run.pk), {"clusters": [7]})
        self.assertEqual(resp.status_code, 400)
        resp = self.send("POST", api("ai_apply", run.pk), {"summary": True, "clusters": [0]})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["applied"]["clusters"][0]["name"], "Dog walking groups")
        self.assertIsNotNone(resp.json()["run"]["applied"])
        resp = self.send("POST", api("ai_apply", run.pk), {"summary": True})
        self.assertEqual((resp.status_code, resp.json()["error"]["code"]), (409, "applied"))
        queued = AiSetupRun.objects.create(site=self.site, kind="full")
        resp = self.send("POST", api("ai_apply", queued.pk), {"summary": True})
        self.assertEqual((resp.status_code, resp.json()["error"]["code"]), (409, "not_ready"))

    def test_logged_out(self):
        self.client.logout()
        for url in (api("ai_status"), api("ai_runs"), api("ai_run", 1), api("ai_apply", 1)):
            self.assertEqual(self.client.get(url).status_code, 401)
