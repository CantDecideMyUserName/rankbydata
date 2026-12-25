from django.db import migrations, models

ANALYTICS = "https://www.googleapis.com/auth/analytics.readonly"


def count_old(apps, schema_editor):
    Conn, Place = apps.get_model("tracker", "GoogleConnection"), apps.get_model("tracker", "AnalyticsPlace")
    Place.objects.bulk_create(Place() for _ in range(Conn.objects.filter(kind="oauth", scopes__contains=ANALYTICS).count()))


class Migration(migrations.Migration):

    dependencies = [
        ('tracker', '0020_share_link_password'),
    ]

    operations = [
        migrations.CreateModel(
            name='AnalyticsPlace',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('at', models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.RunPython(count_old, migrations.RunPython.noop),
    ]
