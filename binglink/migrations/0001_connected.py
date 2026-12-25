import json

from django.db import migrations
from django.utils import timezone


# users who connected Bing before
def link(apps, schema_editor):
    from datakeys.providers.bing import Bing, reference
    from tracker.crypto import encrypt

    DataKey = apps.get_model("datakeys", "DataKey")
    owners = apps.get_model("tracker", "BingConnection").objects.exclude(secret="").values_list("owner_id", flat=True)
    for pk in sorted(set(owners)):
        DataKey.objects.get_or_create(user_id=pk, tool=Bing.slug, defaults={
            "secret": encrypt(json.dumps({"key": reference(pk)})), "limit": Bing.limit * 1_000_000, "added": timezone.now()})


class Migration(migrations.Migration):
    dependencies = [("datakeys", "0001_first"), ("tracker", "0017_bing_oauth")]
    operations = [migrations.RunPython(link, migrations.RunPython.noop)]
