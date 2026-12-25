import hashlib

from django.db import migrations, models


# only when going back
def fill_hash(apps, schema_editor):
    model = apps.get_model("bots", "BotPage")
    rows = []
    for row in model.objects.only("path").iterator(chunk_size=5000):
        row.path_hash = hashlib.sha1(row.path.encode("utf-8")).hexdigest()
        rows.append(row)
    model.objects.bulk_update(rows, ["path_hash"], batch_size=500)


class Migration(migrations.Migration):

    dependencies = [
        ('bots', '0003_plain_indexes'),
        ('tracker', '0023_plain_indexes'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='botpage',
            name='one_bot_page',
        ),
        migrations.AddIndex(
            model_name='botpage',
            index=models.Index(fields=['site', 'source', 'date'], name='bot_page_day'),
        ),
        migrations.RunPython(migrations.RunPython.noop, fill_hash),
        migrations.AlterField(
            model_name='botpage',
            name='path_hash',
            field=models.CharField(default='', max_length=40),
        ),
        migrations.RemoveField(
            model_name='botpage',
            name='path_hash',
        ),
    ]
