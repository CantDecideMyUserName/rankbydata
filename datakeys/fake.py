import hashlib
from datetime import date, timedelta

from .providers.base import Answer, Field, Terms, Tool

# last word of the key picks the problem
TROUBLE = {"bad": "key_refused", "credit": "no_credit", "plan": "not_in_plan", "limit": "too_many", "down": "down"}
SITES = ("gov.uk", "wikipedia.org", "which.co.uk", "example.gov", "example.org", "bbc.co.uk", "example.net",
         "example.com", "reddit.com", "youtube.com", "example.info", "example.edu")
MORE = ("calculator", "2026", "rates", "for dog walkers", "explained", "near me", "online", "examples", "cost",
        "uk", "free", "how much", "rules", "exemption", "deadline")
ASKS = ("what is", "how much is", "when to pay", "who pays", "do i need", "how to work out", "can you avoid")


def pick(*parts):
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


class Fake(Tool):
    slug = "test_tool"
    name = "Test tool"
    website = help_url = "https://example.com/"
    base = "https://example.com"
    brings = "Made-up numbers for trying the pages. No outside service is asked."
    plan = "Any key works."
    fields = (Field("key", "API key", hint="Anything, for example test-key-1234"),)
    limit = 5
    batch = {"positions": 1, "volume": 100}
    parts = ("summary", "trend", "domains", "links", "new", "lost", "broken", "anchors")
    terms = Terms(source="https://example.com/", read="2026-12-24", note="Made up.", share=True, ai=True)

    @classmethod
    def cost(cls, job, ask):
        return {"positions": 0.004, "volume": 0.012, "balance": 0}.get(job, 0.024)

    def _word(self):
        word = self.values["key"].rsplit("-", 1)[-1]
        if word in TROUBLE:
            raise self.fail(TROUBLE[word])

    def balance(self, ask):
        self._word()
        return Answer({"left": 41.27, "total": 50})

    def positions(self, ask):
        self._word()
        word, day = ask.keywords[0], date.today()
        n = 1 + (pick(word) + pick(word, day.isocalendar().week) % 5) % 34
        rows = [{"position": i, "domain": SITES[(pick(word) + i) % 12], "title": f"{word.capitalize()}, result {i}",
                 "url": f"https://{SITES[(pick(word) + i) % 12]}/{word.replace(' ', '-')}"}
                for i in range(1, ask.depth + 1)]
        if n <= ask.depth:
            rows[n - 1] = {"position": n, "domain": ask.domain, "title": word.capitalize(),
                           "url": f"https://{ask.domain}/{word.replace(' ', '-')}/"}
        found = [f for i, f in enumerate(("people_also_ask", "ai_overview", "featured_snippet", "ads", "video", "images"))
                 if pick(word, f) % (i + 1) == 0]
        return Answer([{"keyword": word, "results": rows, "features": found, "checked": day}], 0.004)

    def _numbers(self, word):
        base = (pick(word, "v") % 90 + 1) * 10 ** (pick(word, "z") % 3 + 1)
        return {"keyword": word, "volume": base, "difficulty": pick(word, "d") % 90, "cpc": pick(word, "c") % 700 / 100,
                "competition": pick(word, "k") % 100 / 100,
                "intent": [("informational", "commercial", "transactional", "navigational")[pick(word, "i") % 4]]}

    def volume(self, ask):
        self._word()
        first = date.today().replace(day=1)
        months = [(first - timedelta(days=30 * i)).isoformat()[:7] for i in range(1, 13)]
        return Answer([{**self._numbers(w), "history": [
            {"month": m, "volume": round(self._numbers(w)["volume"] * (70 + pick(w, m) % 60) / 100)} for m in months]}
            for w in ask.keywords], 0.012)

    def ideas(self, ask):
        self._word()
        seed = ask.keyword
        words = [f"{a} {seed}" for a in ASKS] if ask.kind == "questions" else [f"{seed} {m}" for m in MORE]
        words += [f"{w} {m}" for w in words for m in MORE[:6]]
        return Answer({"total": len(words) * 3, "rows": [self._numbers(w) for w in words[:ask.limit]]})

    def site_keywords(self, ask):
        self._word()
        words = [f"{ask.domain.split('.')[0]} {m}" for m in MORE]
        return Answer({"total": 4210, "rows": [
            {**self._numbers(w), "position": 1 + pick(w) % 40, "before": 1 + pick(w, 2) % 40, "traffic": pick(w, 3) % 900,
             "url": f"https://{ask.domain}/{w.replace(' ', '-')}"} for w in words[:ask.limit]]})

    def compare(self, ask):
        self._word()
        words = [f"trail pass {m}" for m in MORE] + [f"parking pass {m}" for m in MORE]
        return Answer({"total": 812, "rows": [
            {**self._numbers(w), "position": 1 + pick(w) % 20, "traffic": pick(w, 3) % 900,
             "url": f"https://{ask.rival}/{w.replace(' ', '-')}"} for w in words[:ask.limit]]})

    def authority(self, ask):
        self._word()
        return Answer({"score": 34, "max": 100, "name": "Test score"})

    def _links(self, ask, new=None, lost=None, status=200, n=40):
        today = date.today()
        pages = ("/", "/calculator/", "/guide/", "/rates/")
        return [{"from": f"https://{SITES[i % 12]}/post-{i}", "to": f"https://{ask.domain}{pages[i % 4]}",
                 "title": f"Post {i} about a weekend outside", "anchor": ("this calculator", ask.domain, "read more", "")[i % 4],
                 "image": i % 9 == 0, "follow": i % 3 != 0, "score": pick(i) % 90, "new": new, "lost": lost,
                 "first_seen": today - timedelta(days=9 * i + 2), "last_seen": today - timedelta(days=i), "status": status}
                for i in range(min(n, ask.limit))]

    def backlinks(self, ask):
        self._word()
        today = date.today().replace(day=1)
        if ask.part == "summary":
            return Answer({"totals": {"links": 1840, "domains": 212, "follow": 1311, "nofollow": 529, "broken": 14,
                                      "new": 37, "lost": 12}})
        if ask.part == "trend":
            return Answer({"trend": [{"date": today - timedelta(days=30 * i), "links": 1840 - 60 * i, "domains": 212 - 6 * i,
                                      "new_links": 80 + i, "lost_links": 20 + i} for i in range(12, -1, -1)]})
        if ask.part == "domains":
            return Answer({"total": 212, "domains": [
                {"domain": s, "score": pick(s) % 100, "links": 1 + pick(s, 1) % 60, "follow": pick(s, 1) % 40,
                 "first_seen": today - timedelta(days=pick(s) % 900)} for s in SITES]})
        if ask.part == "anchors":
            return Answer({"total": 4, "anchors": [{"anchor": a, "links": 40 * (i + 1), "domains": 9 * (i + 1)} for i, a in
                                                   enumerate(("this calculator", ask.domain, "read more", "trail pass"))]})
        rows = {"new": {"new": True, "n": 12}, "lost": {"lost": True, "n": 7}, "broken": {"status": 404, "n": 5}}
        found = self._links(ask, **rows.get(ask.part, {}))
        return Answer({"total": len(found), "links": found})
