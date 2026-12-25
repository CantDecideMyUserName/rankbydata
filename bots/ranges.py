import ipaddress
import json
import logging
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import urlsplit

from django.utils import timezone

from competitors import fetch

from .catalogue import OPEN
from .models import FAKE, REAL, SAYS, BotRange

log = logging.getLogger(__name__)
GOOGLE = "https://developers.google.com/static/crawling/ipranges/"
AMAZON = "https://amzndevresources.com/amazonbot/"
# published by each company, read 2026-12-25
LISTS = {
    "openai-gptbot": "https://openai.com/gptbot.json",
    "openai-search": "https://openai.com/searchbot.json",
    "openai-user": "https://openai.com/chatgpt-user.json",
    "anthropic": "https://claude.com/crawling/bots.json",
    "anthropic-agent": "https://claude.com/.well-known/sail",
    "perplexity-bot": "https://www.perplexity.ai/perplexitybot.json",
    "perplexity-user": "https://www.perplexity.ai/perplexity-user.json",
    "google-common": GOOGLE + "common-crawlers.json",
    "google-user": GOOGLE + "user-triggered-fetchers-google.json",
    "google-agent": GOOGLE + "user-triggered-agents.json",
    "microsoft": "https://www.bing.com/toolbox/bingbot.json",
    "apple": "https://search.developer.apple.com/applebot.json",
    "duckduckgo": "https://duckduckgo.com/duckduckbot.json",
    "mistral-user": "https://mistral.ai/mistralai-user-ips.json",
    "mistral-index": "https://mistral.ai/mistralai-index-ips.json",
    "commoncrawl": "https://index.commoncrawl.org/ccbot.json",
    "amazon-bot": AMAZON + "amazonbot-ip-addresses.json",
    "amazon-search": AMAZON + "searchbot-ip-addresses.json",
    "amazon-user": AMAZON + "amznuser-ip-addresses.json",
    # stands in front of the site
    "cloudflare": "https://api.cloudflare.com/client/v4/ips",
}
PROXY, AGENT = "cloudflare", "anthropic-agent"
FRESH = timedelta(hours=20)
MOST = 3 * 1024 * 1024
SECONDS = 20


def _nets(found):
    out = []
    for text in found:
        net = ipaddress.ip_network(str(text).strip(), strict=False)
        # nobody owns half the internet
        if net.prefixlen < (8 if net.version == 4 else 19):
            raise ValueError("too wide")
        out.append(str(net))
    if not out:
        raise ValueError("empty")
    return sorted(set(out))


def parse(key, raw):
    if key == AGENT:
        data = tomllib.loads(raw.decode())
        names = {n for s in data["services"] if s["name"] == "Claude-Agent" for n in s["prefix_sets"]}
        return _nets(p for s in data["prefix_sets"] if s["name"] in names
                     for p in s.get("ipv4_prefixes", []) + s.get("ipv6_prefixes", []))
    data = json.loads(raw)
    if key == PROXY:
        return _nets(data["result"]["ipv4_cidrs"] + data["result"]["ipv6_cidrs"])
    return _nets(p.get("ipv4Prefix") or p.get("ipv6Prefix") for p in data["prefixes"])


def _read(item):
    key, url = item
    host = urlsplit(url).hostname
    try:
        fetcher = fetch.Fetcher({host}, delay=0)
        fetcher.deadline = fetcher.clock() + SECONDS
        r = fetcher.get(url, max_bytes=MOST, robots=False)
        if r.status != 200 or r.error:
            raise ValueError(r.error or r.status)
        return key, parse(key, r.content)
    except Exception as e:  # noqa: BLE001
        log.warning("bot address list %s: %s", key, type(e).__name__)
        return key, None


def refresh(age=FRESH):
    now = timezone.now()
    fresh = set(BotRange.objects.filter(fetched__gt=now - age).values_list("key", flat=True))
    todo = [(k, u) for k, u in LISTS.items() if k not in fresh]
    if not todo:
        return 0
    # threads fetch, only this one saves
    with ThreadPoolExecutor(6) as pool:
        found = list(pool.map(_read, todo))
    for key, nets in found:
        if nets:
            BotRange.objects.update_or_create(key=key, defaults={"nets": nets, "fetched": now})
    return sum(1 for _, nets in found if nets)


def address(text):
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    return ip.ipv4_mapped or ip if ip.version == 6 else ip


class Book:
    # which lists hold an address
    def __init__(self, rows=None):
        self.nets, self.known, self._seen = {4: {}, 6: {}}, set(), {}
        rows = BotRange.objects.values_list("key", "nets") if rows is None else rows
        for key, nets in rows:
            self.known.add(key)
            for text in nets:
                net = ipaddress.ip_network(text)
                self.nets[net.version].setdefault(net.prefixlen, {}).setdefault(int(net.network_address), set()).add(key)

    def of(self, ip):
        out, n, width = set(), int(ip), ip.max_prefixlen
        for length, found in self.nets[ip.version].items():
            out |= found.get(n >> (width - length) << (width - length), set())
        return out

    def _proof(self, bot, text):
        ip = address(text)
        if ip is None or not ip.is_global:
            return SAYS
        lists = self.of(ip)
        if bot.book in lists:
            return REAL
        # a proxy hides the real address
        return SAYS if PROXY in lists or bot.id in OPEN else FAKE

    def proof(self, bot, text):
        if bot.book not in self.known:
            return SAYS
        found = self._seen.get((bot.id, text))
        if found is None:
            if len(self._seen) > 100_000:
                self._seen.clear()
            found = self._seen[bot.id, text] = self._proof(bot, text)
        return found
