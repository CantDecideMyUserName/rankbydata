from .access import sites_for
from .sitechoice import visible_sites


def site_switch(request):
    match = getattr(request, "resolver_match", None)
    domain = match.kwargs.get("domain") if match else None
    user = getattr(request, "user", None)
    keep = sites_for(user).filter(domain=domain).first() if domain else None
    return {"switch_sites": visible_sites(getattr(request, "user", None), keep).only("domain", "name")}
