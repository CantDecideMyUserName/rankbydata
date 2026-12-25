from .models import Portal, ReportDesign, ReportReader, ReportSchedule


def rows(user):
    # for account.json
    return {"report_designs": list(ReportDesign.objects.filter(owner=user).order_by("pk").values(
        "site__domain", "enabled", "name", "color", "footer", "updated")),
        "client_portals": [{"name": p.name, "sites": sorted(p.sites.values_list("domain", flat=True)),
                            "params": p.params, "has_password": bool(p.password), "views": p.views,
                            "last_viewed": p.last_viewed, "created": p.created}
                           for p in Portal.objects.filter(created_by=user).order_by("pk")]}


def files(user):
    for domain, data in (ReportDesign.objects.filter(owner=user).exclude(logo_w=0).order_by("pk")
                         .values_list("site__domain", "logo")):
        yield f"report-logos/{domain or 'all-sites'}.png", bytes(data)


def forget_site(site):
    Portal.sites.through.objects.filter(site=site).delete()
    Portal.objects.filter(sites=None).delete()
    ReportSchedule.objects.filter(site=site).delete()
    ReportReader.objects.filter(site=site).delete()


def forget_user(user):
    Portal.objects.filter(created_by=user).delete()
    ReportSchedule.objects.filter(created_by=user).delete()
    ReportReader.objects.filter(schedules=None, stopped_at=None).delete()
