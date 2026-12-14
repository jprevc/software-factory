from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0006_dependency_counts'),
    ]

    operations = [
        migrations.CreateModel(
            name='DisplaySettings',
            fields=[
                ('id', models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                ('fold_after', models.PositiveSmallIntegerField(default=6)),
                ('shipped_hours', models.PositiveSmallIntegerField(default=24)),
                ('not_started_minutes', models.PositiveSmallIntegerField(default=30)),
                ('ghost_minutes', models.PositiveSmallIntegerField(default=5)),
                ('stale_minutes', models.PositiveSmallIntegerField(default=5)),
                ('activity_page', models.PositiveSmallIntegerField(default=15)),
                ('activity_window', models.CharField(default='7d', max_length=8)),
                ('activity_refresh', models.PositiveSmallIntegerField(default=60)),
                ('metrics_window', models.CharField(default='30d', max_length=8)),
                ('ledger_weeks', models.PositiveSmallIntegerField(default=8)),
            ],
        ),
    ]
