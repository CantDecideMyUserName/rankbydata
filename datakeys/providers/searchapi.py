import math

from ..serp import A_PAGE, LiveGoogle, result
from .base import Answer, Terms

LANGUAGES = {"he": "iw"}


class SearchApi(LiveGoogle):
    slug = "searchapi"
    name = "SearchApi"
    website = "https://www.searchapi.io/"
    help_url = "https://www.searchapi.io/users/sign_in"
    base = "https://www.searchapi.io"
    brings = "Live Google positions for the keywords you track."
    plan = "Every plan. One search for each keyword, also when it looks 100 results deep."
    limit = 1000
    together = 4
    notes = {"positions": "Shows positions and site links only, no other boxes on the page."}
    terms = Terms(source="https://www.searchapi.io/legal/terms", read="2026-12-24",
                  note="Nothing in the terms limits how long results are kept. Their service may not be passed on to others "
                       "without written permission, so results are not shown on shared links or given to AI agents.")

    def headers(self):
        return {"Authorization": f"Bearer {self.values['key']}"}

    @classmethod
    def cost(cls, job, ask):
        return 1 if job == "positions" else 0

    def balance(self, ask):
        got = self.call("GET", "/api/v1/me").data
        return Answer({"left": got["account"]["remaining_searches"], "total": got["account"]["monthly_allowance"],
                       "resets": (got.get("subscription") or {}).get("period_end")})

    def positions(self, ask):
        got = self.call("GET", "/api/v1/search", timeout=100, params={
            "engine": "google_rank_tracking", "q": ask.keywords[0], "gl": ask.country.lower(), "device": ask.device,
            "hl": LANGUAGES.get(ask.language, ask.language.lower()), "num": ask.depth}).data
        found = got.get("organic_results") or []
        rows = [result(r.get("link"), r.get("title"), r.get("displayed_link"), r.get("domain")) for r in found]
        features = ["sitelinks"] if any(r.get("sitelinks") for r in found) else []
        return self.answer(ask, rows, features, got["search_metadata"].get("created_at"), 1,
                           A_PAGE * math.ceil(len(rows) / A_PAGE))
