import json
from datetime import date, timedelta

from .base import Answer, Ask, Field, Terms, Tool, ToolError, Unit

FEATURES = {
    "ai_overview": "ai_overview", "ai_overview_sitelink": "ai_overview", "snippet": "featured_snippet",
    "question": "people_also_ask", "local_pack": "local_pack", "image": "images", "image_th": "images", "video": "video",
    "video_th": "video", "shopping": "shopping", "organic_shopping": "shopping", "paid_top": "ads", "paid_bottom": "ads",
    "paid_right": "ads", "paid_sitelink": "ads", "knowledge_card": "knowledge_panel", "knowledge_panel": "knowledge_panel",
    "news": "top_stories", "discussion": "discussions", "sitelink": "sitelinks", "tweet": "social",
}
INTENTS = ("informational", "navigational", "commercial", "transactional")
WORDS = ("keyword", "volume", "difficulty", "cpc", "serp_features", *(f"intents.{i}" for i in INTENTS))
RANKED = ("keyword", "best_position", "best_position_prev", "best_position_url", "volume", "keyword_difficulty", "cpc",
          "sum_traffic", "serp_features")
GAP = ("keyword", "volume", "cpc", "keyword_difficulty", "serp_features", "target.position", "target.url",
       "competitor_1.position", "competitor_1.url", "competitor_1.traffic")
SEEN = ("position", "url", "title", "type", "update_date")
LINK = ("url_from", "url_to", "title", "anchor", "is_image", "is_dofollow", "is_new", "is_lost", "domain_rating_source",
        "first_seen_link", "last_seen")
BROKEN = ("url_from", "url_to", "title", "anchor", "is_image", "is_dofollow", "domain_rating_source", "first_seen_link",
          "last_seen", "http_code_target")
DOMAIN = ("domain", "domain_rating", "links_to_target", "dofollow_links", "first_seen", "last_seen")
ANCHOR = ("anchor", "links_to_target", "refdomains")
# units per row, the rest cost 1
DEAR = {"volume": 10, "difficulty": 10, "keyword_difficulty": 10, "sum_traffic": 10, "competitor_1.traffic": 10,
        "refdomains": 5}
LEAST = 50
RECENT = 90
SCORE = "Domain Rating by Ahrefs"


def units(fields, rows):
    return max(LEAST, rows * sum(DEAR.get(f, 1) for f in fields))


def dollars(cents):
    return None if cents is None else cents / 100


class Ahrefs(Tool):
    slug = "ahrefs"
    name = "Ahrefs"
    website = "https://ahrefs.com/"
    help_url = "https://app.ahrefs.com/account/api-keys"
    base = "https://api.ahrefs.com"
    brings = "Backlinks, Domain Rating, search volume, keyword ideas and competitor keywords."
    plan = "Lite and higher. The competitor gap needs Enterprise. Domain Rating works with any key."
    fields = (Field("key", "API key", hint="An owner or admin of the Ahrefs workspace can make one"),)
    unit = Unit("count", "unit", "units")
    limit = 20000
    batch = {"volume": 100}
    most = {"backlinks": 1000}
    parts = ("summary", "trend", "domains", "links", "new", "lost", "broken", "anchors")
    # 60 requests a minute
    gap = 1
    free = ("authority",)
    last_choice = ("positions",)
    notes = {"positions": "This is the last result page Ahrefs saved for the country. It can be some days old and has no phone results.",
             "compare": "Ahrefs gives this to Enterprise plans only."}
    terms = Terms(source="https://docs.ahrefs.com/ahrefs-connect/docs/terms-of-service.md", read="2026-12-24", keep_days=30,
                  drop_with_key=True,
                  note="Data is for the account it came from, is kept only as long as needed and goes when the key is removed. "
                       "Domain Rating is always named Domain Rating by Ahrefs, with a link to ahrefs.com.")

    @classmethod
    def cost(cls, job, ask):
        if job in ("balance", "authority"):
            return 0
        if job == "positions":
            # page features come as rows
            return units(SEEN, ask.depth + 15)
        if job == "volume":
            return units(WORDS, len(ask.keywords))
        if job == "backlinks":
            return {"summary": LEAST, "trend": units(("date", "refdomains"), 14), "domains": units(DOMAIN, ask.limit),
                    "broken": units(BROKEN, ask.limit), "anchors": units(ANCHOR, ask.limit)}.get(ask.part, units(LINK, ask.limit))
        return units({"ideas": WORDS, "site_keywords": RANKED, "compare": GAP}[job], ask.limit)

    def headers(self):
        return {"Authorization": f"Bearer {self.values['key']}"}

    def explain(self, reply):
        said = str((reply.data or {}).get("error", "")).lower() if isinstance(reply.data, dict) else ""
        if reply.status == 403 and "limit" in said and "unit" in said:
            return "no_credit"
        return None

    def check(self):
        try:
            return super().check()
        except ToolError as e:
            if e.code != "not_in_plan":
                raise
        # free accounts have only this
        self.authority(Ask(domain="ahrefs.com"))
        return None

    def _get(self, path, **params):
        reply = self.call("GET", f"/v3/{path}", params=params, timeout=120)
        spent = next((v for k, v in reply.headers.items() if k.lower() == "x-api-units-cost-total-actual"), None)
        return reply.data, int(spent) if spent and spent.isdecimal() else None

    def balance(self, ask):
        got, _ = self._get("subscription-info/limits-and-usage")
        got, left = got["limits_and_usage"], []
        for who in ("api_key", "workspace"):
            total, used = got.get(f"units_limit_{who}"), got.get(f"units_usage_{who}")
            if total is not None:
                left.append((max(0, total - (used or 0)), total))
        left, total = min(left) if left else (None, None)
        return Answer({"left": left, "total": total, "resets": got.get("usage_reset_date")})

    def authority(self, ask):
        got, _ = self._get("public/domain-rating-free", target=ask.domain)
        return Answer({"score": got["domain_rating"]["domain_rating"], "max": 100, "name": SCORE, "link": self.website}, 0)

    def positions(self, ask):
        word = ask.keywords[0]
        got, spent = self._get("serp-overview/serp-overview", select=",".join(SEEN), keyword=word, country=ask.country.lower(),
                               top_positions=ask.depth)
        rows = got["positions"]
        kinds = [k for r in rows for k in r.get("type") or []]
        return Answer([{
            "keyword": word, "live": False, "checked": max((r.get("update_date") or "" for r in rows), default=""),
            "features": [FEATURES.get(k) for k in kinds],
            "results": [{"position": r["position"], "domain": r["url"], "url": r["url"], "title": r.get("title")}
                        for r in rows if "organic" in (r.get("type") or []) and r.get("url")]}], spent)

    @staticmethod
    def _word(row):
        # intents can come nested or flat
        wants = row.get("intents") or {}
        hard = row["difficulty"] if "difficulty" in row else row.get("keyword_difficulty")
        return {"keyword": row["keyword"], "volume": row.get("volume"), "difficulty": hard, "cpc": dollars(row.get("cpc")),
                "intent": [i for i in INTENTS if wants.get(i) or row.get(f"intents.{i}")],
                "features": [FEATURES.get(f) for f in row.get("serp_features") or []]}

    def volume(self, ask):
        # a comma splits words there
        asked = {w.replace(",", " "): w for w in ask.keywords}
        got, spent = self._get("keywords-explorer/overview", select=",".join(WORDS), country=ask.country.lower(),
                               keywords=",".join(asked), limit=len(asked))
        return Answer([{**self._word(r), "keyword": asked.get(r["keyword"], r["keyword"])} for r in got["keywords"]], spent)

    def ideas(self, ask):
        got, spent = self._get("keywords-explorer/matching-terms", select=",".join(WORDS), country=ask.country.lower(),
                               keywords=ask.keyword.replace(",", " "), limit=ask.limit, order_by="volume:desc",
                               terms="questions" if ask.kind == "questions" else "all")
        return Answer({"rows": [self._word(r) for r in got["keywords"]]}, spent)

    def site_keywords(self, ask):
        today = date.today()
        got, spent = self._get("site-explorer/organic-keywords", select=",".join(RANKED), target=ask.domain, mode="subdomains",
                               country=ask.country.lower(), date=today.isoformat(), limit=ask.limit, order_by="sum_traffic:desc",
                               date_compared=(today - timedelta(days=30)).isoformat())
        return Answer({"rows": [{**self._word(r), "position": r["best_position"], "before": r.get("best_position_prev"),
                                 "url": r.get("best_position_url"), "traffic": r.get("sum_traffic")} for r in got["keywords"]]}, spent)

    def compare(self, ask):
        def site(domain):
            return {"url": domain, "mode": "subdomains", "protocol": "both"}

        reply = self.call("POST", "/v3/competitive-analysis/content-gap", timeout=120, data={
            "select": list(GAP), "target": site(ask.domain), "competitors": [site(ask.rival)], "country": ask.country.lower(),
            "date": date.today().isoformat(), "limit": ask.limit, "order_by": ["volume:desc"],
            "where": {"and": [{"field": "target.position", "is": "is_null"},
                              {"not": {"field": "competitor_1.position", "is": "is_null"}}]}})
        rows = []
        for r in reply.data["keywords"]:
            us, them = r.get("target") or {}, r.get("competitor_1") or {}
            rows.append({**self._word(r), "position": them.get("position"), "url": them.get("url"), "traffic": them.get("traffic"),
                         "ours": us.get("position"), "our_url": us.get("url")})
        return Answer({"rows": rows})

    def _table(self, ask, report, fields, **params):
        got, spent = self._get(f"site-explorer/{report}", select=",".join(fields), target=ask.domain, mode="subdomains",
                               limit=ask.limit, **params)
        return next(iter(got.values())), spent

    def backlinks(self, ask):
        today = date.today()
        if ask.part == "summary":
            got, spent = self._get("site-explorer/backlinks-stats", target=ask.domain, mode="subdomains", date=today.isoformat())
            got = got["metrics"]
            return Answer({"totals": {"links": got["live"], "domains": got["live_refdomains"]}}, spent)
        if ask.part == "trend":
            got, spent = self._get("site-explorer/refdomains-history", target=ask.domain, mode="subdomains",
                                   history_grouping="monthly", date_from=(today - timedelta(days=365)).isoformat(),
                                   date_to=today.isoformat())
            return Answer({"trend": [{"date": r["date"], "domains": r["refdomains"]} for r in got["refdomains"]]}, spent)
        if ask.part == "domains":
            rows, spent = self._table(ask, "refdomains", DOMAIN, history="live", order_by="domain_rating:desc")
            return Answer({"domains": [{
                "domain": r["domain"], "score": r["domain_rating"], "links": r["links_to_target"], "follow": r["dofollow_links"],
                "first_seen": r["first_seen"], "last_seen": r["last_seen"]} for r in rows]}, spent)
        if ask.part == "anchors":
            rows, spent = self._table(ask, "anchors", ANCHOR, history="live", order_by="refdomains:desc")
            return Answer({"anchors": [{"anchor": r["anchor"], "links": r["links_to_target"], "domains": r["refdomains"]}
                                       for r in rows]}, spent)
        if ask.part == "broken":
            rows, spent = self._table(ask, "broken-backlinks", BROKEN, aggregation="1_per_domain", order_by="domain_rating_source:desc")
        elif ask.part == "links":
            rows, spent = self._table(ask, "all-backlinks", LINK, aggregation="1_per_domain", history="live",
                                      order_by="domain_rating_source:desc")
        else:
            field, sort = ("is_new", "first_seen_link:desc") if ask.part == "new" else ("is_lost", "last_seen:desc")
            rows, spent = self._table(ask, "all-backlinks", LINK, aggregation="similar_links", order_by=sort,
                                      history=f"since:{today - timedelta(days=RECENT)}",
                                      where=json.dumps({"field": field, "is": ["eq", True]}))
        return Answer({"links": [{
            "from": r["url_from"], "to": r["url_to"], "title": r.get("title"), "anchor": r.get("anchor"), "image": r.get("is_image"),
            "follow": r.get("is_dofollow"), "score": r.get("domain_rating_source"), "first_seen": r.get("first_seen_link"),
            "last_seen": r.get("last_seen"), "new": r.get("is_new"), "lost": r.get("is_lost"),
            "status": r.get("http_code_target")} for r in rows]}, spent)
