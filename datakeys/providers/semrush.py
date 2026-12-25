from .base import Answer, Field, Terms, Tool, Unit

SITE = "/domain-analytics/v1"
WORDS = "/keywords/v1"
LINKS = "/backlinks/v1"
FEATURES = {
    "AI_OVERVIEW": "ai_overview", "FEATURED_SNIPPET": "featured_snippet", "PEOPLE_ALSO_ASK": "people_also_ask",
    "LOCAL_PACK": "local_pack", "ADDRESS_PACK": "local_pack", "IMAGE_PACK": "images", "IMAGE": "images",
    "FEATURED_IMAGES": "images", "VIDEO": "video", "FEATURED_VIDEO": "video", "VIDEO_CAROUSEL": "video", "SHORT_VIDEOS": "video",
    "SHOPPING_ADS": "shopping", "POPULAR_PRODUCTS": "shopping", "RELATED_PRODUCTS": "shopping", "POPULAR_STORES": "shopping",
    "ADS_TOP": "ads", "ADS_MIDDLE": "ads", "ADS_BOTTOM": "ads", "KNOWLEDGE_PANEL": "knowledge_panel",
    "TOP_STORIES": "top_stories", "NEWS": "top_stories", "DISCUSSIONS_AND_FORUMS": "discussions",
    "QUESTIONS_AND_ANSWERS": "discussions", "SITELINKS": "sitelinks", "REVIEWS": "reviews", "JOBS_SEARCH": "jobs",
    "EVENTS": "events", "RECIPES": "recipes", "HOTELS_PACK": "hotels", "FLIGHTS": "flights", "INSTANT_ANSWER": "answer_box",
    "TWEET": "social", "TWITTER_CAROUSEL": "social", "APPLICATION": "apps", "APPLICATION_LIST": "apps",
    "RELATED_SEARCHES": "related_searches", "PEOPLE_ALSO_SEARCH": "related_searches",
}
SCORE = "Authority Score"
MONTHS = 12


def features(names):
    return [FEATURES.get(n) for n in names or []]


def dollars(row):
    cost = row.get("cpc")
    if isinstance(cost, dict):
        return cost.get("value") if cost.get("currency", "USD") == "USD" else None
    # keyword reports use cents
    return None if cost is None else cost / 100


def share(value):
    return None if value is None else value / 100


class Semrush(Tool):
    slug = "semrush"
    name = "Semrush"
    website = "https://www.semrush.com/"
    help_url = "https://www.semrush.com/accounts/api-keys/active"
    base = "https://api.semrush.com"
    brings = "Search volume, keyword ideas, competitor keywords, backlinks and Authority Score."
    plan = "Needs API units: SEO Business with units bought on top, the SEO API plan, or Semrush One Advanced."
    fields = (Field("key", "API key", hint="Use a key for API version 4"),)
    unit = Unit("count", "unit", "units")
    limit = 20000
    most = {"ideas": 1000, "site_keywords": 1000, "compare": 1000, "backlinks": 1000}
    parts = ("summary", "trend", "domains", "links", "new", "lost", "anchors")
    together = 5
    gap = 0.12
    last_choice = ("positions",)
    notes = {"positions": "This is the page Semrush saved for the month. It is some days or weeks old.",
             "volume": "Semrush answers one keyword at a time, so a long list takes a while."}
    terms = Terms(source="https://www.semrush.com/company/legal/terms-of-service/", read="2026-12-24", keep_days=30,
                  drop_with_key=True,
                  note="Results may be kept for one month at most. They are for the account's own people, so not on shared "
                       "links, and may not be given to an AI agent.")

    @classmethod
    def cost(cls, job, ask):
        if job == "volume":
            return 20 * len(ask.keywords)
        if job == "authority":
            return 45
        if job == "backlinks":
            return {"summary": 45, "trend": 40 * MONTHS, "domains": 40 * ask.limit, "anchors": 40 * ask.limit}.get(
                ask.part, 45 * ask.limit)
        return {"positions": 10 * ask.depth, "ideas": 40 * ask.limit, "site_keywords": 10 * ask.limit}.get(job, 20 * ask.limit)

    def headers(self):
        return {"Authorization": f"Apikey {self.values['key']}"}

    def explain(self, reply):
        said = str(reply.data).lower() if reply.status in (400, 402, 403) else ""
        return "no_credit" if "unit" in said and any(w in said for w in ("balance", "limit", "enough", "zero")) else None

    # the one report without a price
    def check(self):
        self.call("GET", f"/apis/v4{SITE}/meta/countries", params={"device_type": "DESKTOP"})

    def _get(self, path, **params):
        return self.call("GET", f"/apis/v4{path}", params=params, timeout=120).data

    def _about(self, path, ask, **params):
        return self._get(path, url=ask.domain, scope="ROOT_DOMAIN", **params)["data"]

    @staticmethod
    def _market(ask):
        # keyword reports call it UK
        return "UK" if ask.country == "GB" else ask.country

    @staticmethod
    def _word(row):
        return {"volume": row.get("volume", row.get("search_volume")), "difficulty": row.get("keyword_difficulty"),
                "cpc": dollars(row), "intent": [i.lower() for i in row.get("intents") or []],
                "competition": share(row.get("competition_density", row.get("competitive_density"))),
                "features": features(row.get("keyword_serp_features") or row.get("serp_features"))}

    def volume(self, ask):
        word = ask.keywords[0]
        row = self._get(f"{WORDS}/metrics", keyword=word, country=self._market(ask))["data"]
        return Answer([{**self._word(row), "keyword": word, "trend": row.get("trends") or []}] if row else [])

    def ideas(self, ask):
        only = {"is_question": "true"} if ask.kind == "questions" else {}
        rows = self._get(f"{WORDS}/ideas/broad-match", keyword=ask.keyword, country=self._market(ask), limit=ask.limit,
                         order_by="search_volume", direction="DESC", **only)["data"]
        return Answer({"rows": [{**self._word(r["metrics"]), "keyword": r["keyword"]} for r in rows]}, 40 * len(rows))

    def positions(self, ask):
        word = ask.keywords[0]
        got = self._get(f"{SITE}/keywords/organic-search/serp-results/monthly", keyword=word, country=ask.country,
                        device_type="MOBILE" if ask.device == "mobile" else "DESKTOP", position_type="ORGANIC", limit=ask.depth)
        rows, month = got["data"], got["meta"].get("month")
        return Answer([{
            "keyword": word, "live": False, "checked": f"{month}-01" if month else "",
            "features": features(f for r in rows for f in r.get("keyword_serp_features") or []),
            "results": [{"position": r["position"], "domain": r.get("domain"), "url": r["url"]} for r in rows]}], 10 * len(rows))

    def site_keywords(self, ask):
        rows = self._about(f"{SITE}/organic-search/keywords/monthly", ask, country=ask.country, device_type="DESKTOP",
                           position_type="ORGANIC", order_by="traffic", direction="DESC", limit=ask.limit)
        return Answer({"rows": [{**self._word(r), "keyword": r["keyword"], "position": r["position"], "url": r.get("url"),
                                 "before": r.get("position_previous"), "traffic": r.get("traffic")} for r in rows]}, 10 * len(rows))

    def compare(self, ask):
        rows = self._get(f"{SITE}/keywords/gap/monthly", channel="ORGANIC", target_url=ask.domain, target_scope="ROOT_DOMAIN",
                         competitor_url=ask.rival, competitor_scope="ROOT_DOMAIN", country=ask.country, device_type="DESKTOP",
                         intersection_type="MISSING", order_by="volume", direction="DESC", limit=ask.limit)["data"]
        out = []
        for r in rows:
            us, them = r.get("target") or {}, r.get("competitor") or {}
            out.append({**self._word(r), "keyword": r["keyword"], "position": them.get("position"), "url": them.get("url"),
                        "ours": us.get("position"), "our_url": us.get("url")})
        return Answer({"rows": out}, 20 * len(rows))

    def authority(self, ask):
        got = self._about(f"{LINKS}/overview", ask)
        return Answer({"score": got["score"], "max": 100, "name": SCORE})

    def backlinks(self, ask):
        if ask.part == "summary":
            got = self._about(f"{LINKS}/overview", ask)
            return Answer({"totals": {
                "links": got["backlinks_count"], "domains": got["domains_count"], "follow": got.get("follows_count"),
                "nofollow": got.get("nofollows_count"), "new": got.get("new_count"), "lost": got.get("lost_count"),
                "pages": got.get("urls_count"), "score": got.get("score"), "score_max": 100, "score_name": SCORE}})
        if ask.part == "trend":
            rows = self._about(f"{LINKS}/summary", ask, limit=MONTHS)
            return Answer({"trend": [{"date": r["month_date"], "links": r["backlinks_count"], "domains": r["domains_count"]}
                                     for r in sorted(rows, key=lambda r: r["month_date"])]}, 40 * len(rows))
        if ask.part == "domains":
            rows = self._about(f"{LINKS}/ref-domains", ask, limit=ask.limit, order_by="domain_score", direction="DESC")
            return Answer({"domains": [{
                "domain": r["domain"], "score": r["domain_score"], "links": r["backlinks_count"],
                "first_seen": r.get("first_seen_at"), "last_seen": r.get("last_seen_at"), "new": r.get("is_new"),
                "lost": r.get("is_lost")} for r in rows]}, 40 * len(rows))
        if ask.part == "anchors":
            rows = self._about(f"{LINKS}/anchors", ask, limit=ask.limit, order_by="domains_count", direction="DESC")
            return Answer({"anchors": [{"anchor": r["anchor"], "links": r["backlinks_count"], "domains": r["domains_count"]}
                                       for r in rows]}, 40 * len(rows))
        sort = {"new": ("first_seen_at", "is_new = true"), "lost": ("last_seen_at", "is_lost = true")}.get(
            ask.part, ("domain_score", "is_lost = false"))
        rows = self._about(f"{LINKS}/links", ask, limit=ask.limit, order_by=sort[0], direction="DESC", filter=sort[1])
        return Answer({"links": [{
            "from": r["source_url"], "to": r["target_url"], "title": r.get("source_title"),
            "anchor": r.get("anchor") or r.get("image_alt"), "image": r.get("is_image"),
            "follow": None if r.get("is_nofollow") is None else not r["is_nofollow"], "score": r.get("domain_score"),
            "first_seen": r.get("first_seen_at"), "last_seen": r.get("last_seen_at"), "new": r.get("is_new"),
            "lost": r.get("is_lost"), "redirect": r.get("redirect_url")} for r in rows]}, 45 * len(rows))
