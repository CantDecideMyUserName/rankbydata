import io
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TestCase, override_settings

from accounts.tests.world import WorldMixin
from aisearch.models import AiDiscoverCountryDay
from competitors import favicon, fetch
from competitors.models import CheckRun, Competitor
from measure import answers
from measure.models import AnswerSite
from tracker import profiles
from tracker.analytics.opps import action, plan
from tracker.connections import service
from tracker.models import (
    GoogleConnection, GscPageDay, GscQueryDay, GscSiteDay, GscTypeSiteDay, Site, SyncRun,
)
from tracker.sources import gsc, limits
from uptime.models import Watch

from .google_profile import Google, entry

User = get_user_model()
TODAY = date(2026, 12, 20)
ANN = "sc-creator-profile:tiktok.com/user/Ann.Bakes"
PAGES = [f"https://www.tiktok.com/@ann.bakes/video/{n}" for n in range(12)]


def found(*entries):
    return profiles.keyed([profiles.read(e) for e in entries])


class KeyTests(TestCase):
    def one(self, *args):
        (domain, prop), = found(entry(*args)).items()
        return domain, prop.name

    def test_names_and_keys(self):
        for args, want in (
            ((ANN, "tiktok", "Ann.Bakes"), ("ann.bakes.tiktok-profile", "@Ann.Bakes on TikTok")),
            ((ANN, "tiktok", "@Ann.Bakes"), ("ann.bakes.tiktok-profile", "@Ann.Bakes on TikTok")),
            (("sc-creator-profile:instagram.com/_ann_", "instagram", "_ann_"), ("_ann_.instagram-profile", "@_ann_ on Instagram")),
            (("sc-creator-profile:x.com/ann", "x", "ann"), ("ann.x-profile", "@ann on X")),
            (("sc-creator-profile:twitter.com/ann", "twitter", "ann"), ("ann.x-profile", "@ann on X")),
            (("sc-creator-profile:threads.net/@ann", "threads", "ann"), ("ann.threads-profile", "@ann on Threads")),
            (("sc-creator-profile:tiktok.com/user/ann",), ("ann.tiktok-profile", "TikTok profile ann")),
            (("sc-creator-profile:new-place.example/ann",), ("ann.new-place-profile", "New place profile ann")),
        ):
            with self.subTest(args):
                self.assertEqual(self.one(*args), want)

    def test_lost_letters_get_a_mark(self):
        channel = "sc-creator-profile:youtube.com/channel/"
        got = found(entry(f"{channel}UCabCd-", "youtube"), entry(f"{channel}UCabcD-", "youtube"),
                    entry("sc-creator-profile:tiktok.com/user/1", "tiktok", "www.ann"),
                    entry("sc-creator-profile:tiktok.com/user/2", "tiktok", "ann..b."),
                    entry("sc-creator-profile:tiktok.com/user/3", "tiktok", "Анна"))
        self.assertEqual(len(got), 5)
        for domain in got:
            self.assertRegex(domain, r"^[a-z0-9_-]+\.(youtube|tiktok)-profile$")
            self.assertTrue(profiles.is_key(domain))

    def test_same_handle_twice(self):
        old, new = "sc-creator-profile:tiktok.com/user/111", "sc-creator-profile:tiktok.com/user/222"
        got = found(entry(old, "tiktok", "ann"), entry(new, "tiktok", "ANN"))
        self.assertEqual(got["ann.tiktok-profile"], old)
        self.assertEqual(sorted(got.values()), [old, new])
        Site.objects.create(name="Ann", domain="ann.tiktok-profile", platform="tiktok", gsc_property=new)
        again = found(entry(old, "tiktok", "ann"), entry(new, "tiktok", "ann"))
        self.assertEqual(again["ann.tiktok-profile"], new)
        self.assertEqual(len(again), 2)

    def test_new_handle_keeps_the_address(self):
        Site.objects.create(name="@ann on TikTok", domain="ann.tiktok-profile", platform="tiktok", gsc_property=ANN)
        self.assertEqual(list(found(entry(ANN, "tiktok", "ann.new"))), ["ann.tiktok-profile"])

    def test_no_website_is_a_profile(self):
        for domain in ("ann.com", "tiktok-profile.com", "my-profile.co.uk", "xn--p1ai", "ann.profile", ""):
            self.assertFalse(profiles.is_key(domain), domain)

    def test_other_entries_stay(self):
        self.assertEqual(profiles.read(entry("sc-domain:ann.com")), "sc-domain:ann.com")
        self.assertNotIsInstance(profiles.read(entry("https://ann.com/")), profiles.Profile)

    def test_session_and_back(self):
        got = found(entry(ANN, "tiktok", "Ann.Bakes"))
        back = profiles.unpack(json.loads(json.dumps(profiles.pack({**got, "ann.com": "sc-domain:ann.com"}))))
        self.assertEqual(back, {**got, "ann.com": "sc-domain:ann.com"})
        self.assertEqual(back["ann.bakes.tiktok-profile"].name, "@Ann.Bakes on TikTok")

    def test_whose_page_is_it(self):
        site = Site(name="@ann on TikTok", domain="ann.tiktok-profile", platform="tiktok", gsc_property=ANN)
        self.assertTrue(profiles.owns(site, PAGES[0]))
        self.assertFalse(profiles.owns(site, "https://ann.tiktok-profile/a"))
        self.assertFalse(profiles.owns(site, "https://nottiktok.com/@ann"))
        self.assertFalse(profiles.owns(site, "javascript:alert(1)"))
        self.assertEqual((site.page_host, site.label, site.file_name), ("www.tiktok.com", "@ann on TikTok", "ann-on-TikTok"))
        site = Site(name="Ann", domain="ann.com")
        self.assertTrue(profiles.owns(site, "https://blog.ann.com/a"))
        self.assertFalse(profiles.owns(site, PAGES[0]))
        self.assertEqual((site.page_host, site.label, site.file_name), ("ann.com",) * 3)


class Account(TestCase):
    def setUp(self):
        self.ann = User.objects.create_user("ann", "ann@example.com")
        self.conn = GoogleConnection.objects.create(owner=self.ann, kind=GoogleConnection.OAUTH, client_email="ann@example.com", secret="x")
        self.google = Google([entry("sc-domain:ann.com"), entry(ANN, "tiktok", "Ann.Bakes")], TODAY)

    def add(self, *domains):
        props = found(entry(ANN, "tiktok", "Ann.Bakes")) | {"ann.com": "sc-domain:ann.com"}
        return service.add_picked(self.ann, self.conn, domains, props, {})

    def sync(self, site):
        with self.google.on(), mock.patch("tracker.sync.timezone.localdate", return_value=TODAY):
            try:
                call_command("sync", "--site", site.domain, "--backfill", "--no-reports", stdout=io.StringIO())
            except SystemExit:
                pass


class AddTests(Account):
    def test_listed_after_the_websites(self):
        props = {"ann.com": "sc-domain:ann.com", **found(self.google.entries[1]), "zoe.com": "sc-domain:zoe.com"}
        rows = service.pick_rows(self.ann, self.conn, props, {})
        self.assertEqual([r["domain"] for r in rows], ["ann.com", "zoe.com", "ann.bakes.tiktok-profile"])
        self.assertEqual([(r["name"], r["platform"]) for r in rows if "platform" in r], [("@Ann.Bakes on TikTok", "tiktok")])

    def test_only_when_ticked(self):
        self.assertEqual(self.add("ann.com")["added"], ["ann.com"])
        self.assertFalse(Site.objects.exclude(platform="").exists())
        self.assertEqual(self.add("ann.bakes.tiktok-profile")["added"], ["ann.bakes.tiktok-profile"])
        site = Site.objects.get(platform="tiktok")
        self.assertEqual((site.name, site.gsc_property, site.ga4_property, site.bing_site_url, site.google_conn),
                         ("@Ann.Bakes on TikTok", ANN, "", "", self.conn))
        self.assertEqual([s.domain for s in Site.websites.all()], ["ann.com"])

    def test_someone_elses_profile(self):
        bob = GoogleConnection.objects.create(owner=User.objects.create_user("bob"), kind=GoogleConnection.OAUTH, secret="x")
        Site.objects.create(name="Theirs", domain="ann.bakes.tiktok-profile", platform="tiktok", gsc_property=ANN, google_conn=bob)
        out = self.add("ann.bakes.tiktok-profile")
        self.assertEqual((out["added"], out["linked"]), ([], []))
        self.assertEqual(Site.objects.get().google_conn, bob)


class SyncTests(Account):
    def setUp(self):
        super().setUp()
        self.add("ann.bakes.tiktok-profile")
        self.site = Site.objects.get()

    def test_every_dataset(self):
        first = TODAY - timedelta(days=30)
        self.google.fill(ANN, PAGES, first, "ann bakes")
        self.sync(self.site)
        self.assertFalse(SyncRun.objects.filter(ok=False).exists())
        self.assertEqual(GscSiteDay.objects.order_by("date").first().date, first)
        self.assertTrue(GscQueryDay.objects.exists())
        self.assertEqual(set(GscPageDay.objects.values_list("page", flat=True)) - set(PAGES), set())
        self.assertIn("discover", GscTypeSiteDay.objects.values_list("search_type", flat=True))
        asked = {json.dumps(b) and u for m, u, b in self.google.calls if m == "POST"}
        self.assertTrue(asked)
        self.assertFalse([u for u in asked if "sc-creator-profile%3Atiktok.com%2Fuser%2FAnn.Bakes" not in u])

    def test_ai_in_discover(self):
        day = (TODAY - timedelta(days=5)).isoformat()
        row = {"type": "ai_disc", "date": day, "query": "", "page": PAGES[0], "country": "gbr", "device": "MOBILE",
               "clicks": 3, "impressions": 40, "position": 1}
        self.google.fill(ANN, PAGES, TODAY - timedelta(days=9))
        self.google.found[ANN].append(row)
        self.sync(self.site)
        self.assertFalse(SyncRun.objects.filter(ok=False).exists())
        self.assertEqual(GscTypeSiteDay.objects.get(search_type="ai_disc", clicks=3).date.isoformat(), day)
        self.assertEqual(AiDiscoverCountryDay.objects.get().clicks, 3)

    def test_nothing_yet(self):
        self.sync(self.site)
        self.assertFalse(SyncRun.objects.filter(ok=False).exists())
        self.assertFalse(GscSiteDay.objects.exists())

    def test_one_refused_dataset(self):
        self.google.fill(ANN, PAGES, TODAY - timedelta(days=9))
        self.google.refuse = {"video", "ai", "ai_disc", "country"}
        self.sync(self.site)
        self.assertFalse(SyncRun.objects.filter(ok=False).exists())
        self.assertTrue(GscPageDay.objects.exists())

    def test_a_website_still_says_so(self):
        self.add("ann.com")
        site = Site.objects.get(domain="ann.com")
        self.google.fill("sc-domain:ann.com", ["https://ann.com/a"], TODAY - timedelta(days=9))
        self.google.refuse = {"country"}
        self.sync(site)
        self.assertTrue(SyncRun.objects.filter(site=site, ok=False).exists())

    def test_lost_access_is_told(self):
        self.google.entries = []
        self.sync(self.site)
        self.assertTrue(SyncRun.objects.filter(site=self.site, ok=False).exists())


class PostAdviceTests(TestCase):
    row = {"query": "rye bread", "clicks": 2, "impressions": 400, "position": 6.0, "usual": 0.05, "gain": 9, "named": False,
           "rivals": [{"page": PAGES[0], "impressions": 300}, {"page": PAGES[1], "impressions": 100}]}
    lost = {"before": 90, "clicks": 20, "impressions": 0, "before_impressions": 900, "searches": None, "top": []}

    def test_nothing_about_links_or_redirects(self):
        for kind in ("ctr", "striking", "cannibal", "decay"):
            for impressions in (0, 50):
                said = plan._step(kind, [self.row], "/@ann/video/1", {**self.lost, "impressions": impressions}, True)[1]
                self.assertNotRegex(said.lower(), "link|redirect|noindex|heading|related pages", kind)
        self.assertIn("one post about", plan._new_task([{**self.row, "closest": None}], True)["steps"][0]["text"])
        self.assertIn("redirect", plan._step("decay", [self.row], "/a", self.lost)[1])

    def test_a_task_about_a_post(self):
        site = Site(name="@ann on TikTok", domain="ann.tiktok-profile", platform="tiktok", gsc_property=ANN)
        self.assertTrue(action.own_page(site, PAGES[0]))
        self.assertFalse(action.own_page(site, "https://ann.com/a"))


APPS = ("competitors", "audit", "measure", "indexnow", "bots", "uptime")
KEY = "ann.bakes.tiktok-profile"
# need a path or a person
SKIPPED = {"account_export", "copy_sqlite", "delete_site", "move_history"}
MORE = {"check_competitors": [["--here"]], "ask_ai_answers": [["--now"]], "check_links": [["--again"]]}
OWN_FEEDS = ("status.search.google.com", "www.googleapis.com", "accounts-hub")


@override_settings(CRUX_API_KEY="k", TRIAGE_API_KEY="k")
class JobTests(WorldMixin, TestCase):
    def setUp(self):
        with mock.patch.object(WorldMixin, "fill", lambda self, user, domain: {}):
            super().setUp()

    def world(self, domain, platform=""):
        self.fill(self.me, domain)
        Watch.objects.update(checked=None, state="new")
        apps.get_model("measure", "SpeedSite").objects.update(checked=None, asked=datetime(2026, 12, 1, tzinfo=timezone.utc))
        if platform:
            Site.objects.update(platform=platform, name="@ann on TikTok", gsc_property=ANN)
        return Site.objects.get(domain=domain)

    @contextmanager
    def watched(self):
        seen = []

        def send(_, request, **kwargs):
            seen.append(f"{request.url} {request.body}")
            raise requests.ConnectionError("no way out")

        def look(host, *args, **kwargs):
            seen.append(str(host))
            raise OSError("no way out")

        def start(args, **kwargs):
            seen.append(" ".join(map(str, args)))
            raise OSError("no way out")

        google = Google([entry(ANN, "tiktok", "Ann.Bakes"), entry(f"sc-domain:{KEY}")], TODAY)
        with (google.on(), mock.patch.object(requests.Session, "send", send), mock.patch("socket.getaddrinfo", look),
              mock.patch("subprocess.Popen", start), mock.patch("tracker.sources.creds.google_token", return_value="t"),
              mock.patch("time.sleep"), mock.patch.object(limits, "wait_for", lambda url: None)):
            yield seen

    def commands(self):
        root = Path(__file__).resolve().parents[2]
        names = {p.stem for p in root.glob("*/management/commands/*.py")} - {"__init__"}
        self.assertLessEqual(SKIPPED, names)
        return sorted(names - SKIPPED)

    def run_all(self):
        out = {}
        for name in self.commands():
            for args in ([], *MORE.get(name, [])):
                with self.watched() as seen:
                    try:
                        call_command(name, *args, stdout=io.StringIO(), stderr=io.StringIO())
                    except (CommandError, OSError, SystemExit) as e:
                        seen.append(f"{type(e).__name__} {e}" if KEY in str(e) else "")
                out[name] = out.get(name, []) + [s for s in seen if s and (KEY in s or not any(f in s for f in OWN_FEEDS))]
        return out

    def rows_of_jobs(self):
        return {k: v for k, v in self.rows().items() if k[0].split(".")[0] in APPS}

    def test_no_job_touches_a_profile(self):
        self.world(KEY, "tiktok")
        before = self.rows_of_jobs()
        told = self.run_all()
        # reads lists of all bots
        told["read_bots"] = [s for s in told["read_bots"] if KEY in s]
        told = {name: seen for name, seen in told.items() if seen}
        self.assertEqual(told, {})
        self.assertEqual(self.rows_of_jobs(), before)
        self.assertEqual(set(SyncRun.objects.exclude(error__contains="srv").values_list("source", "ok")), {("gsc", True)})

    def test_the_same_jobs_do_touch_a_website(self):
        # else the test above proves nothing
        self.world("ann.example")
        got = self.run_all()
        told = {name for name, seen in got.items() if "ann.example" in " ".join(seen) or "--competitor" in " ".join(seen)}
        self.assertLessEqual({"check_competitors", "check_links", "check_speed", "watch_sites"}, told)


class FetchTests(TestCase):
    def test_no_fetch_ever(self):
        with mock.patch("socket.getaddrinfo") as look:
            for host in (KEY, f"www.{KEY}"):
                with self.assertRaises(OSError):
                    fetch.resolve_host(host, 443)
        look.assert_not_called()

    def test_drawn_icon(self):
        with mock.patch.object(requests.Session, "send") as send, mock.patch("socket.getaddrinfo") as look:
            for platform in ("tiktok", "instagram", "x", "youtube", "threads", ""):
                kind, data = profiles.icon(Site(domain=KEY, platform=platform))
                self.assertEqual(kind, "image/svg+xml")
                self.assertIn(b"xmlns=", data)
                self.assertNotIn(b"currentColor", data)
            favicon.get_icon(KEY)
        send.assert_not_called()
        look.assert_not_called()

    def test_no_ai_questions(self):
        for domain, platform in ((KEY, "tiktok"), ("ann.example", "")):
            AnswerSite.objects.create(site=Site.objects.create(name=domain, domain=domain, platform=platform), on=True)
        with mock.patch("measure.answers.check", return_value=0) as check:
            answers.run()
        self.assertEqual([c.args[0].domain for c in check.call_args_list], ["ann.example"])
        with self.assertRaises(CommandError):
            call_command("ask_ai_answers", "--site", KEY, stdout=io.StringIO())

    def test_no_check_starts(self):
        site = Site.objects.create(name="@ann on TikTok", domain=KEY, platform="tiktok", gsc_property=ANN)
        own = Competitor.objects.create(site=site, name="Own", domain=KEY, is_own_site=True)
        with mock.patch("subprocess.Popen") as start, self.assertRaises(CommandError):
            call_command("check_competitors", "--competitor", str(own.pk), "--here", stdout=io.StringIO(), stderr=io.StringIO())
        start.assert_not_called()
        self.assertFalse(CheckRun.objects.exists())


class ListTests(TestCase):
    def test_from_sites_list(self):
        google = Google([entry("sc-domain:ann.com"), entry(ANN, "tiktok", "Ann.Bakes"),
                         entry("sc-creator-profile:x.com/bob", "x", "bob", "siteUnverifiedUser")])
        with google.on():
            self.assertEqual(gsc.list_properties(), ["sc-domain:ann.com", ANN])


class DeployTests(TestCase):
    # the version before knows no platform
    def test_an_older_version_can_add_a_site(self):
        Site.objects.create(name="Old", domain="old.example")
        names = ", ".join(connection.ops.quote_name(f.column) for f in Site._meta.concrete_fields
                          if f.name not in ("id", "domain", "platform"))
        with connection.cursor() as c:
            c.execute(f"INSERT INTO tracker_site (domain, {names}) SELECT 'new.example', {names} FROM tracker_site")
        self.assertEqual(Site.websites.get(domain="new.example").platform, "")
