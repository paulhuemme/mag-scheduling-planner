import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('events', '0049_monthly_flow_weekly_slots')]

    operations = [
        migrations.AddField(
            model_name='pilotqualification', name='color',
            field=models.CharField(blank=True, default='', max_length=7, validators=[
                django.core.validators.RegexValidator('^#[0-9a-fA-F]{6}$', 'Choose a valid color.'),
            ]),
        ),
        migrations.AddField(
            model_name='scheduleassignment', name='additional_codes',
            field=models.ManyToManyField(blank=True, related_name='additional_flight_assignments', to='events.schedulecode'),
        ),
    ]
