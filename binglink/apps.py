from django.apps import AppConfig


class BinglinkConfig(AppConfig):
    name = "binglink"

    def ready(self):
        from . import link  # noqa: F401
