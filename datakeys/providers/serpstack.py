from ..serp import DEEP, LiveGoogle, result, seen
from .base import Terms, Unit

CODES = {101: "key_refused", 102: "account", 104: "no_credit", 105: "not_in_plan", 106: "too_many", 107: "account", 503: "down"}
BOXES = {"related_questions": "people_also_ask", "local_results": "local_pack", "inline_images": "images",
         "inline_videos": "video", "inline_shopping": "shopping", "ads": "ads", "knowledge_graph": "knowledge_panel",
         "top_stories": "top_stories", "related_searches": "related_searches"}


class Serpstack(LiveGoogle):
    slug = "serpstack"
    name = "Serpstack"
    website = "https://serpstack.com/"
    help_url = "https://serpstack.com/login/"
    base = "https://api.serpstack.com"
    brings = "Live Google positions for the keywords you track."
    plan = "Every plan, also the free one. One request for every 10 results."
    unit = Unit("count", "request", "requests")
    limit = 1000
    free_check = False
    notes = {"positions": f"{DEEP} It does not say when Google shows an AI answer."}
    terms = Terms(source="https://www.ideracorp.com/legal/APILayer", read="2026-12-24",
                  note="Another company may only use the account for a customer under a written agreement with that customer "
                       "(2a). The terms do not say if results may be passed on, so they are not shown on shared links or "
                       "given to AI agents.")

    # they answer 200 with an error
    def explain(self, reply):
        if not isinstance(reply.data, dict) or reply.data.get("success") is not False:
            return None
        return CODES.get((reply.data.get("error") or {}).get("code"), "refused")

    def page(self, ask, word, number):
        got = self.call("GET", "/search", timeout=90, params={
            "access_key": self.values["key"], "query": word, "gl": ask.country.lower(), "hl": ask.language.lower(),
            "device": ask.device, "page": number + 1}).data
        found = got["organic_results"]
        rows = [result(r.get("url"), r.get("title"), r.get("displayed_url"), r.get("domain")) for r in found]
        features = seen(got, BOXES)
        if (got.get("answer_box") or {}).get("featured_snippets"):
            features.append("featured_snippet")
        if any(r.get("sitelinks") for r in found):
            features.append("sitelinks")
        return rows, features, None
