from collections import namedtuple

SEARCH, PERSON, TRAINING, OTHER = "search", "person", "training", "other"
PURPOSES = {
    SEARCH: ("Search and answers", "Reads pages so they can show up in search results and AI answers"),
    PERSON: ("A person asking", "Someone asked an assistant, and it opened your page to answer"),
    TRAINING: ("Training", "Collects pages to train AI models"),
    OTHER: ("Other work", "Their maker names neither search nor training"),
}

# word: user agent, book: ranges.py
Bot = namedtuple("Bot", "id name company purpose word book")
# first word found wins
BOTS = [Bot(*row) for row in (
    ("oai-searchbot", "OAI-SearchBot", "openai", SEARCH, "OAI-SearchBot", "openai-search"),
    ("chatgpt-user", "ChatGPT-User", "openai", PERSON, "ChatGPT-User", "openai-user"),
    ("gptbot", "GPTBot", "openai", TRAINING, "GPTBot", "openai-gptbot"),
    ("claude-searchbot", "Claude-SearchBot", "anthropic", SEARCH, "Claude-SearchBot", "anthropic"),
    ("claude-user", "Claude-User", "anthropic", PERSON, "Claude-User", "anthropic"),
    ("claude-agent", "Claude-Agent", "anthropic", PERSON, "Claude-Agent", "anthropic-agent"),
    ("claudebot", "ClaudeBot", "anthropic", TRAINING, "ClaudeBot", "anthropic"),
    ("perplexity-user", "Perplexity-User", "perplexity", PERSON, "Perplexity-User", "perplexity-user"),
    ("perplexitybot", "PerplexityBot", "perplexity", SEARCH, "PerplexityBot", "perplexity-bot"),
    ("google-notebook", "Gemini Notebook", "google", PERSON, "Google-GeminiNotebook", "google-user"),
    ("google-notebooklm", "NotebookLM", "google", PERSON, "Google-NotebookLM", "google-user"),
    ("google-agent", "Google-Agent", "google", PERSON, "Google-Agent", "google-agent"),
    ("google-vertex", "Google-CloudVertexBot", "google", OTHER, "Google-CloudVertexBot", "google-common"),
    ("googleother", "GoogleOther", "google", OTHER, "GoogleOther", "google-common"),
    ("googlebot", "Googlebot", "google", SEARCH, "Googlebot", "google-common"),
    ("bingbot", "Bingbot", "microsoft", SEARCH, "bingbot", "microsoft"),
    ("mistral-user", "MistralAI-User", "mistral", PERSON, "MistralAI-User", "mistral-user"),
    ("mistral-index", "MistralAI-Index", "mistral", SEARCH, "MistralAI-Index", "mistral-index"),
    ("mistral-training", "MistralAI-Training", "mistral", TRAINING, "MistralAI-Training", ""),
    ("applebot", "Applebot", "apple", SEARCH, "Applebot", "apple"),
    ("duckassistbot", "DuckAssistBot", "duckduckgo", PERSON, "DuckAssistBot", "duckduckgo"),
    ("duckduckbot", "DuckDuckBot", "duckduckgo", SEARCH, "DuckDuckBot", "duckduckgo"),
    ("amzn-searchbot", "Amzn-SearchBot", "amazon", SEARCH, "Amzn-SearchBot", "amazon-search"),
    ("amzn-user", "Amzn-User", "amazon", PERSON, "Amzn-User", "amazon-user"),
    ("amazonbot", "Amazonbot", "amazon", TRAINING, "Amazonbot", "amazon-bot"),
    ("meta-fetcher", "Meta-ExternalFetcher", "meta", PERSON, "meta-externalfetcher", ""),
    ("meta-index", "Meta-WebIndexer", "meta", SEARCH, "meta-webindexer", ""),
    ("meta-agent", "Meta-ExternalAgent", "meta", TRAINING, "meta-externalagent", ""),
    ("facebookbot", "FacebookBot", "meta", TRAINING, "FacebookBot", ""),
    ("bytespider", "Bytespider", "bytedance", TRAINING, "Bytespider", ""),
    ("ccbot", "CCBot", "commoncrawl", TRAINING, "CCBot", "commoncrawl"),
    ("yandexbot", "YandexBot", "yandex", SEARCH, "YandexBot", ""),
    ("baiduspider", "Baiduspider", "baidu", SEARCH, "Baiduspider", ""),
)]
# incomplete lists, misses prove nothing
OPEN = {"claudebot", "claude-searchbot", "claude-user", "google-notebook", "google-notebooklm", "google-vertex"}
BY_ID = {b.id: b for b in BOTS}
COMPANIES = {
    "openai": "OpenAI", "anthropic": "Anthropic", "perplexity": "Perplexity", "google": "Google", "microsoft": "Microsoft",
    "mistral": "Mistral", "apple": "Apple", "duckduckgo": "DuckDuckGo", "amazon": "Amazon", "meta": "Meta",
    "bytedance": "ByteDance", "commoncrawl": "Common Crawl", "yandex": "Yandex", "baidu": "Baidu",
}
WORDS = [(b.word.lower(), b) for b in BOTS]
# every word above has one
HINTS = ("bot", "-user", "google-", "googleother", "claude-", "mistral", "spider", "meta-")


def find(agent):
    agent = agent.lower()
    for word, bot in WORDS:
        if word in agent:
            return bot
    return None
