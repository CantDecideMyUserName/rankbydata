from functools import partial

from django.db import transaction
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from tracker.history import store
from tracker.models import BingConnection, GoogleConnection, Site

from . import oauth


@receiver(pre_delete, sender=GoogleConnection)
def release_google_sites(sender, instance, **kwargs):
    Site.all_objects.filter(google_conn=instance).update(gsc_property="", ga4_property="")


# covers deleted users too
@receiver(pre_delete, sender=GoogleConnection)
def end_google_access(sender, instance, **kwargs):
    token = oauth.token_of(instance)
    if token:
        transaction.on_commit(partial(oauth.revoke_token, token), robust=True)


@receiver(pre_delete, sender=BingConnection)
def release_bing_sites(sender, instance, **kwargs):
    Site.all_objects.filter(bing_conn=instance).update(bing_site_url="")


@receiver(post_delete, sender=Site)
def drop_history(sender, instance, **kwargs):
    if store.on():
        transaction.on_commit(partial(store.drop_site, instance.pk))
