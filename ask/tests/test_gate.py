import json
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from accounts.models import RateCounter
from ask import free
from ask.models import AiKey
from competitors import triage
from competitors.models import Change, CheckRun, Competitor, MonitoredPage, TriageCache
from tracker.ai import client, setup
from tracker.mcp import auth, member
from tracker.models import AiSetupRun, GoogleConnection, GscQueryDay, Site, TopicCluster

from .base import CLAUDE_KEY, MINE, SERVER_KEY, THEIRS, AskCase, last_day

SUMMARY = '{"summary": "A site about trail pass."}'
CHAT = "tracker.ai.client.chat"


def host(system, user, max_tokens=4000):
    return {"content": {"summary": "ok"}, "tokens_in": 1, "tokens_out": 1, "model": "house-model", "partial": False}


class SetupTests(AskCase):
    def go(self, user, domain=MINE):
        site = {MINE: self.mine, THEIRS: self.theirs}.get(domain, self.house)
        run = AiSetupRun.objects.create(site=site, user=user, kind="summary")
        with mock.patch(CHAT, side_effect=host) as chat:
            setup.execute(run.pk)
        run.refresh_from_db()
        return run, chat

    def begin(self, domain=MINE):
        with mock.patch("tracker.ai.setup._launch"):
            return self.send("POST", f"/api/s/{domain}/ai/runs/", {"kind": "summary"})

    def test_the_server_key_waits_for_consent(self):
        self.refused(self.begin(), 409, "ai_consent_needed")
        run, chat = self.go(self.me)
        self.assertEqual(run.status, "failed")
        chat.assert_not_called()
        body = self.client.get(f"/api/s/{MINE}/ai/").json()
        self.assertEqual((body["setup"]["ready"], body["setup"]["code"]), (False, "ai_consent_needed"))
        self.assertIn("Host AI", body["privacy"])
        self.assertNotIn("DEEPSEEK", json.dumps(body))
        self.agree()
        body = self.client.get(f"/api/s/{MINE}/ai/")
        self.assertTrue(body.json()["setup"]["ready"])
        self.assertNotIn("DEEPSEEK", body.content.decode())
        self.assertLess(self.begin().status_code, 300)
        run, chat = self.go(self.me)
        self.assertEqual((run.status, chat.call_count), ("done", 1))

    def test_consent_taken_back_while_queued(self):
        self.agree()
        self.begin()
        free.withdraw(self.me)
        with mock.patch(CHAT, side_effect=host) as chat:
            run = setup.execute(AiSetupRun.objects.get().pk)
        self.assertEqual(run.status, "failed")
        chat.assert_not_called()

    def test_own_key_is_used_and_never_the_server_one(self):
        self.agree()
        self.own_key()
        self.script.turns = [SUMMARY]
        run, chat = self.go(self.me)
        self.assertEqual((run.status, run.model, run.tokens_in), ("done", "claude-opus-5-6", 11))
        chat.assert_not_called()
        self.assertEqual(self.script.opened, [("Claude", CLAUDE_KEY, "claude-opus-5-6")])
        self.assertIn("Claude", self.client.get(f"/api/s/{MINE}/ai/").json()["privacy"])

    def test_own_key_trouble_does_not_fall_back(self):
        self.agree()
        self.own_key()
        self.script.turns = ["ai_no_credit"]
        run, chat = self.go(self.me)
        self.assertEqual(run.status, "failed")
        self.assertIn("out of credit", run.error)
        chat.assert_not_called()
        self.assertTrue(AiKey.objects.get().last_error)

    def test_our_account_trouble_stays_ours(self):
        self.agree()
        for user, domain, shown in ((self.me, MINE, "Ask AI is not answering"), (self.boss, "house.example", "credit")):
            run = AiSetupRun.objects.create(site=self.mine if domain == MINE else self.house, user=user, kind="summary")
            with mock.patch(CHAT, side_effect=client.AiError("The account is out of credit (402).")):
                setup.execute(run.pk)
            run.refresh_from_db()
            self.assertIn(shown, run.error)
            self.assertEqual("credit" in run.error, user == self.boss)

    @override_settings(DEEPSEEK_API_KEY="")
    def test_no_key_anywhere(self):
        self.refused(self.begin(), 409, "no_ai_key")
        self.client.force_login(self.boss)
        self.refused(self.begin("house.example"), 503, "not_configured")

    def test_admins(self):
        run, chat = self.go(self.boss, "house.example")
        self.assertEqual((run.status, chat.call_count), ("done", 1))
        run, chat = self.go(self.boss, THEIRS)
        self.assertEqual(run.status, "failed")
        chat.assert_not_called()
        self.agree(self.other)
        self.assertEqual(self.go(self.boss, THEIRS)[0].status, "done")

    def test_a_run_without_a_user(self):
        run, chat = self.go(None)
        self.assertEqual((run.status, run.error[:8]), ("failed", "Agree to"))
        chat.assert_not_called()
        self.assertEqual(self.go(None, "house.example")[0].status, "done")

    def test_all_sites_at_once(self):
        res = self.send("POST", "/api/setup/ai/", {"domains": [MINE]})
        self.assertEqual((res.status_code, res.json()["error"]["code"]), (409, "ai_consent_needed"))

    def test_emails_stay_here(self):
        self.agree()
        GscQueryDay.objects.create(site=self.mine, date=last_day(), query="jane@client.example login", clicks=50,
                                   impressions=90, position=1)
        _, chat = self.go(self.me)
        sent = str(chat.call_args)
        self.assertIn("[email] login", sent)
        for secret in ("client.example", "me@mail.example", SERVER_KEY, THEIRS):
            self.assertNotIn(secret, sent)


@override_settings(AI_SETUP_DAILY=2)
class SetupLimitTests(AskCase):
    def setUp(self):
        super().setUp()
        self.agree()
        self.more = [self.site(f"more{n}.example", self.me) for n in range(3)]

    def begin(self, domain=MINE, kind="summary"):
        res = self.send("POST", f"/api/s/{domain}/ai/runs/", {"kind": kind})
        AiSetupRun.objects.filter(status__in=setup.ACTIVE).update(status="done")
        return res

    def use_up(self):
        for _ in range(2):
            self.assertEqual(self.begin().status_code, 202)

    def drain(self, sites, user):
        with mock.patch("tracker.ai.setup.threading.Thread") as thread, mock.patch(CHAT, side_effect=host) as chat, \
                mock.patch("tracker.ai.setup.connection"):
            setup.start_many(sites, user, "summary")
            for call in thread.call_args_list:
                call.kwargs["target"](*call.kwargs["args"])
        return chat.call_count

    def test_all_sites_share_one_limit(self):
        self.assertEqual(self.begin().status_code, 202)
        self.assertEqual(self.begin("more0.example").status_code, 202)
        for domain in (MINE, "more1.example"):
            text = self.refused(self.begin(domain), 429, "too_many")
        self.assertRegex(text, r"^Daily AI setup limit reached\. Try again in (an hour|\d+ hours), or add your own AI key "
                               r"to remove the limit\.$")
        self.assertEqual(AiSetupRun.objects.count(), 2)

    def test_adding_a_site_again_does_not_reset_it(self):
        self.use_up()
        Site.objects.filter(domain=MINE).delete()
        self.site("again.example", self.me)
        self.refused(self.begin("again.example"), 429, "too_many")

    def test_each_person_has_their_own(self):
        self.use_up()
        self.agree(self.other)
        self.client.force_login(self.other)
        self.assertEqual(self.begin(THEIRS).status_code, 202)

    def test_a_failed_start_is_free(self):
        empty = Site.objects.create(name="Empty", domain="empty.example", google_conn=self.mine.google_conn,
                                    gsc_property="sc-domain:empty.example")
        self.refused(self.begin(empty.domain), 400, "no_data")
        self.refused(self.begin(kind="priorities"), 400, "no_items")
        AiSetupRun.objects.create(site=self.mine, kind="summary")
        self.refused(self.begin(), 409, "busy")
        free.withdraw(self.me)
        self.refused(self.begin(), 409, "ai_consent_needed")
        self.assertFalse(RateCounter.objects.exists())
        self.agree()
        self.use_up()

    def test_own_key_and_admins_have_no_limit(self):
        self.use_up()
        self.own_key()
        self.use_up()
        self.client.force_login(self.boss)
        for _ in range(3):
            self.assertEqual(self.begin("house.example").status_code, 202)

    def test_taking_the_own_key_away_while_queued(self):
        self.use_up()
        key = self.own_key()
        with mock.patch("tracker.ai.setup._launch"):
            run = setup.start(self.mine, self.me, "summary")
        key.delete()
        with mock.patch(CHAT, side_effect=host) as chat:
            run = setup.execute(run.pk)
        self.assertEqual(run.status, "failed")
        self.assertIn("Daily AI setup limit reached", run.error)
        chat.assert_not_called()

    def test_all_sites_at_once(self):
        domains = [s.domain for s in self.more]
        with mock.patch("tracker.ai.setup.start_many") as many, self.captureOnCommitCallbacks(execute=True):
            results = self.send("POST", "/api/setup/ai/", {"domains": domains}).json()["results"]
        self.assertEqual([results[d]["ok"] for d in domains].count(True), 2)
        self.assertEqual(len(many.call_args.args[0]), 2)
        self.assertIn("Daily AI setup limit reached", next(r["error"] for r in results.values() if not r["ok"]))
        self.assertEqual(self.drain(self.more, self.me), 2)
        self.assertEqual(AiSetupRun.objects.count(), 2)
        self.refused(self.send("POST", "/api/setup/ai/", {"domains": domains}), 429, "too_many")
        self.own_key()
        with mock.patch("tracker.ai.setup.start_many"):
            self.assertEqual(self.send("POST", "/api/setup/ai/", {"domains": domains}).status_code, 200)

    def test_an_ai_app_has_the_same_limit(self):
        _, raw = auth.new_key(self.me, "app", level="change")
        TopicCluster.objects.create(site=self.mine, name="Topic", rules=[])
        self.use_up()
        tools = {"start_ai_setup": {"domain": MINE}, "rank_groups_with_ai": {"domain": MINE},
                 "set_up_all_sites": {"action": "ai", "domains": [MINE]}}
        for name, args in tools.items():
            body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
            for offered, text in ((member.TOOLS, "Unknown tool"),
                                  (member.TOOLS | set(tools), "Daily AI setup limit reached")):
                with mock.patch.object(member, "TOOLS", offered):
                    res = self.client.post("/mcp/", json.dumps(body), content_type="application/json",
                                           HTTP_AUTHORIZATION=f"Bearer {raw}")
                self.assertIn(text, res.content.decode(), name)
        self.assertEqual(AiSetupRun.objects.count(), 2)

    def test_a_run_without_a_user_counts_to_the_owner(self):
        self.use_up()
        with self.assertRaisesMessage(setup.BadInput, "Daily AI setup limit reached"):
            setup.start(self.mine, None, "summary")
        setup.start(self.house, None, "summary")

    @override_settings(AI_SETUP_DAILY=20)
    def test_fifteen_new_sites(self):
        sites = self.more + [self.site(f"new{n}.example", self.me) for n in range(12)]
        self.assertEqual(self.drain(sites, self.me), 15)


class TriageTests(AskCase):
    def change(self, site, was="old words", now="new words"):
        at = timezone.now()
        rival, _ = Competitor.objects.get_or_create(site=site, domain="rival.example", defaults={"name": "Rival"})
        run = CheckRun.objects.create(competitor=rival, started=at, pages_checked=1)
        page = MonitoredPage.objects.create(competitor=rival, url=f"https://rival.example/{run.pk}", first_seen=at)
        change = Change.objects.create(competitor=rival, page=page, check_run=run, kind=Change.UPDATED, detected_at=at,
                                       diff={"main_text": [["-", 1, None, was], ["+", None, 1, now]]}, diff_hash="same-hash",
                                       field_stats={"main_text": [1, 1]})
        return run, change

    def sort(self, run):
        reply = mock.Mock()
        reply.json.return_value = {"choices": [{"message": {"content": json.dumps(
            {"results": [{"id": 1, "label": "meaningful", "summary": "New words"}]})}}]}
        with mock.patch("competitors.triage.requests.post", return_value=reply) as post:
            triage.triage_run(run)
        return post

    def label(self, change):
        change.refresh_from_db()
        return change.triage_label

    def test_consent(self):
        run, change = self.change(self.mine)
        self.sort(run).assert_not_called()
        self.assertEqual(self.label(change), Change.UNKNOWN)
        self.agree()
        self.assertEqual(self.sort(run).call_count, 1)
        self.assertEqual(self.label(change), Change.MEANINGFUL)

    def test_own_key(self):
        self.agree()
        self.own_key()
        run, change = self.change(self.mine)
        self.script.turns = ['{"results": [{"id": 1, "label": "automated", "summary": "Dates"}]}']
        self.sort(run).assert_not_called()
        self.assertEqual(self.label(change), Change.AUTOMATED)
        self.assertEqual(self.script.opened[0][:2], ("Claude", CLAUDE_KEY))

    def test_own_key_trouble_does_not_fall_back(self):
        self.agree()
        self.own_key()
        run, change = self.change(self.mine)
        self.script.turns = ["ai_key_refused"]
        with self.assertLogs("competitors.triage", "ERROR") as logs:
            self.sort(run).assert_not_called()
        self.assertNotIn(CLAUDE_KEY, str(logs.output))
        self.assertEqual(self.label(change), Change.UNKNOWN)

    def test_labels_stay_with_their_person(self):
        self.agree()
        run, mine = self.change(self.mine)
        _, theirs = self.change(self.theirs)
        house_run, house = self.change(self.house)
        self.sort(run)
        self.assertEqual([self.label(c) for c in (mine, theirs, house)],
                         [Change.MEANINGFUL, Change.UNKNOWN, Change.UNKNOWN])
        self.assertFalse(TriageCache.objects.exists())
        _, again = self.change(self.mine)
        self.assertEqual(self.sort(house_run).call_count, 1)
        self.assertEqual([self.label(c) for c in (house, theirs, again)],
                         [Change.MEANINGFUL, Change.UNKNOWN, Change.UNKNOWN])
        self.assertEqual(TriageCache.objects.count(), 1)

    @override_settings(AI_TRIAGE_DAILY=2)
    def test_daily_limit(self):
        def go(site):
            run, change = self.change(site)
            return self.sort(run).call_count, self.label(change)

        self.agree()
        self.agree(self.other)
        self.assertEqual([go(self.mine) for _ in range(3)],
                         [(1, Change.MEANINGFUL), (1, Change.MEANINGFUL), (0, Change.UNKNOWN)])
        self.assertEqual(go(self.theirs), (1, Change.MEANINGFUL))
        self.own_key()
        self.script.turns = ['{"results": [{"id": 1, "label": "automated", "summary": "Dates"}]}']
        self.assertEqual(go(self.mine), (0, Change.AUTOMATED))

    @override_settings(AI_TRIAGE_DAILY=1)
    def test_admins_have_no_daily_limit(self):
        for n in range(3):
            run, change = self.change(self.house)
            Change.objects.filter(pk=change.pk).update(diff_hash=f"hash-{n}")
            self.assertEqual(self.sort(run).call_count, 1)

    def test_data_left_by_a_person(self):
        run, change = self.change(self.theirs)
        GoogleConnection.objects.filter(owner=self.other).delete()
        run.refresh_from_db()
        self.sort(CheckRun.objects.get(pk=run.pk)).assert_not_called()
        self.assertEqual(self.label(change), Change.UNKNOWN)

    def test_emails_stay_here(self):
        self.agree()
        run, _ = self.change(self.mine, now="write to sales@rival.example")
        sent = str(self.sort(run).call_args)
        self.assertIn("write to [email]", sent)
        self.assertNotIn("sales@", sent)
