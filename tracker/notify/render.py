from datetime import date, datetime

from django.conf import settings
from django.template.loader import render_to_string
from django.urls import reverse

# --p, --p400, --p300 of theme.css
BRAND = {"purple": ("#9333EA", "#C084FC", "#D8B4FE"), "blue": ("#1D4FD8", "#86A8F7", "#B7CBFB")}


def brand():
    main, mid, light = BRAND.get(settings.LOOK, BRAND["blue"])
    return {"brand": main, "brand_mid": mid, "brand_light": light}


def render(name, ctx):
    ctx = {**brand(), **ctx}
    return {"text": render_to_string(f"rt/email/{name}.txt", ctx).strip() + "\n",
            "html": render_to_string(f"rt/email/{name}.html", ctx)}


def footer(base, domain=""):
    if not base:
        return {"settings_href": "", "emails_href": ""}
    return {"settings_href": base + (reverse("dash:alerts", args=[domain]) if domain else reverse("dash:alerts_all")),
            "emails_href": base + reverse("dash:account_emails")}


def fmt_int(n):
    return f"{int(round(n or 0)):,}"


def plural(n, one, many=None):
    return f"{fmt_int(n)} {one if n == 1 else (many or one + 's')}"


def to_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def fmt_day(value, year=False):
    d = to_date(value)
    if d is None:
        return ""
    return f"{d.day} {d:%b} {d.year}" if year else f"{d.day} {d:%b}"
