from datetime import timedelta

from django.utils import timezone

from audit.tests.base import HOME, AuditCase
from tracker.models import GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay

BODY = "\n".join([
    "Sheds in the rain", "A dry shed keeps your tools safe. Read our guide to shed roofs before you buy.",
    "Which size", "Most gardens have room for a small shed.", "Size | Price", "Small | 200"])


class EditorCase(AuditCase):
    def setUp(self):
        super().setUp()
        self.live = self.page("/sheds", text=BODY, title="Sheds in the rain", description="All about dry sheds.",
                              headings=[["h1", "Sheds in the rain"], ["h2", "Which size"]])
        self.roofs = self.page("/roofs", text="Shed roofs\nEvery kind of roof for a garden shed in the rain.",
                               title="Shed roofs", headings=[["h1", "Shed roofs"]])
        self.day = timezone.localdate() - timedelta(days=3)
        GscSiteDay.objects.get_or_create(site=self.site, date=self.day, defaults={
            "clicks": 1, "impressions": 1, "position": 1})
        for path, query, impressions, position in (
                ("/sheds", "dry shed", 900, 4), ("/sheds", "metal shed", 500, 9), ("/sheds", "which size shed", 80, 6),
                ("/sheds", "how to anchor a shed", 60, 12), ("/roofs", "shed roofs", 400, 3),
                ("/roofs", "metal shed", 700, 5)):
            self.query(path, query, impressions, position)

    def query(self, path, query, impressions, position, clicks=10):
        for model, extra in ((GscQueryPageDay, {"page": f"{HOME}{path}"}), (GscQueryDay, {})):
            row, new = model.objects.get_or_create(site=self.site, date=self.day, query=query, **extra, defaults={
                "clicks": clicks, "impressions": impressions, "position": position})
            if not new:
                model.objects.filter(site=self.site, date=self.day, query=query, **extra).update(
                    impressions=row.impressions + impressions)
        GscPageDay.objects.get_or_create(site=self.site, date=self.day, page=f"{HOME}{path}", defaults={
            "clicks": clicks, "impressions": impressions, "position": position})
