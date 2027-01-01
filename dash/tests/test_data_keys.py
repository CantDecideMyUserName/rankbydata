import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone

from accounts.tests.fake import LoginMixin
from competitors.models import Competitor, MonitoredPage
from datakeys import jobs, live
from datakeys.models import DataJob, DataKey, DataResult, LivePosition, LiveSetting
from datakeys.providers import base
from datakeys.tests.case import Canned, WithFake
from datakeys.tests.test_bing import weeks, word
from tracker.crypto import encrypt
from tracker.models import BingConnection, Ga4NotFoundDay, Ga4SourceDay, Keyword, Portfolio, Site
from tracker.tests.test_opps_plan import THROUGH, Base

ACCOUNT, S = "/api/account/data-keys/", "/api/s/trailpass.example/"


class DataApi(WithFake, LoginMixin, Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.log_in_as("walker@example.com")
        self.me = User.objects.get(username="walker@example.com")
        Site.objects.update(bing_conn=BingConnection.objects.create(owner=self.me, secret="x"))
        DataKey.objects.all().delete()
        for w in ("trail pass refund", "trail pass rates"):
            Keyword.objects.create(site=self.site, text=w)
        self.seen("trail pass refund", 20, 3000, 4, "/refund")
        self.seen("how much is trail pass", 5, 900, 9, "/rates")
        self.spawn = self.enterContext(mock.patch("tracker.connections.service.spawn"))
        self.enterContext(mock.patch.object(jobs, "sleep"))

    def send(self, method, url, **data):
        r = getattr(self.client, method)(url, json.dumps(data), content_type="application/json")
        return r.status_code, r.json()

    def get(self, name, **qs):
        r = self.client.get(f"{S}{name}/", qs)
        self.assertEqual(r["Cache-Control"], "no-store")
        return r.json()

    def add(self, word="good", limit=5):
        return self.send("put", ACCOUNT, tool="test_tool", fields={"key": f"test-key-{word}"}, limit=limit)

    # agree to the price, run it here
    def go(self, **asked):
        code, q = self.send("post", f"{S}data-quote/", **asked)
        self.assertEqual(code, 200, q)
        code, r = self.send("post", f"{S}data-jobs/", **asked, price=q["cost"])
        if r.get("job"):
            live.after(jobs.run(r["job"]["id"]))
        return code, r


class KeyPages(DataApi):
    def test_add_check_limit_choose_remove(self):
        code, got = self.add()
        self.assertEqual(code, 200)
        tool = next(t for t in got["tools"] if t["slug"] == "test_tool")
        self.assertEqual((tool["key"]["hint"], tool["key"]["limit"], tool["key"]["limit_text"], tool["key"]["left_text"]),
                         ("good", 5, "$5.00", "$41.27"))
        self.assertNotIn("test-key-good", json.dumps(got))
        self.assertIn("positions", [c["job"] for c in got["choices"]])
        code, got = self.send("patch", ACCOUNT, tool="test_tool", limit=2)
        self.assertEqual(next(t["key"]["limit"] for t in got["tools"] if t["key"]), 2)
        self.assertEqual(self.send("patch", ACCOUNT, tool="test_tool", job="volume")[0], 200)
        self.assertEqual(self.send("patch", ACCOUNT, tool="ahrefs", job="volume")[0], 400)
        self.assertEqual(self.send("post", f"{ACCOUNT}check/", tool="test_tool")[0], 200)
        code, got = self.send("delete", ACCOUNT, tool="test_tool")
        self.assertEqual((code, [t for t in got["tools"] if t["key"]], got["choices"]), (200, [], []))

    def test_a_bad_key_is_not_saved(self):
        for word, code in (("bad", "key_refused"), ("credit", "no_credit"), ("plan", "not_in_plan"), ("down", "down")):
            status, got = self.add(word)
            self.assertEqual((status, got["error"]["code"]), (400, code))
        self.assertFalse(DataKey.objects.exists())

    def test_guessing_keys_is_slowed(self):
        codes = [self.add("bad")[0] for _ in range(12)]
        self.assertEqual((codes[0], codes[-1]), (400, 429))

    def test_only_admins_hear_about_waiting_tools(self):
        self.assertEqual(self.client.get(ACCOUNT).json()["waiting"], [])
        self.assertNotIn("seranking", [t["slug"] for t in self.client.get(ACCOUNT).json()["tools"]])
        self.client.force_login(User.objects.create_user("boss", is_staff=True))
        self.assertEqual([w["slug"] for w in self.client.get(ACCOUNT).json()["waiting"]], ["peecai", "seranking"])


class JobTests(DataApi):
    def test_no_key_says_what_to_do(self):
        code, got = self.send("post", f"{S}data-quote/", job="positions")
        self.assertEqual((code, got["error"]["code"]), (409, "no_data_key"))
        keys = self.get("live-positions")["keys"]
        self.assertEqual((keys["mine"], keys["tools"]["positions"]), (True, None))
        self.assertIn("DataForSEO", keys["could"])
        # Bing knows no Google positions
        self.assertFalse(keys["bing"])

    def test_price_must_be_agreed(self):
        self.add()
        code, got = self.send("post", f"{S}data-jobs/", job="positions")
        self.assertEqual((code, got["error"]["code"], got["error"]["quote"]["ask"]), (409, "price", 2))
        self.assertFalse(DataJob.objects.exists())
        self.assertEqual(self.go(job="positions")[0], 201)
        self.spawn.assert_called_once()

    def test_positions_next_to_search_console(self):
        self.add()
        self.go(job="positions")
        got = self.get("live-positions")
        row = got["rows"]["trail pass refund"]
        self.assertEqual((row["tool"], row["live"], got["setting"]["every"]), ("Test tool", True, "hand"))
        top = self.client.get(f"{S}live-positions/{row['id']}/").json()
        self.assertEqual((top["keyword"], len(top["results"])), ("trail pass refund", 10))
        self.assertEqual([r["position"] for r in top["results"] if r["ours"]], [row["position"]] if row["position"] else [])
        # asked again the same day: free
        code, r = self.send("post", f"{S}data-jobs/", job="positions", price=0)
        self.assertEqual((code, r["job"], r["quote"]["saved"]), (200, None, 2))

    def test_schedule_and_what_it_uses(self):
        self.add()
        uses = self.get("live-positions")["uses"]
        self.assertEqual((uses["words"], uses["uses"]["10"]["once"]), (2, "$0.008"))
        code, got = self.send("put", f"{S}live-positions/", every="weekly", depth=10, country="GB", language="en", device="mobile")
        self.assertEqual((code, got["setting"]["every"], got["setting"]["device"], got["setting"]["country_name"]),
                         (200, "weekly", "mobile", "United Kingdom"))
        self.assertEqual(LiveSetting.objects.get().by, self.me)
        self.assertEqual(self.send("put", f"{S}live-positions/", every="hourly")[0], 400)

    def test_volume_fills_the_column(self):
        self.add()
        self.go(job="volume")
        self.assertIsNotNone(Keyword.objects.get(text="trail pass refund").volume)
        n = self.get("live-positions")["numbers"]["trail pass refund"]
        self.assertEqual((n["tool"], len(n["history"])), ("Test tool", 12))

    def test_opening_pages_asks_nothing(self):
        self.add()
        with mock.patch("datakeys.fake.Fake.run", side_effect=AssertionError("paid")):
            self.get("live-positions")
            self.get("keyword-research", q="trail pass")
            self.get("backlink-data")
            self.get("backlink-data", part="links")
            self.client.get(ACCOUNT)
        self.assertFalse(DataJob.objects.exists())

    def test_stop(self):
        self.add()
        asked = {"job": "positions"}
        price = self.send("post", f"{S}data-quote/", **asked)[1]["cost"]
        pk = self.send("post", f"{S}data-jobs/", **asked, price=price)[1]["job"]["id"]
        self.assertEqual(self.send("delete", f"{S}data-jobs/{pk}/")[1]["job"]["state"], "stopped")
        self.assertIsNone(jobs.run(pk))

    def test_a_guest_reads_but_never_spends(self):
        self.add()
        self.go(job="positions")
        boss = User.objects.create_user("boss", is_staff=True)
        guest = User.objects.create_user("guest")
        folder = Portfolio.objects.create(owner=boss, name="Shared")
        folder.sites.set([self.site])
        folder.shared_with.set([guest])
        self.client.force_login(guest)
        got = self.get("live-positions")
        self.assertTrue(got["rows"])
        self.assertFalse(got["keys"]["mine"])
        with mock.patch("datakeys.keys.can_edit", return_value=False):
            self.assertFalse(self.get("live-positions")["keys"]["spend"])
            for method, path, data in (("post", "data-jobs/", {"job": "volume", "price": 9}), ("put", "live-positions/", {"every": "daily"}),
                                       ("delete", f"data-jobs/{DataJob.objects.first().pk}/", {})):
                code, r = self.send(method, S + path, **data)
                self.assertEqual((code, r["error"]["code"]), (403, "not_allowed"), path)
        self.assertEqual(DataJob.objects.count(), 1)


class ResearchTests(DataApi):
    def test_own_searches_without_a_key(self):
        got = self.get("keyword-research")
        words = {r["keyword"]: r for r in got["own"]["rows"]}
        self.assertEqual((words["trail pass refund"]["tracked"], words["trail pass refund"]["ours"]["position"]), (True, 4.0))
        self.assertIsNone(got["result"])
        got = self.get("keyword-research", show="questions")
        self.assertEqual([r["keyword"] for r in got["own"]["rows"]], ["how much is trail pass"])
        self.assertEqual(self.get("keyword-research", q="refund")["own"]["total"], 1)

    def test_ideas_beside_our_numbers(self):
        self.add()
        self.go(job="ideas", keyword="trail pass", kind="ideas")
        got = self.get("keyword-research", q="Trail  Pass")
        rows = {r["keyword"]: r for r in got["result"]["rows"]}
        self.assertTrue(rows["trail pass rates"]["tracked"])
        self.assertEqual(got["recent"][0]["q"], "trail pass")
        self.assertIsNone(self.get("keyword-research", q="trail pass", country="FR")["result"])
        # questions are another answer
        self.assertIsNone(self.get("keyword-research", show="questions", q="trail pass")["result"])

    def test_only_bing_is_connected(self):
        keys = self.get("keyword-research")["keys"]
        self.assertEqual((keys["tools"]["ideas"], keys["bing"], "Bing searches" in keys["could"]), (None, True, False))
        conn = BingConnection.objects.get()
        conn.secret = encrypt("connected-key-0001")
        conn.save()
        canned = Canned({"/GetRelatedKeywords": {"d": [word("trail pass rates", 40)]}, "/GetKeywordStats": weeks([5, 5, 5, 5])})
        with mock.patch.object(base, "send", canned):
            self.go(job="ideas", keyword="trail pass", kind="ideas", country="AU")
            self.go(job="volume")
        self.assertEqual((canned.sent[0]["params"]["country"], canned.sent[0]["params"]["language"]), ("au", "en-AU"))
        got = self.get("keyword-research", q="trail pass", country="AU")
        self.assertEqual((got["result"]["engine"], got["result"]["days"], got["result"]["rows"][0]["volume"]), ("Bing", 30, 40))
        self.assertEqual(got["keys"]["tools"]["ideas"]["engine"], "Bing")
        keys = self.get("keyword-research", show="gap")["keys"]
        self.assertEqual((keys["tools"]["compare"], keys["bing"]), (None, False))
        n = self.get("live-positions")["numbers"]["trail pass refund"]
        self.assertEqual((n["volume"], n["engine"]), (20, "Bing"))
        self.assertIsNone(Keyword.objects.get(text="trail pass refund").volume)
        log = self.client.get(ACCOUNT).json()["log"]
        self.assertEqual({r["used"] for r in log}, {"Free"})

    def test_gap_and_site(self):
        self.add()
        Competitor.objects.create(site=self.site, name="Rival", domain="rival.example")
        self.assertEqual(self.get("keyword-research", show="gap")["rivals"], ["rival.example"])
        self.go(job="compare", rival="https://www.rival.example/")
        got = self.get("keyword-research", show="gap", q="rival.example")
        self.assertIn("rival.example", got["result"]["rows"][0]["url"])
        self.assertIsNone(got["own"])
        self.go(job="site_keywords", domain="rival.example")
        self.assertTrue(self.get("keyword-research", show="site", q="rival.example")["result"])
        self.assertTrue(self.get("keyword-research", show="site")["own"]["rows"])

    def test_who_is_above_us(self):
        self.add()
        self.assertEqual(self.get("keyword-research", show="gap")["above"], {"of": 0, "sites": []})
        self.go(job="positions")
        got = self.get("keyword-research", show="gap")["above"]
        self.assertEqual(got["of"], 2)
        self.assertNotIn("trailpass.example", dict(got["sites"]))
        LivePosition.objects.update(position=2, results=[{"position": 1, "domain": "www.rival.example", "url": "", "title": ""},
                                                         {"position": 2, "domain": "trailpass.example", "url": "", "title": ""},
                                                         {"position": 3, "domain": "below.example", "url": "", "title": ""}])
        self.assertEqual(self.get("keyword-research", show="gap")["above"]["sites"], [["rival.example", 2]])

    def test_bad_words(self):
        for qs in ({"show": "x"}, {"q": "a" * 90}, {"show": "gap", "q": "not a site"}, {"country": "XX"}):
            self.assertEqual(self.client.get(f"{S}keyword-research/", qs).status_code, 400, qs)


class BacklinkTests(DataApi):
    def test_own_data_without_a_key(self):
        day = THROUGH
        for source, medium, n in (("news.example", "referral", 30), ("m.news.example", "referral", 10), ("google", "organic", 900), ("chatgpt.com", "referral", 9),
                                  ("www.trailpass.example", "referral", 5), ("uk.search.yahoo.com", "referral", 7)):
            Ga4SourceDay.objects.create(site=self.site, date=day, source=source, medium=medium, sessions=n, engaged=1, key_events=0)
        Ga4SourceDay.objects.create(site=self.site, date=day - timedelta(days=100), source="news.example", medium="referral",
                                    sessions=10, engaged=1, key_events=0)
        Ga4NotFoundDay.objects.create(site=self.site, date=day, page_path="/gone", page_title="404", source_medium="blog.example / referral",
                                      sessions=6, views=6)
        got = self.get("backlink-data")
        self.assertEqual([(r["site"], r["visits"], r["before"]) for r in got["own"]["referrals"]], [("news.example", 40, 10)])
        self.assertEqual(got["own"]["lost"], [{"path": "/gone", "from": "blog.example", "visits": 6}])
        self.assertIsNone(got["totals"])

    def test_links_to_our_broken_pages(self):
        self.add()
        own = Competitor.objects.create(site=self.site, name="Us", domain="trailpass.example", is_own_site=True)
        now = timezone.now()
        MonitoredPage.objects.create(competitor=own, url="https://www.trailpass.example/guide/", first_seen=now, last_status=301,
                                     last_redirect_to="https://www.trailpass.example/new-guide/")
        self.go(job="backlinks", parts=["summary", "trend", "links", "broken", "domains", "anchors"])
        got = self.get("backlink-data")
        self.assertEqual((got["totals"]["domains"], got["tool"], len(got["trend"])), (212, "Test tool", 13))
        fix = {f["url"]: f for f in got["fix"]}
        moved = fix["https://trailpass.example/guide/"]
        self.assertEqual((moved["state"], moved["to"]), ("moved", "https://www.trailpass.example/new-guide/"))
        self.assertGreater(moved["links"], 5)
        self.assertEqual(got["fix"][0]["state"], "broken")
        rows = self.get("backlink-data", part="links")["rows"]
        self.assertEqual({r["page"] for r in rows if r["to"].endswith("/guide/")}, {"Moved"})
        self.assertEqual(len(self.get("backlink-data", part="anchors")["rows"]), 4)

    def test_score(self):
        self.add()
        self.go(job="authority")
        self.assertEqual(self.get("backlink-data")["score"]["name"], "Test score")

    def test_results_go_with_a_strict_key(self):
        self.add()
        self.go(job="backlinks", parts=["summary"])
        self.send("delete", ACCOUNT, tool="test_tool")
        # this tool lets results stay
        self.assertEqual(self.get("backlink-data")["totals"]["domains"], 212)
        self.assertEqual((DataResult.objects.count(), LivePosition.objects.count()), (1, 0))
