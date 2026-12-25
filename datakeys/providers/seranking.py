from datetime import date, timedelta

from .. import places
from .base import Answer, Field, Terms, Tool, ToolError, Unit

FEATURES = {
    "sge": "ai_overview", "featured_snippet": "featured_snippet", "featured_snippets": "featured_snippet",
    "people_also_ask": "people_also_ask", "local_pack": "local_pack", "maps": "local_pack", "images": "images",
    "image_in_block": "images", "video": "video", "videos_block": "video", "shopping_results": "shopping",
    "shopping_results_side": "shopping", "shopping_results_top": "shopping", "shopping_results_main_block": "shopping",
    "tads": "ads", "bads": "ads", "sads": "ads", "mads": "ads", "knowledge_graph": "knowledge_panel",
    "knowledge_card": "knowledge_panel", "top_stories": "top_stories", "discussions_and_forums": "discussions",
    "sitelinks": "sitelinks", "reviews": "reviews", "jobs": "jobs", "events": "events", "recipes": "recipes",
    "hotel_pack": "hotels", "flights": "flights", "twitter": "social", "related_searches": "related_searches",
}
INTENTS = {"I": "informational", "N": "navigational", "C": "commercial", "T": "transactional"}
# a check takes a while there
EVERY, LOOKS = 5, 96
DAYS = 90
SCORE = "Domain InLink Rank"


def known(value):
    # negative means unknown there
    return None if value is None or value < 0 else value


class SERanking(Tool):
    slug = "seranking"
    name = "SE Ranking"
    website = "https://seranking.com/"
    help_url = "https://online.seranking.com/admin.api.dashboard.html"
    base = "https://api.seranking.com"
    brings = "Live Google positions, search volume, keyword ideas, competitor keywords and backlinks."
    plan = "Every current plan has API credits each month. More can be bought there."
    fields = (Field("key", "Data API key", hint="From the API dashboard in your SE Ranking account"),)
    unit = Unit("count", "credit", "credits")
    limit = 10000
    batch = {"positions": 10, "volume": 700}
    most = {"site_keywords": 1000, "compare": 1000}
    parts = ("summary", "trend", "domains", "links", "new", "lost", "anchors")
    gap = 0.12
    notes = {"volume": "SE Ranking describes this price in two ways. The higher one is shown."}
    terms = Terms(source="https://seranking.com/legal/api-terms-of-service.html", read="2026-12-24", consent=True,
                  note="Section 2.2(B): using the data inside a paid product needs SE Ranking's written "
                       "consent first. Section 8.2: API access is not shared with others without written permission.")

    @classmethod
    def cost(cls, job, ask):
        words = len(ask.keywords)
        if job == "backlinks":
            return {"summary": 100, "trend": 2 * (10 + DAYS + 1)}.get(ask.part, ask.limit)
        return {"balance": 0, "positions": 10 * words, "volume": max(100, 10 * words), "ideas": 10 * ask.limit,
                "authority": 5}.get(job, 100)

    def headers(self):
        return {"Authorization": f"Token {self.values['key']}"}

    def explain(self, reply):
        if reply.status == 244:
            return "refused"
        if reply.status in (400, 403) and "insufficient" in str(reply.data).lower():
            return "no_credit"
        return None

    @staticmethod
    def _source(ask):
        return "uk" if ask.country == "GB" else ask.country.lower()

    def balance(self, ask):
        got = self.call("GET", "/v1/account/subscription").data["subscription_info"]
        # their docs spell it two ways
        ends = got.get("expiration_date") or got.get("expiraton_date")
        return Answer({"left": got["units_left"], "total": got["units_limit"], "resets": ends})

    def positions(self, ask):
        tasks = self.call("POST", "/v1/serp/classic/tasks", data={
            "search_engine": "google", "device": ask.device, "language_code": ask.language, "query": list(ask.keywords),
            "google_ads_location_id": 2000 + places.ALL[ask.country].number}).data
        waiting, rows = {t["id"]: t["query"] for t in tasks}, []
        for _ in range(LOOKS):
            self.wait(EVERY)
            for pk, word in list(waiting.items()):
                try:
                    got = self.call("GET", "/v1/serp/classic/tasks/results_advanced", params={"task_id": pk}).data
                except ToolError as e:
                    if e.code not in ("too_many", "down"):
                        # the tasks are paid already
                        raise self.fail(e.code, charged=None) from None
                    break
                if got.get("status") != "processing":
                    rows.append(self._serp(word, got, ask))
                    del waiting[pk]
            if not waiting:
                break
        if not rows:
            raise self.fail("down", charged=None)
        return Answer(rows, 10 * len(ask.keywords))

    @staticmethod
    def _serp(word, got, ask):
        rows = [{"position": r["rank_group"], "domain": r.get("domain"), "url": r.get("url"), "title": r.get("title")}
                for r in got.get("items") or [] if r["type"] == "organic" and r["rank_group"] <= ask.depth]
        return {"keyword": word, "results": rows, "checked": (got.get("request_metadata") or {}).get("crawled_at"),
                "features": [FEATURES.get(f) for f in (got.get("summary") or {}).get("SERP_features") or []]}

    @staticmethod
    def _numbers(row):
        return {"keyword": row["keyword"], "volume": row.get("volume"), "difficulty": row.get("difficulty"), "cpc": row.get("cpc"),
                "competition": row.get("competition"), "intent": [INTENTS.get(i) for i in row.get("intents") or []],
                "features": [FEATURES.get(f) for f in row.get("serp_features") or []]}

    def volume(self, ask):
        got = self.call("POST", "/v1/keywords/export", params={"source": self._source(ask)},
                        data={"keywords": list(ask.keywords)}, timeout=120).data
        return Answer([{**self._numbers(r), "history": [
            {"month": m, "volume": v} for m, v in (r.get("history_trend") or {}).items()]}
            for r in got if r.get("is_data_found", True)])

    def ideas(self, ask):
        path = "questions" if ask.kind == "questions" else "similar"
        got = self.call("GET", f"/v1/keywords/{path}", params={
            "source": self._source(ask), "keyword": ask.keyword, "limit": ask.limit, "sort": "volume", "sort_order": "desc"}).data
        rows = [self._numbers(r) for r in got.get("keywords") or []]
        return Answer({"total": got.get("total"), "rows": rows}, 10 * len(rows))

    def site_keywords(self, ask):
        got = self.call("GET", "/v1/domain/keywords", params={
            "source": self._source(ask), "domain": ask.domain, "type": "organic", "limit": ask.limit, "page": 1,
            "order_field": "traffic", "order_type": "desc"}).data
        return Answer({"rows": [{**self._numbers(r), "position": r["position"], "before": r.get("prev_pos"), "url": r.get("url"),
                                 "traffic": r.get("traffic")} for r in got]})

    def compare(self, ask):
        # words of domain, not of compare
        got = self.call("GET", "/v1/domain/keywords/comparison", params={
            "source": self._source(ask), "domain": ask.rival, "compare": ask.domain, "diff": 1, "type": "organic",
            "limit": ask.limit, "page": 1, "order_field": "volume", "order_type": "desc"}).data
        return Answer({"rows": [{**self._numbers(r), "position": r["position"], "url": r.get("url"), "traffic": r.get("traffic"),
                                 "ours": r.get("compare_position"), "our_url": r.get("compare_url")} for r in got]})

    def authority(self, ask):
        got = self.call("GET", "/v1/backlinks/authority/domain", params={"target": ask.domain}).data["pages"]
        return Answer({"score": known(got[0]["domain_inlink_rank"]) if got else None, "max": 100, "name": SCORE})

    def _links_api(self, path, ask, **params):
        return self.call("GET", f"/v1/backlinks/{path}", params={"target": ask.domain, "mode": "domain", **params}, timeout=120).data

    def backlinks(self, ask):
        today = date.today()
        if ask.part == "summary":
            got = self._links_api("summary", ask)["summary"][0]
            return Answer({"totals": {
                "links": got["backlinks"], "domains": got["refdomains"], "follow": got.get("dofollow_backlinks"),
                "nofollow": got.get("nofollow_backlinks"), "score": known(got.get("domain_inlink_rank")), "score_max": 100,
                "score_name": SCORE}})
        if ask.part == "trend":
            days = {"date_from": (today - timedelta(days=DAYS)).isoformat(), "date_to": today.isoformat()}
            count = self._links_api("history/count", ask, **days)["new_lost_backlinks_count"]
            moved = {r["date"]: r for r in count}
            try:
                every = self._links_api("history/cumulative", ask, **days)["backlinks_count"]
            except ToolError as e:
                # the first call is paid
                raise self.fail(e.code, charged=None) from None
            return Answer({"trend": [{"date": r["date"], "links": r["backlinks"], "new_links": moved.get(r["date"], {}).get("new"),
                                      "lost_links": moved.get(r["date"], {}).get("lost")}
                                     for r in sorted(every, key=lambda r: r["date"])]}, 20 + len(every) + len(count))
        if ask.part == "domains":
            rows = self._links_api("refdomains", ask, limit=ask.limit, order_by="domain_inlink_rank")["refdomains"]
            return Answer({"domains": [{
                "domain": r["refdomain"], "score": known(r["domain_inlink_rank"]), "links": r["backlinks"],
                "follow": r["dofollow_backlinks"], "first_seen": r["first_seen"]} for r in rows]}, len(rows))
        if ask.part == "anchors":
            rows = self._links_api("anchors", ask, limit=ask.limit, order_by="backlinks")["anchors"]
            return Answer({"anchors": [{"anchor": r["anchor"], "links": r["backlinks"], "domains": r["refdomains"]}
                                       for r in rows]}, len(rows))
        if ask.part == "links":
            rows = self._links_api("all", ask, limit=ask.limit, per_domain=1, order_by="domain_inlink_rank")["backlinks"]
        else:
            rows = self._links_api("history", ask, limit=ask.limit, new_lost_type=ask.part, order_by="new_lost_date",
                                   date_from=(today - timedelta(days=DAYS)).isoformat(), date_to=today.isoformat())["new_lost_backlinks"]
        return Answer({"links": [{
            "from": r["url_from"], "to": r["url_to"], "title": r.get("title"), "anchor": r.get("anchor") or r.get("alt"),
            "image": r.get("image"), "follow": not r["nofollow"], "score": known(r.get("domain_inlink_rank")),
            "first_seen": r.get("first_seen"), "last_seen": r.get("last_visited") or r.get("new_lost_date"),
            "new": ask.part == "new" or None, "lost": ask.part == "lost" or None} for r in rows]}, len(rows))
