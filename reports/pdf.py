import math
import threading
from datetime import date, timedelta
from io import BytesIO

from reportlab import rl_config
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from . import words as W
from .content import LABELS, label
from .design import OURS
from .glyphs import BOLD, TEXT, Line, fit

# plain bytes, a fifth smaller
rl_config.useA85 = 0
PAGE_W, PAGE_H = 595.28, 841.89
EDGE, GAP = 34, 12
ROOM = PAGE_W - 2 * EDGE
TOP, BOTTOM = 52, PAGE_H - 42
INK, INK2, MUTED, FAINT = "#1B1D22", "#3F434B", "#70757F", "#A3A7AF"
RULE, HAIR, RING = "#ECEDEF", "#F0F1F3", "#E6E7EA"
METRIC = {"impressions": "#B4238F", "ctr": "#12A08C", "position": "#E06A00"}
ROW, HEAD, FOOT = 17, 44, 23
MARKS = 12
# room for each number
WIDE_COLS = {"clicks": 70, "impressions": 80, "ctr": 80, "position": 60}
SLIM_COLS = {"clicks": 62, "impressions": 66, "ctr": 72, "position": 58}
SPOT = {"ctr": 38, "position": 28}
# little memory, one at a time
busy = threading.Lock()


def blend(color, part):
    # the colour on white paper
    return "#" + "".join(f"{round(255 - (255 - int(color[i:i + 2], 16)) * part):02X}" for i in (1, 3, 5))


class Sheet:
    def __init__(self, canvas, look):
        self.c, self.look, self.v = canvas, look, look.shades

    def ink(self, color, line=None):
        self.c.setFillColor(HexColor(color))
        if line:
            self.c.setStrokeColor(HexColor(line))

    def text(self, x, y, text, size=8.5, font=TEXT, color=INK, room=None, right=False, middle=False):
        line = fit(text, font, size, room, middle) if room else Line(text, font, size)
        self.ink(color)
        line.draw(self.c, x - line.width if right else x, PAGE_H - y)
        return line.width

    def rule(self, x1, y1, x2, y2, color=RULE, wide=.7, dash=None):
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(wide)
        self.c.setDash(*(dash or ([],)))
        self.c.line(x1, PAGE_H - y1, x2, PAGE_H - y2)
        self.c.setDash([])

    def box(self, x, y, w, h, fill=None, line=None, r=0):
        if w <= 0 or h <= 0:
            return
        if fill:
            self.c.setFillColor(HexColor(fill))
        if line:
            self.c.setStrokeColor(HexColor(line))
            self.c.setLineWidth(.7)
        self.c.roundRect(x, PAGE_H - y - h, w, h, min(r, w / 2, h / 2), stroke=int(bool(line)), fill=int(bool(fill)))

    def path(self, points, color, wide=1.4, dash=None, cap=1):
        p, on = self.c.beginPath(), False
        for q in points:
            if q is None:
                on = False
                continue
            (p.lineTo if on else p.moveTo)(q[0], PAGE_H - q[1])
            on = True
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(wide)
        self.c.setLineJoin(1)
        self.c.setLineCap(cap)
        self.c.setDash(*(dash or ([],)))
        self.c.drawPath(p)
        self.c.setDash([])
        self.c.setLineCap(0)

    def shade(self, points, floor, color, top):
        p = self.c.beginPath()
        p.moveTo(points[0][0], PAGE_H - floor)
        for x, y in points:
            p.lineTo(x, PAGE_H - y)
        p.lineTo(points[-1][0], PAGE_H - floor)
        p.close()
        self.c.saveState()
        self.c.clipPath(p, stroke=0, fill=0)
        self.c.linearGradient(0, PAGE_H - top, 0, PAGE_H - floor, (HexColor(blend(color, .17)), HexColor("#FFFFFF")))
        self.c.restoreState()

    def color(self, metric):
        return METRIC.get(metric, self.v["--p"])

    def better(self, sign):
        return self.v["--p"] if sign > 0 else INK2 if sign < 0 else MUTED

    def picture(self, data, x, y, most_w, most_h):
        im = ImageReader(BytesIO(data))
        w, h = im.getSize()
        k = min(most_w / w, most_h / h)
        self.c.drawImage(im, x, PAGE_H - y - h * k, w * k, h * k, mask="auto")
        return w * k, h * k


class Card:
    # one piece, never cut
    def __init__(self, height, draw, half=False):
        self.height, self.draw, self.half = height, draw, half


def _nice(v):
    p = 10 ** math.floor(math.log10(v or 1))
    return next((z * p for z in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if z * p >= v - 1e-12), v)


def _axis(metric, v):
    if metric == "ctr":
        return f"{round(100 * v, 2):g}%"
    if v >= 1e6:
        return f"{v / 1e6:g}M"
    return f"{round(v / 1e3, 1):g}K" if v >= 1e3 else f"{round(v, 2):g}"


def _bucket(b):
    if b["start"] == b["end"]:
        return W.day(b["start"])
    first, after = date.fromisoformat(b["start"]), date.fromisoformat(b["end"]) + timedelta(days=1)
    if first.day == 1 and after.day == 1 and (after - first).days < 32:
        return f"{first:%b}"
    return f"{W.day(b['start'])} to {W.day(b['end'])}"


def _scale(metric, values, top, floor):
    flip = metric == "position"
    most = max([*values, .0001 if metric == "ctr" else .01])
    low = max(1, math.floor(min([*values, most])) - 1) if flip else 0
    step = _nice(((math.ceil(most) if flip else most) - low) / 4)
    if metric != "ctr":
        step = max(1, math.ceil(step))
    high = low + step * 4

    def y(v):
        part = (v - low) / (high - low)
        return top + part * (floor - top) if flip else floor - part * (floor - top)

    return y, [low + k * step for k in range(5)]


def _tick(buckets, few):
    first, last = buckets[0]["start"], buckets[-1]["end"]
    # paper has no hover, so years
    long = (date.fromisoformat(last) - date.fromisoformat(first)).days > 200
    months = not few and (long or _monthly(buckets))
    if months:
        return lambda b: f"{date.fromisoformat(b['start']):%b %Y}" if long or first[:4] != last[:4] else (
            f"{date.fromisoformat(b['start']):%b}")
    return _bucket if few else lambda b: W.day(b["start"])


def _monthly(buckets):
    return len(buckets) > 1 and all(b["start"][8:] == "01" for b in buckets[1:]) and any(
        b["start"][8:] == "01" and b["end"][8:] > "27" for b in buckets)


def _pins(spots):
    # neighbours share one pin
    groups = []
    for number, px in spots:
        if groups and px - groups[-1][-1][1] < 11:
            groups[-1].append((number, px))
        else:
            groups.append([(number, px)])
    for group in groups:
        first, last = group[0][0], group[-1][0]
        said = f"{first}" if first == last else f"{first}, {last}" if last == first + 1 else f"{first} to {last}"
        yield (group[0][1] + group[-1][1]) / 2, said


def plot(s, x, y, w, h, chart, metrics, had, marks=()):
    buckets, n = chart["buckets"], len(chart["buckets"])
    two, many, few = len(metrics) == 2, len(metrics) > 2, n < 4
    left, right = x + (8 if many else 34), x + w - (34 if two else 8)
    top, floor = y + 8, y + h - 20
    band = (right - left) / max(n, 1)

    def at(i):
        return left + (i + .5) * band if few else left + i * (right - left) / max(n - 1, 1)

    drawn = []
    for metric in metrics:
        now = chart["series"]["cur"][metric]
        was = (chart["series"].get("prev") or {}).get(metric) if had and not many else None
        scale, ticks = _scale(metric, [v for v in [*now, *(was or [])] if v is not None], top, floor)
        points = [None if v is None else (at(i), scale(v)) for i, v in enumerate(now)]
        drawn.append((metric, now, was, scale, ticks, points))
    # below the grid, or it hides lines
    if not few and not many and metrics[0] != "position" and None not in drawn[0][5]:
        s.shade(drawn[0][5], floor, s.color(metrics[0]), top)
    for k, v in enumerate(drawn[0][4]):
        line = drawn[0][3](v)
        s.rule(left, line, right, line)
        if not many:
            s.text(left - 6, line + 2.6, _axis(metrics[0], v), 7.2, color=MUTED, right=True)
        if two:
            other = drawn[1][4][k]
            s.text(right + 6, drawn[1][3](other) + 2.6, _axis(metrics[1], other), 7.2, color=MUTED)
    count, tick = min(7, n), _tick(buckets, few)
    for t in range(count):
        i = int(t * (n - 1) / (count - 1) + .5) if count > 1 else 0
        said = Line(tick(buckets[i]), TEXT, 7.2)
        px = at(i) - (said.width / 2 if few or 0 < t < count - 1 else 0 if t == 0 else said.width)
        s.ink(MUTED)
        said.draw(s.c, px, PAGE_H - (floor + 14))
    spots = []
    for number, (day, _) in enumerate(marks, 1):
        i = next((k for k, b in enumerate(buckets) if b["end"] >= day), None)
        if i is not None:
            spots.append((number, left + i * band + 9 if few else max(left + 9, at(i))))
            if not few:
                s.rule(at(i), top, at(i), floor, FAINT, .6, ([2, 2.5],))
    # an unfinished end is dotted
    firm = n - 1 if n > 1 and buckets[-1].get("partial") else n
    for metric, now, was, scale, _, points in reversed(drawn):
        color = s.color(metric)
        if few:
            sets = [v for v in (was, now) if v]
            bar = min(40, band * .7 / (len(drawn) * len(sets)))
            slot = [d[0] for d in drawn].index(metric) * len(sets)
            for j, values in enumerate(sets):
                for i, v in enumerate(values):
                    if v is None or i >= n:
                        continue
                    px = at(i) + (slot + j - len(drawn) * len(sets) / 2) * bar + 1.5
                    tone = blend(color, .3) if len(sets) == 2 and not j else color
                    if metric == "position":
                        s.box(px + bar / 2 - 4.5, scale(v) - 3, 6, 6, tone, r=3)
                    else:
                        s.box(px, scale(v), bar - 3, max(floor - scale(v), .8), tone, r=2)
            continue
        if was:
            s.path([None if v is None else (at(i), scale(v)) for i, v in enumerate(was[:n])], blend(color, .55), .8,
                   ([2.6, 2.6],))
        s.path(points[:firm], color)
        if firm < n:
            s.path(points[firm - 1:], color, dash=([.01, 3],))
        for i, p in enumerate(points):
            if p and not (i and points[i - 1]) and not (i + 1 < n and points[i + 1]):
                s.box(p[0] - 1.2, p[1] - 1.2, 2.4, 2.4, color, r=1.2)
    for px, text in _pins(spots):
        said = Line(text, BOLD, 6.4)
        wide = max(10, said.width + 6)
        s.box(px - wide / 2, floor - 5, wide, 10, "#FFFFFF", RING, 5)
        s.ink(INK2)
        said.draw(s.c, px - said.width / 2, PAGE_H - floor - 2.2)


def _dot(s, x, y, color, text, size=8.5):
    s.box(x, y - 5.6, 5.4, 5.4, color, r=2.7)
    return 9 + s.text(x + 9, y, text, size)


def _unfinished(buckets):
    b = buckets[-1]
    if len(buckets) < 4 or not b.get("partial"):
        return ""
    return f"Dotted: {'month' if _monthly(buckets) else 'week'} not complete"


def _mark_lines(marks):
    # two in a row when both fit
    room, lines = ROOM / 2 - 50, []
    for n, (day, name) in enumerate(marks, 1):
        slim = Line(name, TEXT, 8).width + Line(W.day(day), TEXT, 8).width <= room
        if slim and lines and len(lines[-1]) == 1 and lines[-1][0][3]:
            lines[-1].append((n, day, name, slim))
        else:
            lines.append([(n, day, name, slim)])
    return lines


def chart_card(report):
    marks, many = report.notes[-MARKS:], len(report.metrics) > 2
    lines, few = _mark_lines(marks), len(report.chart["buckets"]) < 4
    height = 30 + 168 + (8 + 13 * len(lines) if marks else 0) + 8

    def draw(s, x, y, w, h):
        s.box(x, y, w, h, line=RULE, r=8)
        px = x + 12
        for metric in report.metrics:
            px += _dot(s, px, y + 19, s.color(metric), LABELS[metric]) + 14
        if report.had and not many:
            old = blend(s.color(report.metrics[0]), .3 if few else .55)
            if few:
                s.box(px, y + 13, 7, 7, old, r=1.5)
            else:
                s.rule(px, y + 16, px + 12, y + 16, old, 1, ([2.6, 2.6],))
            px += 17 + s.text(px + (12 if few else 17), y + 19, _compared(report), 8.5, color=MUTED)
        said = ". ".join(filter(None, ("Each line has its own scale, top is best" if many else "",
                                       _unfinished(report.chart["buckets"]))))
        s.text(x + w - 12, y + 19, said, 7.6, color=MUTED, room=x + w - 24 - px, right=True)
        s.rule(x, y + 30, x + w, y + 30, HAIR)
        plot(s, x + 8, y + 34, w - 16, 164, report.chart, report.metrics, report.had, marks)
        for row, line in enumerate(lines):
            for k, (n, day, name, _) in enumerate(line):
                cx, cy = x + 14 + k * (w / 2 - 6), y + 210 + 13 * row
                s.text(cx, cy, f"{n}", 7.6, BOLD, INK2)
                wide = s.text(cx + 13, cy, W.day(day), 8, color=MUTED)
                s.text(cx + 18 + wide, cy, name, 8, room=w - 48 - wide)

    return Card(height, draw)


def _number(s, x, y, metric, now, was, had):
    # right edge of the number, change after it
    s.text(x, y, W.value(metric, now), 8.5, BOLD, right=True)
    said, sign = W.delta(metric, now, was) if had else ("", 0)
    if said:
        s.text(x + 4, y, said, 7, color=s.better(sign))


def table(title, rows, had, cols, name=label, total=0, middle=False, fresh=False):
    more, by = total > len(rows), next(iter(cols))
    height = HEAD + ROW * len(rows) + (FOOT if more else 8)
    # a low position has no bar
    most = 0 if by == "position" else max([r["cur"].get(by) or 0 for r in rows] + [1e-9])

    def draw(s, x, y, w, h):
        s.box(x, y, w, h, line=RULE, r=8)
        edge = x + w - 8
        spots = []
        for metric, room in reversed(list(cols.items())):
            # number, then its change
            spots.append((metric, edge - (4 if fresh else SPOT.get(metric, 34))))
            edge -= room
        wide = s.text(x + 12, y + 20, title, 10.5, BOLD, room=w - 24)
        if fresh:
            s.text(x + 18 + wide, y + 20, "Not seen in the dates compared with", 7.6, color=MUTED, room=w - 30 - wide)
        for metric, px in spots:
            s.text(px, y + 36, LABELS[metric], 7.6, color=MUTED, right=True)
        room = edge - x - 8
        for n, row in enumerate(rows):
            top = y + HEAD + ROW * n
            part = (row["cur"].get(by) or 0) / most if most else 0
            if part:
                s.box(x + 8, top, max(3, room * part), ROW - 3, s.v["--p2"], r=4)
            s.text(x + 14, top + 10, name(row), 8.5, room=room - 14, middle=middle)
            for metric, px in spots:
                _number(s, px, top + 10, metric, row["cur"].get(metric), (row.get("prev") or {}).get(metric),
                        had and not fresh)
        if more:
            s.text(x + 14, y + HEAD + ROW * len(rows) + 12, f"{len(rows)} of {W.num(total)}", 7.8, color=MUTED)

    return Card(height, draw)


def _tones(s, n):
    # the lightest must survive printing
    if n == 4:
        return [s.v["--p700"], s.v["--p500"], s.v["--p300"], s.v["--p180"]]
    return [s.v["--p700"], s.v["--p400"], s.v["--p180"]]


def parts_card(part, buckets, had):
    def draw(s, x, y, w, h):
        s.box(x, y, w, h, line=RULE, r=8)
        s.text(x + 12, y + 20, part.title, 10.5, BOLD)
        s.text(x + w - 12, y + 20, part.note, 7.6, color=MUTED, right=True)
        tones, n = _tones(s, len(part.names)), len(part.names)
        slot = (w - 24) / n
        for k, name in enumerate(part.names):
            px = x + 12 + k * slot
            _dot(s, px, y + 37, tones[k], name, 7.8)
            wide = s.text(px, y + 51, W.short(part.values[k]), 11, BOLD)
            said, sign = W.delta("clicks", part.values[k], part.before[k]) if had else ("", 0)
            if said and wide + 32 < slot + 6:
                s.text(px + wide + 4, y + 51, said, 7, color=s.better(sign))
        top, floor = y + 62, y + h - 24
        columns = list(zip(*part.series))
        most = max([sum(v or 0 for v in c) for c in columns] + [1])
        wide = (w - 24) / max(len(columns), 1)
        gap = max(wide - 40, 2 if wide > 7 else 1 if wide > 3 else .3)
        s.rule(x + 12, floor, x + w - 12, floor, RULE)
        for i, column in enumerate(columns):
            y0 = floor
            for k, v in enumerate(column):
                tall = (v or 0) / most * (floor - top)
                s.box(x + 12 + i * wide + (gap / 2 if gap > 2 else 0), y0 - tall, wide - gap, tall, tones[k])
                y0 -= tall
        first, last = buckets[0]["start"], buckets[-1]["end"]
        year = first[:4] != last[:4]
        if first == last:
            s.text(x + w / 2 - 10, y + h - 11, W.day(last), 7.2, color=MUTED)
            return
        s.text(x + 12, y + h - 11, W.day(first, year), 7.2, color=MUTED)
        s.text(x + w - 12, y + h - 11, W.day(last, year), 7.2, color=MUTED, right=True)

    return Card(HEAD + 140, draw, half=not part.wide)


def _title(s, look, logo, name, small, right):
    # returns where the page goes on
    v = look.color if look.on else s.v["--p"]
    s.box(0, 0, PAGE_W, 5, v)
    x = EDGE
    if look.on:
        if logo:
            wide, tall = s.picture(logo, x, 24, 132, 28)
        else:
            wide = s.text(x, 43, look.name, 13.5, BOLD, room=190)
        x += wide + 12
        s.rule(x, 27, x, 49, RING)
        x += 12
    end = s.text(EDGE + ROOM, 42, right, 8.5, color=MUTED, right=True)
    room = EDGE + ROOM - end - 14 - x
    wide = s.text(x, 43, name, 14, BOLD, room=room)
    if small and wide + 60 < room:
        s.text(x + wide + 7, 43, small, 8.5, color=MUTED, room=room - wide - 7)
    s.rule(EDGE, 64, EDGE + ROOM, 64)


def _tiles(s, y, report):
    totals, had = report.totals, report.had
    now, was = totals["cur"], totals.get("prev") or {}
    slot = ROOM / len(report.shown)
    s.rule(EDGE, y, EDGE + ROOM, y)
    s.rule(EDGE, y + 48, EDGE + ROOM, y + 48)
    for k, metric in enumerate(report.shown):
        x = EDGE + k * slot + (12 if k else 0)
        if k:
            s.rule(EDGE + k * slot, y, EDGE + k * slot, y + 48)
        s.text(x, y + 17, LABELS[metric], 8.5, color=MUTED)
        wide = s.text(x, y + 37, W.value(metric, now.get(metric)), 16, BOLD)
        said, sign = W.delta(metric, now.get(metric), was.get(metric)) if had else ("", 0)
        if report.bare and metric == "clicks":
            said = "no earlier data"
        s.text(x + wide + 6, y + 37, said, 9, color=s.better(sign))


def _pack(blocks, first):
    # pages of (block, x, y, w, h)
    lines, todo = [], list(blocks)
    while todo:
        line = [todo.pop(0)]
        other = next((k for k, b in enumerate(todo) if b.half), None) if line[0].half else None
        if other is not None:
            line.append(todo.pop(other))
        lines.append(line)
    pages, y = [[]], first
    while lines:
        # a shorter line may fill the page
        n = next((n for n, line in enumerate(lines) if y + max(b.height for b in line) <= BOTTOM), None)
        if n is None and pages[-1]:
            pages.append([])
            y = TOP
            continue
        line = lines.pop(n or 0)
        tall, wide = max(b.height for b in line), (ROOM - GAP * (len(line) - 1)) / len(line)
        pages[-1] += [(b, EDGE + k * (wide + GAP), y, wide, tall) for k, b in enumerate(line)]
        y += tall + GAP
    return pages


def _card(report, part, wide):
    if not part.is_list:
        return parts_card(part, report.chart["buckets"], report.had)
    fresh = part.key.startswith("new_")
    if fresh:
        cols = {k: WIDE_COLS[k] for k in ("impressions", "clicks")}
    elif wide:
        cols = {k: WIDE_COLS[k] for k in sorted(report.shown, key=lambda k: k != report.cols[0])}
    else:
        cols = {k: SLIM_COLS[k] for k in report.cols}
    return table(part.title, part.rows, report.had, cols, total=part.total, middle=part.key in ("pages", "new_pages"),
                 fresh=fresh)


def _alone(halves):
    # an odd one takes a row, pairs stay even
    if len(halves) % 2 == 0:
        return None

    def uneven(n):
        tall = [card.height for _, card in halves[:n] + halves[n + 1:]]
        return sum(abs(a - b) for a, b in zip(tall[::2], tall[1::2]))

    return halves[min(reversed(range(len(halves))), key=uneven)][0]


def _blocks(report):
    out = [chart_card(report)] if report.chart else []
    alone = _alone([(p, _card(report, p, False)) for p in report.parts if not p.wide])
    for part in report.parts:
        wide = part.wide or part is alone
        card = _card(report, part, wide)
        card.half = not wide
        out.append(card)
    return out


def _write(look, name, head, first_page, blocks, start):
    out = BytesIO()
    maker = look.name if look.on else OURS
    c = Canvas(out, pagesize=(PAGE_W, PAGE_H), pageCompression=1)
    c.setTitle(f"{name}, {head}")
    for put in (c.setAuthor, c.setCreator, c.setProducer):
        put(maker)
    c.setSubject("Search results")
    s = Sheet(c, look)
    pages = _pack(blocks, start)
    for n, page in enumerate(pages, 1):
        if n == 1:
            first_page(s)
        else:
            wide = s.text(EDGE, 32, name, 9, BOLD, room=ROOM / 3)
            s.text(EDGE + ROOM, 32, head, 8.5, color=MUTED, right=True, room=ROOM - wide - 16)
            s.rule(EDGE, 41, EDGE + ROOM, 41)
        for block, x, y, w, h in page:
            block.draw(s, x, y, w, h)
        s.rule(EDGE, PAGE_H - 34, EDGE + ROOM, PAGE_H - 34)
        wide = s.text(EDGE, PAGE_H - 20, maker, 8, BOLD, INK2, room=190)
        if look.on and look.footer:
            s.text(EDGE + wide + 10, PAGE_H - 20, look.footer, 8, color=MUTED, room=ROOM - wide - 80)
        s.text(EDGE + ROOM, PAGE_H - 20, f"Page {n} of {len(pages)}", 8, color=MUTED, right=True)
        c.showPage()
    c.save()
    return out.getvalue()


def _compared(report):
    return W.span(report.compare, report.compare["end"][:4] != report.range["end"][:4])


def _lines(report):
    first = f"{report.kind}, {W.span(report.range, True)}"
    if report.had:
        first += f", compared with {_compared(report)}"
    return [first, *([f"Showing {', '.join(report.only)}"] if report.only else []), *report.said]


def _nothing(s, y, report):
    s.box(EDGE, y, ROOM, 96, line=RULE, r=8)
    said = Line(report.why or "No data in these dates", TEXT, 10)
    s.ink(MUTED)
    said.draw(s.c, EDGE + (ROOM - said.width) / 2, PAGE_H - y - 51)


def make(report, look):
    site, lines = report.site, _lines(report)
    logo = look.logo() if look.on else None
    tiles = 94 + 13 * (len(lines) - 1)
    start = tiles + (62 if report.totals else 0)

    def first(s):
        _title(s, look, logo, site.name, site.domain if site.name != site.domain else "",
               f"Data to {W.day(report.through)}")
        for n, line in enumerate(lines):
            s.text(EDGE, 82 + 13 * n, line, 9, color=MUTED, room=ROOM)
        if report.totals:
            _tiles(s, tiles, report)
        if not report.has_data:
            _nothing(s, start, report)

    head = f"{report.kind}, {W.span(report.range, True)}{', filtered' if report.only else ''}"
    with busy:
        return _write(look, site.name, head, first, _blocks(report) if report.has_data else [], start)
