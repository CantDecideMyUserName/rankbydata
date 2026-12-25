from ..serp import CREDITS, LiveGoogle, result, seen
from .base import Answer, Terms


class Scrapingdog(LiveGoogle):
    slug = "scrapingdog"
    name = "Scrapingdog"
    website = "https://www.scrapingdog.com/"
    help_url = "https://api.scrapingdog.com/dashboard"
    base = "https://api.scrapingdog.com"
    brings = "Live Google positions for the keywords you track."
    plan = "Every plan, also the free one. 5 credits for every 10 results on a computer, 10 on a phone."
    unit = CREDITS
    limit = 5000
    together = 2
    terms = Terms(source="https://www.scrapingdog.com/terms/", read="2026-12-24", share=True, ai=True,
                  note="Results may be stored, shown and passed on. No limit on how long they are kept.")

    @classmethod
    def each(cls, ask):
        return 10 if ask.device == "mobile" else 5

    def balance(self, ask):
        got = self.call("GET", "/account", params={"api_key": self.values["key"]}).data
        return Answer({"left": got["requestLimit"] - got["requestUsed"], "total": got["requestLimit"]})

    def page(self, ask, word, number):
        params = {"api_key": self.values["key"], "query": word, "country": ask.country.lower(),
                  "language": ask.language.lower(), "page": number}
        if ask.device == "mobile":
            params["mob_search"] = "true"
        got = self.call("GET", "/google", params=params, timeout=90).data
        rows = [result(r.get("link"), r.get("title"), r.get("displayed_link")) for r in got.get("organic_results") or []]
        return rows, seen(got, {"relatedSearches": "related_searches"}), None
