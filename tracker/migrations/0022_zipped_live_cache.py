import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tracker', '0021_analytics_places'),
    ]

    operations = [
        # only a cache, a new table is quicker
        migrations.DeleteModel(name='LiveCache'),
        migrations.CreateModel(
            name='LiveCache',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('key', models.CharField(help_text='sha256 of the site and request', max_length=64, unique=True)),
                ('created', models.DateTimeField(auto_now=True)),
                ('expires', models.DateTimeField(db_index=True, default=django.utils.timezone.now, help_text='Never read after this')),
                ('payload', models.BinaryField()),
                ('site', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='tracker.site')),
            ],
        ),
    ]
