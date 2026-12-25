import re
from time import thread_time

from competitors.diff import opcodes

from .clean import blocks

WORD = re.compile(r"\s+|\w+|[^\w\s]")
# per side, after equal ends
MOST_BLOCKS, MOST_WORDS, MOST_PARTS = 200, 150, 300
SECONDS = 1


# join changes over a space
def _join(parts):
    out = []
    for n, (mark, text) in enumerate(parts):
        if mark == "=" and not text.strip() and 0 < n < len(parts) - 1:
            mark = parts[n - 1][0]
        if out and out[-1][0] == mark:
            out[-1][1] += text
        else:
            out.append([mark, text])
    return out


def _words(a, b):
    left, right = WORD.findall(a), WORD.findall(b)
    old, new = [], []
    for op, i, j, k, n in opcodes(left, right, MOST_PARTS):
        if i < j:
            old.append(["=" if op == "equal" else "-", "".join(left[i:j])])
        if k < n:
            new.append(["=" if op == "equal" else "+", "".join(right[k:n])])
    return _join(old), _join(new)


def _close(a, b):
    a, b = a.split(), b.split()
    same = sum(j - i for op, i, j, _, _ in opcodes(a, b, MOST_WORDS) if op == "equal")
    return 2 * same >= 0.4 * (len(a) + len(b))


def _side(block, parts=None, mark="="):
    return {"tag": block[0], "parts": parts or [[mark, block[1]]]}


# one row for each block
def rows(a, b):
    left, right = [(t, x) for t, x, _ in blocks(a)], [(t, x) for t, x, _ in blocks(b)]
    out, end = [], thread_time() + SECONDS
    for op, i, j, k, n in opcodes(left, right, MOST_BLOCKS):
        if op == "equal":
            out += [{"same": True, "a": _side(x), "b": _side(x)} for x in left[i:j]]
            continue
        olds, news, at = left[i:j], right[k:n], 0
        for old in olds:
            # the first close enough block
            near = next((m for m in range(at, min(len(news), at + 6)) if thread_time() < end and _close(
                old[1], news[m][1])), None)
            if near is None:
                out.append({"same": False, "a": _side(old, mark="-"), "b": None})
                continue
            out += [{"same": False, "a": None, "b": _side(x, mark="+")} for x in news[at:near]]
            before, after = _words(old[1], news[near][1])
            out.append({"same": old == news[near], "a": _side(old, before), "b": _side(news[near], after)})
            at = near + 1
        out += [{"same": False, "a": None, "b": _side(x, mark="+")} for x in news[at:]]
    return out


def pair(a, b):
    before, after = _words(a, b) if a != b else ([["=", a]], [["=", b]])
    return {"same": a == b, "a": before if a else [], "b": after if b else []}
