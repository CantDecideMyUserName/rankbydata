# SEO tools people connect with their own key

Every user adds their own key for a tool. Every question runs on that user's own account at the tool.
A tool is one file in `datakeys/providers/` and one test file in `datakeys/tests/`. Nothing else changes: the page, limits,
saved results and the log pick it up.

## Add a tool

1. Read the tool's current API docs and its terms. Not from memory.
2. Write `datakeys/providers/<slug>.py` with one subclass of `Tool`. `slug` is the file name.
3. Write `datakeys/tests/test_<slug>.py` with answers copied from the docs. Put `ToolChecks` before `SimpleTestCase`.
4. Add the tool to the two tables at the end of this file.
5. Run `manage.py test datakeys`. Never call the real tool with a paid question.

### What a tool says

| Name | Meaning |
|---|---|
| `slug`, `name`, `website`, `help_url` | `help_url` is the page where a user finds the key |
| `brings`, `plan` | One line each on screen: what it brings, and which plan at the tool has API access |
| `base` | The fixed `https://` address. Every call starts with it. Never built from what a user types |
| `fields` | What the key needs. `Field("login", "Login", secret=False)`. `pattern` only if no other tool's key fits it |
| `unit` | `MONEY` (US dollars) or `Unit("count", "credit", "credits")` |
| `limit` | Start value of the monthly limit, in that unit. The user can change it |
| `terms` | `Terms(...)`, see below |
| `free_check` | `False` when the tool has no free call to test a key |
| `batch` | Most keywords in one call: `{"volume": 700}`. Without it, one |
| `most` | Most rows in one call: `{"ideas": 1000}` |
| `parts` | Which parts of `backlinks` it has |
| `together`, `gap` | Calls at the same time, and seconds between two calls |
| `notes` | One line beside a job on screen, for example that a position is not live |
| `free` | Jobs the tool never charges for |
| `last_choice` | Jobs it does only when no other key can |
| `engine`, `days` | Whose searches the numbers count, and how many days one number covers for each job. Screens name every engine that is not Google |
| `day` | For free tools: the most calls sent in a day for one person. Count them yourself and give the count in `used_today()` |

### What a tool does

Write a method only for what the tool can do. A job without a method is not offered.
Each method gets one `Ask` and returns `Answer(data, cost)`. `cost` is what the tool says it used, or `None` when it does not say.

| Method | Reads from `ask` | `data` |
|---|---|---|
| `positions` | `keywords`, `domain`, `country`, `language`, `device` (desktop, mobile), `depth` | list of `{keyword, results: [{position, domain, url, title}], features, checked, live}` |
| `volume` | `keywords`, `country`, `language` | list of `{keyword, volume, difficulty, cpc, competition, intent, features, history: [{month, volume}], trend}` |
| `ideas` | `keyword`, `kind` (ideas, questions), `country`, `language`, `limit` | `{total, rows: [{keyword, volume, difficulty, cpc, competition, intent, features}]}` |
| `site_keywords` | `domain`, `country`, `language`, `limit` | `{total, rows: [... and position, before, url, traffic]}` |
| `compare` | `domain` (ours), `rival`, `country`, `language`, `limit` | `{total, rows: [... and position, url, traffic (theirs), ours, our_url]}`. Only words where we do not rank |
| `backlinks` | `domain`, `part`, `limit` | one part, see below |
| `authority` | `domain` | `{score, max, name, rank, link}`. `name` is the tool's own name for it, `link` where its terms ask for one |
| `balance` | nothing | `{left, total, resets}`. Must be a free call. Also used to check a new key |

Parts of `backlinks`:

| Part | `data` |
|---|---|
| `summary` | `{totals: {links, domains, follow, nofollow, broken, pages, new, lost, score, score_max, score_name}}`. Give the score when this answer already has it, so nobody pays twice |
| `trend` | `{trend: [{date, links, domains, new_links, lost_links, new_domains, lost_domains}]}` |
| `domains` | `{total, domains: [{domain, score, links, follow, first_seen, last_seen, new, lost}]}` |
| `links`, `new`, `lost`, `broken` | `{total, links: [{from, to, title, anchor, image, follow, score, first_seen, last_seen, new, lost, status, redirect}]}` |
| `anchors` | `{total, anchors: [{anchor, links, domains}]}` |

Rules for the values, checked in `datakeys/shapes.py`:
- Leave a value out, or give `None`, when the tool does not say. Never guess and never put 0 for unknown.
- A name that is not in the shape is an error, so spelling mistakes show up in your test.
- `cpc` is US dollars (turn cents into dollars). `difficulty` is 0 to 100. `competition` is 0 to 1.
- `trend` is only for tools that give relative months. With `history` it is worked out for you.
- `position` counts normal results only, not ads or boxes. Give all results, our own place is found for you. Only a tool that gives
  just our place sends `position` and `url` itself.
- `features` uses the names in `shapes.FEATURES`, `intent` the names in `shapes.INTENTS`. Others are dropped.
- `live` is `False` when the tool reads its own saved results, with `checked` as the day it saved them.
- Countries arrive as two capital letters (`GB`). `places.ALL[code].number` has the ISO number. Languages are like `en`.

### Cost

`cost(job, ask)` is a class method: the most one call can use, in the tool's unit, from its docs. It runs before the user agrees and must not
call anything. When the docs disagree, take the higher number. The system then:
- shows the price and starts only after the user agrees to it,
- keeps that amount from the monthly limit before the call, so two jobs at once cannot pass it,
- corrects it to `Answer.cost` when the tool says what it used,
- counts nothing for a refusal, and the full estimate when a call is cut off and may have been charged.

### Calls and errors

Use `self.call(method, path, params=..., data=...)`. It sends to `base` only, never follows redirects, and never logs or shows the tool's text, since that can
quote the key. Put the key in `headers()` or `auth()`, not in the address, unless the tool allows nothing else.
401, 402, 403, 429 and 5xx are understood. For anything else write `explain(reply)` and return one of `key_refused`, `no_credit`, `not_in_plan`,
`account` (the user must sort something out at the tool), `too_many`, `down`, `refused`, or `None` when the answer is fine. Raise `self.fail(code)` for the same reason inside a method.
"No results" is an empty list, not an error. For answers that need waiting use `self.wait(seconds)` in a loop that ends after 8 minutes.

### Terms

`Terms(source, read, note, keep_days, share, ai, consent, drop_with_key)`. `read` is the day you read them.

| Name | Meaning |
|---|---|
| `keep_days` | Results are deleted after this many days. `None`: no limit in the terms |
| `share` | May be shown on a link that opens without a login. If the terms do not clearly allow it: `False` |
| `ai` | May be given to an AI agent. Only then the volume is written to the tracked keyword, which AI agents can read |
| `consent` | The tool wants to agree in writing before its data goes into a paid product. It stays hidden until its slug is in `DATAKEYS_CONSENT` in `.env` |
| `drop_with_key` | Saved results are deleted when the key is removed |

## Full example

`datakeys/providers/rankly.py` (a made-up tool):

```python
from .base import Answer, Field, Terms, Tool, Unit

FEATURES = {"ai_answer": "ai_overview", "paa": "people_also_ask"}


class Rankly(Tool):
    slug = "rankly"
    name = "Rankly"
    website = "https://rankly.example/"
    help_url = "https://rankly.example/account/api"
    base = "https://api.rankly.example"
    brings = "Live positions and search volume."
    plan = "Every paid plan. Each question uses credits."
    fields = (Field("key", "API key", pattern=r"rk_[0-9a-f]{32}"),)
    unit = Unit("count", "credit", "credits")
    limit = 5000
    batch = {"volume": 100}
    together = 4
    gap = 0.2
    terms = Terms(source="https://rankly.example/terms", read="2026-12-24", keep_days=90, share=False, ai=True,
                  note="Results may be kept for 90 days. No showing them to the public.")

    def headers(self):
        return {"Authorization": f"Bearer {self.values['key']}"}

    # they answer 200 with an error inside
    def explain(self, reply):
        if isinstance(reply.data, dict) and reply.data.get("error") == "out_of_credits":
            return "no_credit"
        return None

    @classmethod
    def cost(cls, job, ask):
        return {"positions": 2 * (ask.depth / 10), "volume": len(ask.keywords), "balance": 0}[job]

    def balance(self, ask):
        got = self.call("GET", "/v1/account").data
        return Answer({"left": got["credits_left"], "total": got["credits"]})

    def positions(self, ask):
        word = ask.keywords[0]
        got = self.call("GET", "/v1/serp", params={"q": word, "gl": ask.country.lower(), "hl": ask.language,
                                                   "device": ask.device, "num": ask.depth}).data
        rows = [{"position": r["rank"], "domain": r["host"], "url": r["link"], "title": r["title"]} for r in got["organic"]]
        return Answer([{"keyword": word, "results": rows, "features": [FEATURES.get(b) for b in got["blocks"]]}],
                      got["credits_used"])

    def volume(self, ask):
        got = self.call("POST", "/v1/volume", data={"keywords": list(ask.keywords), "country": ask.country}).data
        return Answer([{"keyword": r["keyword"], "volume": r["searches"], "cpc": r["cpc_cents"] / 100} for r in got["items"]])
```

`datakeys/tests/test_rankly.py`:

```python
from django.test import SimpleTestCase

from datakeys.providers.base import Reply
from datakeys.providers.rankly import Rankly

from .case import ToolChecks

# copied from https://rankly.example/docs, 2026-12-24
SERP = {"organic": [{"rank": 1, "host": "a.example", "link": "https://a.example/", "title": "A"},
                    {"rank": 2, "host": "www.mine.example", "link": "https://www.mine.example/x", "title": "Mine"}],
        "blocks": ["paa"], "credits_used": 2}


class RanklyTests(ToolChecks, SimpleTestCase):
    tool = Rankly
    values = {"key": "rk_" + "0a" * 16}

    def test_positions(self):
        answer = self.ask("positions", {"/v1/serp": SERP}, keywords=("shoes",), domain="mine.example", country="GB")
        row = answer.data[0]
        self.assertEqual((row["position"], row["url"], answer.cost), (2, "https://www.mine.example/x", 2))
        self.assertEqual(row["features"], ["people_also_ask"])
        self.assertEqual(self.sent[0]["params"]["gl"], "gb")

    def test_errors(self):
        for reply, code in ((Reply(401), "key_refused"), (Reply(429), "too_many"),
                            (Reply(200, {}, {"error": "out_of_credits"}), "no_credit")):
            self.assertEqual(self.refused("positions", {"/v1/serp": reply}, keywords=("a",)), code)
```

`ToolChecks` adds `test_contract`: addresses, terms, a price for every job, no long dashes in the words on screen.
For a tool that answers later, give a list of `Reply` for one path: they are sent in turn.

## Tools

Read from each tool's own pages on 24 December 2026. Look again before you change an adapter.

| Tool | Who can use its API | Where the key is | Unit | What is free |
| --- | --- | --- | --- | --- |
| DataForSEO | Everyone, by adding credit. No plan. | app.dataforseo.com/api-access, login and API password | US dollars | Reading the balance |
| SE Ranking | Every current plan, with credits each month | online.seranking.com/admin.api.dashboard.html | credits | Reading the balance, fetching a finished check |
| Ahrefs | Lite and higher. Competitor gap: Enterprise | app.ahrefs.com/account/api-keys, owners and admins | units | Reading the balance, Domain Rating |
| Semrush | SEO Business with bought units, SEO API plan, Semrush One Advanced | semrush.com/accounts/api-keys/active | units | The list of countries, used to check the key |
| Keywords Everywhere | Every plan with credits, Bronze included | On the account page at keywordseverywhere.com, under API | credits | Reading the balance |
| Open Page Rank | Paid Keywords Everywhere plans. A free key works from one internet address only | keywordseverywhere.com/account/openpagerank | domains | Reading the balance |
| KeywordTool.io | Starter and higher, and the older API plans | keywordtool.io/pro | requests: one takes up to 1,000 keywords | Reading what is left |
| KeywordsPeopleUse | All paid plans, 15 free credits to try | keywordspeopleuse.com/settings, starts with sk_ | credits: one per search | Nothing, so a key is not checked when saved |
| DomDetailer | Any account with credits | On the account page | credits: one per list, up to 5,000 rows | Reading the balance |
| Semust | Any account with a balance | API Access page, username and password | US dollars: 0.01 a keyword, about 0.03 for 100 rows | Checking the key |
| SerpApi | Every plan, also the free one | serpapi.com/manage-api-key | searches, one for 10 results | Reading the balance, a repeated search within an hour |
| SearchApi | Every plan | searchapi.io, on the account page after logging in | searches, one for a keyword at any depth | Reading the balance (their pages do not state a price) |
| Scrapingdog | Every plan, also the free one | api.scrapingdog.com/dashboard | credits, 5 for 10 results, 10 on a phone | Reading the balance (their pages do not state a price) |
| HasData | Every plan, also the free one | app.hasdata.com, account settings | credits, 10 for 10 results | Reading the balance, fetching a finished search again |
| Zenserp | Every plan, also the free one | app.zenserp.com | searches, one for 10 results | Reading the balance (their pages do not state a price) |
| Serpstack | Every plan, also the free one | serpstack.com, in the dashboard | requests, one for 10 results | Nothing, so the key is saved without a check |
| Bing searches | Everyone with a Bing Webmaster Tools account | Bing Webmaster Tools, Settings, API access. A connected Bing needs no key | questions | Everything |
| Peec AI | Pro, Advanced, Enterprise and agency plans. Starter has no API access | app.peec.ai/api-keys, under Company. The project id is in the address bar | requests | Listing projects, used to check the key |

Things to know:

- DataForSEO: `positions` is asked live. The answer carries its real price, which replaces the estimate.
- SE Ranking: `positions` is a task that is read again every 5 seconds, for 8 minutes at most. Their pages give two prices for
  `volume` (10 credits a keyword, or 100 a call), so the higher one is used. The United Kingdom is `uk`.
- Ahrefs: a call costs at least 50 units. Fields used to filter or sort are counted too. `positions` is the last page Ahrefs
  saved, so it is `live: False` and `last_choice`. The real price comes in the header `x-api-units-cost-total-actual`.
- Semrush: `positions` is a monthly copy, so `live: False` and `last_choice`. `volume` takes one keyword a call. Keyword
  reports call the United Kingdom `UK`, all others `GB`. No call gives the balance, so none is shown.
- Keywords Everywhere: seven countries only (`uk` for the United Kingdom), others are refused before the call. `ideas` gives words without
  numbers and without a country, and has no questions. `domains` costs 5 credits a row, `links` 1.
- Open Page Rank: the server's address is the one they see. They allow one free account for each address, so only one free key
  works on each server. The refusal shows as `account`. Its count of linking domains is weighted, so it is not shown as a count.
- KeywordTool.io: nearly every error is an HTTP 404 with a number in `error.code`. `notice.code` 10 means some words are missing and the
  request was free. Requests are counted per day, not per month, and shared with their website. `analyze-competitors` gives words Google
  connects with a page, not words it ranks for, so there is no `site_keywords`.
- KeywordsPeopleUse: 5 calls a minute and 1,000 a day. HTTP 429 means too fast or no credit, only the text says which. No call gives the balance.
  Ideas come from their Keyword Generator (11 languages), questions from People also ask.
- DomDetailer: only their own index is read. The same key also gives Moz and Majestic numbers, left out because Moz and Majestic want to be asked.
  They want an `app` name in every call, ours is RankByData. HTTP 404 means the key is unknown.
- Semust: a slow call gives HTTP 202, then `/tasks/<id>` is read every 10 seconds for two minutes. A language it does not know comes back in Turkish, so
  that answer is refused. An API user can be closed to other server addresses, shown as an account problem. No price for a search results page is
  on their site, so there are no `positions`. Linking websites and link texts have no sample answer, so they are left out.
- Bing searches: the numbers are searches on Bing, not Google, so it is `last_choice` and never fills in the volume of a tracked
  keyword. A user who connected Bing has it without a key: `binglink` saves a signed reference to their connection as the
  key. `volume` is the last 4 weeks added up. `backlinks` works for the user's own verified sites only. Microsoft names no
  limits, so Rank by Data sends one call a second and 2,000 a day for one user. A key goes to `ssl.bing.com`, a sign-in to
  `www.bing.com` (learn.microsoft.com/en-us/bingwebmaster/api-protocols and /oauth2). Error 17 is not in Microsoft's list but is
  sent when an address asks too much. A word it does not know has an empty `Query` or no rows.

| Tool | Days kept here | Shared links | AI agents | Needs their consent | Terms |
| --- | --- | --- | --- | --- | --- |
| DataForSEO | 400 | yes | yes | no | https://dataforseo.com/terms-of-service |
| SE Ranking | 400 | no | no | yes, in writing (2.2 B, 8.2) | https://seranking.com/legal/api-terms-of-service.html |
| Ahrefs | 30, gone with the key | no | no | no, but see below | https://docs.ahrefs.com/ahrefs-connect/docs/terms-of-service.md |
| Semrush | 30, gone with the key | no | no | no | https://www.semrush.com/company/legal/terms-of-service/ |
| Keywords Everywhere | 400 | no | yes | no | https://keywordseverywhere.com/terms.html |
| Open Page Rank | 400 | no | yes | no | https://keywordseverywhere.com/terms.html |
| KeywordTool.io | 400 | no | yes | no | https://keywordtool.io/terms-service and https://keywordtool.io/fair-usage |
| KeywordsPeopleUse | 400 | no | yes | no | https://keywordspeopleuse.com/terms |
| DomDetailer | 400 | no | no | no, other tools may ask people for a key (https://domdetailer.com/integrations) | https://domdetailer.com/terms |
| Semust | 400 | no | no | no | https://semust.com/en/terms-of-service |
| SerpApi | 400 | no | no | no, but no reselling or passing on (2) | https://serpapi.com/legal |
| SearchApi | 400 | no | no | no, but no passing on to others | https://www.searchapi.io/legal/terms |
| Scrapingdog | 400 | yes | yes | no | https://www.scrapingdog.com/terms/ |
| HasData | 400 | yes | yes | no | https://hasdata.com/terms-of-service |
| Zenserp | 400 | no | no | no, but using it for somebody else needs a written agreement with them (2a) | https://www.ideracorp.com/legal/APILayer |
| Serpstack | 400 | no | no | no, but using it for somebody else needs a written agreement with them (2a) | https://www.ideracorp.com/legal/APILayer |
| Bing searches | 90, gone with the key | no | no | no | https://www.microsoft.com/en-us/servicesagreement, named as the API's terms on learn.microsoft.com/en-us/bingwebmaster. No rule about keeping results was found in it, so the careful choice is used. |
| Peec AI | 400, gone with the key | no | no | yes, in writing (1.5 c, 1.3) | https://peec.ai/terms |

- SE Ranking is off until you set `DATAKEYS_CONSENT=seranking`. Its terms want written consent before the data goes into a paid product.
- Peec AI is off until you set `DATAKEYS_CONSENT=peecai`. Its terms forbid building a competing product (1.5 c) and
  allow internal business use only (1.3), so read them and decide for yourself before you turn it on.
- Ahrefs has an official way for apps, Ahrefs Connect, where they approve the app first. Your own API key works
  without it.
- Ahrefs Domain Rating must always be shown as "Domain Rating by Ahrefs" with a link to ahrefs.com
  (https://ahrefs.com/legal/domain-rating-license).
- Semrush allows results to be kept for one month and not to be given to an AI agent (3.3).
- Peec AI reads prompts Peec already runs, it does not run them. One job is three calls: the project's brands to find
  your own, the brands report grouped by prompt, then the wording of each prompt. The window is the last 28 days.
  200 calls a minute for one project. Peec never says what a call used, so the estimate stands.
