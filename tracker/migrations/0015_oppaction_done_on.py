from django.db import migrations, models
from django.utils import timezone

TAG = "From Opportunities: "


def fill(apps, schema_editor):
    db = schema_editor.connection.alias
    OppAction = apps.get_model("tracker", "OppAction")
    Note = apps.get_model("tracker", "Note")
    # the page kept dates in notes
    dates = {(sid, text): day for sid, text, day in Note.objects.using(db).filter(description__startswith=TAG)
             .order_by("date", "id").values_list("site_id", "description", "date")}
    for row in OppAction.objects.using(db).filter(status="done"):
        day = dates.get((row.site_id, f"{TAG}{row.kind}: {row.key}")) or timezone.localdate(row.updated)
        OppAction.objects.using(db).filter(pk=row.pk).update(done_on=day)


class Migration(migrations.Migration):
    dependencies = [("tracker", "0013_clarity")]

    operations = [
        migrations.AddField("oppaction", "done_on",
                            models.DateField(blank=True, help_text="Finish date, only when done", null=True)),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
