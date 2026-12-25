from datetime import date, timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from audit import run
from audit.models import Problem
from competitors import links
from competitors.models import CheckRun, Competitor, LinkTarget, MonitoredPage, PageLink, Snapshot
from tracker.models import GscPageDay, GscSiteDay, IndexPage, IndexSetting, IndexSitemap, Site

HOME = "https://mine.com"
TITLE = "A fair title about garden sheds"
TEXT = "This is what we say about garden sheds and how to keep the rain away from them all year. "
DESCRIPTION = "Everything about garden sheds, with sizes, prices and what the rain does to them."


class AuditCase(TestCase):
    def setUp(self):
        cache.clear()
        spawn = mock.patch("tracker.connections.service.spawn")
        self.spawn = spawn.start()
        self.addCleanup(spawn.stop)
        self.site = Site.objects.create(name="Mine", domain="mine.com", gsc_property="sc-domain:mine.com")
        self.own = Competitor.objects.create(site=self.site, name="Mine", domain="mine.com", is_own_site=True)
        self.day = date(2026, 12, 20)
        GscSiteDay.objects.create(site=self.site, date=self.day, clicks=1, impressions=1, position=1)
        self.at = timezone.now() - timedelta(days=3)
        self.check()
        self.front = self.page("/", text=TEXT * 9, title="Garden sheds for every garden", h1="Sheds")

    def check(self):
        self.at += timedelta(hours=1)
        self.last = CheckRun.objects.create(competitor=self.own, started=self.at, finished=self.at, pages_checked=9,
                                            pages_found=9, source="sitemap")

    def page(self, path, text=None, title=None, description=None, h1=None, canonical=None, robots="", status=200,
             version=2, linked=True, to="", headings=None, words=None, **fields):
        url = f"{HOME}{path}"
        name = path.strip("/") or "home"
        page, _ = MonitoredPage.objects.update_or_create(competitor=self.own, url=url, defaults={
            "first_seen": self.at, "last_seen": self.at, "last_status": status, "last_redirect_to": to,
            "links_read": True})
        if status == 200:
            body = TEXT * 8 + " ".join(f"{name}{i} word" for i in range(150)) if text is None else text
            Snapshot.objects.create(
                page=page, fetched_at=self.at, version=version, content_hash=str(self.at), http_status=200,
                title=f"{TITLE}, {name}" if title is None else title,
                meta_description=f"{DESCRIPTION} {name}" if description is None else description,
                headings=headings if headings is not None else [["h1", h1 or name]], main_text=body,
                word_count=len(body.split()), canonical=url if canonical is None else canonical, robots=robots, **fields)
        if linked and path != "/":
            target, _ = LinkTarget.objects.get_or_create(competitor=self.own, url=url, defaults={
                "internal": True, "state": "ok" if status == 200 and not to else "broken", "status": status,
                "checked_at": self.at, "page": page, "pages": 1})
            PageLink.objects.get_or_create(page=self.front, target=target, defaults={"first_seen": self.at})
        return page

    def robots(self, text):
        page, _ = MonitoredPage.objects.get_or_create(competitor=self.own, url=f"{HOME}/robots.txt", defaults={
            "is_file": True, "first_seen": self.at, "last_status": 200})
        Snapshot.objects.create(page=page, fetched_at=self.at, version=2, content_hash=text[:60], http_status=200,
                                main_text=text)

    def clicks(self, path, clicks=5, impressions=100):
        GscPageDay.objects.create(site=self.site, date=self.day, page=f"{HOME}{path}", clicks=clicks,
                                  impressions=impressions, position=4)

    def sitemap(self, *paths, **fields):
        IndexSetting.objects.get_or_create(site=self.site)
        IndexSitemap.objects.update_or_create(site=self.site, url=f"{HOME}/sitemap.xml", defaults={
            "selected": True, "last_status": 200, "last_fetched": self.at, **fields})
        IndexPage.objects.filter(site=self.site).update(active=False)
        for path in paths:
            IndexPage.objects.update_or_create(site=self.site, url=f"{HOME}{path}", defaults={
                "active": True, "first_seen": self.at})

    def audit(self):
        # as the link check does
        links.tally(self.own)
        return run.audit_site(self.site)

    def open(self, kind=None):
        rows = Problem.objects.filter(site=self.site, fixed=None)
        if kind:
            return {p.url.removeprefix(HOME): p.value for p in rows.filter(kind=kind)}
        return sorted((p.kind, p.url.removeprefix(HOME)) for p in rows)
