from .access import is_admin

LIMITS = (("gsc_property", 190), ("bing_site_url", 190), ("ga4_property", 40))


def save_site(user, site, data):
    if "name" in data:
        site.name = " ".join(str(data["name"]).split())[:120] or site.name
    if is_admin(user):
        for field, size in LIMITS:
            if field in data and not (site.platform and field != "gsc_property"):
                setattr(site, field, str(data[field]).strip()[:size])
        if "active" in data:
            site.active = bool(data["active"])
    site.save(update_fields=["name", "gsc_property", "bing_site_url", "ga4_property", "active"])
    return site
