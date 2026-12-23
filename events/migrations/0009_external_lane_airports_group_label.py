from django.db import migrations, models


def seed_airport_locations(apps, schema_editor):
    FlightAirportLocation = apps.get_model('events', 'FlightAirportLocation')
    airports = [
        ('RJOI', 'MCAS Iwakuni', 0),
        ('RJFN', 'Nyutabaru', 1),
        ('RJFZ', 'Tsuiki', 2),
        ('RJOA', 'Hiroshima', 3),
        ('RJFF', 'Fukuoka', 4),
    ]
    for icao, name, order in airports:
        FlightAirportLocation.objects.get_or_create(
            icao=icao,
            defaults={'name': name, 'order': order, 'is_active': True},
        )


def move_external_agencies_to_lane(apps, schema_editor):
    ScheduleAssignment = apps.get_model('events', 'ScheduleAssignment')
    ScheduleAssignment.objects.filter(external_agency__isnull=False).update(lane='external_agency')


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0008_airspace_subselections_grouping_weather'),
    ]

    operations = [
        migrations.CreateModel(
            name='FlightAirportLocation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('icao', models.CharField(max_length=8)),
                ('name', models.CharField(max_length=120)),
                ('is_active', models.BooleanField(default=True)),
                ('order', models.PositiveIntegerField(default=0)),
            ],
            options={
                'ordering': ['order', 'icao'],
            },
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='group_label',
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AlterField(
            model_name='scheduleassignment',
            name='lane',
            field=models.CharField(choices=[('planned_flow', 'Duties and Snivs'), ('airspace', 'Airspace'), ('flights', 'Flights'), ('simulator', 'Simulator'), ('external_agency', 'External Agencies'), ('meeting', 'Meeting')], default='flights', max_length=30),
        ),
        migrations.RunPython(seed_airport_locations, migrations.RunPython.noop),
        migrations.RunPython(move_external_agencies_to_lane, migrations.RunPython.noop),
    ]
