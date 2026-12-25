from importlib import import_module
from types import SimpleNamespace

from tracker.analytics import context, errors, filters, sections, state
from tracker.registry import ENGINES

PARTS = ("state", "context", "sections", "filters")


def load(source="google"):
    if source == "google":
        return SimpleNamespace(errors=errors, state=state, context=context, sections=sections, filters=filters)
    base = ENGINES[source]
    return SimpleNamespace(errors=errors, **{name: import_module(f"{base}.{name}") for name in PARTS})
