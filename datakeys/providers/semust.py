from .base import MONEY, Answer, Field, Terms, Tool, ToolError

WRONG = {"SERVICE_NOT_ENABLED": "not_in_plan", "IP_NOT_WHITELISTED": "account"}
SCORE = "Semust Rate"
TYPES = {"links": "backlinks", "lost": "backlinks", "trend": "history"}
# after their own 80 seconds
LOOKS, REST = 12, 10


def words_price(rows):
    return max(0.01, round(rows * 0.0003, 6))


def links_price(rows):
    return round(0.0264 + rows * 0.0000396, 6)


def site_price(rows):
    return round(0.0132 + rows * 0.000132, 6)


class Semust(Tool):
    slug = "semust"
    name = "Semust"
    website = "https://semust.com/en"
    help_url = "https://semust.com/en/docs/api/authentication"
    base = "https://data.semust.com/v1"
    brings = "Search volume, keyword ideas, the words any website ranks for, and backlinks. The most data for Turkey."
    plan = "Any account with a balance and an API user."
    fields = (Field("user", "API username", secret=False),
              Field("password", "API password", hint="Both are on the API Access page of Semust"))
    unit = MONEY
    limit = 10
    most = {"ideas": 1000, "site_keywords": 1000, "compare": 1000, "backlinks": 1000}
    parts = ("summary", "trend", "links", "lost")
    notes = {"volume": "One cent for each keyword, asked one at a time.",
             "ideas": "Related words only. No separate list of questions."}
    terms = Terms(source="https://semust.com/en/terms-of-service", read="2026-12-25",
                  note="Nothing about other apps or how long results may be kept. Section 6.2: the customer keeps the data confidential, so "
                       "nothing goes on shared links or to AI agents.")

    @classmethod
    def cost(cls, job, ask):
        if job == "volume":
            return round(words_price(1) * len(ask.keywords), 6)
        if job == "ideas":
            return words_price(ask.limit)
        if job in ("site_keywords", "compare"):
            return site_price(ask.limit)
        # twelve months, one may start
        return links_price({"links": ask.limit, "lost": ask.limit, "trend": 13}.get(ask.part, 1))

    def headers(self):
        return {"SEMUST-API-USER": self.values["user"], "SEMUST-API-PASSWORD": self.values["password"]}

    def explain(self, reply):
        return WRONG.get(reply.data.get("code")) if reply.status == 403 and isinstance(reply.data, dict) else None

    # list of own tasks, free
    def check(self):
        self.call("GET", "/tasks")

    def _ask(self, path, **data):
        reply = self.call("POST", path, data=data, timeout=110)
        for _ in range(LOOKS):
            if reply.status != 202:
                return reply.data
            self.wait(REST)
            try:
                reply = self.call("GET", f"/tasks/{reply.data['task_id']}")
            except ToolError as e:
                # the task is paid already
                raise self.fail(e.code, charged=None) from None
        if reply.status == 202:
            raise self.fail("down", charged=None)
        return reply.data

    def _words(self, ask, word, kind, most):
        got = self._ask("/keyword-data", keyword=word, country=ask.country, language=ask.language, match_type=kind, limit=most)
        rows = got.get("data") or []
        # unknown languages come back Turkish
        if any(r["language"].lower() != ask.language for r in rows):
            raise self.fail("refused", charged=got["cost"])
        return [{"keyword": r["keyword"], "volume": r["search_volume"], "cpc": r["cpc"], "intent": [r["intent"]],
                 "competition": None if r["competition"] is None else r["competition"] / 100}
                for r in rows], got.get("cost", words_price(len(rows)))

    def volume(self, ask):
        found, cost = [], 0
        for word in ask.keywords:
            rows, used = self._words(ask, word, "exact_match", 1)
            cost += used
            found += [{**r, "keyword": word} for r in rows[:1]]
        return Answer(found, round(cost, 6))

    def ideas(self, ask):
        if ask.kind == "questions":
            raise self.fail("refused")
        rows, cost = self._words(ask, ask.keyword, "broad", ask.limit)
        return Answer({"total": None, "rows": rows}, cost)

    def _site(self, ask, kind, **more):
        got = self._ask("/domain-research", type=kind, domain=ask.domain, country=ask.country, language=ask.language, limit=ask.limit,
                        **more)
        return got["items"], got

    @staticmethod
    def _numbers(row):
        return {"keyword": row["keyword"], "volume": row["volume"], "cpc": row["cpc"], "difficulty": row["difficulty"],
                "intent": [row["intent"]]}

    def site_keywords(self, ask):
        rows, got = self._site(ask, "keywords")
        return Answer({"total": got["total"], "rows": [
            {**self._numbers(r), "position": r["position"], "url": r["url"], "traffic": r["traffic"]} for r in rows]}, got["cost"])

    def compare(self, ask):
        rows, got = self._site(ask, "keyword_gap", competitor=ask.rival, mode="missing")
        return Answer({"total": got["total"], "rows": [
            {**self._numbers(r), "position": r["competitor_position"], "url": r["competitor_url"]} for r in rows]}, got["cost"])

    def _links(self, ask, **more):
        return self._ask("/backlinks", target=ask.domain, type=TYPES.get(ask.part, "summary"), **more)

    def authority(self, ask):
        got = self._links(ask)
        return Answer({"score": got["result"]["semust_rate"], "max": 100, "name": SCORE}, got["cost"])

    def backlinks(self, ask):
        if ask.part == "summary":
            got = self._links(ask)
            r = got["result"]
            return Answer({"totals": {"links": r["total_backlinks"], "domains": r["referring_domains"], "follow": r["dofollow_backlinks"],
                                      "nofollow": r["nofollow_backlinks"], "broken": r["broken_backlinks"], "pages": r["referring_pages"],
                                      "score": r["semust_rate"], "score_max": 100, "score_name": SCORE}}, got["cost"])
        if ask.part == "trend":
            got = self._links(ask)
            return Answer({"trend": [{
                "date": r["date"], "links": r["total_backlinks"], "domains": r["referring_domains"], "new_links": r["new_backlinks"],
                "lost_links": r["lost_backlinks"], "new_domains": r["new_referring_domains"], "lost_domains": r["lost_referring_domains"]}
                for r in sorted(got["results"], key=lambda r: r["date"])]}, got["cost"])
        lost = ask.part == "lost"
        got = self._links(ask, status="lost" if lost else "live", limit=ask.limit)
        return Answer({"total": got["total"], "links": [{
            "from": r["source_url"], "to": r["target_url"], "title": r["source_page_title"], "anchor": r["anchor_text"],
            "image": r["link_type"] == "image", "follow": r["is_dofollow"], "score": r["source_domain_rate"], "first_seen": r["first_seen"],
            "last_seen": r["last_seen"], "new": r["is_new"], "lost": lost or None} for r in got["results"]]}, got["cost"])
