from ..serp import A_PAGE, CREDITS, LiveGoogle, has, result, seen
from .base import Answer, Terms, ToolError

FEATURES = {"aiOverview": "ai_overview", "relatedQuestions": "people_also_ask", "localResults": "local_pack",
            "inlineImages": "images", "inlineVideos": "video", "immersiveProducts": "shopping", "ads": "ads",
            "knowledgeGraph": "knowledge_panel", "topStories": "top_stories", "discussionsAndForums": "discussions",
            "relatedSearches": "related_searches"}


def read(got):
    return [result(r.get("link"), r.get("title"), r.get("displayedLink")) for r in got.get("organicResults") or []]


class HasData(LiveGoogle):
    slug = "hasdata"
    name = "HasData"
    website = "https://hasdata.com/"
    help_url = "https://app.hasdata.com/sign-in"
    base = "https://api.hasdata.com"
    brings = "Live Google positions for the keywords you track."
    plan = "Every plan, also the free one. 10 credits for every 10 results."
    unit = CREDITS
    limit = 10000
    together = 2
    terms = Terms(source="https://hasdata.com/terms-of-service", read="2026-12-24", share=True, ai=True,
                  note="Results may be stored and shown to others inside a product. No limit on how long they are kept.")

    def headers(self):
        return {"x-api-key": self.values["key"]}

    # 403 is credits used up
    def explain(self, reply):
        return {403: "no_credit", 400: "down"}.get(reply.status)

    @classmethod
    def each(cls, ask):
        return 10

    def balance(self, ask):
        got = self.call("GET", "/user/me/usage").data["data"]
        return Answer({"left": got["availableCredits"], "total": got["totalCredits"]})

    # they finish hidden links later
    def finish(self, got, ask):
        meta = got.get("requestMetadata") or {}
        for seconds in (5, 10, 20):
            rows = read(got)
            if meta.get("linkResolutionStatus") != "inProgress" or has(rows, ask.domain) or all(r["domain"] for r in rows):
                break
            self.wait(seconds)
            try:
                later = self.call("GET", "/search/archive", params={"requestId": meta["id"]}).data
            except ToolError:
                continue
            meta, got = later["requestMetadata"], {**got, "organicResults": later.get("organicResults")}
        return got

    def page(self, ask, word, number):
        got = self.call("GET", "/scrape/google/serp", timeout=300, params={
            "q": word, "gl": ask.country.lower(), "hl": ask.language.lower(), "deviceType": ask.device,
            "start": number * A_PAGE}).data
        got = self.finish(got, ask)
        features = seen(got, FEATURES)
        box = got.get("answerBox")
        if box:
            features.append("featured_snippet" if box.get("type") == "organicResult" else "answer_box")
        if any(r.get("sitelinks") for r in got.get("organicResults") or []):
            features.append("sitelinks")
        return read(got), features, None
