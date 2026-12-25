import re
from dataclasses import dataclass

from competitors.fetch import Robots

SEARCH, PERSON, TRAINING = "search", "person", "training"
NAMED = re.compile(r"^\s*user[- ]?agent\s*:?\s*([^#\r\n]+)", re.I | re.M)
TOKEN = re.compile(r"[a-z_-]+")


@dataclass(frozen=True)
class Bot:
    name: str
    company: str
    job: str
    does: str
    docs: str
    # may open pages anyway
    free: bool = False
    # not named: follows this one
    like: str = ""


OPENAI = "https://developers.openai.com/api/docs/bots"
ANTHROPIC = "https://support.claude.com/en/articles/8896518"
GOOGLE = "https://developers.google.com/crawling/docs/crawlers-fetchers/google-common-crawlers"
BING = "https://www.bing.com/webmasters/help/webmaster-guidelines-30fba23a"
PERPLEXITY = "https://docs.perplexity.ai/docs/resources/perplexity-crawlers"
META = "https://developers.facebook.com/documentation/sharing/webmasters/web-crawlers"
APPLE = "https://support.apple.com/en-us/119829"
AMAZON = "https://developer.amazon.com/docs/amazonbot/amazonbot"
MISTRAL = "https://docs.mistral.ai/robots"

# companies' docs, 24 Dec 2026
BOTS = [
    Bot("OAI-SearchBot", "OpenAI", SEARCH, "Finds pages to show in ChatGPT search.", OPENAI),
    Bot("ChatGPT-User", "OpenAI", PERSON, "Opens a page when someone asks ChatGPT about it.", OPENAI, True),
    Bot("GPTBot", "OpenAI", TRAINING, "Collects pages that may be used to train OpenAI's models.", OPENAI),
    Bot("Claude-SearchBot", "Anthropic", SEARCH, "Reads pages for the search results in Claude.", ANTHROPIC),
    Bot("Claude-User", "Anthropic", PERSON, "Opens a page when someone asks Claude a question.", ANTHROPIC),
    Bot("ClaudeBot", "Anthropic", TRAINING, "Collects pages that may be used to train Claude.", ANTHROPIC),
    Bot("Googlebot", "Google", SEARCH, "Reads pages for Google Search, with its AI Overviews and AI Mode.", GOOGLE),
    Bot("Google-Extended", "Google", TRAINING,
        "Not a visitor, only a name in robots.txt. It says if Google may train Gemini on your pages and use them in "
        "Gemini's answers. Google Search does not look at it.",
        "https://developers.google.com/crawling/docs/google-extended"),
    Bot("Bingbot", "Microsoft", SEARCH, "Reads pages for Bing and for the answers in Copilot.", BING),
    Bot("PerplexityBot", "Perplexity", SEARCH, "Finds pages to show and link in Perplexity. Not used for training.",
        PERPLEXITY),
    Bot("Perplexity-User", "Perplexity", PERSON, "Opens a page when someone asks Perplexity a question.", PERPLEXITY,
        True),
    Bot("Meta-WebIndexer", "Meta", SEARCH, "Reads pages so Meta AI can name and link them in its answers.", META),
    Bot("Meta-ExternalFetcher", "Meta", PERSON, "Opens a link when someone asks for it in a Meta product.", META, True),
    Bot("Meta-ExternalAgent", "Meta", TRAINING, "Collects pages to train Meta's models or improve its products.", META),
    Bot("Applebot", "Apple", SEARCH, "Reads pages for Siri, Spotlight and Safari.", APPLE, like="Googlebot"),
    Bot("Applebot-Extended", "Apple", TRAINING,
        "Not a visitor, only a name in robots.txt. It says if Apple may train its models on the pages Applebot read.",
        APPLE),
    Bot("Amzn-SearchBot", "Amazon", SEARCH, "Reads pages for search in Amazon products such as Alexa.", AMAZON,
        like="Googlebot"),
    Bot("Amzn-User", "Amazon", PERSON, "Opens a page when someone asks Alexa something new.", AMAZON, True),
    Bot("Amazonbot", "Amazon", TRAINING, "Collects pages for Amazon's products, and may use them to train its models.",
        AMAZON),
    Bot("MistralAI-Index", "Mistral", SEARCH, "Reads pages for the search in Mistral's assistant.", MISTRAL),
    Bot("MistralAI-User", "Mistral", PERSON, "Opens a page when someone asks Mistral's assistant a question.", MISTRAL),
    Bot("MistralAI-Training", "Mistral", TRAINING, "Collects pages to train Mistral's models.", MISTRAL),
    Bot("DuckAssistBot", "DuckDuckGo", SEARCH, "Reads pages for DuckDuckGo's AI answers, which name their sources.",
        "https://duckduckgo.com/duckduckgo-help-pages/results/duckassistbot"),
    Bot("CCBot", "Common Crawl", TRAINING, "Makes a free copy of the web that companies and researchers can use.",
        "https://commoncrawl.org/faq"),
]


# exact names only, unlike the parser
def _named(text):
    out = {}
    for raw in NAMED.findall(text):
        token = TOKEN.match(raw.strip().lower())
        if token:
            out.setdefault(token[0], raw.strip())
    return out


def read(text, urls):
    rules, named, seen = Robots.parse(text), _named(text), {}
    out = {}
    for bot in BOTS:
        by = next((n for n in (bot.name, bot.like) if n.lower() in named), "")
        group = named[by.lower()] if by else "*"
        if group not in seen:
            seen[group] = sum(1 for url in urls if not rules.can_fetch(url, group))
        out[bot.name] = {"out": seen[group], "by": by}
    return out


def shut(found, pages):
    return pages > 0 and found["out"] * 2 >= pages


def notes(f):
    if f.rules_text is None:
        return {"state": "failed" if f.why["robots"] == "robots_failed" else "unread"}
    return {"state": "read" if f.rules_text else "none", "pages": len(f.asked), "bots": f.bots}


def summary(notes):
    if "bots" not in notes:
        return {"state": notes.get("state", "unread"), "bots": []}
    rows = [{"name": b.name, "company": b.company, "job": b.job, "does": b.does, "docs": b.docs, "free": b.free,
             "out": found["out"], "by": found["by"],
             "state": "in" if not found["out"] else "out" if shut(found, notes["pages"]) else "part"}
            for b in BOTS if (found := notes["bots"].get(b.name))]
    return {"state": notes["state"], "pages": notes["pages"], "bots": rows}
