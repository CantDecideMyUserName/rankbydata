from django.db.models import Q

from .access import sites_for
from .models import UserSitePref


def hidden_ids(user):
    if user is None or not user.is_authenticated:
        return set()
    return set(UserSitePref.objects.filter(user=user, hidden=True).values_list("site_id", flat=True))


def visible_sites(user, keep=None):
    qs = sites_for(user).filter(active=True)
    hidden = hidden_ids(user)
    if hidden:
        # current site stays listed
        cond = ~Q(pk__in=hidden)
        if keep is not None:
            cond |= Q(pk=keep.pk)
        qs = qs.filter(cond)
    return qs.order_by("domain")


def save_choice(user, shown_ids):
    shown = set(shown_ids)
    prefs = {p.site_id: p for p in UserSitePref.objects.filter(user=user)}
    for site_id in sites_for(user).filter(active=True).values_list("pk", flat=True):
        hide = site_id not in shown
        pref = prefs.get(site_id)
        if pref is None:
            if hide:
                UserSitePref.objects.create(user=user, site_id=site_id, hidden=True)
        elif pref.hidden != hide:
            pref.hidden = hide
            pref.save(update_fields=["hidden", "updated"])
