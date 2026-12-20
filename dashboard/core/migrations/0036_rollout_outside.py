from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0035_rollout_items'),
    ]

    operations = [
        migrations.AddField(
            model_name='rolloutcontrol',
            name='outside',
            field=models.JSONField(default=list),
        ),
    ]
