import json
from unittest import mock

from competitors import jobs
from competitors.models import Change, CheckRun, Competitor, ExclusionRule
from competitors.tests.helpers import hold_check
from competitors.tests.test_views import Base as Data
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.tests.fake import LoginMixin
from tracker.models import BingConnection, Site


class Base(LoginMixin, Data):
    def api(self, path="", method="get", data=None, client=None, site=None):
        url = f"/api/s/{(site or self.site).domain}/competitors/{path}"
        client = client or self.client
        if method == "get":
            r = client.get(url, data or {})
        else:
            r = getattr(client, method)(url, json.dumps(data or {}), content_type="application/json")
        return r.status_code, r.json()

    def mine(self):
        self.client.logout()
        self.log_in_as("walker@example.com")
        who = User.objects.get(pk=self.client.session["_auth_user_id"])
        conn = BingConnection.objects.create(owner=who, secret="x")
        site = Site.objects.create(name="Shop", domain="shop.example.com", bing_conn=conn)
        return site


class ListTests(Base):
    def test_numbers_of_each_site(self):
        self.change("/a", kind=Change.NEW_PAGE, old=None)
        self.change("/b", days=3)
        self.change("/c", days=3, reviewed=True)
        self.change("/d", days=45)
        self.change("/e", label=Change.AUTOMATED)
        for path in ("/f", "/g", "/h"):
            self.change(path, group="same-edit")
        code, r = self.api()
        row = r["competitors"][0]
        self.assertEqual((code, r["days"], r["running"], row["pages"]), (200, 30, False, 8))
        self.assertEqual(row["month"], {"new_page": 1, "updated": 3, "removed": 0, "status_change": 0, "links": 0})
        self.assertEqual(sum(row["weeks"]), 5)
        self.assertEqual(row["last_check"]["state"], "complete")
        self.assertEqual(row["to_review"], 4)

    def test_query_count_does_not_grow(self):
        with CaptureQueriesContext(connection) as seen:
            self.api()
        for n in range(5):
            Competitor.objects.create(site=self.site, name=f"More {n}", domain=f"more{n}.com")
        with self.assertNumQueries(len(seen)):
            self.api()


class WriteTests(Base):
    def test_add(self):
        code, r = self.api("", "post", {"domain": "https://www.New.com/about", "name": "New",
                                        "sections": ["/blog/", " ", "guides"]})
        self.assertEqual(code, 201)
        c = Competitor.objects.get(pk=r["competitor"]["id"])
        self.assertEqual((c.site, c.name, c.scope, c.scope_prefixes),
                         (self.site, "New", Competitor.SCOPE_PREFIXES, ["/blog/", "/guides"]))
        self.assertFalse(r["check_started"])

    def test_add_and_check(self):
        with mock.patch.object(jobs, "spawn", return_value=True) as spawn:
            code, r = self.api("", "post", {"domain": "new.com", "check": True})
        self.assertEqual((code, r["check_started"], spawn.call_count), (201, True, 1))

    def test_a_site_that_cannot_be_read(self):
        c = Competitor.objects.create(site=self.site, name="Shut", domain="shut.com")
        for note, reason, checked, said in (
            ("No pages found", "http 403", 0, "This website blocks automatic checks"),
            ("No pages found", "http 404", 0, "No pages found"), ("Error: boom", "", 0, "The check could not finish"),
            ("Interrupted", "", 0, ""), ("Time limit reached", "", 5, ""), ("", "", 5, "")):
            with self.subTest(note=note, reason=reason):
                CheckRun.objects.create(competitor=c, started=timezone.now(), finished=timezone.now(), note=note,
                                        pages_checked=checked, failures=[{"url": "https://shut.com/", "reason": reason}])
                self.assertEqual(self.api(f"{c.pk}/")[1]["checks"][0]["problem"], said)

    def test_add_while_the_places_are_full(self):
        self.addCleanup(cache.clear)
        with mock.patch.object(jobs, "check_competitor", side_effect=jobs.Busy("full")):
            r = self.api("", "post", {"domain": "new.com", "check": True})[1]
        self.assertEqual((r["check_started"], r["competitor"]["waiting"]), (False, True))
        one = self.api(f"{r['competitor']['id']}/")[1]
        self.assertEqual((one["competitor"]["waiting"], one["running"]), (True, False))
        with mock.patch.object(jobs, "spawn", return_value=1) as spawn:
            jobs.start_waiting()
            jobs.start_waiting()
        self.assertEqual(spawn.call_count, 1)
        self.assertFalse(self.api(f"{r['competitor']['id']}/")[1]["competitor"]["waiting"])

    def test_add_refuses_bad_input(self):
        for data in ({"domain": "nonsense"}, {"domain": "rival.com"}, {"domain": "mine.com"}, {}):
            code, r = self.api("", "post", data)
            self.assertEqual((code, r["ok"]), (400, False), data)
            self.assertTrue(r["error"]["message"])
        self.assertEqual(Competitor.objects.count(), 1)

    def test_own_site_once(self):
        code, r = self.api("", "post", {"own": True})
        self.assertEqual((code, r["competitor"]["own"], r["competitor"]["domain"]), (201, True, "mine.com"))
        self.api("", "post", {"own": True})
        self.assertEqual(Competitor.objects.filter(is_own_site=True).count(), 1)

    def test_edit_keeps_what_was_not_sent(self):
        self.api(f"{self.comp.pk}/", "patch", {"sections": ["/blog/"], "max_pages": 20})
        code, r = self.api(f"{self.comp.pk}/", "patch", {"name": "Better name", "active": False})
        self.assertEqual(code, 200)
        self.assertEqual({k: r["competitor"][k] for k in ("name", "sections", "max_pages", "active")},
                         {"name": "Better name", "sections": ["/blog/"], "max_pages": 20, "active": False})
        r = self.api(f"{self.comp.pk}/", "patch", {"sections": [], "max_pages": None})[1]
        self.assertEqual((r["competitor"]["sections"], r["competitor"]["max_pages"]), ([], None))
        self.assertEqual(self.api(f"{self.comp.pk}/", "patch", {"max_pages": 0})[0], 400)

    def test_delete(self):
        self.change("/a")
        self.assertEqual(self.api(f"{self.comp.pk}/", "delete")[0], 200)
        self.assertEqual((Competitor.objects.count(), Change.objects.count()), (0, 0))

    def test_exclusions(self):
        code, r = self.api("exclusions/", "post", {"kind": "url", "value": "/tag/", "competitor": self.comp.pk})
        self.assertEqual((code, r["exclusion"]["applies_to"]), (201, "Rival"))
        self.api("exclusions/", "post", {"kind": "selector", "value": ".ad"})
        self.assertEqual(self.api("exclusions/", "post", {"kind": "selector", "value": "div[[["})[0], 400)
        self.assertEqual({x["value"] for x in self.api("exclusions/")[1]["exclusions"]}, {".ad", "/tag/"})
        self.assertEqual(len(self.api(f"{self.comp.pk}/")[1]["exclusions"]), 2)
        pk = r["exclusion"]["id"]
        self.assertEqual(self.api(f"exclusions/{pk}/", "delete")[0], 200)
        self.assertEqual(self.api(f"exclusions/{pk}/", "delete")[0], 404)
        self.assertEqual(ExclusionRule.objects.count(), 1)


class CheckTests(Base):
    def test_start_one_and_all(self):
        with mock.patch.object(jobs, "spawn", return_value=True) as spawn:
            self.assertEqual(self.api("check/", "post", {"competitor": self.comp.pk})[0], 200)
            self.assertEqual(self.api("check/", "post")[0], 409)
            cache.clear()
            self.assertEqual(self.api("check/", "post")[0], 200)
        self.assertEqual(spawn.call_count, 2)
        self.assertEqual(self.api("check/", "post", {"competitor": 999})[0], 404)

    def test_progress(self):
        hold_check(self, self.comp)
        CheckRun.objects.create(competitor=self.comp, started=timezone.now(), pages_found=40, pages_checked=9)
        r = self.api("check/")[1]
        self.assertEqual((r["running"], r["competitors"]),
                         (True, [{"id": self.comp.pk, "checked": 9, "found": 40}]))
        r = self.api(f"{self.comp.pk}/")[1]
        self.assertEqual((r["running"], r["progress"]), (True, {"checked": 9, "found": 40}))
        self.assertEqual(self.api("check/", "post")[0], 409)

    def test_read_a_check(self):
        self.change("/a")
        self.run.failures = [{"url": "https://rival.com/x", "reason": "timeout"}]
        self.run.pages_failed = 1
        self.run.save()
        code, r = self.api(f"{self.comp.pk}/checks/{self.run.pk}/")
        self.assertEqual((code, r["kinds"]["updated"], r["check"]["source"]), (200, 1, "sitemap"))
        self.assertEqual(r["failures"][0]["url"], "https://rival.com/x")
        self.assertEqual(self.api(f"{self.comp.pk}/checks/999/")[0], 404)

    def test_checks_count_pages(self):
        seen = lambda: [c["changes"] for c in self.api(f"{self.comp.pk}/")[1]["checks"]]
        self.assertEqual(seen(), [0])
        self.change("/a")
        menu = self.change("/b")
        Change.objects.filter(pk=menu.pk).update(pages=6)
        self.assertEqual(seen(), [7])


class ChangeTests(Base):
    def test_feed_and_filters(self):
        a = self.change("/a", old=("Old", "one\ntwo"), new=("New", "one\nthree\nfour"))
        self.change("/b", kind=Change.REMOVED, new=None, detail={"status": [200, 404]})
        self.change("/c", reviewed=True)
        r = self.api("changes/")[1]
        self.assertEqual((r["total"], r["any"], len(r["rows"])), (2, True, 2))
        row = next(x for x in r["rows"] if x["id"] == a.pk)
        self.assertEqual([(w["name"], w["minus"], w["plus"]) for w in row["what"]],
                         [("title", 1, 1), ("main_text", 1, 2)])
        gone = next(x for x in r["rows"] if x["kind"] == "removed")
        self.assertEqual((gone["what"][0]["before"], gone["what"][0]["after"]), (200, 404))
        for params, n in (({"type": "removed"}, 1), ({"status": "reviewed"}, 1), ({"status": "all"}, 3),
                          ({"q": "/b"}, 1), ({"q": "zzz"}, 0)):
            self.assertEqual(self.api("changes/", data=params)[1]["total"], n, params)
        self.assertTrue(self.api("changes/", data={"q": "zzz"})[1]["any"])

    def test_automated_filter_only_with_labels(self):
        self.change("/a")
        self.assertIs(self.api("changes/")[1]["automated"], False)
        self.change("/b", label=Change.AUTOMATED)
        r = self.api("changes/")[1]
        self.assertEqual((r["automated"], r["total"]), (True, 1))
        self.assertEqual(self.api("changes/", data={"triage": "all"})[1]["total"], 2)

    def test_many_changes_come_in_pages(self):
        for n in range(53):
            self.change(f"/p{n}")
        first, last = self.api("changes/")[1], self.api("changes/", data={"p": "2"})[1]
        self.assertEqual((first["total"], first["pages"], len(first["rows"]), len(last["rows"])), (53, 2, 50, 3))
        self.assertEqual(self.api("changes/", data={"p": "junk"})[1]["page"], 1)

    def test_before_and_after(self):
        same = "".join(f"line {n}\n" for n in range(12))
        c = self.change("/a", old=("Old title", same + "two"), new=("New title", same + "three"))
        code, r = self.api(f"changes/{c.pk}/")
        title = r["fields"][0]
        self.assertEqual((code, title["label"], title["rows"]),
                         (200, "Page title", [{"t": "del", "text": "Old title"}, {"t": "add", "text": "New title"}]))
        self.assertEqual((r["position"], r["total"], r["prev"], r["next"]), (1, 1, None, None))
        full = self.api(f"changes/{c.pk}/", data={"full": "main_text"})[1]
        text = next(f for f in full["fields"] if f["name"] == "main_text")
        self.assertTrue(text["full"])
        self.assertEqual([x["t"] for x in text["rows"]], ["eq"] * 12 + ["del", "add"])
        short = next(f for f in r["fields"] if f["name"] == "main_text")
        self.assertEqual((short["can_full"], short["rows"][0]), (True, {"t": "skip", "n": 9}))

    def test_mark_reviewed_moves_on(self):
        a, b = self.change("/a", days=2), self.change("/b", days=1)
        code, r = self.api(f"changes/{b.pk}/", "patch", {"reviewed": True})
        self.assertEqual((code, r["updated"], bool(r["reviewed"])), (200, 1, True))
        self.assertIn(a.pk, (r["next"], r["prev"]))
        self.api(f"changes/{b.pk}/", "patch", {"reviewed": False})
        b.refresh_from_db()
        self.assertIsNone(b.reviewed_at)
        self.assertEqual(self.api(f"changes/{b.pk}/", "patch", {"reviewed": "yes"})[0], 400)

    def test_mark_a_sitewide_edit(self):
        rows = [self.change(f"/{n}", group="same") for n in range(4)]
        r = self.api(f"changes/{rows[0].pk}/")[1]
        self.assertEqual((r["group"]["count"], r["pages"]), (4, 4))
        self.api(f"changes/{rows[0].pk}/", "patch", {"reviewed": True, "scope": "group"})
        self.assertEqual(Change.objects.filter(reviewed_at__isnull=True).count(), 0)


class AccessTests(Base):
    def paths(self):
        c, x = self.comp.pk, self.change("/a").pk
        rule = ExclusionRule.objects.create(site=self.site, kind="url", value="/x/").pk
        return [("", "get"), ("", "post"), ("check/", "get"), ("check/", "post"), ("changes/", "get"),
                (f"changes/{x}/", "get"), (f"changes/{x}/", "patch"), ("exclusions/", "get"), ("exclusions/", "post"),
                (f"exclusions/{rule}/", "delete"), (f"{c}/", "get"), (f"{c}/", "patch"),
                (f"{c}/checks/{self.run.pk}/", "get"), (f"{c}/", "delete")]

    def test_another_person_gets_404(self):
        paths = self.paths()
        shop = self.mine()
        for path, method in paths:
            self.assertEqual(self.api(path, method, {"reviewed": True})[0], 404, (path, method))
        # ids of others, through my site
        for path, method in paths:
            if any(ch.isdigit() for ch in path):
                self.assertEqual(self.api(path, method, {"reviewed": True}, site=shop)[0], 404, (path, method))
        self.assertEqual((Competitor.objects.count(), ExclusionRule.objects.count()), (1, 1))

    def test_rule_for_a_competitor_of_someone_else(self):
        shop = self.mine()
        code, _ = self.api("exclusions/", "post", {"kind": "url", "value": "/x/", "competitor": self.comp.pk}, site=shop)
        self.assertEqual((code, ExclusionRule.objects.count()), (400, 0))

    def test_signed_out(self):
        self.client.logout()
        self.assertIn(self.client.get(f"/api/s/{self.site.domain}/competitors/").status_code, (302, 401))

    def test_person_can_do_all_of_it(self):
        shop = self.mine()
        code, r = self.api("", "post", {"domain": "other.com"}, site=shop)
        self.assertEqual(code, 201)
        self.assertEqual(self.api(f"{r['competitor']['id']}/", "delete", site=shop)[0], 200)

    def test_page_opens(self):
        self.assertEqual(self.client.get(reverse("dash:competitors", args=[self.site.domain])).status_code, 200)
