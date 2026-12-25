from ..serp import DEEP, LiveGoogle, result, seen
from .base import Answer, Terms, ToolError


class Zenserp(LiveGoogle):
    slug = "zenserp"
    name = "Zenserp"
    website = "https://zenserp.com/"
    help_url = "https://app.zenserp.com/login"
    base = "https://app.zenserp.com"
    brings = "Live Google positions for the keywords you track."
    plan = "Every plan, also the free one. One search for every 10 results."
    limit = 1000
    together = 4
    notes = {"positions": f"{DEEP} It does not say when Google shows an AI answer."}
    terms = Terms(source="https://www.ideracorp.com/legal/APILayer", read="2026-12-24",
                  note="Another company may only use the account for a customer under a written agreement with that customer "
                       "(2a). The terms do not say if results may be passed on, so they are not shown on shared links or "
                       "given to AI agents.")

    def headers(self):
        return {"apikey": self.values["key"]}

    # one code, three reasons
    def explain(self, reply):
        if reply.status != 403:
            return None
        said = str(reply.data)
        if "Invalid API key" in said or "No apikey" in said:
            return "key_refused"
        return "no_credit" if "Not enough requests" in said else "not_in_plan"

    def balance(self, ask):
        return Answer({"left": self.call("GET", "/api/v2/status").data["remaining_requests"]})

    def page(self, ask, word, number):
        try:
            got = self.call("GET", "/api/v2/search", timeout=90, params={
                "q": word, "gl": ask.country.lower(), "hl": ask.language.lower(), "device": ask.device,
                "start": number * 10}).data
        except ToolError as e:
            # an empty page is charged
            if e.code == "refused":
                raise self.fail("refused", charged=1) from None
            raise
        found = got["organic"]
        rows = [result(r["url"], r.get("title"), r.get("destination")) for r in found if r.get("url")]
        boxes = {"questions": "people_also_ask", "videos": "video"}
        features = [name for key, name in boxes.items() if any(r.get(key) for r in found)]
        return rows, features + seen(got, {"paid_results": "ads", "knowledge_graph": "knowledge_panel",
                                           "related_searches": "related_searches"}), None
