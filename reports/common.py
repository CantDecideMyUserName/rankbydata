import re

from tracker.access import can_edit
from tracker.api.common import BadInput, get_site

READ_ONLY = "You can look at this site, not change it."
# names and subjects strangers read
LINKS = re.compile(r"://|www\.|\w\.\w{2,}|[<>@]")


def edit_site(user, domain):
    # unknown sites answer 404 first
    site = get_site(user, domain)
    if not can_edit(user, site):
        raise BadInput(READ_ONLY, code="read_only", status=403)
    return site
