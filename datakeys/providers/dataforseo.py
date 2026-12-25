from datetime import date, timedelta

from .. import places, questions
from .base import MONEY, Answer, Field, Terms, Tool

LABS = "/v3/dataforseo_labs/google"
FEATURES = {
    "ai_overview": "ai_overview", "featured_snippet": "featured_snippet", "people_also_ask": "people_also_ask",
    "local_pack": "local_pack", "map": "local_pack", "images": "images", "video": "video", "short_videos": "video",
    "shopping": "shopping", "popular_products": "shopping", "paid": "ads", "knowledge_graph": "knowledge_panel",
    "top_stories": "top_stories", "discussions_and_forums": "discussions", "perspectives": "discussions",
    "related_searches": "related_searches", "answer_box": "answer_box", "jobs": "jobs", "events": "events",
    "recipes": "recipes", "hotels_pack": "hotels", "google_flights": "flights", "google_reviews": "reviews",
    "twitter": "social", "app": "apps",
}
CODES = {40100: "key_refused", 40104: "account", 40201: "account", 40203: "account", 40207: "account",
         40200: "no_credit", 40210: "no_credit", 40204: "not_in_plan", 40202: "too_many", 40205: "too_many",
         40206: "too_many", 40209: "too_many", 40601: "down", 40602: "down"}
# no results, or some
FINE = (20000, 40102, 40106)
SCORE = "DataForSEO Rank"


def code_of(status):
    if status in FINE:
        return None
    return CODES.get(status) or ("down" if status >= 50000 else "refused")


class DataForSEO(Tool):
    slug = "dataforseo"
    name = "DataForSEO"
    website = "https://dataforseo.com/"
    help_url = "https://app.dataforseo.com/api-access"
    base = "https://api.dataforseo.com"
    brings = "Live Google positions, search volume, keyword ideas, competitor keywords and backlinks."
    plan = "No plan needed. You add credit to your account and each question uses a little of it."
    fields = (Field("login", "API login", secret=False, hint="The email of your DataForSEO account"),
              Field("password", "API password", hint="From the API access page, not the one you log in with"))
    unit = MONEY
    limit = 10
    batch = {"volume": 700}
    most = {"ideas": 1000, "site_keywords": 1000, "compare": 1000, "backlinks": 1000}
    parts = ("summary", "trend", "domains", "links", "new", "lost", "broken", "anchors")
    together = 5
    terms = Terms(source="https://dataforseo.com/terms-of-service", read="2026-12-24", share=True, ai=True,
                  note="Results may be kept and shown to your own people and clients in reports. "
                       "They may not be sold on or handed out as raw data.")

    @classmethod
    def cost(cls, job, ask):
        if job == "balance":
            return 0
        if job == "positions":
            # 10 results, then each 10 more
            return 0.004 + 0.002 * (max(1, -(-ask.depth // 10)) - 1)
        if job == "volume":
            return 0.012 + 0.00012 * len(ask.keywords)
        if job in ("ideas", "site_keywords", "compare"):
            return 0.012 + 0.00012 * ask.limit
        rows = {"summary": 1, "trend": 13}.get(ask.part, ask.limit) if job == "backlinks" else 1
        return 0.024 + 0.000036 * rows

    def auth(self):
        return self.values["login"], self.values["password"]

    def explain(self, reply):
        if not isinstance(reply.data, dict) or "status_code" not in reply.data:
            return None
        bad = code_of(reply.data["status_code"])
        if bad:
            return bad
        return next((code for t in reply.data.get("tasks") or [] if (code := code_of(t["status_code"]))), None)

    def _task(self, path, **data):
        got = self.call("POST", path, data=[data], timeout=120).data
        task = got["tasks"][0]
        return (task.get("result") or [None])[0] or {}, got.get("cost")

    def _where(self, ask):
        return {"location_code": 2000 + places.ALL[ask.country].number, "language_code": ask.language}

    def balance(self, ask):
        got = self.call("GET", "/v3/appendix/user_data").data["tasks"][0]["result"][0]["money"]
        return Answer({"left": got["balance"], "total": got["total"]})

    def positions(self, ask):
        word = ask.keywords[0]
        found, cost = self._task("/v3/serp/google/organic/live/advanced", keyword=word, device=ask.device,
                                 depth=ask.depth, **self._where(ask))
        rows = [{"position": r["rank_group"], "domain": r.get("domain"), "url": r.get("url"), "title": r.get("title")}
                for r in found.get("items") or [] if r["type"] == "organic"]
        return Answer([{"keyword": word, "results": rows, "checked": found.get("datetime"),
                        "features": [FEATURES.get(t) for t in found.get("item_types") or []]}], cost)

    @staticmethod
    def _numbers(row):
        info = row.get("keyword_info") or {}
        intent = (row.get("search_intent_info") or {}).get("main_intent")
        return {"keyword": row["keyword"], "volume": info.get("search_volume"), "cpc": info.get("cpc"),
                "competition": info.get("competition"), "intent": [intent] if intent else [],
                "difficulty": (row.get("keyword_properties") or {}).get("keyword_difficulty"),
                "features": [FEATURES.get(t) for t in (row.get("serp_info") or {}).get("serp_item_types") or []]}

    def volume(self, ask):
        found, cost = self._task(f"{LABS}/keyword_overview/live", keywords=list(ask.keywords), include_serp_info=True,
                                 **self._where(ask))
        rows = []
        for row in found.get("items") or []:
            months = (row.get("keyword_info") or {}).get("monthly_searches") or []
            rows.append({**self._numbers(row), "history": [
                {"month": f"{m['year']}-{m['month']:02d}", "volume": m["search_volume"]} for m in months]})
        return Answer(rows, cost)

    def ideas(self, ask):
        more = {}
        if ask.kind == "questions":
            pattern = questions.pattern(ask.language)
            if pattern is None:
                raise self.fail("refused")
            more["filters"] = [["keyword", "regex", pattern]]
        found, cost = self._task(f"{LABS}/keyword_suggestions/live", keyword=ask.keyword, limit=ask.limit,
                                 order_by=["keyword_info.search_volume,desc"], include_serp_info=True, **self._where(ask), **more)
        return Answer({"total": found.get("total_count"), "rows": [self._numbers(r) for r in found.get("items") or []]}, cost)

    def site_keywords(self, ask):
        found, cost = self._task(f"{LABS}/ranked_keywords/live", target=ask.domain, item_types=["organic"], limit=ask.limit,
                                 order_by=["ranked_serp_element.serp_item.etv,desc"], **self._where(ask))
        rows = []
        for row in found.get("items") or []:
            at = row["ranked_serp_element"]["serp_item"]
            rows.append({**self._numbers(row["keyword_data"]), "position": at["rank_group"], "url": at.get("url"),
                         "traffic": at.get("etv")})
        return Answer({"total": found.get("total_count"), "rows": rows}, cost)

    def compare(self, ask):
        # words of the first, not the second
        found, cost = self._task(f"{LABS}/domain_intersection/live", target1=ask.rival, target2=ask.domain, intersections=False,
                                 item_types=["organic"], limit=ask.limit,
                                 order_by=["keyword_data.keyword_info.search_volume,desc"], **self._where(ask))
        rows = []
        for row in found.get("items") or []:
            at = row["first_domain_serp_element"]
            rows.append({**self._numbers(row["keyword_data"]), "position": at["rank_group"], "url": at.get("url"),
                         "traffic": at.get("etv")})
        return Answer({"total": found.get("total_count"), "rows": rows}, cost)

    def authority(self, ask):
        found, cost = self._task("/v3/backlinks/summary/live", target=ask.domain, rank_scale="one_hundred")
        return Answer({"score": found.get("rank"), "max": 100, "name": SCORE}, cost)

    def backlinks(self, ask):
        return getattr(self, "_links" if ask.part in ("links", "new", "lost", "broken") else f"_{ask.part}")(ask)

    def _summary(self, ask):
        got, cost = self._task("/v3/backlinks/summary/live", target=ask.domain, rank_scale="one_hundred")
        return Answer({"totals": {"links": got.get("backlinks"), "domains": got.get("referring_domains"),
                                  "broken": got.get("broken_backlinks"), "pages": got.get("referring_pages"),
                                  "score": got.get("rank"), "score_max": 100, "score_name": SCORE}}, cost)

    def _trend(self, ask):
        today = date.today()
        got, cost = self._task("/v3/backlinks/history/live", target=ask.domain,
                               date_from=(today - timedelta(days=365)).isoformat(), date_to=today.isoformat())
        return Answer({"trend": [{
            "date": r["date"], "links": r["backlinks"], "domains": r["referring_domains"], "new_links": r["new_backlinks"],
            "lost_links": r["lost_backlinks"], "new_domains": r["new_referring_domains"],
            "lost_domains": r["lost_referring_domains"]} for r in got.get("items") or []]}, cost)

    def _domains(self, ask):
        got, cost = self._task("/v3/backlinks/referring_domains/live", target=ask.domain, limit=ask.limit,
                               order_by=["rank,desc"], exclude_internal_backlinks=True, rank_scale="one_hundred")
        return Answer({"total": got.get("total_count"), "domains": [{
            "domain": r["domain"], "score": r["rank"], "links": r["backlinks"], "first_seen": r["first_seen"],
            "lost": bool(r.get("lost_date"))} for r in got.get("items") or []]}, cost)

    def _links(self, ask):
        more = {"links": {"mode": "one_per_domain"}, "new": {"mode": "as_is", "filters": ["is_new", "=", True]},
                "lost": {"mode": "as_is", "backlinks_status_type": "lost"},
                "broken": {"mode": "as_is", "filters": ["is_broken", "=", True]}}[ask.part]
        got, cost = self._task("/v3/backlinks/backlinks/live", target=ask.domain, limit=ask.limit, rank_scale="one_hundred",
                               order_by=["rank,desc"], **more)
        return Answer({"total": got.get("total_count"), "links": [{
            "from": r["url_from"], "to": r["url_to"], "title": r.get("page_from_title"), "anchor": r.get("anchor") or r.get("alt"),
            "image": r.get("item_type") == "image", "follow": r.get("dofollow"), "score": r.get("domain_from_rank"),
            "first_seen": r.get("first_seen"), "last_seen": r.get("last_seen"), "new": r.get("is_new"), "lost": r.get("is_lost"),
            "status": r.get("url_to_status_code"), "redirect": r.get("url_to_redirect_target")}
            for r in got.get("items") or []]}, cost)

    def _anchors(self, ask):
        got, cost = self._task("/v3/backlinks/anchors/live", target=ask.domain, limit=ask.limit, order_by=["backlinks,desc"])
        return Answer({"total": got.get("total_count"), "anchors": [{
            "anchor": r["anchor"], "links": r["backlinks"], "domains": r["referring_domains"]}
            for r in got.get("items") or []]}, cost)
