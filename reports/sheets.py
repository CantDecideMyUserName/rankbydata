import re
from datetime import date
from io import BytesIO

import xlsxwriter

from tracker.api import views as V
from tracker.api.common import state_errors
from tracker.share.options import SKIP
from tracker.sources import offline

from . import words as W
from .content import FEW, LABELS, METRICS, PARTS, Source
from .design import OURS

NUMBER = re.compile(r"-?(?:0|[1-9]\d{0,14})(?:\.\d+)?%?")
DAY = re.compile(r"\d{4}-\d\d-\d\d")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
ROWS, WIDEST = 20000, 70


def _kind(values, first):
    # one type for the whole column
    found = [v for v in values if v not in (None, "")]
    if not found:
        return "text"
    if all(isinstance(v, date) or isinstance(v, str) and DAY.fullmatch(v) for v in found):
        return "day"
    if first:
        # a search can be a number
        return "text"
    if any(isinstance(v, bool) for v in found):
        return "text"
    if all(isinstance(v, (int, float)) or NUMBER.fullmatch(str(v)) for v in found):
        said = [str(v) for v in found if isinstance(v, str)]
        if any(v.endswith("%") for v in said):
            return "percent"
        whole = all(float(v).is_integer() for v in found) and not any("." in v for v in said)
        return "whole" if whole else "part"
    return "text"


def _value(kind, v):
    if v in (None, ""):
        return None
    if kind == "day":
        return v if isinstance(v, date) else date.fromisoformat(v)
    if kind == "percent":
        return float(str(v).rstrip("%")) / 100
    if kind in ("whole", "part"):
        return float(v)
    return CONTROL.sub("", str(v))[:32000]


class Book:
    def __init__(self, maker, color, on_color):
        self.out = BytesIO()
        self.wb = xlsxwriter.Workbook(self.out, {
            "constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False,
            "strings_to_numbers": False, "default_date_format": "d mmm yyyy"})
        self.wb.set_properties({"author": maker, "title": "Search results"})
        make = self.wb.add_format
        self.head = make({"bold": True, "bg_color": color, "font_color": on_color, "valign": "vcenter"})
        self.strong, self.muted = make({"bold": True, "font_size": 14}), make({"font_color": "#70757F"})
        self.formats = {"day": make({"num_format": "d mmm yyyy", "align": "left"}), "text": make(),
                        "whole": make({"num_format": "#,##0"}), "part": make({"num_format": "#,##0.0"}),
                        "percent": make({"num_format": "0.00%"}),
                        # editing the cell keeps it text
                        "risky": make({"quote_prefix": True})}
        self.names = set()

    def _name(self, title):
        name = re.sub(r"[\[\]:*?/\\']", " ", title)[:31].strip() or "Sheet"
        base, n = name, 1
        while name.lower() in self.names:
            n += 1
            name = f"{base[:28]} {n}"
        self.names.add(name.lower())
        return name

    def put(self, sheet, row, col, value, kind="text"):
        value = _value(kind, value)
        if value is None:
            return
        if kind == "day":
            sheet.write_datetime(row, col, value, self.formats[kind])
        elif kind == "text":
            sheet.write_string(row, col, value, self.formats["risky" if value.startswith(V.FORMULA) else "text"])
        else:
            sheet.write_number(row, col, value, self.formats[kind])

    def table(self, title, header, rows):
        rows = [list(r) for r in rows]
        sheet = self.wb.add_worksheet(self._name(title))
        kinds = [_kind([r[c] for r in rows], c == 0) for c in range(len(header))]
        for c, name in enumerate(header):
            most = max([len(str(name)) + 3, *(len(str(r[c])) + 2 for r in rows[:300] if r[c] is not None)])
            sheet.set_column(c, c, min(WIDEST, max(12, most)))
        sheet.freeze_panes(1, 0)
        sheet.set_row(0, 20)
        for c, name in enumerate(header):
            sheet.write_string(0, c, str(name), self.head)
        for n, row in enumerate(rows, 1):
            for c, value in enumerate(row):
                self.put(sheet, n, c, value, kinds[c])
        if rows:
            sheet.autofilter(0, 0, len(rows), len(header) - 1)
        return sheet

    def bytes(self):
        self.wb.close()
        return self.out.getvalue()


def _summary(book, meta, had, totals, site, shown):
    sheet = book.wb.add_worksheet(book._name("Summary"))
    sheet.set_column(0, 0, 24)
    sheet.set_column(1, 3, 20)
    sheet.write_string(0, 0, site.name, book.strong)
    said = W.span(meta["range"], True) + (f", compared with {W.span(meta['compare'], True)}" if had else "")
    sheet.write_string(1, 0, said, book.muted)
    if meta["only"]:
        sheet.write_string(2, 0, f"Showing {', '.join(meta['only'])}"[:32000], book.muted)
    if not (totals["cur"].get("impressions") or totals["cur"].get("clicks")):
        sheet.write_string(4, 0, "No data in these dates", book.formats["text"])
        return False
    head = ["", "Now"] + (["Before", "Change"] if had else [])
    for c, name in enumerate(head):
        sheet.write_string(4, c, name, book.head)
    now, was = totals["cur"], totals.get("prev") or {}
    kinds = {"clicks": "whole", "impressions": "whole", "ctr": "percent", "position": "part"}
    for n, metric in enumerate(shown, 5):
        a, b = now.get(metric), was.get(metric)
        sheet.write_string(n, 0, LABELS[metric], book.formats["text"])
        for c, v in enumerate((a, b) if had else (a,), 1):
            if v is not None:
                sheet.write_number(n, c, v, book.formats[kinds[metric]])
        if had and a is not None and b is not None:
            share = metric in ("clicks", "impressions")
            if not share or b:
                sheet.write_number(n, 3, (a - b) / b if share else a - b,
                                   book.formats["percent" if share or metric == "ctr" else "part"])
    return True


def _short(header, rows):
    # our own groups stay ours
    keep = [n for n, name in enumerate(header) if name not in SKIP]
    return [header[n] for n in keep], ([row[n] for n in keep] for row in rows)


def make(link, look, query=None):
    # (range, bytes) of every row
    src = Source(link, query)
    shades = look.shades
    with offline.no_live(offline.SHARED):
        meta = src.meta()
        compare, few = meta.get("compare"), FEW.get(meta["state"]["type"])
        # same rule as the PDF
        had = bool(compare) and (meta.get("earliest") or "") <= min(compare["start"], meta["range"]["start"])
        chart = src.get("chart")
        book = Book(look.name if look.on else OURS, shades["--b"], shades["--on"])
        empty = {"cur": {}, "prev": {}}
        if not _summary(book, meta, had, empty if chart.get("unavailable") else chart["totals"], link.site,
                        METRICS[:3] if few else METRICS):
            return meta["range"], book.bytes()
        with state_errors(src.eng):
            state, _ = V._state(src.eng, src.query)
            ctx = src.eng.context.build_context(link.site, state, user=src.user)
            wanted = [("chart", "By day" if meta["range"]["granularity"] == "day" else "Over time")]
            for name in src.options.show:
                if not few or name in few:
                    wanted += [(key, title) for key, title, _ in PARTS[name] if had or not key.startswith("new_")]
            for key, title in wanted:
                header, rows = src.eng.sections.export_rows(ctx, key)
                header, rows = _short(header, rows)
                rows = [r for _, r in zip(range(ROWS), rows)]
                if rows:
                    book.table(title, header, rows)
    return meta["range"], book.bytes()
