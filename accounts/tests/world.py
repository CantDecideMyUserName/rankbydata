import re
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core import serializers
from django.urls import URLPattern, get_resolver

from aisearch.models import AiCountryDay, AiDeviceDay, AiDiscoverCountryDay
from audit.models import Audit, Ignored, Problem
from competitors.models import (
    Change, CheckRun, Competitor, ExclusionRule, LinkTarget, MonitoredPage, PageLink,
)
from teams.models import Invite, Member, Task, Team
from measure.models import Answer, AnswerKey, AnswerPrompt, AnswerSite, SpeedRecord, SpeedSite
from reports.models import Portal, ReportDelivery, ReportDesign, ReportHold, ReportReader, ReportSchedule
from datakeys.models import (
    DataChoice, DataJob, DataKey, DataMonth, DataResult, KeywordNumbers, LivePosition, LiveSetting,
)
from bots.models import BotCloudflare, BotDay, BotLog, BotPage
from indexnow.models import IndexNow, IndexNowPage
from moved.models import Redirect
from tracker.crypto import encrypt
from hooks.models import Channel, Delivery
from editor.models import Draft, Version
from tracker.models import (
    AiSetupRun, AlertEvent, AlertSetting, ApiKey, BingConnection, ClarityConnection, ContentGroup,
    GoogleConnection, GscCountryDay, GscPageDay, GscQueryDay, GscSiteDay, GscTypePageDay, GscTypeSiteDay, IndexPage, IndexSitemap, Keyword, KeywordGroup, McpCall,
    Note, OppAction, Portfolio, SavedFilter, ShareLink, Site, SiteMigration, SyncRun, TopicCluster,
)
from score.formula import VERSION
from score.models import SiteScore
from uptime.models import Watch, WatchDay, WatchEvent, WatchMail, WatchPerson

from tracker.notify.models import PageAlert

from .fake import LoginMixin

User = get_user_model()
SECRET = "zqsecret"
OWNER, OTHER, MINE = f"{SECRET}-owner.example", f"{SECRET}-other.example", "mine.example"
NOWHERE = "nowhere.example"
MISSING = 987654321
MAIL = "new@example.com"


def patterns(resolver=None, prefix="", defaults=None):
    for p in (resolver or get_resolver()).url_patterns:
        route = prefix + str(p.pattern)
        if isinstance(p, URLPattern):
            yield route, {**(defaults or {}), **p.default_args}
        else:
            yield from patterns(p, route, {**(defaults or {}), **p.default_kwargs})


class WorldMixin(LoginMixin):
    def new(self, model, **kwargs):
        # ids no other text contains
        self.pks = getattr(self, "pks", 700000) + 1
        return model.objects.create(pk=self.pks, **kwargs)

    def fill(self, user, domain):
        # one of each thing, with ids
        made = {"domain": domain, "twin": f"twin.{domain}", "user": user.pk}
        google = self.new(GoogleConnection, owner=user, client_email=f"bot@{domain}", secret="x")
        bing = self.new(BingConnection, owner=user, secret="x")
        site = self.new(Site, name=f"{SECRET} {domain}", domain=domain, gsc_property=f"sc-domain:{domain}",
                                   bing_site_url=f"https://{domain}/", google_conn=google, bing_conn=bing,
                                   backfill_pending=True)
        day, at = date(2026, 12, 1), datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.new(GscSiteDay, site=site, date=day, clicks=5, impressions=50, position=3)
        self.new(GscQueryDay, site=site, date=day, query=f"{SECRET} query", clicks=5, impressions=50, position=3)
        self.new(GscPageDay, site=site, date=day, page=f"https://{domain}/a", clicks=5, impressions=50, position=3)
        self.new(GscCountryDay, site=site, date=day, country="zzz", clicks=5, impressions=50, position=3)
        self.new(GscTypeSiteDay, site=site, date=day, search_type="ai", clicks=5, impressions=50)
        self.new(GscTypePageDay, site=site, date=day, search_type="ai", page=f"https://{domain}/a", clicks=5, impressions=50)
        self.new(AiCountryDay, site=site, date=day, country="zzz", clicks=5, impressions=50)
        self.new(AiDeviceDay, site=site, date=day, device="MOBILE", clicks=5, impressions=50)
        self.new(GscTypeSiteDay, site=site, date=day, search_type="ai_disc", clicks=777000001, impressions=777000001)
        self.new(GscTypePageDay, site=site, date=day, search_type="ai_disc", page=f"https://{domain}/{SECRET}", clicks=777000001,
                 impressions=777000001)
        self.new(AiDiscoverCountryDay, site=site, date=day, country="zzz", clicks=777000001, impressions=777000001)
        self.new(SyncRun, site=site, source="gsc", error=f"{SECRET} /srv/key.json", finished=at)
        kwgroup = self.new(KeywordGroup, site=site, name=f"{SECRET} group")
        sitemap = self.new(IndexSitemap, site=site, url=f"https://{domain}/s.xml", origin="custom")
        self.new(IndexPage, site=site, url=f"https://{domain}/{SECRET}", sitemap=sitemap, first_seen=at)
        self.new(ClarityConnection, site=site, owner=user, project_id=SECRET[:8], secret="x")
        rival = self.new(Competitor, site=site, name=f"{SECRET} rival", domain=f"rival.{domain}")
        page = self.new(MonitoredPage, competitor=rival, url=f"https://rival.{domain}/{SECRET}", first_seen=at)
        check = self.new(CheckRun, competitor=rival, started=at, finished=at, note=SECRET)
        change = self.new(Change, competitor=rival, page=page, check_run=check, kind="new", detected_at=at)
        rule = self.new(ExclusionRule, site=site, kind="url", value=f"/{SECRET}")
        own = self.new(Competitor, site=site, name=f"{SECRET} own", domain=domain, is_own_site=True)
        mine = self.new(MonitoredPage, competitor=own, url=f"https://{domain}/{SECRET}", first_seen=at, last_status=200)
        link = self.new(LinkTarget, competitor=own, url=f"https://gone.example/{SECRET}", state="broken", status=404,
                        state_since=at)
        self.new(PageLink, page=mine, target=link, anchor=SECRET, first_seen=at)
        self.new(Change, competitor=own, page=mine, check_run=self.new(CheckRun, competitor=own, started=at, finished=at),
                 kind="links", detected_at=at, triage_label="meaningful", triage_summary=f"{SECRET} lost 1 internal link",
                 field_stats={"inbound": [-1, 0]}, detail={"links": {"lost": 1, "gained": 0, "before": 2, "after": 1}},
                 diff={"inbound": [["-", 1, None, f"{SECRET} -> https://{domain}/{SECRET}"]]})
        audit = self.new(Audit, site=site, check_run=1, pages_read=at, finished=at, ran=["title_none"])
        self.new(Problem, site=site, kind="title_none", url=f"https://{domain}/{SECRET}", url_hash=SECRET,
                 value={"text": SECRET}, level="important", found=at, found_in=audit)
        self.new(Ignored, site=site, kind="title_short", url=f"https://{domain}/{SECRET}", url_hash=SECRET, by=user)
        draft = self.new(Draft, site=site, page=f"https://{domain}/{SECRET}", query=SECRET, title=SECRET,
                         html=f"<p>{SECRET}</p>", by=user)
        self.new(Version, site=site, draft=draft, number=1, title=SECRET, html=f"<p>{SECRET}</p>", by=user)
        self.new(IndexNow, site=site, key=f"{SECRET}key", on=True, since=at, problem=SECRET)
        self.new(IndexNowPage, site=site, url=f"https://{domain}/{SECRET}", url_hash="x", why="new", found_at=at)
        moved = self.new(Redirect, site=site, old=f"https://{domain}/a", new=f"https://{domain}/{SECRET}")
        self.new(BotCloudflare, site=site, zone="0" * 32, zone_name=domain, plan=SECRET, secret=encrypt(f"{SECRET}token"), last_error=SECRET)
        self.new(BotLog, site=site, added=at, first_at=at, last_at=at, lines=777000001, visits=777000001)
        self.new(BotDay, site=site, source="log", date=day, bot="gptbot", status=200, visits=777000001)
        self.new(BotPage, site=site, source="log", date=day, bot="gptbot", status=404, path=f"/{SECRET}", visits=777000001)
        self.new(Watch, site=site, on=True, since=at, state="down", reason=SECRET, checked=at, url=f"https://{domain}/{SECRET}", domain=domain,
                 cert_from=SECRET, domain_note=SECRET)
        self.new(SiteScore, site=site, day=day, now=77, trend="falling", reason=SECRET, starred_reason=SECRET, version=VERSION)
        self.new(WatchPerson, user=user, site=site)
        self.new(WatchDay, site=site, day=day, checks=6, answered=5)
        outage = self.new(WatchEvent, site=site, kind="down", start=at, reason=SECRET)
        self.new(WatchMail, event=outage, site=site, user=user, note=SECRET)
        self.new(AlertSetting, user=user, site=site, enabled=True)
        self.new(AlertEvent, user=user, site=site, kind="site", label=SECRET, metric="clicks", before=9, after=1,
                 window_start=day, window_end=day)
        alert = self.new(PageAlert, user=user, site=site, run=check, title=f"{SECRET} changed", created=at, rank=0,
                         content={"lead": {"text": SECRET, "href": f"/{domain}/"}})
        self.new(ShareLink, site=site, token_hash=ShareLink.hash_token(domain), prefix=SECRET[:8],
                 created_by=user)
        self.new(SpeedSite, site=site, origin=f"https://{domain}", checked=at)
        self.new(SpeedRecord, site=site, url=f"https://{domain}/{SECRET}", device="PHONE", has_data=True,
                 weeks=[{"end": "2026-12-01", "lcp": [900, 1, 0, 0]}])
        self.new(AnswerKey, user=user, company="claude", secret="x", hint=SECRET[:4])
        self.new(AnswerSite, site=site, by=user, on=True, companies={"claude": SECRET}, names=[SECRET])
        question = self.new(AnswerPrompt, site=site, text=f"{SECRET} question?")
        answer = self.new(Answer, site=site, prompt=question, company="claude", text=f"{SECRET} answer", at=at,
                          named=True, tone="good", tone_text=f"{SECRET} is good",
                          sources=[{"url": f"https://rival.{domain}/{SECRET}", "title": SECRET, "own": False}])
        holder = None if user.is_superuser else user
        for place in (None, site):
            self.new(ReportDesign, owner=holder, site=place, enabled=True, name=f"{SECRET} studio", footer=SECRET,
                     logo=SECRET.encode(), logo_w=9, logo_h=9)
        twin = self.new(Site, name=f"{SECRET} twin", domain=made["twin"], google_conn=google)
        folder = self.new(Portfolio, owner=user, name=f"{SECRET} folder", shared=True)
        folder.sites.set([site, twin])
        tool = {"user": user, "tool": "dataforseo"}
        self.new(DataKey, **tool, secret=encrypt(f'{{"login": "{SECRET}", "password": "{SECRET}-word"}}'), hint=SECRET[:4], added=at,
                 last_error=SECRET)
        self.new(DataChoice, **tool, job="volume")
        self.new(DataMonth, **tool, month="2026-12", used=777000001)
        data_job = self.new(DataJob, **tool, site=site, job="volume", ask={"keywords": [SECRET]}, ask_hash="x", state="done", error=SECRET,
                            month="2026-12", created=at, beat=at, finished=at)
        self.new(DataResult, **tool, site=site, job="ideas", ask={"keyword": SECRET, "kind": "ideas", "country": "US", "language": "en"},
                 ask_hash="x", data={"total": 1, "rows": [{"keyword": SECRET}]}, got=at)
        self.new(KeywordNumbers, **tool, site=site, text=f"{SECRET} word", country="US", language="en", volume=4321, got=at)
        live = self.new(LivePosition, **tool, site=site, text=f"{SECRET} word", country="US", language="en", device="desktop", day=day,
                        depth=10, position=3, url=f"https://{domain}/{SECRET}", got=at,
                        results=[{"position": 3, "domain": domain, "url": f"https://{domain}/{SECRET}", "title": SECRET}])
        self.new(LiveSetting, site=site, by=user, country="US", language="en", every="weekly", error=SECRET)
        key = self.new(ApiKey, user=user, name=f"{SECRET} key", prefix=SECRET[:8], key_hash=ApiKey.hash_key(domain))
        self.new(McpCall, key=key, user=user, tool=f"{SECRET}_tool", status="done")
        team = self.new(Team, owner=user, name=f"{SECRET} team")
        helper = User.objects.create_user(f"{SECRET}-helper-{domain}", f"helper@{domain}")
        member = self.new(Member, team=team, user=helper, role="viewer", all_sites=True)
        invite = self.new(Invite, team=team, email=f"{SECRET}@{domain}", role="viewer", all_sites=True, invited_by=user,
                          token_hash=Invite.hash_token(domain), expires=datetime.now(timezone.utc) + timedelta(days=1))
        portal = self.new(Portal, created_by=user, name=f"{SECRET} portal", prefix=SECRET[:8],
                          token_hash=ShareLink.hash_token(f"portal {domain}"))
        portal.sites.set([site, twin])
        reader = self.new(ReportReader, site=site, email=f"{SECRET}@client.{domain}")
        report = self.new(ReportSchedule, site=site, created_by=user, message=SECRET, since=at, on=False)
        report.readers.set([reader])
        self.new(ReportHold, schedule=report, period=day, start=day, end=day, note=SECRET)
        self.new(ReportDelivery, schedule=report, reader=reader, period=day, start=day, end=day, note=SECRET)
        channel = self.new(Channel, user=user, kind="slack", name=f"{SECRET} channel", secret="x", hint=SECRET,
                           alerts=["drops"], limited=True)
        channel.sites.set([site])
        self.new(Delivery, channel=channel, alert="drops", title=f"{SECRET} title", state="sent")
        made.update({name: row.pk for name, row in {
            "portal": portal, "report": report,
            "channel": channel,
            "team": team, "member": member, "invite": invite,
            "task": self.new(Task, site=site, title=f"{SECRET} task", note=f"{SECRET} to do", made_by=user, person=user),
            "site": site, "google": google, "bing": bing, "kwgroup": kwgroup, "sitemap": sitemap, "rival": rival,
            "check": check, "change": change, "rule": rule, "link": link, "portfolio": folder, "key": key,
            "question": question, "answer": answer,
            "alert": alert, "redirect": moved,
            "draft": draft,
            "keyword": self.new(Keyword, site=site, text=f"{SECRET} word", group=kwgroup),
            "note": self.new(Note, site=site, author=user, date=day, title=f"{SECRET} note"),
            "cluster": self.new(TopicCluster, site=site, name=f"{SECRET} cluster", rules=[]),
            "group": self.new(ContentGroup, site=site, name=f"{SECRET} pages", rules=[]),
            "item": self.new(OppAction, site=site, kind="striking", key=f"{SECRET} key", status="todo"),
            "run": self.new(AiSetupRun, site=site, user=user), "data_job": data_job, "live": live,
            "filter": self.new(SavedFilter, user=user, name=f"{SECRET} filter", params="f=query:contains:a"),
            "migration": self.new(SiteMigration, owner=user, name=f"{SECRET} move", from_site=site, to_site=twin,
                                  shared=True)}.items()})
        return made

    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_user(f"{SECRET}-boss", f"boss@{OWNER}", is_superuser=True, is_staff=True,
                                              pk=600001)
        self.other = User.objects.create_user(f"{SECRET}-guest", f"guest@{OTHER}", pk=600002)
        self.theirs = [self.fill(self.owner, OWNER), self.fill(self.other, OTHER)]
        self.log_in_as(MAIL)
        self.me = User.objects.get(username=MAIL)
        # no network, no jobs
        for name in ("socket.getaddrinfo", "subprocess.Popen"):
            patch = mock.patch(name, side_effect=OSError)
            patch.start()
            self.addCleanup(patch.stop)

    def own_site(self):
        self.my_bing = BingConnection.objects.create(owner=self.me, secret="x")
        return Site.objects.create(name="Mine", domain=MINE, bing_conn=self.my_bing, bing_site_url=f"https://{MINE}/")

    def rows(self):
        return {(m._meta.label, o.pk): serializers.serialize("json", [o])
                for app in ("tracker", "notify", "competitors", "aisearch", "audit", "editor", "datakeys", "reports", "measure", "hooks", "teams",
                            "indexnow", "bots", "uptime", "score", "moved")
                 for m in apps.get_app_config(app).get_models()
                for o in m._base_manager.all()}

    def assertUntouched(self, before):
        after = self.rows()
        self.assertEqual({k: after.get(k) for k in before}, before)

    def plain(self, text, *mine):
        # what we asked for is not news
        for value in sorted(map(str, mine), key=len, reverse=True):
            text = text.replace(value, "ASKED")
        # random on every page
        return re.sub(r"\b[A-Za-z0-9]{64}\b", "CSRF", text)
