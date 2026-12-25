from .base import Answer, Field, Terms, Tool, Unit

# their Keyword Generator only
LANGUAGES = frozenset("en nl fr de el hi it pt ru es tr".split())
PATHS = {"ideas": "/clustering", "questions": "/alsoask"}


def every(rows):
    for row in rows or []:
        yield row["question"]
        yield from every(row.get("children"))


class KeywordsPeopleUse(Tool):
    slug = "keywordspeopleuse"
    name = "KeywordsPeopleUse"
    website = "https://keywordspeopleuse.com/"
    help_url = "https://keywordspeopleuse.com/settings"
    base = "https://keywordspeopleuse.com/api"
    brings = "Questions people also ask on Google, and longer versions of a word that people type."
    plan = "Every paid plan. A free account has 15 credits to try it."
    fields = (Field("key", "API key", pattern=r"sk_\S+", hint="Starts with sk_, under API access in Settings"),)
    unit = Unit("count", "credit", "credits")
    limit = 500
    # five calls a minute
    gap = 12.1
    free_check = False
    notes = {"ideas": "Words and questions only, without numbers. A search can take up to a minute."}
    terms = Terms(source="https://keywordspeopleuse.com/terms", read="2026-12-25", ai=True,
                  note="Nothing about other apps or how long results may be kept, so nothing goes on shared links. Their help pages say you "
                       "can build the data into your own tools and give it to AI agents.")

    @classmethod
    def cost(cls, job, ask):
        return 1

    def headers(self):
        return {"x-api-key": self.values["key"]}

    def explain(self, reply):
        said = str(reply.data).lower()
        if reply.status == 400 and "invalid plan" in said:
            return "account"
        if reply.status == 429 and "plan limit reached" in said:
            return "no_credit"
        return "key_refused" if reply.status == 403 else None

    def ideas(self, ask):
        if ask.kind == "ideas" and ask.language not in LANGUAGES:
            raise self.fail("refused")
        got = self.call("GET", PATHS[ask.kind], timeout=120,
                        params={"q": ask.keyword, "hl": ask.language, "gl": ask.country.lower()}).data
        words = list(dict.fromkeys(every((got["result"] or {}).get("children"))))
        # nothing found is free
        return Answer({"total": len(words), "rows": [{"keyword": w} for w in words[:ask.limit]]}, 1 if words else 0)
