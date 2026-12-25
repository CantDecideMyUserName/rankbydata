import io
import threading
import time
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from datakeys import asks, jobs, keys, live, money, providers, saved
from datakeys.fake import Fake
from datakeys.models import (
    DataChoice, DataJob, DataKey, DataMonth, DataResult, KeywordNumbers, LivePosition, LiveSetting,
)
from datakeys.providers.base import Answer, Field, Terms, ToolError
from tracker.api.common import BadInput
from tracker.models import GoogleConnection, Keyword, Site

from .case import WithFake

User = get_user_model()
KEY = "test-key-0123456789-good"


class Second(Fake):
    slug = "second_tool"
    name = "Second tool"
    fields = (Field("key", "API key", pattern=r"second-.+"),)
    last_choice = ("positions",)
    terms = Terms(source="https://example.com/", read="2026-12-24", note="Strict.", keep_days=30, drop_with_key=True)
    asked = []

    def volume(self, ask):
        self.asked.append(ask.keywords)
        return super().volume(ask)


class Locked(Fake):
    slug = "locked_tool"
    name = "Locked tool"
    terms = Terms(source="https://example.com/", read="2026-12-24", note="Needs a yes.", consent=True)


class Base(WithFake, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.me = User.objects.create_user("me", "me@mail.example")
        self.other = User.objects.create_user("other", "other@mail.example")
        self.site = self.new_site("mine.example", self.me)
        for w in ("blue shoes", "red shoes", "green shoes"):
            Keyword.objects.create(site=self.site, text=w)
        real = providers.tools
        self.enterContext(mock.patch.object(providers, "tools", lambda: {**real(), "second_tool": Second,
                                                                         "locked_tool": Locked}))
        self.spawn = self.enterContext(mock.patch("tracker.connections.service.spawn"))
        self.enterContext(mock.patch.object(jobs, "sleep"))
        self.enterContext(mock.patch("socket.getaddrinfo", side_effect=AssertionError("network")))
        self.asked = Second.asked = []

    def new_site(self, domain, owner):
        conn = owner and GoogleConnection.objects.create(owner=owner, client_email=f"bot@{domain}", secret="x")
        return Site.objects.create(name=domain, domain=domain, gsc_property=f"sc-domain:{domain}", google_conn=conn)

    def read(self, job, **data):
        return asks.read(self.site, job, data, live.setting(self.site))

    def go(self, job, again=False, user=None, **data):
        asked = self.read(job, **data)
        out = jobs.quote(user or self.me, self.site, job, asked, again)[0]
        row, _ = jobs.start(user or self.me, self.site, job, asked, again, seen=out["cost"])
        return jobs.run(row.pk) if row else None

    def code(self, fn, *args, **kwargs):
        with self.assertRaises(BadInput) as caught:
            fn(*args, **kwargs)
        return caught.exception.code

    def month(self):
        row = DataMonth.objects.get()
        return row.used, row.held


class KeyTests(Base):
    def test_saved_encrypted_with_a_hint(self):
        keys.save(self.me, Fake.slug, {"key": KEY}, 5)
        row = DataKey.objects.get()
        self.assertEqual((row.hint, row.limit, row.checked, row.balance["left"]), ("good", 5_000_000, True, 41.27))
        with connection.cursor() as c:
            c.execute("select * from datakeys_datakey")
            self.assertNotIn(KEY, str(c.fetchall()))
        self.assertEqual(keys.connect(row).values, {"key": KEY})

    def test_wrong_keys_are_not_saved(self):
        for value, code in ((KEY[:-4] + "bad", "key_refused"), ("", "bad_input"), ("has space in it", "bad_input"),
                            ("second-key-for-another-tool", "bad_input"), (None, "bad_input"), ("test-key-credit", "no_credit")):
            self.assertEqual(self.code(keys.save, self.me, Fake.slug, {"key": value}, 5), code, value)
        self.assertEqual(self.code(keys.save, self.me, "no_such", {"key": KEY}, 5), "bad_input")
        self.assertEqual(self.code(keys.save, self.me, Fake.slug, {"key": KEY}, -1), "bad_input")
        self.assertFalse(DataKey.objects.exists())

    def test_a_tool_that_needs_consent_is_off(self):
        self.assertEqual(self.code(keys.save, self.me, "locked_tool", {"key": KEY}, 5), "bad_input")
        with override_settings(DATAKEYS_CONSENT=["locked_tool"]):
            keys.save(self.me, "locked_tool", {"key": KEY}, 5)
            self.assertIn("locked_tool", keys.of(self.me))
        # consent withdrawn: the key rests
        self.assertEqual(keys.of(self.me), {})

    def test_person_picks_the_tool_per_job(self):
        keys.save(self.me, "second_tool", {"key": "second-key"}, 5)
        self.add_key(self.me)
        # the weak one comes last
        self.assertEqual(keys.chosen(self.me, "positions").tool, Fake.slug)
        self.assertEqual(keys.chosen(self.me, "volume").tool, "second_tool")
        keys.choose(self.me, "volume", Fake.slug)
        self.assertEqual(keys.chosen(self.me, "volume").tool, Fake.slug)
        self.assertEqual(self.code(keys.choose, self.me, "volume", "dataforseo_x"), "bad_input")
        self.assertEqual(self.code(keys.choose, self.other, "volume", Fake.slug), "bad_input")
        keys.remove(self.me, Fake.slug)
        self.assertEqual(keys.chosen(self.me, "volume").tool, "second_tool")
        self.assertFalse(DataChoice.objects.exists())

    def test_no_silent_switch_to_another_key(self):
        keys.save(self.me, "second_tool", {"key": "second-key"}, 5)
        self.add_key(self.me)
        keys.choose(self.me, "volume", Fake.slug)
        with mock.patch.object(Fake, "volume", side_effect=ToolError("no_credit", "Test tool")):
            row = self.go("volume")
        self.assertEqual((row.state, row.error_code, row.tool), ("failed", "no_credit", Fake.slug))
        self.assertEqual(self.asked, [])
        self.assertIn("Test tool", DataKey.objects.get(tool=Fake.slug).last_error)

    def test_whose_key_and_who_may_spend(self):
        boss = User.objects.create_user("boss", is_staff=True)
        house = self.new_site("house.example", None)
        self.assertEqual((keys.holder(self.me, self.site), keys.holder(boss, self.site)), (self.me, self.me))
        self.assertEqual((keys.holder(boss, house), keys.holder(self.me, house)), (boss, None))
        self.assertEqual([keys.may_spend(u, self.site) for u in (self.me, self.other, boss)], [True, False, False])
        self.assertTrue(keys.may_spend(boss, house))
        self.add_key(self.me)
        self.assertEqual(self.code(jobs.start, boss, self.site, "volume", self.read("volume"), seen=9), "not_allowed")


class MoneyTests(Base):
    def test_price_is_agreed_first(self):
        self.add_key(self.me)
        asked = self.read("positions")
        out = jobs.quote(self.me, self.site, "positions", asked)[0]
        self.assertEqual((out["cost"], out["uses"], out["ask"], out["left"], out["enough"]), (0.012, "$0.012", 3, 5.0, True))
        self.assertEqual(self.code(jobs.start, self.me, self.site, "positions", asked), "price")
        self.assertEqual(self.code(jobs.start, self.me, self.site, "positions", asked, seen=0.01), "price")
        self.assertFalse(DataJob.objects.exists())
        row, _ = jobs.start(self.me, self.site, "positions", asked, seen=0.012)
        self.spawn.assert_called_once_with(["data_jobs", "--job", str(row.pk)])
        self.assertEqual(self.month(), (0, 12000))
        row = jobs.run(row.pk)
        self.assertEqual((row.state, row.done, self.month()), ("done", 3, (12000, 0)))
        # a finished job never runs again
        self.assertIsNone(jobs.run(row.pk))

    def test_limit_stops_a_job(self):
        self.add_key(self.me, limit=0.01)
        asked = self.read("positions")
        self.assertFalse(jobs.quote(self.me, self.site, "positions", asked)[0]["enough"])
        self.assertEqual(self.code(jobs.start, self.me, self.site, "positions", asked, seen=1), "limit")
        self.assertEqual((DataJob.objects.count(), self.month() if DataMonth.objects.exists() else (0, 0)), (0, (0, 0)))
        keys.set_limit(self.me, Fake.slug, None)
        self.assertEqual(self.go("positions").state, "done")

    def test_a_dearer_call_than_planned_stops_at_the_limit(self):
        self.add_key(self.me, limit=0.012)
        real = Fake.positions

        def dear(tool, ask):
            return Answer(real(tool, ask).data, 0.0085)

        with mock.patch.object(Fake, "positions", dear):
            row = self.go("positions")
        # the second call no longer fits
        self.assertEqual((row.state, row.error_code, row.done), ("failed", "limit", 1))
        self.assertEqual(self.month(), (8500, 0))

    def test_what_was_really_used_counts(self):
        self.add_key(self.me)
        real = Fake.volume
        with mock.patch.object(Fake, "volume", lambda t, a: Answer(real(t, a).data, 0.0021)):
            row = self.go("volume")
        self.assertEqual((row.estimate, row.used, self.month()), (12000, 2100, (2100, 0)))

    def test_a_refusal_is_free_and_a_timeout_is_not(self):
        self.add_key(self.me)
        for charged, used in ((0, 0), (None, 12000)):
            with mock.patch.object(Fake, "volume", side_effect=ToolError("failed", "Test tool", charged=charged)):
                row = self.go("volume")
            self.assertEqual((row.state, row.used), ("failed", used))
        self.assertEqual(self.month(), (12000, 0))

    def test_only_free_refusals_are_repeated(self):
        self.add_key(self.me)
        for charged, calls in ((0, 4), (None, 1)):
            with mock.patch.object(Fake, "volume", side_effect=ToolError("down", "Test tool", charged=charged)) as asked:
                self.go("volume")
            self.assertEqual(asked.call_count, calls)

    def test_the_total_outlives_the_key(self):
        self.add_key(self.me, limit=0.013)
        self.go("volume")
        keys.remove(self.me, Fake.slug)
        self.add_key(self.me, limit=0.013)
        asked = self.read("volume")
        self.assertEqual(self.code(jobs.start, self.me, self.site, "volume", asked, True, seen=1), "limit")
        with mock.patch.object(money, "this_month", return_value="2099-01"):
            self.assertEqual(self.go("volume", again=True).state, "done")

    def test_dead_jobs_give_back_what_they_held(self):
        self.add_key(self.me)
        row, _ = jobs.start(self.me, self.site, "positions", self.read("positions"), seen=1)
        money.charge(row, 4000)
        DataJob.objects.update(state="running", beat=timezone.now() - timedelta(minutes=30))
        jobs.sweep()
        self.assertEqual(self.month(), (4000, 0))
        self.assertEqual(DataJob.objects.get().state, "failed")
        jobs.sweep()
        self.assertEqual(self.month(), (4000, 0))

    def test_a_double_click_pays_once(self):
        self.add_key(self.me)
        asked = self.read("volume")
        one, _ = jobs.start(self.me, self.site, "volume", asked, seen=1)
        two, _ = jobs.start(self.me, self.site, "volume", asked, seen=1)
        self.assertEqual(one.pk, two.pk)
        self.assertEqual(self.month(), (0, 12000))

    def test_not_too_many_at_once(self):
        self.add_key(self.me)
        for n in range(jobs.OPEN_JOBS):
            jobs.start(self.me, self.site, "ideas", self.read("ideas", keyword=f"word {n}"), seen=1)
        self.assertEqual(self.code(jobs.start, self.me, self.site, "ideas", self.read("ideas", keyword="more"), seen=1), "busy")

    def test_stop(self):
        self.add_key(self.me)
        row, _ = jobs.start(self.me, self.site, "positions", self.read("positions"), seen=1)
        real = Fake.positions

        def then_stop(tool, ask):
            DataJob.objects.update(stop=True)
            return real(tool, ask)

        with mock.patch.object(Fake, "positions", then_stop):
            row = jobs.run(row.pk)
        self.assertEqual((row.state, row.done, self.month()), ("stopped", 1, (4000, 0)))
        row, _ = jobs.start(self.me, self.site, "positions", self.read("positions"), seen=1)
        jobs.stop(row)
        self.assertEqual((jobs.run(row.pk), self.month()), (None, (4000, 0)))
        # it began in the same moment
        row, _ = jobs.start(self.me, self.site, "positions", self.read("positions"), seen=1)
        held = self.month()
        DataJob.objects.filter(pk=row.pk).update(state=DataJob.RUNNING)
        jobs.stop(row)
        row.refresh_from_db()
        self.assertEqual((row.state, row.stop, self.month()), (DataJob.RUNNING, True, held))

    def test_a_removed_key_stops_the_job(self):
        self.add_key(self.me)
        real = Fake.positions

        def then_remove(tool, ask):
            keys.remove(self.me, Fake.slug)
            return real(tool, ask)

        with mock.patch.object(Fake, "positions", then_remove):
            row = self.go("positions")
        self.assertEqual((row.state, row.error_code, row.done), ("failed", "no_data_key", 1))


class SavedTests(Base):
    def test_same_question_is_paid_once(self):
        self.add_key(self.me)
        self.go("ideas", keyword="blue shoes")
        used = self.month()
        self.assertIsNone(self.go("ideas", keyword="  Blue   SHOES "))
        self.assertEqual(self.month(), used)
        self.assertEqual(self.go("ideas", keyword="blue shoes", again=True).state, "done")
        self.assertEqual((self.month(), DataResult.objects.count()), ((2 * used[0], 0), 1))

    def test_shared_by_the_sites_of_one_person_only(self):
        self.add_key(self.me)
        self.add_key(self.other)
        self.go("volume")
        two, theirs = self.new_site("two.example", self.me), self.new_site("theirs.example", self.other)
        for site in (two, theirs):
            Keyword.objects.create(site=site, text="blue shoes")
        asked = self.read("volume", words=["blue shoes"])
        self.assertEqual(jobs.quote(self.me, two, "volume", asked)[0]["ask"], 0)
        self.assertEqual(jobs.quote(self.other, theirs, "volume", asked)[0]["ask"], 1)
        mine = Keyword.objects.get(site=self.site, text="blue shoes").volume
        self.assertEqual([k.volume for k in Keyword.objects.filter(text="blue shoes").order_by("pk")], [mine, mine, None])

    def test_only_new_words_are_asked(self):
        self.add_key(self.me)
        self.go("volume", words=["blue shoes"])
        out = jobs.quote(self.me, self.site, "volume", self.read("volume"))[0]
        self.assertEqual((out["ask"], out["saved"]), (2, 1))

    def test_typed_volume_stays(self):
        Keyword.objects.filter(text="red shoes").update(volume=777)
        self.add_key(self.me)
        self.go("volume")
        self.assertEqual(Keyword.objects.get(text="red shoes").volume, 777)
        blue = KeywordNumbers.objects.get(text="blue shoes")
        self.assertEqual(Keyword.objects.get(text="blue shoes").volume, blue.volume)
        self.assertEqual((len(blue.more["history"]), len(blue.more["trend"])), (12, 12))

    def test_a_word_without_numbers_is_not_asked_again(self):
        self.add_key(self.me)
        with mock.patch.object(Fake, "volume", return_value=Answer([])):
            self.go("volume", words=["odd word"])
        self.assertIsNone(KeywordNumbers.objects.get().volume)
        self.assertEqual(jobs.quote(self.me, self.site, "volume", self.read("volume", words=["odd word"]))[0]["ask"], 0)

    def test_strict_terms_are_followed(self):
        keys.save(self.me, "second_tool", {"key": "second-key"}, 5)
        self.go("volume")
        self.go("positions")
        # volume goes to AI agents, so not this one
        self.assertEqual(set(Keyword.objects.values_list("volume", flat=True)), {None})
        for model in (KeywordNumbers, LivePosition):
            row = model.objects.first()
            self.assertEqual((row.expires - row.got).days, 30)
        KeywordNumbers.objects.update(expires=timezone.now() - timedelta(seconds=1))
        self.assertEqual((saved.purge(), KeywordNumbers.objects.count(), LivePosition.objects.count()), (3, 0, 3))
        keys.remove(self.me, "second_tool")
        self.assertFalse(LivePosition.objects.exists())

    def test_old_numbers_leave_the_keyword_too(self):
        self.add_key(self.me)
        self.go("volume")
        Keyword.objects.filter(text="red shoes").update(volume=5)
        KeywordNumbers.objects.update(expires=timezone.now())
        saved.purge()
        self.assertEqual(set(Keyword.objects.values_list("text", "volume")),
                         {("blue shoes", None), ("green shoes", None), ("red shoes", 5)})

    def test_one_odd_word_stops_nothing(self):
        self.add_key(self.me)
        real = Fake.positions

        def odd(tool, ask):
            if ask.keywords == ("green shoes",):
                raise tool.fail("refused")
            return real(tool, ask)

        with mock.patch.object(Fake, "positions", odd):
            row = self.go("positions")
        self.assertEqual((row.state, row.done, row.total, self.month()), ("done", 2, 3, (8000, 0)))

    def test_backlinks_part_by_part(self):
        self.add_key(self.me)
        self.assertEqual(self.go("backlinks", parts=["summary", "links"]).done, 2)
        out = jobs.quote(self.me, self.site, "backlinks", self.read("backlinks", parts=["summary", "links", "anchors"]))[0]
        self.assertEqual((out["ask"], out["saved"]), (1, 2))
        self.assertEqual({r.ask["part"]: sorted(r.data) for r in DataResult.objects.all()},
                         {"summary": ["total", "totals"], "links": ["links", "total"]})
        with mock.patch.object(Fake, "parts", ("summary",)):
            asked = self.read("backlinks", parts=["anchors"])
            self.assertEqual(self.code(jobs.quote, self.me, self.site, "backlinks", asked), "not_offered")


class AskTests(Base):
    def test_bad_questions(self):
        for job, data in (("balance", {}), ("nothing", {}), ("ideas", {}), ("ideas", {"keyword": "x" * 81}),
                          ("ideas", {"keyword": "a", "limit": 7}), ("ideas", {"keyword": "a", "kind": "x"}),
                          ("ideas", {"keyword": "a", "country": "ZZ"}), ("ideas", {"keyword": "a", "language": "xx"}),
                          ("compare", {"rival": "mine.example"}), ("compare", {"rival": "http://"}), ("compare", {}),
                          ("compare", {"rival": "a b.com"}), ("compare", {"rival": 5}), ("backlinks", {"parts": ["x"]}),
                          ("backlinks", {}), ("volume", {"words": []}), ("volume", {"ids": ["1"]}), ("volume", {"ids": [999999]})):
            self.assertEqual(self.code(self.read, job, **data), "bad_input", (job, data))

    def test_clean_questions(self):
        self.assertEqual(self.read("compare", rival="https://www.Rival.example/a?b", limit=50)["rival"], "rival.example")
        self.assertEqual(self.read("positions")["keywords"], ["blue shoes", "green shoes", "red shoes"])
        self.assertEqual(self.read("ideas", keyword="a", country="GB", language="en")["country"], "GB")

    def test_country_is_guessed(self):
        self.assertEqual(live.guess(self.new_site("shop.co.uk", None)).code, "GB")
        self.assertEqual(live.guess(self.site).code, "US")


class LiveTests(Base):
    def test_board_shows_movement(self):
        self.add_key(self.me)
        self.go("positions")
        LivePosition.objects.filter(text="blue shoes").update(day=timezone.now().date() - timedelta(days=7), position=9,
                                                              got=timezone.now() - timedelta(days=7))
        self.go("positions")
        found = live.board(self.site, live.setting(self.site))["blue shoes"]
        self.assertEqual((found["before"]["position"], len(found["days"]), found["tool"]), (9, 2, "Test tool"))
        self.assertEqual(live.one(self.site, found["id"])["results"][0]["position"], 1)
        self.assertEqual(self.code(live.one, self.new_site("b.example", self.me), found["id"]), "not_found")

    def test_schedule(self):
        self.add_key(self.me)
        row = live.change(self.me, self.site, {"every": "daily", "depth": 10, "country": "GB"})
        self.assertEqual((live.plan(row, row.next_run) is not None, list(live.due())), (True, []))
        DataJob.objects.all().delete()
        DataMonth.objects.all().delete()
        LiveSetting.objects.update(next_run=timezone.now() - timedelta(days=2, hours=1))
        out = io.StringIO()
        call_command("data_jobs", stdout=out)
        self.assertIn("mine.example: positions done, 3 of 3", out.getvalue())
        row.refresh_from_db()
        self.assertGreater(row.next_run, timezone.now())
        self.assertLess(row.next_run, timezone.now() + timedelta(days=1))
        self.assertEqual((row.error, bool(row.last_run), LivePosition.objects.count()), ("", True, 3))
        call_command("data_jobs", stdout=out)
        self.assertEqual(LivePosition.objects.count(), 3)

    def test_schedule_says_why_it_did_not_run(self):
        live.change(self.me, self.site, {"every": "weekly"})
        LiveSetting.objects.update(next_run=timezone.now())
        call_command("data_jobs", stdout=io.StringIO())
        self.assertIn("needs a key", LiveSetting.objects.get().error)
        self.add_key(self.me, limit=0.001)
        LiveSetting.objects.update(next_run=timezone.now())
        call_command("data_jobs", stdout=io.StringIO())
        self.assertIn("monthly limit for Test tool", LiveSetting.objects.get().error)
        self.assertFalse(LivePosition.objects.exists())

    def test_expected_use(self):
        self.assertIsNone(live.per_month(self.site, self.me))
        self.add_key(self.me)
        uses = live.per_month(self.site, self.me)
        self.assertEqual((uses["words"], uses["uses"][10]), (3, {"once": "$0.012", "weekly": "$0.0521", "daily": "$0.365"}))

    def test_words_no_longer_tracked_are_tidied(self):
        self.add_key(self.me)
        self.go("positions")
        Keyword.objects.filter(text="red shoes").delete()
        self.assertNotIn("red shoes", live.board(self.site, live.setting(self.site)))
        self.assertEqual(live.tidy(), 0)
        LivePosition.objects.update(got=timezone.now() - timedelta(days=100))
        self.assertEqual((live.tidy(), LivePosition.objects.count()), (1, 2))


class TogetherTests(WithFake, TransactionTestCase):
    def test_jobs_at_once_never_pass_the_limit(self):
        user = User.objects.create_user("me")
        conn = GoogleConnection.objects.create(owner=user, client_email="b@x", secret="x")
        site = Site.objects.create(name="a", domain="a.example", google_conn=conn)
        # room for three of eight
        key = self.add_key(user, limit=0.08)
        gate, out = threading.Barrier(8), []

        def go(n):
            asked = {"domain": "a.example", "country": "US", "language": "en", "keyword": f"w{n}", "kind": "ideas", "limit": 50}
            calls = asks.split(Fake, "ideas", asked)
            try:
                gate.wait()
                for _ in range(400):
                    try:
                        jobs.create(key, Fake, user, site, "ideas", asked, calls, 24000)
                        out.append("yes")
                        return
                    except OperationalError:
                        # test copy lives in memory
                        time.sleep(0.01)
                out.append("stuck")
            except BadInput as e:
                out.append(e.code)
            finally:
                connection.close()

        with mock.patch.object(jobs, "OPEN_JOBS", 99):
            threads = [threading.Thread(target=go, args=(n,)) for n in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual((out.count("yes"), out.count("limit")), (3, 5), out)
        self.assertEqual((DataMonth.objects.get().held, DataJob.objects.count()), (72000, 3))
