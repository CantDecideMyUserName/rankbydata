from .base import Answer, Field, Terms, Tool, Unit


class DomDetailer(Tool):
    slug = "domdetailer"
    name = "DomDetailer"
    website = "https://domdetailer.com/"
    help_url = "https://domdetailer.com/docs-api"
    base = "https://domdetailer.com/api2"
    brings = "Backlinks from their own index: up to 5,000 links or websites for one credit."
    plan = "Any account with credits. They do not run out with time."
    fields = (Field("key", "API key", hint="On your DomDetailer account page"),)
    unit = Unit("count", "credit", "credits")
    limit = 1000
    most = {"backlinks": 5000}
    parts = ("summary", "domains", "links")
    notes = {"backlinks": "One credit for each list, however long. From DomDetailer's own index."}
    terms = Terms(source="https://domdetailer.com/terms", read="2026-12-25",
                  note="Other tools may use your own key, and they ask you to keep results instead of asking again. Results may not "
                       "be shared or resold, so nothing goes on shared links or to AI agents. Moz and Majestic numbers have rules of "
                       "their own, so they are not read.")

    @classmethod
    def cost(cls, job, ask):
        return 0 if job == "balance" else 1

    def headers(self):
        return {"apikey": self.values["key"]}

    def explain(self, reply):
        # their code for unknown accounts
        return "key_refused" if reply.status == 404 else None

    # they ask which app calls
    def _get(self, name, **params):
        return self.call("GET", f"/{name}.php", params={"app": "RankByData", **params}, timeout=120).data

    def balance(self, ask):
        return Answer({"left": self._get("checkBalance")[1]})

    def backlinks(self, ask):
        got = self._get("getBacklinks", domain=ask.domain, **({"onePerDomain": 1} if ask.part == "domains" else {}))
        sums, rows = got["metrics"], (got.get("backlinks") or [])[:ask.limit]
        if ask.part == "summary":
            return Answer({"totals": {"links": sums["links_in"], "domains": sums["ref_domains"], "follow": sums["backlinks_follow"],
                                      "nofollow": sums["backlinks_nofollow"]}}, 1)
        if ask.part == "domains":
            return Answer({"total": sums["ref_domains"], "domains": [{"domain": r["source"]} for r in rows]}, 1)
        return Answer({"total": sums["links_in"], "links": [{
            "from": r["source"], "to": r["target"], "title": r["title"], "anchor": r["anchor"], "follow": r["nf"] == 0} for r in rows]}, 1)
