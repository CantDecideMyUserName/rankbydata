from datetime import date

from django.db import transaction

from tracker.models import GscTypePageDay, GscTypeSiteDay
from tracker.sources import gsc

from .models import AiCountryDay, AiDeviceDay

TYPE = "ai"
# Google has nothing earlier
FIRST_DAY = date(2026, 5, 18)


def sync(site, start, end, chunks):
    total = 0
    for a, b in chunks(max(start, FIRST_DAY), end):
        def rows(*dims):
            for r in gsc.fetch(site.gsc_property, a, b, ["date", *dims], search_type=TYPE):
                yield (date.fromisoformat(r["keys"][0]), *r["keys"][1:]), {
                    "site": site, "clicks": r["clicks"], "impressions": r["impressions"]}

        made = [
            (GscTypeSiteDay, {"search_type": TYPE},
             {k: GscTypeSiteDay(date=k[0], search_type=TYPE, **v) for k, v in rows()}),
            (GscTypePageDay, {"search_type": TYPE},
             {(d, p[:600]): GscTypePageDay(date=d, page=p[:600], search_type=TYPE, **v) for (d, p), v in rows("page")}),
            (AiCountryDay, {},
             {(d, c[:3].lower()): AiCountryDay(date=d, country=c[:3].lower(), **v) for (d, c), v in rows("country")}),
            (AiDeviceDay, {},
             {(d, x[:10].upper()): AiDeviceDay(date=d, device=x[:10].upper(), **v) for (d, x), v in rows("device")}),
        ]
        with transaction.atomic():
            for model, only, items in made:
                model.objects.filter(site=site, date__range=(a, b), **only).delete()
                model.objects.bulk_create(items.values(), batch_size=5000)
                total += len(items)
    return total
