import math
import re

HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
INK, WHITE, BLACK = "#1B1D22", "#FFFFFF", "#000000"
# WCAG AA for normal text
READABLE = 4.5
# lightness step from --p, share of its colour
DARKER = {"--p900": (-.146, .64), "--p800": (-.09, .76), "--p750": (-.053, .88), "--p700": (-.053, .88)}
LIGHTER = {"--p500": (.62, .83), "--p400": (.74, .56), "--p300": (.843, .33), "--p250": (.857, .3),
           "--p200": (.897, .2), "--p180": (.909, .18), "--p160": (.924, .14), "--p-grey": (.924, .07),
           "--p100": (.939, .09), "--p2": (.946, .11), "--p3": (.979, .05)}


def clean(value):
    text = str(value or "").strip()
    if re.fullmatch(r"#?[0-9a-fA-F]{3}", text):
        text = "#" + "".join(c * 2 for c in text.lstrip("#"))
    if text and not text.startswith("#"):
        text = f"#{text}"
    if not HEX.match(text):
        raise ValueError("Pick a colour, like #1D4FD8.")
    return text.upper()


def rgb(color):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _linear(c):
    return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4


def _curve(c):
    return 12.92 * c if c <= .0031308 else 1.055 * c ** (1 / 2.4) - .055


def luminance(color):
    r, g, b = map(_linear, rgb(color))
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + .05) / (lo + .05)


# https://bottosson.github.io/posts/oklab/
def _lch(color):
    r, g, b = map(_linear, rgb(color))
    p = [math.cbrt(x) for x in (.4122214708 * r + .5363325363 * g + .0514459929 * b,
                                .2119034982 * r + .6806995451 * g + .1073969566 * b,
                                .0883024619 * r + .2817188376 * g + .6299787005 * b)]
    a = 1.9779984951 * p[0] - 2.4285922050 * p[1] + .4505937099 * p[2]
    k = .0259040371 * p[0] + .7827717662 * p[1] - .8086757660 * p[2]
    return .2104542553 * p[0] + .7936177850 * p[1] - .0040720468 * p[2], math.hypot(a, k), math.atan2(k, a)


def _channels(light, chroma, hue):
    a, b = chroma * math.cos(hue), chroma * math.sin(hue)
    p = [(light + .3963377774 * a + .2158037573 * b) ** 3, (light - .1055613458 * a - .0638541728 * b) ** 3,
         (light - .0894841775 * a - 1.2914855480 * b) ** 3]
    return (4.0767416621 * p[0] - 3.3077115913 * p[1] + .2309699292 * p[2],
            -1.2684380046 * p[0] + 2.6097574011 * p[1] - .3413193965 * p[2],
            -.0041960863 * p[0] - .7034186147 * p[1] + 1.7076147010 * p[2])


def _hex(light, chroma, hue):
    light = min(max(light, 0), 1)
    # less colour until screens can show it
    while chroma > .002 and not all(-.0005 <= c <= 1.0005 for c in _channels(light, chroma, hue)):
        chroma *= .96
    return "#" + "".join(f"{round(255 * min(max(_curve(min(max(c, 0), 1)), 0), 1)):02X}"
                         for c in _channels(light, chroma, hue))


def text_on(color):
    # white first, it looks calmer
    if contrast(WHITE, color) >= READABLE:
        return WHITE
    return INK if contrast(INK, color) >= READABLE else BLACK


def on_white(color):
    # same hue, dark enough to read
    if contrast(WHITE, color) >= READABLE:
        return color
    light, chroma, hue = _lch(color)
    while True:
        light -= .01
        out = _hex(light, chroma, hue)
        if light < .1 or contrast(WHITE, out) >= READABLE:
            return out


def shades(color):
    main = on_white(color)
    light, chroma, hue = _lch(main)
    out = {"--p": main}
    for name, (step, part) in DARKER.items():
        out[name] = _hex(max(light + step, .12), chroma * part, hue)
    _, chroma, hue = _lch(color)
    for name, (level, part) in LIGHTER.items():
        out[name] = _hex(max(level, light + .05) if name == "--p500" else level, chroma * part, hue)
    return {**out, "--b": color, "--on": text_on(color)}
