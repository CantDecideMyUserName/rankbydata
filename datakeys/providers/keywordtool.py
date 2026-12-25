from .. import places
from .base import Answer, Field, Terms, Tool, Unit

# nearly every error is a 404
CODES = {4: "key_refused", 5: "key_refused", 6: "too_many", 7: "too_many", 44: "too_many", 9: "no_credit", 43: "no_credit",
         37: "not_in_plan"}
# answer with holes, free
HOLES = 10


class KeywordTool(Tool):
    slug = "keywordtool"
    name = "KeywordTool.io"
    website = "https://keywordtool.io/"
    help_url = "https://keywordtool.io/api"
    base = "https://api.keywordtool.io"
    brings = "Google search volume with up to four years of history, and what people type into Google, questions too."
    plan = "The Starter plan and up, and the older API plans."
    fields = (Field("key", "API key", hint="From your KeywordTool.io account"),)
    unit = Unit("count", "request", "requests")
    limit = 1000
    batch = {"volume": 1000}
    most = {"ideas": 1000}
    # old plans: ten a minute
    gap = 6.1
    notes = {"volume": "One request takes up to 1,000 keywords, so ask for many at once.",
             "balance": "Requests left today."}
    terms = Terms(source="https://keywordtool.io/terms-service", read="2026-12-24", ai=True,
                  note="Nothing about other apps or how long results may be kept, so nothing goes on shared links. They have an MCP "
                       "server of their own for AI agents.")

    @classmethod
    def cost(cls, job, ask):
        return 0 if job == "balance" else 1

    def explain(self, reply):
        error = reply.data.get("error") if isinstance(reply.data, dict) else None
        return CODES.get(error.get("code")) if isinstance(error, dict) and reply.status == 404 else None

    def _get(self, path, **data):
        # keeps the key out of addresses
        got = self.call("POST", f"/v2/{path}", timeout=120, data={"apikey": self.values["key"], **data}).data
        return got, 0 if (got.get("notice") or {}).get("code") == HOLES else 1

    @staticmethod
    def _google(ask):
        language = "iw" if ask.language == "he" else ask.language
        return language, {"metrics_location": [2000 + places.ALL[ask.country].number], "metrics_language": [language.lower()],
                          "metrics_currency": "USD"}

    @staticmethod
    def _numbers(word, row):
        return {"keyword": word, "volume": row.get("volume"), "cpc": row.get("cpc"), "competition": row.get("cmp")}

    @staticmethod
    def _months(row):
        return [{"month": f"{row[f'm{n}_year']}-{row[f'm{n}_month']:02}", "volume": row[f"m{n}"]} for n in range(1, 49)
                if row.get(f"m{n}") is not None and row.get(f"m{n}_month") and row.get(f"m{n}_year")]

    def balance(self, ask):
        day = self._get("quota")[0]["limits"]["daily"]
        return Answer({"left": day["remaining"], "total": day["quota"]})

    def volume(self, ask):
        got, cost = self._get("search/volume/google", keyword=list(ask.keywords), **self._google(ask)[1])
        return Answer([{**self._numbers(word, row), "history": self._months(row)} for word, row in (got["results"] or {}).items()], cost)

    def ideas(self, ask):
        language, metrics = self._google(ask)
        got, cost = self._get("search/suggestions/google", keyword=ask.keyword, country=ask.country, language=language, metrics=True,
                              type="questions" if ask.kind == "questions" else "suggestions", **metrics)
        # one word, several lists
        found = {row["string"]: row for rows in (got["results"] or {}).values() for row in rows}
        rows = sorted(found.values(), key=lambda r: r.get("volume") or 0, reverse=True)
        return Answer({"total": len(rows), "rows": [self._numbers(r["string"], r) for r in rows[:ask.limit]]}, cost)
