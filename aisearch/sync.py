from datetime import date

from django.db import transaction

from tracker.models import GscTypePageDay, GscTypeSiteDay
from tracker.sources import gsc

from .models import AiCountryDay, AiDeviceDay

TYPE = "ai"
# Google has nothing earlier
FIRST_DAY = date(2026, 5, 18)


def sync(site, start, end, chunks, fetched):
    total = 0

    def ask(chunk):
        return tuple(list(gsc.fetch(site.gsc_property, *chunk, ["date", *dims], search_type=TYPE))
                     for dims in (("page",), ("country",), ("device",), ()))

    for (a, b), found in fetched(chunks(max(start, FIRST_DAY), end), ask):
        answers = iter(found)

        def rows():
            for r in next(answers):
                yield (date.fromisoformat(r["keys"][0]), *r["keys"][1:]), {
                    "site": site, "clicks": r["clicks"], "impressions": r["impressions"]}

        made = [
            (GscTypePageDay, {"search_type": TYPE},
             {(d, p[:600]): GscTypePageDay(date=d, page=p[:600], search_type=TYPE, **v) for (d, p), v in rows()}),
            (AiCountryDay, None,
             {(d, c[:3].lower()): AiCountryDay(date=d, country=c[:3].lower(), **v) for (d, c), v in rows()}),
            (AiDeviceDay, None,
             {(d, x[:10].upper()): AiDeviceDay(date=d, device=x[:10].upper(), **v) for (d, x), v in rows()}),
            # last, the next sync starts from it
            (GscTypeSiteDay, {"search_type": TYPE},
             {k: GscTypeSiteDay(date=k[0], search_type=TYPE, **v) for k, v in rows()}),
        ]
        with transaction.atomic():
            for model, only, items in made:
                total += model.objects.replace_days(site, a, b, items.values(), only=only)
    return total
