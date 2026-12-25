import difflib
import hashlib
import json
import os
import re
from bisect import bisect_left
from collections import Counter
from functools import lru_cache

from .addresses import DATED_FOLDER, plain_address
from .clocks import is_clock, still
from .text import countdown

FIELDS = [
    ("title", "Page title"),
    ("meta_description", "Meta description"),
    ("canonical", "Canonical"),
    ("headings", "Headings"),
    ("main_text", "Page content"),
    ("robots", "Robots rules"),
    ("hreflang", "Hreflang"),
    ("schema", "Structured data"),
    ("social", "Social tags"),
    ("images", "Images"),
    ("links", "Links"),
]
# read since snapshot version 2
NEWER = {"robots", "hreflang", "schema", "social", "images", "links"}
NO_TEXT = {"links": "(no text)", "images": "(no alt text)"}
ADDRESSED = {"links", "images", "hreflang"}
# where version 2 stopped
OLD_LIMITS = {"social": 100, "hreflang": 500, "images": 1000, "links": 2000, "schema": 600}
# the picture is what counts
SIZES = re.compile(r"(?:og|twitter):image:(?:width|height): |\S*\.(?:image|logo|photo|thumbnail|primaryImageOfPage)\.(?:width|height): ")
CONTEXT = 3
MAX_ROWS = 500
MAX_LINE = 1000
# stored per field
MAX_CHARS = 100_000
LEAD = 200
# exact matching is superlinear on repeats
EXACT_LINES = 500
MAX_DIFF_LINES = 4000


# lines found once on both sides, in order
def _anchors(a, b):
    in_a, in_b = Counter(a), Counter(b)
    at = {line: j for j, line in enumerate(b) if in_b[line] == 1}
    pairs = [(i, at[line]) for i, line in enumerate(a) if in_a[line] == 1 and line in at]
    lowest, ends, before = [], [], []
    for n, (_, j) in enumerate(pairs):
        k = bisect_left(lowest, j)
        lowest[k:k + 1], ends[k:k + 1] = [j], [n]
        before.append(ends[k - 1] if k else None)
    run, n = [], ends[-1] if ends else None
    while n is not None:
        run.append(pairs[n])
        n = before[n]
    return run[::-1]


# too long to match every line
def _long(a, b, most):
    ops, i, j, left = [], 0, 0, most
    for i2, j2 in [*_anchors(a, b), (len(a), len(b))]:
        size = max(i2 - i, j2 - j)
        if size > left:
            ops.append(("replace" if i2 > i and j2 > j else "delete" if i2 > i else "insert", i, i2, j, j2))
        elif size:
            left -= size
            ops += [(tag, a1 + i, a2 + i, b1 + j, b2 + j) for tag, a1, a2, b1, b2 in opcodes(a[i:i2], b[j:j2], most)]
        if i2 < len(a) and j2 < len(b):
            ops.append(("equal", i2, i2 + 1, j2, j2 + 1))
        i, j = i2 + 1, j2 + 1
    joined = []
    for op in ops:
        if joined and op[0] == joined[-1][0] == "equal":
            joined[-1] = ("equal", joined[-1][1], op[2], joined[-1][3], op[4])
        else:
            joined.append(op)
    return joined


def opcodes(a, b, most=None):
    n = min(len(a), len(b))
    head = 0
    while head < n and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < n - head and a[len(a) - 1 - tail] == b[len(b) - 1 - tail]:
        tail += 1
    a_mid, b_mid = a[head:len(a) - tail], b[head:len(b) - tail]
    longest, most = max(len(a_mid), len(b_mid)), most or MAX_DIFF_LINES
    if not a_mid and not b_mid:
        mid = []
    elif not a_mid or not b_mid:
        mid = [("insert" if not a_mid else "delete", 0, len(a_mid), 0, len(b_mid))]
    elif longest > most:
        mid = _long(a_mid, b_mid, most)
    else:
        sm = difflib.SequenceMatcher(None, a_mid, b_mid, autojunk=longest > EXACT_LINES)
        mid = sm.get_opcodes()
    ops = [("equal", 0, head, 0, head)] if head else []
    ops.extend((tag, i1 + head, i2 + head, j1 + head, j2 + head) for tag, i1, i2, j1, j2 in mid)
    if tail:
        ops.append(("equal", len(a) - tail, len(a), len(b) - tail, len(b)))
    return ops


def _shown(name, row):
    if name in ("headings", "social"):
        return "%s: %s" % (row[0], row[1])
    if name == "hreflang":
        return "%s -> %s" % (row[0], row[1])
    if name in NO_TEXT:
        return "%s -> %s" % (row[1] if row[1] and not is_clock(row[1]) else NO_TEXT[name], row[0])
    return row


# what counts, without clocks and spellings
@lru_cache(maxsize=20_000)
def _key(name, line):
    if name == "canonical":
        return plain_address(line)
    if name in ADDRESSED:
        text, arrow, address = line.rpartition(" -> ")
        address = DATED_FOLDER.sub("", address) if name == "images" else address
        return still(text) + arrow + plain_address(address)
    return still(line)


def key(name, line):
    if name in ("robots", "schema"):
        return line
    return _key(name, line) if name in ADDRESSED or len(line) < 200 else still(line)


def _mark(name, line):
    return hashlib.blake2b(key(name, line).encode("utf-8", "replace"), digest_size=5).hexdigest()


# stands for a row not stored
def mark(name, row):
    return _mark(name, _shown(name, row))


def _unique(name, lines):
    return [by for _, by in sorted({key(name, line): line for line in lines}.items(), key=lambda pair: pair[1])]


# spelled: "3 hours" counts as text
def _lines(name, value, spelled=True):
    if name in ("main_text", "robots"):
        lines = value.split("\n" if name == "main_text" else ", ") if value else []
        return [line for line in lines if " | " in line or not is_clock(line, not spelled)] if name == "main_text" else lines
    if name in ("headings", "social"):
        runs_down = countdown([row[1] for row in value or []]) if name == "headings" else ()
        lines = [_shown(name, row) for i, row in enumerate(value or [])
                 if i not in runs_down and not is_clock(row[1], not spelled)]
        return [line for line in lines if name == "headings" or not SIZES.match(line)]
    if name in NEWER:
        lines = [_shown(name, row) for row in value or []]
        if name == "schema":
            return [line for line in lines if not SIZES.match(line)]
        return _unique(name, lines) if name in NO_TEXT else lines
    return [value] if value else []


def field_lines(obj):
    return {name: _lines(name, getattr(obj, name, "") if obj is not None else "") for name, _ in FIELDS}


# long lines from where they differ
def _cut(line, other):
    if len(line) <= MAX_LINE:
        return line
    same = len(os.path.commonprefix((line, other)))
    start = line.rfind(" ", 0, max(same - LEAD, 0)) + 1 if same > MAX_LINE - LEAD else 0
    return ("\u2026 " if start else "") + line[start:start + MAX_LINE]


def _size(rows):
    return sum(len(row[-1]) for row in rows if row[0] != "~")


def _fitting(rows, most=MAX_ROWS, room=None):
    room = MAX_CHARS if room is None else room
    for n, row in enumerate(rows[:most]):
        room -= len(row[-1]) if row[0] != "~" else 0
        if room < 0:
            return rows[:n]
    return rows[:most]


def _rows(a, b, ops, context):
    rows = []
    last = len(ops) - 1
    for idx, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag == "equal":
            head = 0 if idx == 0 else context
            tail = 0 if idx == last else context
            n = i2 - i1
            keep = list(range(i1, i2))
            if n > head + tail + 1:
                keep = list(range(i1, i1 + head)) + [None] + list(range(i2 - tail, i2))
            for k in keep:
                if k is None:
                    rows.append(["~", n - head - tail])
                else:
                    rows.append(["=", k + 1, j1 + (k - i1) + 1, a[k][:MAX_LINE]])
            continue
        for k in range(i1, i2):
            rows.append(["-", k + 1, None, _cut(a[k], b[j1 + k - i1] if j1 + k - i1 < j2 else "")])
        for k in range(j1, j2):
            rows.append(["+", None, k + 1, _cut(b[k], a[i1 + k - j1] if i1 + k - j1 < i2 else "")])
    return _fitting(rows)


# order has no meaning here
def loose_rows(name, a, b):
    keys_a, keys_b = [key(name, line) for line in a], [key(name, line) for line in b]
    gone, new = Counter(keys_a) - Counter(keys_b), Counter(keys_b) - Counter(keys_a)
    rows, at = [], {}
    for i, (line, k) in enumerate(zip(a, keys_a), 1):
        if gone[k] > 0:
            gone[k] -= 1
            rows.append(["-", i, None, line])
        else:
            at.setdefault(k, []).append(i)
    for j, (line, k) in enumerate(zip(b, keys_b), 1):
        if new[k] > 0:
            new[k] -= 1
            rows.append(["+", None, j, line])
        else:
            rows.append(["=", at[k].pop(0), j, line])
    return rows


def _unstored(obj, name):
    return set((getattr(obj, "rest", None) or {}).get(name) or ())


# rest: marks of rows not stored
def _loose(name, a, b, rest_a=frozenset(), rest_b=frozenset()):
    rows = loose_rows(name, a, b)
    minus = [r for r in rows if r[0] == "-" and not (rest_b and _mark(name, r[3]) in rest_b)]
    plus = [r for r in rows if r[0] == "+" and not (rest_a and _mark(name, r[3]) in rest_a)]
    lost = len(rest_a - rest_b - {_mark(name, line) for line in b}) if rest_a else 0
    came = len(rest_b - rest_a - {_mark(name, line) for line in a}) if rest_b else 0
    # both sides get their share
    cut_a, cut_b = ([[*r[:3], r[3][:MAX_LINE]] for r in side[:MAX_ROWS]] for side in (minus, plus))
    kept = _fitting(cut_a, max(MAX_ROWS // 2, MAX_ROWS - len(cut_b)), max(MAX_CHARS // 2, MAX_CHARS - _size(cut_b)))
    kept += _fitting(cut_b, MAX_ROWS - len(kept), MAX_CHARS - _size(kept))
    same = sum(r[0] == "=" for r in rows)
    changed = {"-": [key(name, r[3]) for r in minus], "+": [key(name, r[3]) for r in plus]}
    if lost or came:
        changed["?"] = [lost, came]
    return [-len(minus) - lost, len(plus) + came], kept + ([["~", same]] if same else []), changed


def comparable(old, new):
    both = all(obj is None or getattr(obj, "version", 1) >= 2 for obj in (old, new))
    return [name for name, _ in FIELDS if both or name not in NEWER]


def _is_older(obj, version):
    return obj is not None and getattr(obj, "version", 1) < version


# as the version of old read it
def as_before(old, new, name):
    value = getattr(new, name, "") or ""
    if name == "main_text" and _is_older(old, 4) and hasattr(new, "old_text"):
        return new.old_text
    if not _is_older(old, 3):
        return value
    if name == "canonical" and hasattr(new, "old_canonical"):
        return new.old_canonical
    return getattr(old, name) if len(getattr(old, name) or "") == OLD_LIMITS.get(name) else value


def compare(old, new, names=None, context=CONTEXT):
    stats, rows, changed = {}, {}, {}
    spelled = not _is_older(old, 4)
    for name in comparable(old, new):
        if names and name not in names:
            continue
        was, now = getattr(old, name, "") or "", as_before(old, new, name)
        if was == now and not _unstored(old, name) and not _unstored(new, name):
            continue
        a, b = _lines(name, was, spelled), _lines(name, now, spelled)
        if name in NEWER:
            stat, found, lines = _loose(name, a, b, _unstored(old, name), _unstored(new, name))
            if any(stat):
                stats[name], rows[name], changed[name] = stat, found, lines
            continue
        keys_a, keys_b = [key(name, line) for line in a], [key(name, line) for line in b]
        if keys_a == keys_b:
            continue
        ops = opcodes(keys_a, keys_b)
        minus, plus = [], []
        for tag, i1, i2, j1, j2 in ops:
            if tag != "equal":
                minus.extend(keys_a[i1:i2])
                plus.extend(keys_b[j1:j2])
        # a long part was not matched
        if max(len(minus), len(plus)) > MAX_DIFF_LINES:
            gone, came = Counter(minus) - Counter(plus), Counter(plus) - Counter(minus)
            if gone or came:
                minus, plus = list(gone.elements()), list(came.elements())
        stats[name] = [-len(minus), len(plus)]
        changed[name] = {"-": minus, "+": plus}
        rows[name] = _rows(a, b, ops, context)
    return stats, rows, diff_hash(changed)


def _placed(obj, name):
    inside, beside = [], []
    for row in getattr(obj, name, None) or []:
        (beside if len(row) > 2 and row[2] == "nav" else inside).append(_shown(name, row))
    return _unique(name, inside), _unique(name, beside)


# an edit in menu or footer alone
def beside(old, new, stats):
    if old is None or getattr(old, "version", 1) < 3 or not stats.keys() <= NO_TEXT.keys():
        return None
    found, rows, changed = {}, {}, {}
    for name in NO_TEXT:
        if getattr(old, name) == getattr(new, name) and not _unstored(old, name):
            continue
        if _unstored(old, name):
            return None
        (main_a, nav_a), (main_b, nav_b) = _placed(old, name), _placed(new, name)
        if [key(name, line) for line in main_a] != [key(name, line) for line in main_b]:
            return None
        stat, kept, lines = _loose(name, nav_a, nav_b)
        if any(stat):
            found[name], rows[name], changed[name] = stat, kept, lines
    return (found, rows, diff_hash(changed)) if found else None


def diff_hash(changed):
    if not changed:
        return ""
    payload = json.dumps(changed, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def changed_lines(rows):
    out = {}
    for name, field_rows in rows.items():
        minus = [r[3] for r in field_rows if r[0] == "-"]
        plus = [r[3] for r in field_rows if r[0] == "+"]
        if minus or plus:
            out[name] = {"-": minus, "+": plus}
    return out
