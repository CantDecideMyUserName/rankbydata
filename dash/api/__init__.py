from importlib import import_module
from pkgutil import iter_modules

from dash import converters  # noqa: F401

app_name = "dash_api"
# every file adds its addresses
urlpatterns = [p for m in iter_modules(__path__) for p in import_module(f"{__name__}.{m.name}").urlpatterns]
