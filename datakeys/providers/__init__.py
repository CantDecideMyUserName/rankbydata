from functools import cache
from importlib import import_module
from pkgutil import iter_modules

from django.conf import settings

from .base import Tool


@cache
def found():
    out = {}
    for m in iter_modules(__path__):
        if m.name == "base":
            continue
        module = import_module(f"{__name__}.{m.name}")
        mine = [c for c in vars(module).values()
                if isinstance(c, type) and issubclass(c, Tool) and c.__module__ == module.__name__]
        if len(mine) != 1 or mine[0].slug != m.name:
            raise RuntimeError(f"datakeys/providers/{m.name}.py needs one Tool with slug = {m.name!r}")
        out[m.name] = mine[0]
    return dict(sorted(out.items(), key=lambda kv: kv[1].name.lower()))


def tools():
    every = dict(found())
    if settings.DEBUG and settings.DATAKEYS_FAKE:
        from ..fake import Fake
        every[Fake.slug] = Fake
    return every


def agreed(cls):
    return not cls.terms.consent or cls.slug in settings.DATAKEYS_CONSENT


def offered():
    return {slug: cls for slug, cls in tools().items() if agreed(cls)}
