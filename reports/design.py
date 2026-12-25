from dataclasses import dataclass
from functools import cached_property

from django.db.models import Q

from tracker.access import is_admin, owner_of

from . import colors, logo
from .common import LINKS
from .models import ReportDesign

NAME_MOST, FOOTER_MOST = 60, 160
OURS = "Rank by Data"


@dataclass(frozen=True)
class Look:
    on: bool = False
    name: str = ""
    color: str = "#1D4FD8"
    footer: str = ""
    logo_w: int = 0
    logo_h: int = 0
    version: int = 0
    pk: int = 0

    @cached_property
    def shades(self):
        return colors.shades(self.color)

    @property
    def css(self):
        return "".join(f"{k}:{v};" for k, v in self.shades.items())

    def logo(self):
        if not self.logo_w:
            return None
        data = ReportDesign.objects.filter(pk=self.pk).values_list("logo", flat=True).first()
        return bytes(data) if data else None

    def key(self):
        # equal looks print the same
        return (self.on, self.name, self.color, self.footer, self.pk if self.logo_w else 0)


PLAIN = Look()


def look_of(row):
    if row is None or not row.enabled:
        return PLAIN
    return Look(True, row.name, row.color, row.footer, row.logo_w, row.logo_h, int(row.updated.timestamp()), row.pk)


def _owner(user):
    # admins share one design
    return None if user is None or is_admin(user) else user


def holder_of(site):
    return _owner(owner_of(site))


def holder_for(user):
    return _owner(user)


def row_of(holder, site=None):
    return ReportDesign.objects.filter(owner=holder, site=site).defer("logo").order_by("pk").first()


def look_for(site):
    holder = holder_of(site)
    return look_of(row_of(holder, site) or row_of(holder))


def look_for_sites(sites):
    holders = {getattr(h, "pk", None): h for h in map(holder_of, sites)}
    if len(holders) != 1:
        return PLAIN
    holder, = holders.values()
    rows = {r.site_id: r for r in ReportDesign.objects.filter(owner=holder).filter(Q(site=None) | Q(site__in=sites))
            .defer("logo").order_by("-pk")}
    usual = look_of(rows.get(None))
    looks = [look_of(rows[s.pk]) if s.pk in rows else usual for s in sites]
    if len({look.key() for look in looks}) == 1:
        return looks[0]
    # sites that differ show the usual one
    own = {look.key(): look for look in looks if look.on}
    return usual if usual.on or len(own) != 1 else next(iter(own.values()))


def _line(data, key, most, label):
    value = data.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    value = " ".join(value.split())
    if len(value) > most:
        raise ValueError(f"{label} can be up to {most} letters.")
    return value


def clean(data):
    out = {"name": _line(data, "name", NAME_MOST, "The name"), "footer": _line(data, "footer", FOOTER_MOST, "The last line"),
           "color": colors.clean(data.get("color"))}
    # the sender name in emails
    if LINKS.search(out["name"]):
        raise ValueError("Use a name without a web address or email in it.")
    if not isinstance(data.get("on", False), bool):
        raise ValueError("on must be true or false.")
    out["enabled"] = data.get("on", False)
    if out["enabled"] and not out["name"]:
        raise ValueError("Type the name your clients know you by.")
    if "logo" in data:
        out.update(logo.clean(logo.read(data["logo"])) if data["logo"]
                   else {"logo": None, "logo_w": 0, "logo_h": 0, "logo_light": False})
    return out


def save(holder, site, values):
    row = row_of(holder, site)
    if row is None:
        # a new one starts with the usual logo
        base = ReportDesign.objects.filter(owner=holder, site=None).first() if site and "logo" not in values else None
        row = ReportDesign(owner=holder, site=site)
        for key in ("logo", "logo_w", "logo_h", "logo_light") if base else ():
            setattr(row, key, getattr(base, key))
    for key, value in values.items():
        setattr(row, key, value)
    row.save()
    return row


def as_json(row):
    row = row or ReportDesign()
    picture = None
    if row.logo_w:
        data = row.logo if row.pk is None else ReportDesign.objects.values_list("logo", flat=True).get(pk=row.pk)
        picture = logo.as_url(data)
    return {"on": row.enabled, "name": row.name, "color": row.color, "footer": row.footer, "logo": picture,
            "logo_w": row.logo_w, "logo_h": row.logo_h, "logo_light": row.logo_light, "vars": colors.shades(row.color)}
