from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0003_pilot_schedule_models'),
    ]

    operations = [
        migrations.AddField(
            model_name='scheduleassignment',
            name='arrival_airport',
            field=models.CharField(blank=True, max_length=8),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='departure_airport',
            field=models.CharField(blank=True, max_length=8),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='secondary_pilot',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='secondary_schedule_assignments', to='events.pilot'),
        ),
    ]
