import calendar
from collections import defaultdict
from datetime import timedelta

from django.core import signing
from django.utils import timezone

from accounts import ratelimit
from tracker.connections import service
from tracker.models import BingConnection
from tracker.sources import bing, creds

from ..questions import is_question
from .base import Answer, Field, Terms, Tool, ToolError, Unit

OWN = "own_"
SALT = "datakeys.bing"
# learn.microsoft.com, ApiErrorCode. 17, 18: not listed there
CODES = {1: "down", 2: "down", 3: "key_refused", 4: "too_many", 5: "too_many", 6: "account", 10: "key_refused",
         13: "refused", 14: "refused", 15: "down", 17: "too_many", 18: "key_refused"}
WEEKS, MONTH, A_DAY = timedelta(days=28), timedelta(days=30), 86400
OLD = timedelta(days=62)
LINK_PAGES = 100
LINK_CALLS = 200


# stands for a user's Bing connection
def reference(user_id):
    return OWN + signing.Signer(salt=SALT).sign(str(user_id))


def is_reference(values):
    return str(values.get("key", "")).startswith(OWN)


def _months(weeks):
    by = defaultdict(list)
    for day, n in weeks:
        by[day.year, day.month].append(n)
    # half a month says nothing
    return [{"month": f"{y}-{m:02}", "volume": round(sum(v) / (7 * len(v)) * calendar.monthrange(y, m)[1])}
            for (y, m), v in sorted(by.items()) if len(v) >= 4]


class Bing(Tool):
    slug = "bing"
    name = "Bing searches"
    website = "https://www.bing.com/webmasters"
    help_url = "https://learn.microsoft.com/en-us/bingwebmaster/getting-access"
    base = bing.BASE.rstrip("/")
    brings = "How often people search a keyword on Bing, related keywords, and links to your own site."
    plan = "Free with a Bing Webmaster Tools account. It comes on by itself when you connect Bing."
    fields = (Field("key", "Bing Webmaster Tools API key"),)
    unit = Unit("count", "question", "questions")
    limit = 5000
    parts = ("summary", "links")
    most = {"ideas": 500, "backlinks": 1000}
    # Microsoft names no limits
    gap = 1
    day = 2000
    free = ("volume", "ideas", "backlinks")
    # Google numbers come first
    last_choice = ("volume", "ideas", "backlinks")
    engine = "Bing"
    days = {"volume": WEEKS.days, "ideas": MONTH.days}
    notes = {"volume": "Searches on Bing in the last 4 weeks, not Google. Bing has fewer searches, so use it to compare keywords.",
             "ideas": "Searches on Bing in the last 30 days, not Google.",
             "backlinks": "The links Bing knows. It does not say which are followed."}
    # keep the Bing name beside
    terms = Terms(source="https://www.microsoft.com/en-us/servicesagreement", read="2026-12-25", keep_days=90,
                  drop_with_key=True, note="Your own numbers from Bing. Kept for 90 days and not shown on shared links.")

    def __init__(self, values):
        super().__init__(values)
        self._token = None
        self._counted = {}
        self.linked = is_reference(values)

    @classmethod
    def cost(cls, job, ask):
        return 0

    def fail(self, code, charged=0):
        text = "Bing did not accept your connection. Connect Bing again under Connections."
        return ToolError(code, "Bing", text=text if self.linked and code == "key_refused" else "", charged=charged)

    def used_today(self):
        return ratelimit.used("bing-day", self.values["key"], A_DAY)

    def _connection(self):
        try:
            owner = signing.Signer(salt=SALT).unsign(self.values["key"].removeprefix(OWN))
        except signing.BadSignature:
            raise self.fail("key_refused") from None
        found = BingConnection.objects.filter(owner_id=owner).exclude(secret="").first()
        if found is None:
            raise ToolError("key_refused", text="Bing is not connected any more. Connect it again under Connections.")
        return found.pk

    def _login(self, fresh):
        if not self.linked:
            return None, self.values["key"]
        with creds.use_connections(bing=self._connection()):
            if fresh:
                creds.forget_current_bing()
            try:
                return creds.bing_login()
            except creds.BingReconnectNeeded:
                raise ToolError("key_refused", text=creds.BING_RECONNECT) from None
            except RuntimeError as e:
                raise self.fail("down" if str(e).startswith("Could not reach") else "key_refused") from None

    def headers(self):
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    def explain(self, reply):
        code = reply.data.get("ErrorCode") if isinstance(reply.data, dict) else None
        return CODES.get(code, "refused") if code else None

    def _get(self, method, **params):
        for fresh in (False, True):
            self._token, key = self._login(fresh)
            self.base = bing.address(self._token).rstrip("/")
            if ratelimit.too_many("bing-day", self.values["key"], self.day, A_DAY):
                raise ToolError("limit", text=f"Rank by Data asks Bing at most {self.day:,} questions a day for you. "
                                              "Go on tomorrow, the answers so far are saved.")
            try:
                return self.call("GET", f"/{method}", params={**({"apikey": key} if key else {}), **params}).data["d"]
            except ToolError as e:
                # a sign-in ends after an hour
                if fresh or not self._token or e.code != "key_refused":
                    raise

    def check(self):
        self._get("GetUserSites")

    def _place(self, ask):
        said = ask.language.split("-")[0]
        # Norwegian has its own tag
        return {"country": ask.country.lower(), "language": f"{'nb' if said == 'no' else said}-{ask.country}"}

    def volume(self, ask):
        word, today = ask.keywords[0], timezone.now().date()
        weeks = sorted((bing.to_date(w["Date"]), w["Impressions"]) for w in self._get("GetKeywordStats", q=word, **self._place(ask)) or [])
        if not weeks:
            return Answer([], 0)
        last = weeks[-1][0]
        now = [n for day, n in weeks if day > last - WEEKS]
        return Answer([{"keyword": word, "volume": sum(now) if len(now) == 4 and last > today - OLD else None,
                        "history": _months(weeks)}], 0)

    def ideas(self, ask):
        today = timezone.now().date()
        found = self._get("GetRelatedKeywords", q=ask.keyword, **self._place(ask), startDate=(today - MONTH).isoformat(),
                          endDate=(today - timedelta(days=1)).isoformat()) or []
        rows = [{"keyword": r["Query"], "volume": r["Impressions"]} for r in found
                if r["Query"] and (ask.kind != "questions" or is_question(r["Query"], ask.language))]
        rows.sort(key=lambda r: -r["volume"])
        return Answer({"total": len(rows), "rows": rows[:ask.limit]}, 0)

    def _site(self, domain):
        mine = service.by_host([s["Url"] for s in self._get("GetUserSites") or [] if s.get("IsVerified")])
        if service.host(domain) not in mine:
            raise ToolError("refused", text=f"Bing has no verified site {domain} on this account. Verify it in Bing Webmaster Tools.")
        return mine[service.host(domain)]

    def _count(self, domain):
        if domain not in self._counted:
            site, pages, total, at = self._site(domain), [], 1, 0
            while at < min(total, LINK_PAGES):
                got = self._get("GetLinkCounts", siteUrl=site, page=at)
                pages, total, at = pages + (got["Links"] or []), got["TotalPages"] or 0, at + 1
            self._counted[domain] = site, pages, sum(p["Count"] for p in pages) if total <= LINK_PAGES else None
        return self._counted[domain]

    def backlinks(self, ask):
        site, pages, links = self._count(ask.domain)
        if ask.part == "summary":
            return Answer({"totals": {"links": links, "pages": len(pages) if links is not None else None}}, 0)
        return Answer({"total": links, "links": self._links(site, pages, ask.limit)}, 0)

    # one step per page, then deeper
    def _links(self, site, pages, limit):
        queue, out, calls = [(p["Url"], 0) for p in sorted(pages, key=lambda p: -p["Count"])], [], 0
        while queue and len(out) < limit and calls < LINK_CALLS:
            (url, at), calls = queue.pop(0), calls + 1
            got = self._get("GetUrlLinks", siteUrl=site, link=url, page=at)
            out += [{"from": r["Url"], "to": url, "anchor": r["AnchorText"]} for r in got["Details"] or []]
            if at + 1 < (got["TotalPages"] or 0):
                queue.append((url, at + 1))
        return out[:limit]
