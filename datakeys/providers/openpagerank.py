from .base import Answer, Field, Terms, Tool, Unit


class OpenPageRank(Tool):
    slug = "openpagerank"
    name = "Open Page Rank"
    website = "https://keywordseverywhere.com/openpagerank"
    help_url = "https://keywordseverywhere.com/account/openpagerank"
    base = "https://openpagerank.keywordseverywhere.com"
    brings = "A score from 0 to 10 for a website, from the open Common Crawl data."
    plan = "A paid Keywords Everywhere plan. A free key works from one internet address only, so it may be refused here."
    fields = (Field("key", "Open Page Rank API key", pattern=r"opr_live_[\x21-\x7e]+", hint="It starts with opr_live_"),)
    unit = Unit("count", "domain", "domains")
    limit = 1000
    terms = Terms(source="https://keywordseverywhere.com/terms.html", read="2026-12-24", ai=True,
                  note="The terms set no limit on keeping results. Open Page Rank has its own server for AI assistants. "
                       "Showing results to the public is not mentioned.")

    @classmethod
    def cost(cls, job, ask):
        return 0 if job == "balance" else 1

    def headers(self):
        return {"Authorization": f"Bearer {self.values['key']}"}

    def explain(self, reply):
        error = reply.data.get("error") if isinstance(reply.data, dict) else None
        kind = error.get("type") if isinstance(error, dict) else None
        return {"quota_error": "no_credit", "rate_limit_error": "too_many", "address_error": "account"}.get(kind)

    def balance(self, ask):
        got = self.call("GET", "/v1/usage").data
        return Answer({"left": got["domains_remaining"], "total": got["monthly_domain_limit"], "resets": got["resets_at"]})

    def authority(self, ask):
        got = self.call("POST", "/v1/domains/bulk", data={"domains": [ask.domain], "include_history": False}).data["results"]
        row = got[0] if got else {}
        # a subdomain has its own score
        row = (row.get("hosts") or [row])[0]
        return Answer({"score": row.get("open_page_rank"), "max": 10, "name": "Open Page Rank", "rank": row.get("rank")})
