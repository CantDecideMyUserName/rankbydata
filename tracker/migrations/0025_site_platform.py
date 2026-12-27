from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tracker', '0024_syncrun_done'),
    ]

    operations = [
        migrations.AddField(
            model_name='site',
            name='platform',
            field=models.CharField(blank=True, db_default='', default='', help_text='Social profiles only, for example tiktok', max_length=20),
        ),
    ]
