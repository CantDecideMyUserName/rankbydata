import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_URL = 600
LINK = re.compile(r"\[([^\[\]]*)\]\((https?://[^\s()<>]+(?:\([^\s()<>]*\)[^\s()<>]*)*)(?:\s+\"[^\"]*\")?\)")
BARE = re.compile(r"https?://[^\s<>\"'`\])}|*]+", re.I)
# links in brackets are only sources
NOTED = re.compile(r"[(\[]\s*(?:\[[^\[\]]*\]\(https?://[^\s()]+(?:\([^\s()]*\)[^\s()]*)*\)[\s,;]*)+[)\]]")
NUMBER = re.compile(r"\s*\[(?:web:)?\d+\]\(https?://[^\s()]+(?:\([^\s()]*\)[^\s()]*)*\)")

HEAD = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
NUMBERED = re.compile(r"^(\d{1,3})[.):]\s+(.*)$")
BOLD_NUMBER = re.compile(r"^(?:\*\*|__)\s*(\d{1,3})[.):]\s+(.*)$")
ITEM = re.compile(r"^(\s*)(?:(\d{1,3})[.)]|[-*+\u2022])\s+(.*)$")
BOLD = re.compile(r"^(?:\*\*|__)(.+?)(?:\*\*|__)")
HR = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")


def host_of(url):
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def is_own(url, domain):
    host, domain = host_of(url), domain.lower().removeprefix("www.")
    return host == domain or host.endswith(f".{domain}")


def tidy(url):
    # tracking parts the company adds
    try:
        p = urlsplit(url.strip().rstrip(".,;:!?"))
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.hostname:
        return ""
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not k.startswith("utm_")])
    url = urlunsplit((p.scheme, p.netloc, p.path, query, "" if ":~:" in p.fragment else p.fragment))
    return url if len(url) <= MAX_URL else ""


def links(text):
    found = {}
    for m in LINK.finditer(text):
        label = "" if re.fullmatch(r"(?:web:)?\d+", m[1].strip()) else m[1].strip()
        found.setdefault(tidy(m[2]), label)
    for m in BARE.finditer(LINK.sub(" ", text)):
        found.setdefault(tidy(m[0]), "")
    found.pop("", None)
    return [{"url": u, "title": t[:200]} for u, t in found.items()]


def plain(text):
    text = NUMBER.sub("", NOTED.sub(" ", text))
    text = LINK.sub(lambda m: m[1] or host_of(m[2]), text)
    return BARE.sub(lambda m: host_of(m[0]), text)


class Names:
    def __init__(self, domain, names=()):
        host = re.escape(domain.lower().removeprefix("www."))
        self.host = re.compile(rf"(?<![\w-])(?:[\w-]+\.)*{host}(?![\w-])(?!\.\w)", re.I)
        self.names = [(re.compile(r"(?<!\w)" + r"[\W_]{0,3}".join(f"({re.escape(w)})" for w in words) + r"(?!\w)", re.I),
                       words) for n in names if (words := re.findall(r"[^\W_]+", str(n)))]

    # typed with capitals, so read with capitals
    @staticmethod
    def _same(m, words):
        joined = m.end() - m.start() == sum(map(len, words))
        return joined or all(m[i][0].isupper() for i, w in enumerate(words, 1) if w[0].isupper())

    def spots(self, text):
        yield from (m.start() for m in self.host.finditer(text))
        for pattern, words in self.names:
            yield from (m.start() for m in pattern.finditer(text) if self._same(m, words))

    def __contains__(self, text):
        return next(self.spots(text), None) is not None

    def leads(self, text, label=False):
        # "Shop", or "Best overall: Shop"
        text = re.sub(r"[*_`]", "", text)
        before = [text[:n] for n in self.spots(text)]
        return any(not re.search(r"\w", b) or label and re.search(r"[:\u2013\u2014-]\s+$", b) for b in before)


def _runs(lines, read, ends, cut=False):
    # 1, 2, 3 or a new list
    runs, later, blank = [], None, False
    for line in lines:
        n = read(line)
        if n is not None:
            if runs and n == runs[-1][-1][0] + 1:
                runs[-1][-1][1].extend(later or [])
            else:
                runs.append([])
            runs[-1].append((n, [line]))
            later = None
        elif runs:
            if later is None and ends(line, blank):
                later = []
            (runs[-1][-1][1] if later is None else later).append(line)
        blank = not line.strip()
    out = [["\n".join(text) for _, text in run] for run in runs]
    # closing words are not an item
    return [[*run[:-1], "\n\n".join(run[-1].split("\n\n")[:2])] for run in out] if cut else out


def _head_number(line):
    m = HEAD.match(line)
    body = re.sub(r"[*_`]", "", m[2]) if m else None
    m = NUMBERED.match(body) if m else BOLD_NUMBER.match(line)
    return int(m[1]) if m else None


def _number(line):
    m = ITEM.match(line)
    return int(m[2]) if m and m[2] and len(m[1]) < 4 else None


def _bullets(lines):
    # nested lines stay inside
    runs, now, level = [], [], 0
    for line in lines:
        m = ITEM.match(line)
        depth = len(m[1].expandtabs(4)) if m else 0
        if m and not m[2] and (not now or depth <= level):
            if now and depth < level:
                runs.append(now)
                now = []
            level = depth
            now.append(line)
        elif now and (not line.strip() or line[:1] in " \t"):
            now[-1] += "\n" + line
        elif now:
            runs.append(now)
            now = []
    return [*runs, now]


def _tables(lines):
    rows, out = [], []
    for line in [*lines, ""]:
        if line.count("|") > 1 or rows and "|" in line:
            rows.append(line)
            continue
        if len(rows) > 2 and RULE.match(rows[1]):
            out.append([[c.strip() for c in r.strip().strip("|").split("|")] for r in [rows[0], *rows[2:]]])
        rows = []
    return out


def _heads(lines):
    levels, bold = {}, []
    for line in lines:
        if m := HEAD.match(line):
            levels.setdefault(len(m[1]), []).append(m[2])
        elif m := BOLD.match(line):
            bold.append(m[1])
    return [*(levels[k] for k in sorted(levels)), bold]


def _lists(lines):
    return [r for r in [
        *_runs(lines, _head_number, lambda line, blank: HEAD.match(line) or HR.match(line), cut=True),
        *_runs(lines, _number, lambda line, blank: HEAD.match(line) or HR.match(line)
               or blank and line[:1].strip() and not ITEM.match(line)),
        *_bullets(lines)] if len(r) > 1]


def _title(item):
    line = item.split("\n")[0]
    m = HEAD.match(line)
    return re.sub(r"^[\s*_]*(?:\d{1,3}[.):]|[-+\u2022])\s+", "", m[2] if m else line)


def place(text, names):
    lines = plain(text).splitlines()
    lists = _lists(lines)
    for items in lists:
        for n, item in enumerate(items, 1):
            if names.leads(_title(item)):
                return n, len(items)
    for head, *rows in _tables(lines):
        for n, row in enumerate(rows, 1):
            if any(cell in names for cell in row):
                return n, len(rows)
        for n, cell in enumerate(head[1:], 1):
            if cell in names and len(head) > 2:
                return n, len(head) - 1
    for items in _heads(lines):
        if len(items) > 1:
            for n, item in enumerate(items, 1):
                if names.leads(item, label=True):
                    return n, len(items)
    for items in lists:
        for n, item in enumerate(items, 1):
            if item in names:
                return n, len(items)
    return None, None


def read(text, sources, domain, names):
    known = Names(domain, names)
    named = plain(text) in known
    n, of = place(text, known) if named else (None, None)
    merged = {}
    for s in [*sources, *links(text)]:
        url = tidy(s.get("url") or "")
        if url and url not in merged:
            merged[url] = {"url": url, "title": (s.get("title") or "")[:200], "own": is_own(url, domain)}
    rows = list(merged.values())
    return {"named": named, "place": n, "places": of, "sources": rows, "cited": any(r["own"] for r in rows)}
