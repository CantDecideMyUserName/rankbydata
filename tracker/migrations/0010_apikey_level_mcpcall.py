import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def to_level(apps, schema_editor):
    ApiKey = apps.get_model("tracker", "ApiKey")
    ApiKey.objects.filter(can_write=True).update(level="change")


def to_can_write(apps, schema_editor):
    ApiKey = apps.get_model("tracker", "ApiKey")
    ApiKey.objects.exclude(level="read").update(can_write=True)


class Migration(migrations.Migration):

    dependencies = [
        ("tracker", "0009_users_connections"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="apikey",
            name="level",
            field=models.CharField(choices=[("read", "Read only"), ("change", "Read and change"),
                                            ("full", "Full admin")], default="read", max_length=8),
        ),
        migrations.RunPython(to_level, to_can_write),
        migrations.RemoveField(model_name="apikey", name="can_write"),
        migrations.CreateModel(
            name="McpCall",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("tool", models.CharField(max_length=80)),
                ("args", models.JSONField(default=dict, help_text="Secrets replaced with [hidden]")),
                ("status", models.CharField(choices=[("done", "Done"), ("preview", "Asked to confirm"),
                                                     ("error", "Error")], max_length=8)),
                ("error", models.CharField(blank=True, max_length=300)),
                ("created", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("key", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL,
                                          related_name="calls", to="tracker.apikey")),
                ("user", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL,
                                           related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created", "-id"]},
        ),
    ]
