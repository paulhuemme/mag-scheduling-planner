from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0005_pilot_qualification_battle_rhythm'),
    ]

    operations = [
        migrations.AlterField(
            model_name='schedulecode',
            name='code_type',
            field=models.CharField(choices=[('event', 'Event Code'), ('simulator', 'Simulator'), ('airspace', 'Airspace')], default='event', max_length=20),
        ),
    ]
