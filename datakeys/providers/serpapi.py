from ..serp import A_PAGE, LiveGoogle, result, seen
from .base import Answer, Terms

FEATURES = {"ai_overview": "ai_overview", "related_questions": "people_also_ask", "local_results": "local_pack",
            "local_map": "local_pack", "inline_images": "images", "inline_videos": "video",
            "shopping_results": "shopping", "ads": "ads", "knowledge_graph": "knowledge_panel",
            "top_stories": "top_stories", "discussions_and_forums": "discussions", "recipes_results": "recipes",
            "related_searches": "related_searches"}
LANGUAGES = {"he": "iw"}


class SerpApi(LiveGoogle):
    slug = "serpapi"
    name = "SerpApi"
    website = "https://serpapi.com/"
    help_url = "https://serpapi.com/manage-api-key"
    base = "https://serpapi.com"
    brings = "Live Google positions for the keywords you track."
    plan = "Every plan, also the free one. One search for every 10 results."
    limit = 1000
    together = 4
    terms = Terms(source="https://serpapi.com/legal", read="2026-12-24",
                  note="Nothing in the terms limits how long results are kept. Their service may not be resold or passed "
                       "on without written permission, so results are not shown on shared links or given to AI agents.")

    # nothing found is an answer too
    def explain(self, reply):
        said = reply.data.get("error") if isinstance(reply.data, dict) else None
        if reply.status == 429 and "run out of searches" in str(said):
            return "no_credit"
        if reply.status == 403:
            return "account"
        if reply.status == 200 and said and "hasn't returned any results" not in str(said):
            return "refused"
        return None

    def balance(self, ask):
        got = self.call("GET", "/account", params={"api_key": self.values["key"]}).data
        return Answer({"left": got["total_searches_left"], "total": got["searches_per_month"],
                       "resets": got.get("plan_renewal_date")})

    def page(self, ask, word, number):
        got = self.call("GET", "/search", timeout=100, params={
            "engine": "google", "q": word, "gl": ask.country.lower(), "device": ask.device,
            "hl": LANGUAGES.get(ask.language, ask.language.lower()), "start": number * A_PAGE,
            "api_key": self.values["key"]}).data
        found = got.get("organic_results") or []
        features = seen(got, FEATURES)
        box = got.get("answer_box")
        if box:
            features.append("featured_snippet" if box.get("type") == "organic_result" else "answer_box")
        if any(r.get("sitelinks") for r in found):
            features.append("sitelinks")
        rows = [result(r.get("link"), r.get("title"), r.get("displayed_link")) for r in found]
        return rows, features, got["search_metadata"].get("created_at")
