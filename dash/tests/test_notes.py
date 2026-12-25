from datetime import date
from pathlib import Path

from django.urls import reverse

from accounts.tests.fake import LoginMixin
from tracker.analytics import impact, tracking
from tracker.models import Ga4SiteDay, Note
from tracker.tests.test_tracking import Base as Data


class NotesTests(LoginMixin, Data):
    def ga4(self, revenue):
        Ga4SiteDay.objects.create(site=self.site, date=date(2026, 11, 13), sessions=9, engaged=4, key_events=0, users=8, views=12,
                                  revenue=revenue)

    def analytics_metrics(self):
        meta = self.api("tracking_meta").json()
        return next(s["metrics"] for s in meta["sources"] if s["id"] == "ga4")

    def test_a_note_newer_than_the_data_has_no_before_numbers(self):
        self.gsc_days(date(2026, 6, 1), date(2026, 11, 13))
        t = tracking.seo_test(self.site, tracking.Scope("site"), date(2026, 12, 20), None, 28)
        self.assertEqual((t["state"], t["before_totals"]), ("waiting", None))
        # half filled window still counts
        t = tracking.seo_test(self.site, tracking.Scope("site"), date(2026, 11, 20), None, 28)
        self.assertEqual((t["state"], t["before_totals"]["clicks"]), ("waiting", 210))

    def test_revenue_only_when_the_site_has_some(self):
        self.ga4(0)
        self.assertNotIn("revenue", self.analytics_metrics())
        Ga4SiteDay.objects.update(revenue=5)
        self.assertIn("revenue", self.analytics_metrics())

    def test_the_page_has_both_views(self):
        page = reverse("dash:notes", args=[self.site.domain])
        for query in ("", "?view=results", "?impact=change:1", "?impact=note:1"):
            r = self.client.get(page + query)
            self.assertContains(r, f'<a href="{page}?view=results">Results by month</a>', html=True)
            self.assertContains(r, 'id="rm" hidden')

    def test_the_list_shows_the_days_the_server_counts(self):
        code = Path("dash/static/dash/pages/notes.js").read_text()
        self.assertIn("num(r.wait_days)", code)
        self.assertNotIn("28 - ", code)

    def test_every_result_has_its_words(self):
        code = Path("dash/static/dash/pages/notes.js").read_text()
        for label in impact.RANK:
            self.assertRegex(code, rf'{label}: "\w')
        self.assertIn('not_sure: "Not sure"', code)

    def test_another_person_gets_404(self):
        note = Note.objects.create(site=self.site, author=self.user, title="Ours", date=date(2026, 11, 1))
        self.client.logout()
        self.log_in_as("other@example.com")
        self.assertEqual(self.api("tracking_timeline").status_code, 404)
        self.assertEqual(self.api("note_test", note.pk).status_code, 404)
        self.assertEqual(self.api("tracking_results").status_code, 404)
        self.assertEqual(self.client.get(reverse("dash:notes", args=[self.site.domain])).status_code, 404)
        self.assertEqual(self.send("patch", "note", {"title": "Mine"}, note.pk).status_code, 404)
        self.assertEqual(self.send("delete", "note", {}, note.pk).status_code, 404)
        self.assertEqual(Note.objects.get().title, "Ours")
