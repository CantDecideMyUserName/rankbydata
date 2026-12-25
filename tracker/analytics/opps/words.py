import re
from functools import lru_cache

WORD = re.compile(r"[^\W_]+")
YEAR = re.compile(r"(?<!\d)(199\d|20\d\d)(?!\d)")
SPAN = re.compile(r"(?<!\d)(20\d\d)\s?[-/]\s?(\d\d)(?!\d)")
# "award 2020" is a name
NAMED = re.compile(r"\b(?:acts?|awards?|bill|codes?|orders?|regulations?|standards?|directive|iso)\s+(?:\d+[:-])?(?:19|20)\d\d\b")
SITE_NAME = re.compile(r"(?:https?:|www\.|\b[\w-]+\.(?:com|net|org|info|io|app|co|gov|edu|ac|uk|au|us|nz|ca|ie|in|eu|de|fr"
                       r"|es|it|nl)\b)", re.I)
OPERATOR = re.compile(r"(?:^|\s)-?(?:site|inurl|intitle|intext|filetype|related|cache):|\s-\"|^\"[^\"]+\"$", re.I)
CODE = re.compile(r"(?=[a-z0-9]*[a-z])(?=[a-z0-9]*\d)[a-z]{2,6}\d{1,6}[a-z]?")
STOP = frozenset(
    "a an and any are as at be been before by can cant did do does doesnt dont for from get has have how i if in into is "
    "isnt it its me much many my need no not of off on or our out over per should so than that the their them then there "
    "these they this to too up us was we were what whats when where which who whom whos why will with without would you "
    "your yours vs versus im ive am about after also just like make s t".split())
# "yes please", "how much is it"
TALK = frozenset(
    "a am an and are do does hello hey hi how i is it its many me much my no nope of ok okay or please so sure thank "
    "thanks that the they this we what when where which who why yeah yep yes you your".split())
# large sites used as a filter word
# words that name no topic
GENERIC = frozenset("list advice update updated latest today amount info information explain explained meaning mean "
                    "definition guide rule rules example examples best new current online free full complete work works "
                    "apply applies applying different difference between good way ways big old go going take takes "
                    "want still million thousand pound pounds dollar dollars people someone every other others thing things first uk usa us australia australian "
                    "british america american india".split())
PLATFORMS = frozenset("reddit youtube amazon ebay etsy facebook instagram tiktok pinterest wikipedia quora linkedin "
                      "chatgpt".split())


def plain(q):
    return q.lower().replace("’", "'").replace("'", "")


@lru_cache(maxsize=4096)
def _words(q):
    return tuple(WORD.findall(plain(q)))


def words(q):
    return list(_words(q))


@lru_cache(maxsize=65536)
def stem(w):
    if len(w) < 4 or not w.isascii() or w.isdigit():
        return w
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    for end in ("able", "ment"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            return w[: -len(end)]
    for end in ("ing", "ed"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            w = w[: -len(end)]
            if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
                w = w[:-1]
            break
    return w[:-1] if w.endswith("e") and len(w) > 3 else w


@lru_cache(maxsize=65536)
def stems(q):
    ws = words(q)
    kept = [stem(w) for w in ws if w not in STOP]
    return frozenset(kept or ws)


# amounts and filler left out
@lru_cache(maxsize=65536)
def topic(q):
    return frozenset(stem(w) for w in words(q) if w not in STOP and w not in GENERIC and not w[0].isdigit())


def alike(a, b):
    return a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))


# same words, any order or spelling
@lru_cache(maxsize=65536)
def same(q):
    return " ".join(sorted(stems(q)))


def squash(text):
    return "".join(words(text))


def years(q):
    if "19" not in q and "20" not in q:
        return []
    q = NAMED.sub(" ", q.lower())
    out = [int(y) for y in YEAR.findall(q)]
    out += [int(a) // 100 * 100 + int(b) for a, b in SPAN.findall(q)]
    return out


def script(text):
    if text.isascii():
        return any(map(str.isalpha, text))
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c < "\u0250" or "\u1e00" <= c < "\u1f00" for c in letters) * 2 >= len(letters)


def path_words(url):
    path = re.sub(r"^https?://[^/]+", "", url).split("?")[0].split("#")[0]
    return [w for w in words(path.replace("%20", " ")) if w not in ("html", "htm", "php", "index")]


# jump links are the same page
def page_url(url):
    return url.split("#", 1)[0]


def acronyms(ws):
    return {"".join(w[0] for w in part[a:b]) for part in (ws, [w for w in ws if w not in STOP])
            for a in range(len(part)) for b in range(a + 2, len(part) + 1)}
