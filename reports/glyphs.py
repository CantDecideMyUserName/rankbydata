import re
import unicodedata
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import ShapedStr, TTFont, shapeStr

FOLDER = Path(__file__).resolve().parent / "fonts"
TEXT, BOLD = "InstrumentSans-Text", "InstrumentSans-SemiBold"
WIDE, ASIA, GONE = "NotoSans", "DroidSansFallback", "\ufffd"
SCRIPTS = (
    (0x0530, 0x058F, "NotoSansArmenian"), (0x0590, 0x05FF, "NotoSansHebrew"),
    (0x0600, 0x06FF, "NotoSansArabic"), (0x0750, 0x077F, "NotoSansArabic"), (0x0780, 0x07BF, "NotoSansThaana"),
    (0x08A0, 0x08FF, "NotoSansArabic"), (0x0900, 0x097F, "NotoSansDevanagari"),
    (0x0980, 0x09FF, "NotoSansBengali"), (0x0A00, 0x0A7F, "NotoSansGurmukhi"),
    (0x0A80, 0x0AFF, "NotoSansGujarati"), (0x0B00, 0x0B7F, "NotoSansOriya"), (0x0B80, 0x0BFF, "NotoSansTamil"),
    (0x0C00, 0x0C7F, "NotoSansTelugu"), (0x0C80, 0x0CFF, "NotoSansKannada"),
    (0x0D00, 0x0D7F, "NotoSansMalayalam"), (0x0D80, 0x0DFF, "NotoSansSinhala"),
    (0x0E00, 0x0E7F, "NotoSansThai"), (0x0E80, 0x0EFF, "NotoSansLao"), (0x0F00, 0x0FFF, "NotoSerifTibetan"),
    (0x1000, 0x109F, "NotoSansMyanmar"), (0x10A0, 0x10FF, "NotoSansGeorgian"), (0x1100, 0x11FF, "ReportHangul"),
    (0x1200, 0x139F, "NotoSansEthiopic"), (0x1780, 0x17FF, "NotoSansKhmer"),
    (0x1C90, 0x1CBF, "NotoSansGeorgian"), (0x2D00, 0x2D2F, "NotoSansGeorgian"),
    (0x2D80, 0x2DDF, "NotoSansEthiopic"), (0x2E80, 0x312F, ASIA), (0x3130, 0x318F, "ReportHangul"),
    (0x3190, 0x9FFF, ASIA), (0xA9E0, 0xA9FF, "NotoSansMyanmar"), (0xAA60, 0xAA7F, "NotoSansMyanmar"),
    (0xAB00, 0xAB2F, "NotoSansEthiopic"), (0xAC00, 0xD7A3, "ReportHangul"), (0xF900, 0xFAFF, ASIA),
    (0xFB13, 0xFB17, "NotoSansArmenian"), (0xFB1D, 0xFB4F, "NotoSansHebrew"),
    (0xFB50, 0xFDFF, "NotoSansArabic"), (0xFE70, 0xFEFC, "NotoSansArabic"), (0xFF00, 0xFFEF, ASIA),
)
RIGHT = ("NotoSansHebrew", "NotoSansArabic", "NotoSansThaana")
PLAIN = (TEXT, BOLD, WIDE, ASIA, "ReportHangul")
JOINERS = "\u200c\u200d"
MIRROR = str.maketrans("()[]{}<>", ")(][}{><")


def font(name):
    # read from disk when first needed
    if name not in pdfmetrics._fonts:
        made = TTFont(name, str(FOLDER / f"{name}.ttf"))
        # equal names share one file
        made.face.name = name.encode()
        pdfmetrics.registerFont(made)
    return pdfmetrics.getFont(name)


def has(name, char):
    return ord(char) in font(name).face.charToGlyph


def _font_for(char, base):
    if has(base, char):
        return base
    code = ord(char)
    for lo, hi, name in SCRIPTS:
        if lo <= code <= hi:
            return name if has(name, char) else None
    return next((name for name in (WIDE, ASIA) if has(name, char)), None)


def _side(char, name):
    if name in RIGHT:
        return "N" if char.isdigit() else "R"
    return "N" if char.isdigit() else "L" if char.isalpha() else ""


def _clean(text):
    out = []
    for char in unicodedata.normalize("NFC", text):
        kind = unicodedata.category(char)
        if char.isspace():
            char = " "
        elif char in "\ufe0e\ufe0f" or kind in ("Cc", "Cs", "Cn", "Co") or kind == "Cf" and char not in JOINERS:
            continue
        out.append(char)
    return re.sub(" +", " ", "".join(out))


def _pieces(text, base):
    # [font, text, side] in typing order
    out, text = [], _clean(text)
    turns = any(unicodedata.bidirectional(char) in ("R", "AL") for char in text)
    for char in text:
        kind = unicodedata.category(char)[0]
        last = out[-1] if out else None
        if char in JOINERS and (not last or last[0] in PLAIN):
            continue
        if char == " " and last and last[1][-1] == " ":
            continue
        if last and (kind == "M" or char in JOINERS or last[2] == "R" and char == " ") and has(last[0], char):
            last[1] += char
            continue
        name = _font_for(char, base)
        if name is None:
            if kind != "L":
                continue
            name, char = WIDE, GONE
        side = _side(char, name)
        if last and last[2] == "N" and char in "%.,:/":
            side = "N"
        if side == "L" and last and last[2] == "R" and last[1][-1] == " ":
            # the gap belongs to neither side
            last[1] = last[1][:-1]
            out.append([base, " ", ""])
            last = out[-1]
        if last and last[0] == name and (last[2] == side or not turns):
            last[1] += char
        else:
            out.append([name, char, side])
    return out


def _seen(pieces):
    # order on paper, right to left words
    strong = [p[2] for p in pieces if p[2] in ("L", "R")]
    if "R" not in strong:
        return pieces
    base, groups = strong[0], []
    for n, piece in enumerate(pieces):
        before = next((p[2] for p in pieces[n::-1] if p[2] in ("L", "R")), base)
        side = piece[2]
        if side == "N":
            side = before
        elif not side:
            after = next((p[2] for p in pieces[n:] if p[2] in ("L", "R")), base)
            side = before if before == after else base
            if side == "R":
                piece = [piece[0], piece[1][::-1].translate(MIRROR), ""]
        if groups and groups[-1][0] == side:
            groups[-1][1].append(piece)
        else:
            groups.append((side, [piece]))
    turned = [group[::-1] if side == "R" else group for side, group in groups]
    return [p for group in (turned[::-1] if base == "R" else turned) for p in group]


class Line:
    def __init__(self, text, name, size):
        self.size, self.runs, self.width = size, [], 0
        for run, words, side in _seen(_pieces(str(text), name)):
            # readers turn these letters back
            said = words[::-1] if side == "R" else words
            if run not in PLAIN:
                if side == "N" and run in RIGHT:
                    words = words[::-1]
                words = shapeStr(words, run, size)
            wide = (sum(d.x_advance for d in words.__shapeData__) * size / 1000 if isinstance(words, ShapedStr)
                    else pdfmetrics.stringWidth(words, run, size))
            self.runs.append((run, words, wide, said))
            self.width += wide

    def draw(self, canvas, x, y):
        for name, words, wide, said in self.runs:
            canvas.setFont(name, self.size)
            shaped = name not in PLAIN
            if shaped:
                # joined letters still copy right
                canvas._code.append(f"/Span <</ActualText <FEFF{said.encode('utf-16-be').hex()}>>> BDC")
            canvas.drawString(x, y, words)
            if shaped:
                canvas._code.append("EMC")
            x += wide


def width(text, name, size):
    return Line(text, name, size).width


def _whole(text):
    # never between a letter and its marks, or after a joining sign
    return [m.end() for m in re.finditer(r"[^\u200c\u200d](?:[\u200c\u200d][^\u200c\u200d]?|(?=.)\B)?", text)
            if m.end() >= len(text)
            or unicodedata.category(text[m.end()])[0] != "M" and unicodedata.combining(text[m.end() - 1]) != 9]


def fit(text, name, size, room, middle=False):
    line = Line(text, name, size)
    if line.width <= room:
        return line
    text = str(text)
    tail = ""
    if middle and len(text) > 24:
        # whole words at the end
        found = re.search(r"[-/_?=][^/]{8,22}/?$", text)
        tail = found[0] if found else text[-14:]
        if width(tail, name, size) > room * .6:
            tail = ""
    ends = _whole(text[:len(text) - len(tail)])
    lo, hi = 0, len(ends)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        head = text[:ends[mid - 1]].rstrip(" -/_")
        if width(f"{head}\u2026{tail}", name, size) <= room:
            lo = mid
        else:
            hi = mid - 1
    head = text[:ends[lo - 1]].rstrip(" -/_") if lo else ""
    return Line(f"{head}\u2026{tail}", name, size)
