from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0011_security_kind'),
    ]

    operations = [
        migrations.AlterField(
            model_name='run',
            name='kind',
            field=models.CharField(choices=[('triage', 'Triage'), ('implement', 'Implement'), ('steward', 'Steward'), ('audit', 'Audit'), ('retro', 'Retro'), ('sweep', 'Sweep'), ('security-sweep', 'Security Sweep')], max_length=20),
        ),
    ]
