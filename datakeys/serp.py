import math
import re
from urllib.parse import parse_qs, urlsplit

from . import shapes
from .providers.base import Answer, Tool, ToolError, Unit

SEARCHES = Unit("count", "search", "searches")
CREDITS = Unit("count", "credit", "credits")
A_PAGE = 10
DEEP = "Google shows about 10 results a page, so a deeper check uses more. It may stop after 30 results on a computer."
GOOGLE = re.compile(r"(www\.)?google(\.[a-z]{2,3}){1,2}\Z")
HOST = re.compile(r"[\w-]+(\.[\w-]+)*\.[^\W\d_][\w-]+\Z")


def pages(ask):
    return max(1, math.ceil(ask.depth / A_PAGE))


# "https://a.example > shoes" to a.example
def shown_host(shown):
    parts = re.split(r"[\s\u203a>]", shapes.text(shown), maxsplit=1)
    found = shapes.host(parts[0])
    return found if HOST.match(found) else ""


def result(link, title, shown="", domain=""):
    at = urlsplit(shapes.link(link))
    if GOOGLE.match(at.netloc.lower()):
        # Google hides some addresses
        if at.path == "/url":
            asked = parse_qs(at.query)
            link = (asked.get("q") or asked.get("url") or [""])[0]
        elif at.path == "/goto":
            link = ""
            domain = "" if GOOGLE.match(shapes.host(domain)) else domain
    link = shapes.link(link)
    return {"domain": shapes.host(link) or shapes.host(domain) or shown_host(shown), "url": link, "title": title}


def has(rows, domain):
    return any(shapes.ours(r["url"] or r["domain"], domain) for r in rows)


def seen(data, names):
    return list(dict.fromkeys(name for key, name in names.items() if data.get(key)))


class LiveGoogle(Tool):
    unit = SEARCHES
    notes = {"positions": DEEP}
    # pages they can read
    reach = 10

    # price of one page
    @classmethod
    def each(cls, ask):
        return 1

    @classmethod
    def cost(cls, job, ask):
        return min(cls.reach, pages(ask)) * cls.each(ask) if job == "positions" else 0

    # results, features, day checked
    def page(self, ask, word, number):
        raise NotImplementedError

    def positions(self, ask):
        ask = ask.but(depth=min(ask.depth, self.reach * A_PAGE))
        word, each = ask.keywords[0], self.each(ask)
        rows, features, checked, used, read = [], [], None, 0, 0
        for number in range(pages(ask)):
            try:
                more, boxes, when = self.page(ask, word, number)
            except ToolError as e:
                if not number:
                    raise
                # keep the pages already paid
                used += each if e.charged is None else e.charged
                break
            used += each
            if not number:
                features, checked = boxes, when
            if not more:
                break
            rows += more
            read += 1
        return self.answer(ask, rows, features, checked, used, A_PAGE * read)

    def answer(self, ask, rows, features, checked, used, depth):
        for position, row in enumerate(rows, 1):
            row["position"] = position
        hidden = sum(not r["domain"] for r in rows)
        if hidden * 2 > len(rows) and not has(rows, ask.domain):
            raise self.fail("failed", charged=used)
        return Answer([{"keyword": ask.keywords[0], "results": rows, "features": features, "checked": checked,
                        "depth": min(ask.depth, max(A_PAGE, depth))}], used)
