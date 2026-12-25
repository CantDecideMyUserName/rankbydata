import json

from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from datakeys import keys
from datakeys.models import DataKey
from datakeys.providers.bing import Bing, is_reference, reference
from tracker.crypto import CryptoError, decrypt, encrypt
from tracker.models import BingConnection


def ours(key):
    try:
        return is_reference(json.loads(decrypt(key.secret)))
    except (CryptoError, ValueError):
        return False


def _key(user_id):
    return DataKey.objects.filter(user=user_id, tool=Bing.slug).first()


def on(user_id):
    key = _key(user_id)
    if key is None:
        DataKey.objects.get_or_create(user_id=user_id, tool=Bing.slug, defaults={
            "secret": encrypt(json.dumps({"key": reference(user_id)})), "limit": Bing.limit * 1_000_000,
            "added": timezone.now()})
    elif key.last_error and ours(key):
        DataKey.objects.filter(pk=key.pk).update(last_error="")


def off(user_id):
    key = _key(user_id)
    if key and ours(key):
        keys.remove(key.user, Bing.slug)


@receiver(post_save, sender=BingConnection, dispatch_uid="binglink-on")
def connected(sender, instance, raw=False, **kwargs):
    if not raw:
        (on if instance.secret else off)(instance.owner_id)


@receiver(post_delete, sender=BingConnection, dispatch_uid="binglink-off")
def disconnected(sender, instance, origin=None, **kwargs):
    # a removed account takes everything along
    if getattr(origin, "model", type(origin)) is BingConnection:
        off(instance.owner_id)
