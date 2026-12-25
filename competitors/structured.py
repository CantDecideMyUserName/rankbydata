import json
import re

from .addresses import stable_image, stable_link
from .fetch import strip_controls

# change without an edit
MOVING = {
    "@context", "datemodified", "sddatepublished", "pricevaliduntil", "lastreviewed", "ratingvalue", "ratingcount",
    "reviewcount", "interactioncount", "userinteractioncount", "commentcount", "answercount", "upvotecount",
}
IMAGE_KEYS = {"image", "logo", "thumbnailurl", "contenturl", "photo", "primaryimageofpage"}
BROKEN = "Not valid JSON"
MAX_DEPTH = 12
MAX_VALUES = 20000
MAX_CHARS = 2_000_000
MAX_TYPE = 200
MAX_VALUE = 400
MARKUP = re.compile(r"<[^<>]{1,200}>")
WRAPPING = re.compile(r"^\s*(?:<!--|//\s*<!\[CDATA\[|<!\[CDATA\[)|(?:-->|//\s*\]\]>|\]\]>)\s*$")


def _text(value):
    value = value.encode("utf-8", "replace").decode("utf-8")
    return " ".join(MARKUP.sub(" ", strip_controls(value)).split())


def _type(node):
    value = node.get("@type")
    names = value if isinstance(value, list) else [value]
    names = [re.split(r"[/#:]", _text(n))[-1] for n in names if isinstance(n, str)]
    return "/".join(sorted(set(filter(None, names))))[:MAX_TYPE]


class _Reader:
    def __init__(self):
        self.left, self.room = MAX_VALUES, MAX_CHARS

    def value(self, raw, path):
        if raw is None or self.left <= 0 or self.room <= 0:
            return []
        self.left -= 1
        if isinstance(raw, bool):
            text = "true" if raw else "false"
        else:
            text = _text(str(raw))
        if text.startswith(("http://", "https://", "/")):
            image = IMAGE_KEYS & set(path.lower().split(".")[-2:])
            text = stable_image(text) if image else stable_link(text)
        if not text:
            return []
        line = "%s: %s" % (path, text[:MAX_VALUE])
        self.room -= len(line)
        return [line]

    def node(self, node, path, depth):
        if depth > MAX_DEPTH or self.left <= 0 or self.room <= 0:
            return []
        if isinstance(node, list):
            blocks = sorted(self.node(item, path, depth + 1) for item in node)
            return [line for block in blocks for line in block]
        if not isinstance(node, dict):
            return self.value(node, path)
        lines = []
        for key in sorted(node, key=str):
            if key.startswith("@") or key.lower() in MOVING:
                continue
            lines += self.node(node[key], "%s.%s" % (path, _text(key)[:80]), depth + 1)
        if lines:
            return lines
        return self.value(node.get("@value") or _type(node) or node.get("@id"), path)

    def roots(self, data, depth=0):
        if depth > MAX_DEPTH:
            return []
        if isinstance(data, list):
            return [block for item in data for block in self.roots(item, depth + 1)]
        if not isinstance(data, dict):
            return []
        out = self.roots(data["@graph"], depth + 1) if "@graph" in data else []
        node = {k: v for k, v in data.items() if k != "@graph"}
        name = _type(node)
        if name or len(node) > ("@context" in node) + ("@id" in node):
            out.append(self.node(node, name or "No type", 0))
        return out


def read_json_ld(texts):
    reader = _Reader()
    blocks = []
    for raw in texts:
        try:
            data = json.loads(WRAPPING.sub("", raw or "").strip(), strict=False)
        except (ValueError, RecursionError):
            if (raw or "").strip():
                blocks.append([BROKEN])
            continue
        try:
            blocks += reader.roots(data)
        except RecursionError:
            blocks.append([BROKEN])
    unique = sorted({tuple(block) for block in blocks if block})
    return [line for block in unique for line in block]


def parts(lines):
    return {".".join(line.split(": ", 1)[0].split(".")[:2]) for line in lines or [] if line != BROKEN}
