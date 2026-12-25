import re
from datetime import timedelta

from django.db.models import Sum

from tracker.analytics.dates import data_bounds
from tracker.analytics.opps.words import STOP
from tracker.models import GscQueryDay

from . import mentions

DAYS = 90
# searches read before picking
READ = 4000
SHOW, TOPICS = 18, 6
WORDS = 16
ASKS = re.compile(
    r"^(how|what|whats|which|who|whos|where|when|why|is|are|can|could|do|does|should|will|would|"
    r"como|cómo|que|qué|cual|cuál|donde|dónde|cuanto|cuánto|quien|quién|"
    r"comment|quel|quelle|quels|quelles|combien|pourquoi|où|"
    r"wie|was|welche|welcher|welches|wo|warum|wer|wann|"
    r"come|quale|quali|quanto|dove|perché|hoe|wat|welke|waar|waarom|qual|quais|onde|quando)\b", re.I)
# people compare before they buy
CHOICE = re.compile(r"\b(best|top \d+|cheapest|vs|versus|alternatives?|compared?|comparison|reviews?|recommended|"
                    r"mejor|mejores|meilleure?s?|besten?|migliori?|beste|melhor|melhores)\b", re.I)
ODD = re.compile(r"https?:|www\.|\b(site|inurl|intitle|cache):|[\"<>{}|\\^`~=]|\d{6,}")


def _say(text):
    text = re.sub(r"\bi\b", "I", text[0].upper() + text[1:])
    return f"{text}?" if ASKS.match(text) and not text.endswith("?") else text


def _key(text):
    words = re.findall(r"\w+", text.lower())
    # "when" and "how" ask different things
    return {w.rstrip("s") for w in words if w not in STOP} | {w for w in words[:1] if ASKS.match(text)}


def _near(key, seen):
    return any(len(key & s) >= 0.75 * len(key | s) for s in seen)


# searches people already find the site with
def suggest(site, names, have=()):
    _, through = data_bounds(site)
    if through is None:
        return []
    rows = (GscQueryDay.objects.filter(site=site, date__gt=through - timedelta(days=DAYS), date__lte=through)
            .order_by().values_list("query").annotate(i=Sum("impressions"), c=Sum("clicks")).order_by("-i", "-query")[:READ])
    known = mentions.Names(site.domain, [n.lower() for n in names])
    taken, old = [_key(t) for t in have], re.compile(r"\b20\d\d\b")
    asked, topics = [], []
    for query, shown, clicks in rows:
        text = " ".join(query.split()).rstrip("?").strip()
        # naming the site is no test
        if len(text) > 200 or len(text.split()) > WORDS or ODD.search(text) or text in known:
            continue
        # last year's question
        if any(int(y) < through.year for y in old.findall(text)):
            continue
        asks, key = bool(ASKS.match(text) or CHOICE.search(text)) and len(text.split()) > 2, _key(text)
        rows, most = (asked, SHOW) if asks else (topics, TOPICS)
        if len(rows) == most or not key or _near(key, taken):
            continue
        taken.append(key)
        rows.append({"text": _say(text) if asks else f'Which websites are best for "{text}"?', "search": text,
                     "impressions": shown, "clicks": clicks, "topic": not asks})
    return asked + topics
