from django.apps import AppConfig
from django.db.models.signals import pre_delete


def forget_site(sender, instance, **kwargs):
    from .models import Delivery

    # messages name the site
    Delivery.objects.filter(sites=instance).delete()


class HooksConfig(AppConfig):
    name = "hooks"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        pre_delete.connect(forget_site, sender="tracker.Site", dispatch_uid="hooks.forget_site")
