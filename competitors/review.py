from .diff import FIELDS, NEWER, field_lines, key, loose_rows, opcodes
from .models import Change
from .triage import unread_reason

FULL_MAX_ROWS = 5000
# of a change in internal links
LINKED = [("linked", "Linked pages"), ("inbound", "Pages with the link")]
KINDS = {"=": "eq", "-": "del", "+": "add"}


def convert(rows):
    out = []
    for row in rows or []:
        if row[0] == "~":
            out.append({"t": "skip", "n": row[1]})
        elif row[0] in KINDS:
            out.append({"t": KINDS[row[0]], "old": row[1], "new": row[2], "text": row[3]})
    return out


def full_rows(a, b, name, stored=None):
    if name in NEWER and stored is not None:
        # the menu may have moved on
        there, changed = {key(name, line) for line in a}, [r for r in stored if r[0] in "-+"]
        rows = changed + [["=", None, j, line] for j, line in enumerate(b, 1) if key(name, line) in there]
        return convert(rows[:FULL_MAX_ROWS]), max(0, len(rows) - FULL_MAX_ROWS)
    rows = loose_rows(name, a, b) if name in NEWER else []
    ops = [] if name in NEWER else opcodes([key(name, line) for line in a], [key(name, line) for line in b])
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            rows.extend(["=", i1 + k + 1, j1 + k + 1, a[i1 + k]] for k in range(i2 - i1))
        else:
            rows.extend(["-", k + 1, None, a[k]] for k in range(i1, i2))
            rows.extend(["+", None, k + 1, b[k]] for k in range(j1, j2))
    return convert(rows[:FULL_MAX_ROWS]), max(0, len(rows) - FULL_MAX_ROWS)


def side_by_side(rows):
    out, dels, adds = [], [], []

    def flush():
        for i in range(max(len(dels), len(adds))):
            out.append({
                "t": "chg",
                "left": dels[i] if i < len(dels) else None,
                "right": adds[i] if i < len(adds) else None,
            })
        dels.clear()
        adds.clear()

    for row in rows:
        if row["t"] == "del":
            dels.append(row)
        elif row["t"] == "add":
            adds.append(row)
        else:
            flush()
            out.append({"t": row["t"], "n": row.get("n"), "left": row, "right": row})
    flush()
    return out


# version 4 reads more text
def _same_reading(before, after):
    return (before.version >= 4) == (after.version >= 4)


def _counts(rows):
    return sum(1 for r in rows if r["t"] == "del"), sum(1 for r in rows if r["t"] == "add")


# rows left out of the copy
def _cut(snapshot, name):
    return len((snapshot.rest or {}).get(name) or ())


def build_fields(change, side=False, expand=None):
    before = change.before if change.before_id else None
    after = change.after if change.after_id else None
    stored = change.diff or {}
    stats = change.field_stats or {}
    synth = None
    if not stored:
        if change.kind == Change.NEW_PAGE and after is not None:
            synth = (field_lines(None), field_lines(after))
        elif change.kind == Change.REMOVED and before is not None:
            synth = (field_lines(before), field_lines(None))
    full_source = None
    if stored and before is not None and after is not None and before.pk != after.pk:
        full_source = (field_lines(before), field_lines(after))

    fields = []
    for name, label in LINKED if change.kind == Change.LINKS else FIELDS:
        # changed rows not shown
        truncated = 0
        if name in stored:
            rows = convert(stored[name])
            minus, plus = shown = _counts(rows)
            if name in stats:
                truncated |= minus + plus < abs(stats[name][0]) + stats[name][1]
                minus, plus = abs(stats[name][0]), stats[name][1]
            truncated = max(0, minus + plus - sum(shown))
        elif synth and (synth[0][name] or synth[1][name]):
            rows, truncated = full_rows(synth[0][name], synth[1][name], name)
            minus, plus = len(synth[0][name]), len(synth[1][name])
            truncated += _cut(before or after, name)
        else:
            continue
        whole = name != "main_text" or full_source is not None and _same_reading(before, after)
        can_full = full_source is not None and whole and (truncated or any(r["t"] == "skip" for r in rows))
        full = None
        # full text only on request
        if can_full and expand == name:
            full, full_truncated = full_rows(
                full_source[0][name], full_source[1][name], name, None if truncated else stored[name]
            )
            if side:
                full = side_by_side(full)
            full = {"rows": full, "truncated": full_truncated}
        fields.append({
            "name": name,
            "label": "robots.txt" if name == "main_text" and change.page.is_file else label,
            "minus": minus,
            "plus": plus,
            "rows": side_by_side(rows) if side else rows,
            "truncated": truncated,
            "can_full": can_full,
            "full": full,
        })
    return fields


# addresses only: lost on, gained on, linked
def link_rows(diff):
    out = {"-": [], "+": [], "all": []}
    for name in ("inbound", "linked"):
        for sign, _, _, text in (diff or {}).get(name) or []:
            out[sign if name == "inbound" else "all"].append(text.rpartition(" -> ")[2])
    return out.values()


def status_rows(change):
    detail = change.detail or {}
    rows = []
    status = detail.get("status")
    if status and status[0] != status[1]:
        rows.append({"label": "HTTP status", "before": status[0] or "", "after": status[1] or ""})
    if detail.get("loop"):
        rows.append({"label": "Page", "before": "Opens", "after": "Redirect loop"})
    if detail.get("unread"):
        rows.append({"label": "Page", "before": "Could be read", "after": "Could not be read, %s" % unread_reason(detail)})
    if detail.get("type"):
        rows.append({"label": "File type", "before": "Web page", "after": detail["type"][1]})
    redirect = detail.get("redirect_to")
    if redirect and redirect[0] != redirect[1]:
        rows.append({"label": "Redirects to", "before": redirect[0] or "", "after": redirect[1] or "", "url": True})
    return rows
