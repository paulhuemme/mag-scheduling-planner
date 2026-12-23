from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0027_meeting_attendees_poc'),
    ]

    operations = [
        migrations.AlterField(
            model_name='schedulecode',
            name='code_type',
            field=models.CharField(
                choices=[
                    ('event', 'Event Code'),
                    ('simulator', 'Simulator'),
                    ('airspace', 'Airspace'),
                    ('duty', 'Duty Type'),
                    ('sniv', 'SNIV Type'),
                    ('mx', 'MX Node'),
                    ('s2', 'S-2 Node'),
                    ('s4', 'S-4 Node'),
                    ('s5', 'S-5 Node'),
                    ('s6', 'S-6 Node'),
                ],
                default='event',
                max_length=20,
            ),
        ),
    ]
