import base64
import binascii
import threading
from io import BytesIO

from PIL import Image, ImageOps

MOST_BYTES = 1_500_000
MOST_PIXELS, MOST_SIDE = 4_000_000, 4_000
BOX = (640, 240)
KINDS = ("PNG", "JPEG", "WEBP")
WRONG = "Use a PNG, JPG or WebP picture."
# an open picture fills memory
opening = threading.Lock()


def read(text):
    # data:image/png;base64,...
    head, _, body = str(text or "").partition(",")
    if not head.startswith("data:") or not head.endswith(";base64") or len(body) > MOST_BYTES * 4 // 3 + 8:
        raise ValueError(f"{WRONG} It can be up to 1.5 MB.")
    try:
        return base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(WRONG) from None


def clean(raw):
    if not raw or len(raw) > MOST_BYTES:
        raise ValueError("The logo can be up to 1.5 MB.")
    with opening:
        return _clean(raw)


def _clean(raw):
    try:
        # the content decides, never the name
        im = Image.open(BytesIO(raw), formats=KINDS)
        if im.width * im.height > MOST_PIXELS or max(im.size) > MOST_SIDE:
            raise ValueError("That picture is too large. Make it 2,000 by 2,000 or smaller first.")
        if im.format == "JPEG":
            im.draft("RGB", (BOX[0] * 2, BOX[1] * 2))
        im = ImageOps.exif_transpose(im).convert("RGBA")
    except ValueError as e:
        raise ValueError(str(e) if str(e).startswith("That") else WRONG) from None
    except Exception:  # noqa: BLE001
        raise ValueError(WRONG) from None
    # empty edges only
    box = im.getchannel("A").getbbox()
    if box is None:
        raise ValueError("That picture is empty.")
    im = im.crop(box)
    im.thumbnail(BOX, Image.Resampling.LANCZOS)
    out = BytesIO()
    im.save(out, "PNG", optimize=True)
    return {"logo": out.getvalue(), "logo_w": im.width, "logo_h": im.height, "logo_light": _light(im)}


def _light(im):
    # would vanish on white paper
    seen = [(r + g + b) / 3 for r, g, b, a in im.resize((32, 32)).get_flattened_data() if a > 60]
    return bool(seen) and min(seen) > 215


def as_url(data):
    return f"data:image/png;base64,{base64.b64encode(bytes(data)).decode()}"
