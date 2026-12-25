import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.tests.fake import LoginMixin
from competitors.models import Change
from tracker.models import (
    AlertEvent, AlertSetting, BingConnection, EmailPref, GscQueryDay, GscSiteDay, Keyword, Site,
)
from tracker.notify import alerts, page_alerts
from tracker.notify.models import PageAlert, PageAlertPref, PageAlertSetting
from tracker.tests.test_notify import OFF, ON, T, Base as Data, daily, split
from tracker.tests.test_page_alerts import Data as Pages


@override_settings(**OFF)
class Base(LoginMixin, Data):
    def setUp(self):
        super().setUp()
        today = mock.patch("tracker.notify.alerts.latest_date", side_effect=self.last)
        today.start()
        self.addCleanup(today.stop)

    def last(self, site):
        return T if GscSiteDay.objects.filter(site=site).exists() else None

    def get(self, path=None, client=None, **params):
        r = (client or self.client).get(f"/api/{path or self.path}", params)
        return r.status_code, r.json()

    def put(self, data, path=None):
        r = self.client.put(f"/api/{path or self.path}", json.dumps(data), content_type="application/json")
        return r.status_code, r.json()

    def post(self, path, data):
        r = self.client.post(f"/api/{path}", json.dumps(data), content_type="application/json")
        return r.status_code, r.json()

    @property
    def path(self):
        return f"s/{self.site.domain}/alerts/"

    def keyword(self, text, before, after, imp, site=None):
        Keyword.objects.create(site=site or self.site, text=text)
        f = split(before, after)
        daily(GscQueryDay, site or self.site, T - timedelta(days=13), T,
              lambda d: {"query": text, "clicks": 1, "impressions": imp, "position": f(d)})


class SiteTests(Base):
    def test_drops_first_and_small_falls_apart(self):
        self.site_days(50, 20)
        self.keyword("big", 3.0, 9.0, 60)
        self.keyword("biggest", 3.0, 7.0, 90)
        self.keyword("small", 3.0, 30.0, 4)
        self.keyword("steady", 3.0, 3.5, 90)
        code, r = self.get()
        self.assertEqual((code, [(d["kind"], d["label"]) for d in r["drops"]]),
                         (200, [("site", self.site.domain), ("keyword", "biggest"), ("keyword", "big")]))
        self.assertEqual(([d["label"] for d in r["small"]], r["small_total"], r["steady"]), (["small"], 1, []))
        self.assertEqual((r["drops"][1]["impressions"], r["drops"][1]["clicks"]),
                         ({"before": 630, "after": 630}, {"before": 7, "after": 7}))
        self.assertEqual(r["window"]["cur"], {"start": "2026-11-07", "end": "2026-11-13"})
        self.assertEqual(r["window"]["prev"], {"start": "2026-10-31", "end": "2026-11-06"})

    def test_preview_of_limits_not_saved(self):
        self.site_days(50, 20)
        path = f"{self.path}preview/drop_alerts/"
        self.assertIn("dropped 60% this week", self.get(path)[1]["html"])
        self.assertIn("Nothing dropped", self.get(path, drop_pct=90)[1]["html"])
        self.assertIn("Nothing dropped", self.get(path, site_clicks="0")[1]["html"])
        self.assertEqual(self.get(path, drop_pct=99)[0], 400)
        self.assertEqual(AlertSetting.objects.count(), 0)

    def test_limit_moves_a_small_fall_up(self):
        self.site_days(50, 50)
        self.keyword("small", 3.0, 30.0, 4)
        self.assertEqual(self.get()[1]["drops"], [])
        code, r = self.put({"setting": {"min_impressions": 28}})
        self.assertEqual((code, r["setting"]["min_impressions"], [d["label"] for d in r["drops"]], r["small_total"]),
                         (200, 28, ["small"], 0))
        self.assertEqual([d["label"] for d in r["steady"]], [self.site.domain])

    def test_no_data_yet(self):
        code, r = self.get()
        self.assertEqual((code, r["window"], r["drops"], r["events"]), (200, None, [], {"total": 0, "items": []}))

    def test_one_save_for_site_and_email(self):
        code, r = self.put({"setting": {"enabled": True, "drop_pct": 40}, "email": {"weekly": False,
                                                                                 "address": "me@example.com"}})
        s = AlertSetting.objects.get()
        pref = EmailPref.objects.get()
        self.user.refresh_from_db()
        self.assertEqual((code, s.enabled, s.drop_pct, self.user.email), (200, True, 40, "me@example.com"))
        self.assertEqual((pref.wants("weekly_indexing"), pref.wants("drop_alerts")), (False, True))
        self.assertEqual((r["email"]["weekly"], r["email"]["drops"]), (False, True))

    def test_turning_on_turns_the_email_on(self):
        EmailPref.objects.create(user=self.user, mode="none")
        r = self.put({"setting": {"enabled": True}})[1]
        self.assertEqual((r["setting"]["enabled"], r["email"]["drops"], r["email"]["weekly"]), (True, True, False))
        r = self.put({"setting": {"enabled": False}})[1]
        self.assertEqual((r["setting"]["enabled"], r["email"]["drops"]), (False, True))

    def test_nothing_saved_when_one_part_is_wrong(self):
        for data in ({"setting": {"enabled": True, "drop_pct": 1}}, {"setting": "x"}, {"email": []},
                     {"setting": {"enabled": True}, "email": {"address": "nope"}},
                     {"setting": {"enabled": True}, "email": {"weekly": "yes"}}):
            code, r = self.put(data)
            if data != {"email": []}:
                self.assertEqual((code, r["ok"]), (400, False), data)
        self.assertEqual((AlertSetting.objects.count(), EmailPref.objects.count()), (0, 0))

    def test_past_alerts_in_pages(self):
        for n in range(40):
            AlertEvent.objects.create(user=self.user, site=self.site, kind="keyword", key=f"k{n}", label=f"k{n}",
                                      key_hash=str(n), metric="position", before=2, after=8,
                                      window_start=T - timedelta(days=6), window_end=T)
        r = self.get()[1]["events"]
        self.assertEqual((r["total"], len(r["items"])), (40, 12))
        more = self.get(self.path + "more/", offset=12)[1]
        self.assertEqual((len(more["items"]), more["items"][0]["label"]), (25, "k12"))
        self.assertEqual(self.get(self.path + "more/", offset="x")[1]["items"][0]["label"], "k0")

    def test_event_has_numbers_of_its_week(self):
        self.site_days(50, 50)
        self.keyword("kw", 3.0, 9.0, 60)
        alerts.check_site(self.setting())
        ev = self.get()[1]["events"]["items"][0]
        self.assertEqual((ev["key"], ev["domain"], ev["impressions"]),
                         ("kw", self.site.domain, {"before": 420, "after": 420}))

    def test_email_previews(self):
        self.site_days(50, 20)
        for kind in ("drop_alerts", "weekly_indexing"):
            code, r = self.get(f"{self.path}preview/{kind}/")
            self.assertEqual((code, "</html>" in r["html"]), (200, True))
        with override_settings(SITE_URL="https://app.example.com", LOOK="blue"):
            self.assertIn("#1D4FD8", self.get(f"{self.path}preview/drop_alerts/")[1]["html"])
        self.assertEqual(self.get(f"{self.path}preview/other/")[0], 404)
        self.assertEqual(self.get("alerts/preview/drop_alerts/")[0], 200)


class AllTests(Base):
    def test_only_sites_with_data(self):
        self.site_days(50, 20)
        Site.objects.create(name="Empty", domain="empty.example.com")
        code, r = self.get("alerts/")
        self.assertEqual((code, [s["domain"] for s in r["sites"]]), (200, [self.site.domain]))
        self.assertEqual([d["kind"] for d in r["sites"][0]["drops"]], ["site"])

    def test_queries_for_each_site_stay_few(self):
        self.site_days(50, 20)
        with CaptureQueriesContext(connection) as one:
            self.get("alerts/")
        for n in range(3):
            self.site_days(50, 20, site=Site.objects.create(name=str(n), domain=f"s{n}.example.com"))
        with CaptureQueriesContext(connection) as four:
            self.get("alerts/")
        self.assertLessEqual(len(four) - len(one), 3 * 6)

    def test_save_emails(self):
        code, r = self.put({"email": {"drops": False, "weekly": True}}, "alerts/")
        self.assertEqual((code, r["email"]["drops"], r["email"]["weekly"]), (200, False, True))
        self.assertEqual(EmailPref.objects.get().mode, "custom")
        self.assertEqual(AlertSetting.objects.count(), 0)


class AccessTests(Base):
    def walker(self):
        self.client.logout()
        self.log_in_as("walker@example.com")
        return User.objects.get(pk=self.client.session["_auth_user_id"])

    def test_another_person_gets_404(self):
        self.setting()
        self.walker()
        for path in ("", "more/", "preview/drop_alerts/", "settings/", "events/"):
            self.assertEqual(self.get(self.path + path)[0], 404, path)
        self.assertEqual(self.put({"setting": {"enabled": True}})[0], 404)
        self.assertEqual(AlertSetting.objects.count(), 1)

    def test_person_sees_only_own_sites_and_alerts(self):
        self.site_days(50, 20)
        alerts.check_site(self.setting())
        who = self.walker()
        conn = BingConnection.objects.create(owner=who, secret="x")
        shop = Site.objects.create(name="Shop", domain="shop.example.com", bing_conn=conn)
        self.site_days(50, 20, site=shop)
        r = self.get("alerts/")[1]
        self.assertEqual(([s["domain"] for s in r["sites"]], r["events"]["total"]), ([shop.domain], 0))
        self.assertEqual(r["email"]["env"], [])
        path = f"s/{shop.domain}/alerts/"
        self.assertEqual(self.put({"setting": {"enabled": True}}, path)[0], 200)

    def test_env_names_only_for_admins(self):
        User.objects.filter(pk=self.user.pk).update(is_superuser=True)
        self.assertIn("EMAIL_HOST", self.get()[1]["email"]["env"])

    @override_settings(**ON)
    def test_ready(self):
        self.assertTrue(self.get()[1]["email"]["ready"])

    def test_pages_open(self):
        self.assertEqual(self.client.get(reverse("dash:alerts", args=[self.site.domain])).status_code, 200)
        self.assertEqual(self.client.get(reverse("dash:alerts_all")).status_code, 200)

    def test_a_huge_offset_is_an_empty_page(self):
        code, data = self.get("alerts/more/", offset="9" * 30)
        self.assertEqual((code, data["items"]), (200, []))

    def test_page_alerts_of_another_person(self):
        alert = PageAlert.objects.create(user=self.user, site=self.site, title="Secret", created=timezone.now())
        who = self.walker()
        conn = BingConnection.objects.create(owner=who, secret="x")
        shop = Site.objects.create(name="Shop", domain="shop.example.com", bing_conn=conn)
        for path in ("", "preview/page_changes/"):
            self.assertEqual(self.get(self.path + path)[0], 404, path)
        self.assertEqual(self.get(self.path + "more/", kind="pages")[0], 404)
        self.assertEqual(self.put({"pages": {"enabled": True}})[0], 404)
        self.assertEqual(PageAlertSetting.objects.count(), 0)
        for path in (f"s/{shop.domain}/alerts/preview/page_changes/", "alerts/preview/page_changes/"):
            self.assertEqual(self.get(path, id=alert.pk)[0], 404, path)
        self.assertEqual(self.get("alerts/more/", kind="pages")[1]["total"], 0)

    def test_page_alerts_vanish_with_the_access(self):
        who = self.walker()
        PageAlert.objects.create(user=who, site=self.site, title="Old", created=timezone.now())
        self.assertEqual(self.get("alerts/")[1]["pages"]["events"]["total"], 0)
        self.assertEqual(self.get("alerts/more/", kind="pages")[1]["total"], 0)


class PageTests(Pages, Base):
    def setUp(self):
        Base.setUp(self)
        Site.objects.all().delete()
        User.objects.all().delete()
        self.make()
        self.client.force_login(self.user)

    def one(self):
        self.on()
        run = self.check()
        self.noindex(run)
        page_alerts.after_run(run)
        return PageAlert.objects.get()

    def test_starting_values(self):
        r = self.get()[1]
        self.assertEqual(r["pages"]["setting"],
                         {"dashboard": True, "enabled": False, "level": "important", "broken_links": True,
                          "competitors": False})
        self.assertEqual((r["pages"]["own"], r["pages"]["rivals"], r["pages"]["events"], r["email"]["pages"]),
                         (True, 0, {"total": 0, "items": []}, True))

    def new(self, *names, site=None):
        for n, rank in names:
            PageAlert.objects.create(user=self.user, site=site or self.site, title=n, rank=rank, created=timezone.now(),
                                     content={"lead": {"tag": "critical", "text": n, "note": "", "more": 0}})

    def test_new_alerts_worst_first(self):
        other = Site.objects.create(name="Two", domain="two.example")
        self.new(("minor", 3), ("old critical", 0), ("important", 1), ("critical", 0))
        self.new(("theirs", 0), site=other)
        path, texts = f"{self.path}new/", lambda r: [i["lead"]["text"] for i in r["items"]]
        r = self.get(path)[1]
        self.assertEqual((r["total"], texts(r)), (4, ["critical", "old critical", "important"]))
        every = self.get("alerts/new/")[1]
        self.assertEqual((every["total"], [i["domain"] for i in every["items"]]),
                         (5, ["two.example", self.site.domain, self.site.domain]))
        code, r = self.post(path, {"id": r["items"][0]["id"]})
        self.assertEqual((code, r["total"], texts(r)), (200, 3, ["old critical", "important", "minor"]))
        page = self.get()[1]["pages"]
        self.assertEqual((page["new"], [i["new"] for i in page["events"]["items"]]), (3, [False, True, True, True]))
        # came in after the page
        seen = self.get("alerts/new/")[1]["last"]
        self.new(("late", 0))
        code, r = self.post("alerts/new/", {"upto": seen})
        self.assertEqual((code, r["total"], texts(r)), (200, 1, ["late"]))

    def test_lines_for_each_alert(self):
        for n in range(3):
            run = self.check()
            for path in "abc":
                self.change(run, f"/{n}{path}/", Change.CRITICAL, Change.REMOVED)
            self.change(run, "/robots.txt", is_file=True, triage_summary="robots.txt changed")
            page_alerts.after_run(run)
        items = self.get(f"{self.path}new/")[1]["items"]
        self.assertEqual([([x["text"] for x in i["top"]], i["more"]) for i in items], [
            (["/2a/ was removed", "/2b/ was removed", "robots.txt changed"], 1),
            (["/1a/ was removed", "robots.txt changed"], 2), (["/0a/ was removed", "robots.txt changed"], 2)])

    def test_read_needs_a_real_alert(self):
        other = Site.objects.create(name="Two", domain="two.example")
        self.new(("theirs", 0), site=other)
        path, pk = f"{self.path}new/", PageAlert.objects.get().pk
        for bad in ({}, {"id": "1"}, {"id": True}, {"upto": None}, {"upto": "9"}):
            self.assertEqual(self.post(path, bad)[0], 400, bad)
        self.assertEqual(self.post(path, {"id": pk})[0], 404)
        PageAlert.objects.update(user=User.objects.create_user("someone"))
        self.assertEqual(self.post("alerts/new/", {"id": pk})[0], 404)
        self.post("alerts/new/", {"upto": pk})
        self.assertIsNone(PageAlert.objects.get().read_at)

    def test_client_link_shows_nothing(self):
        from tracker.models import ShareLink
        self.new(("a secret alert", 0))
        ShareLink.objects.create(site=self.site, created_by=self.user, token_hash=ShareLink.hash_token("t" * 40))
        self.client.logout()
        r = self.client.get(f"/share/{'t' * 40}/", follow=True)
        self.assertEqual(r.status_code, 200)
        for text in ("a secret alert", 'class="unread"', "alerts/new"):
            self.assertNotContains(r, text)

    def test_saved_and_read_again(self):
        want = {"dashboard": False, "enabled": True, "level": "all", "broken_links": False, "competitors": True}
        code, r = self.put({"pages": want})
        self.assertEqual((code, r["pages"]["setting"], self.get()[1]["pages"]["setting"]), (200, want, want))
        self.put({"pages": {"level": "critical"}})
        self.assertEqual(self.get()[1]["pages"]["setting"], {**want, "level": "critical"})
        self.assertEqual(AlertSetting.objects.count(), 0)

    def test_wrong_values(self):
        for data in ({"level": "loud"}, {"enabled": 1}, {"broken_links": "yes"}):
            self.assertEqual(self.put({"pages": data})[0], 400, data)
        self.assertEqual(self.put({"email": {"pages": "yes"}})[0], 400)
        self.assertEqual((PageAlertSetting.objects.count(), PageAlertPref.objects.count()), (0, 0))

    def test_turning_on_turns_only_this_email_on(self):
        EmailPref.objects.create(user=self.user, mode="none")
        r = self.put({"pages": {"enabled": True}})[1]
        self.assertEqual([r["email"][k] for k in ("pages", "drops", "weekly")], [True, False, False])

    def test_switch_for_all_sites(self):
        r = self.put({"email": {"pages": False}}, "alerts/")[1]
        self.assertEqual([r["email"][k] for k in ("pages", "drops", "weekly")], [False, True, True])
        self.assertEqual(EmailPref.objects.get().mode, "custom")
        r = self.put({"email": {"pages": True}}, "alerts/")[1]
        self.assertEqual((r["email"]["pages"], EmailPref.objects.get().mode), (True, "all"))

    def test_account_emails(self):
        self.assertIs(self.get("email/prefs/")[1]["page_changes"], True)
        r = self.put({"mode": "custom", "page_changes": False}, "email/prefs/")[1]
        self.assertEqual((r["page_changes"], r["drop_alerts"]), (False, True))
        self.assertFalse(page_alerts.wants(self.user))
        self.assertEqual(self.put({"page_changes": 1}, "email/prefs/")[0], 400)
        self.put({"mode": "all"}, "email/prefs/")
        self.assertTrue(page_alerts.wants(self.user))
        self.put({"mode": "none"}, "email/prefs/")
        self.assertFalse(page_alerts.wants(self.user))

    def test_list_says_why(self):
        alert = self.one()
        row = self.get()[1]["pages"]["events"]["items"][0]
        self.assertEqual((row["id"], row["about"], row["state"], row["counts"]["critical"], row["emailed_at"]),
                         (alert.pk, "/a/", "not_configured", 1, None))
        self.assertEqual(self.get("alerts/")[1]["pages"]["events"]["total"], 1)
        for values, state in (({"email_note": "opted_out"}, "opted_out"), ({"email_note": "failed: OSError"}, "retry"),
                              ({"email_note": ""}, "waiting"), ({"emailed_at": timezone.now()}, "sent")):
            PageAlert.objects.update(**values)
            self.assertEqual(self.get()[1]["pages"]["events"]["items"][0]["state"], state)

    def test_list_in_pages(self):
        for n in range(30):
            PageAlert.objects.create(user=self.user, site=self.site, title=str(n), created=timezone.now())
        self.assertEqual(len(self.get()[1]["pages"]["events"]["items"]), 12)
        r = self.get(self.path + "more/", kind="pages", offset=12)[1]
        self.assertEqual((r["total"], len(r["items"]), r["items"][0]["title"]), (30, 18, "17"))

    @override_settings(SITE_URL="https://app.example.net")
    def test_previews(self):
        path = f"{self.path}preview/page_changes/"
        self.assertIn("no email to show yet", self.get(path)[1]["html"])
        self.assertIn("No site has page change emails on.", self.get("alerts/preview/page_changes/")[1]["html"])
        alert = self.one()
        for p in (path, "alerts/preview/page_changes/"):
            html = self.get(p)[1]["html"]
            self.assertIn("is hidden from Google", html)
            self.assertIn("Preview. This email was not sent.", html)
            self.assertIn("#1D4FD8", html)
        self.assertIn("Preview. This email was not sent.", self.get(path, id=alert.pk)[1]["html"])
        PageAlert.objects.update(emailed_at=timezone.now())
        self.assertNotIn("Preview.", self.get(path, id=alert.pk)[1]["html"])
        for wrong in ("0", "x", "999999"):
            self.assertEqual(self.get(path, id=wrong)[0], 404)
        Change.objects.all().delete()
        html = self.get(path, id=alert.pk)[1]["html"]
        self.assertIn("Hidden from Google (noindex)", html)
        self.assertNotIn("not sent", html)
        PageAlert.objects.update(content={})
        html = self.get(path, id=alert.pk)[1]["html"]
        self.assertIn("no longer kept", html)
        self.assertNotIn("not sent", html)

    def test_preview_of_choices_not_saved(self):
        self.on(level="critical")
        run = self.check()
        self.change(run, "/minor/", Change.MINOR)
        self.broken(run)
        path = f"{self.path}preview/page_changes/"
        self.assertIn("no email to show yet", self.get(path)[1]["html"])
        html = self.get(path, level="all")[1]["html"]
        self.assertIn("/minor/", html)
        self.assertIn("Broken links", html)
        self.assertNotIn("Broken links", self.get(path, level="all", broken_links="0")[1]["html"])
        self.assertEqual(self.get(path, level="loud")[0], 400)
        self.assertEqual(self.get(path, broken_links="maybe")[0], 400)
        self.assertEqual(PageAlertSetting.objects.get().level, "critical")

    def test_site_that_cannot_be_read(self):
        self.check(at=timezone.now(), partial=True, note="The site was down", pages_checked=0)
        r = self.get()[1]["pages"]
        self.assertEqual(r["failed"]["why"], "The site was down")
        self.assertLess(r["last_check"], r["failed"]["at"])

    def test_all_sites_say_which_pages_are_not_checked(self):
        GscSiteDay.objects.create(site=self.site, date=T, clicks=1, impressions=1, position=1)
        row = lambda: self.get("alerts/")[1]["sites"][0]["pages"]  # noqa: E731
        self.assertIs(row()["own"], True)
        self.own.delete()
        self.put({"pages": {"enabled": True}})
        self.assertEqual((row()["own"], row()["enabled"]), (False, True))

    def test_not_tracked_yet(self):
        self.own.delete()
        r = self.get()[1]["pages"]
        self.assertEqual((r["own"], r["last_check"], r["failed"]), (False, None, None))
        r = self.put({"pages": {"enabled": True}})[1]["pages"]
        self.assertEqual((r["own"], r["setting"]["enabled"]), (False, True))
