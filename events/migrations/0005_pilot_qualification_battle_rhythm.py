from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0004_scheduleassignment_flight_details'),
    ]

    operations = [
        migrations.AddField(
            model_name='pilot',
            name='qualification',
            field=models.CharField(blank=True, choices=[('section_lead', 'Section Lead'), ('division_lead', 'Division Lead'), ('lti', 'LTI'), ('mission_commander', 'Mission Commander'), ('wti', 'WTI')], max_length=40),
        ),
        migrations.AlterField(
            model_name='defaultmeeting',
            name='day_of_week',
            field=models.PositiveSmallIntegerField(blank=True, choices=[(0, 'Monday'), (1, 'Tuesday'), (2, 'Wednesday'), (3, 'Thursday'), (4, 'Friday'), (5, 'Saturday'), (6, 'Sunday')], help_text='Monday is 0, Sunday is 6.', null=True),
        ),
        migrations.AlterField(
            model_name='scheduleassignment',
            name='lane',
            field=models.CharField(choices=[('planned_flow', 'Duties and Snivs'), ('airspace', 'Airspace'), ('flights', 'Flights'), ('simulator', 'Simulator'), ('meeting', 'Meeting')], default='flights', max_length=30),
        ),
        migrations.AddField(
            model_name='defaultmeeting',
            name='monthly_pattern',
            field=models.CharField(choices=[('date', 'Specific date'), ('weekday', 'Weekday pattern')], default='date', max_length=20),
        ),
        migrations.AddField(
            model_name='defaultmeeting',
            name='monthly_week',
            field=models.PositiveSmallIntegerField(blank=True, choices=[(1, 'First'), (2, 'Second'), (3, 'Third'), (4, 'Fourth'), (5, 'Last')], null=True),
        ),
        migrations.AddField(
            model_name='defaultmeeting',
            name='monthly_weekday',
            field=models.PositiveSmallIntegerField(blank=True, choices=[(0, 'Monday'), (1, 'Tuesday'), (2, 'Wednesday'), (3, 'Thursday'), (4, 'Friday'), (5, 'Saturday'), (6, 'Sunday')], null=True),
        ),
    ]
