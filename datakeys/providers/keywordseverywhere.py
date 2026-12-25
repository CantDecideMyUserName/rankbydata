from .base import Answer, Field, Terms, Tool, Unit

# their full list of countries
COUNTRIES = {"AU": "au", "CA": "ca", "GB": "uk", "IN": "in", "NZ": "nz", "US": "us", "ZA": "za"}
MONTHS = {name: n for n, name in enumerate((
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1)}
ONLY = "Only for Australia, Canada, India, New Zealand, South Africa, the United Kingdom and the United States."


class KeywordsEverywhere(Tool):
    slug = "keywordseverywhere"
    name = "Keywords Everywhere"
    website = "https://keywordseverywhere.com/"
    help_url = "https://keywordseverywhere.com/api-documentation.html"
    base = "https://api.keywordseverywhere.com"
    brings = "Google search volume with 12 months of history, related words, keywords a site ranks for and backlinks."
    plan = "Every plan with credits, Bronze included. The key is on your account page there, under API."
    fields = (Field("key", "API key", hint="From your Keywords Everywhere account page, under API"),)
    unit = Unit("count", "credit", "credits")
    limit = 5000
    batch = {"volume": 100}
    parts = ("domains", "links")
    notes = {"volume": ONLY, "site_keywords": ONLY,
             "ideas": "Words only, without their numbers, and for all countries together. No questions."}
    terms = Terms(source="https://keywordseverywhere.com/terms.html", read="2026-12-24", ai=True,
                  note="The terms set no limit on keeping results. Their API page invites use in your own app and with AI tools. "
                       "Showing results to the public is not mentioned.")

    @classmethod
    def cost(cls, job, ask):
        if job == "backlinks":
            return ask.limit * (5 if ask.part == "domains" else 1)
        return {"balance": 0, "volume": len(ask.keywords)}.get(job, 2 * ask.limit)

    def headers(self):
        return {"Authorization": f"Bearer {self.values['key']}"}

    def explain(self, reply):
        # also 402, but no plan
        if reply.status == 402 and "subscription" in str(reply.data).lower():
            return "not_in_plan"
        return None

    def _country(self, ask):
        if ask.country not in COUNTRIES:
            raise self.fail("refused")
        return COUNTRIES[ask.country]

    def balance(self, ask):
        return Answer({"left": self.call("GET", "/v1/account/credits").data[0]})

    def volume(self, ask):
        got = self.call("POST", "/v1/get_keyword_data", data={
            "kw": list(ask.keywords), "country": self._country(ask), "currency": "usd", "dataSource": "gkp"}).data
        return Answer([{"keyword": r["keyword"], "volume": r["vol"], "cpc": r["cpc"]["value"], "competition": r["competition"],
                        "history": [{"month": f"{t['year']}-{MONTHS[t['month']]:02}", "volume": t["value"]} for t in r["trend"]]}
                       for r in got["data"]], got["credits_consumed"])

    def ideas(self, ask):
        if ask.kind == "questions":
            raise self.fail("refused")
        got = self.call("POST", "/v1/get_related_keywords", data={"keyword": ask.keyword, "num": ask.limit}).data
        return Answer({"rows": [{"keyword": word} for word in got["data"]]}, got["credits_consumed"])

    def site_keywords(self, ask):
        got = self.call("POST", "/v1/get_domain_keywords", data={
            "domain": ask.domain, "country": self._country(ask), "num": ask.limit}).data
        return Answer({"rows": [{"keyword": r["keyword"], "position": r["serp_position"], "traffic": r["estimated_monthly_traffic"]}
                                for r in got["data"]]}, got["credits_consumed"])

    def backlinks(self, ask):
        path = "get_unique_domain_backlinks" if ask.part == "domains" else "get_domain_backlinks"
        got = self.call("POST", f"/v1/{path}", data={"domain": ask.domain, "num": ask.limit}).data
        if ask.part == "domains":
            return Answer({"domains": [{"domain": r["domain_source"]} for r in got["data"]]}, got["credits_consumed"])
        return Answer({"links": [{"from": r["url_source"], "to": r["url_target"], "anchor": r["anchor_text"]}
                                 for r in got["data"]]}, got["credits_consumed"])
