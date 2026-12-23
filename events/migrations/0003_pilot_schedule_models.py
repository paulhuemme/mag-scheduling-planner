from datetime import time

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def create_default_schedule_items(apps, schema_editor):
    ScheduleCode = apps.get_model('events', 'ScheduleCode')
    DefaultMeeting = apps.get_model('events', 'DefaultMeeting')

    for order, code, label, code_type, color in [
        (1, 'T&R', 'Training and Readiness', 'event', '#4a6f52'),
        (2, 'QUAL', 'Qualification Designation', 'event', '#e60000'),
        (3, 'ENVIR', 'Environmental Training', 'event', '#1f9ec7'),
        (4, 'HOTBOARD', 'Hotboard', 'event', '#0d6efd'),
        (5, 'SNIVS', 'SNIVS', 'event', '#c218c2'),
        (6, 'CEP', 'CEP', 'event', '#0dcaf0'),
        (7, '2K3K', '2K/3K Event', 'event', '#0dcaf0'),
        (8, 'SIM', 'Simulator Block', 'simulator', '#701f1f'),
    ]:
        ScheduleCode.objects.get_or_create(
            code=code,
            defaults={
                'label': label,
                'code_type': code_type,
                'color': color,
                'order': order,
            },
        )

    for title, recurrence, day_of_week, day_of_month, start_time, end_time, order in [
        ('Daily Maintenance Meeting', 'daily', None, None, time(7, 30), time(8, 0), 1),
        ('Weekly Flight Schedule Review', 'weekly', 0, None, time(9, 0), time(10, 0), 2),
        ('Monthly Training Review', 'monthly', None, 1, time(13, 0), time(14, 0), 3),
    ]:
        DefaultMeeting.objects.get_or_create(
            title=title,
            defaults={
                'recurrence': recurrence,
                'day_of_week': day_of_week,
                'day_of_month': day_of_month,
                'start_time': start_time,
                'end_time': end_time,
                'order': order,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('events', '0002_event_archive_fields'),
    ]

    operations = [
        migrations.CreateModel(
            name='Pilot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=120)),
                ('color', models.CharField(default='#e60000', max_length=7)),
                ('currency_valid_until', models.DateField(blank=True, null=True)),
                ('is_active', models.BooleanField(default=True)),
                ('order', models.PositiveIntegerField(default=0)),
            ],
            options={
                'ordering': ['order', 'name'],
            },
        ),
        migrations.CreateModel(
            name='ScheduleCode',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=24)),
                ('label', models.CharField(max_length=120)),
                ('code_type', models.CharField(choices=[('event', 'Event Code'), ('simulator', 'Simulator')], default='event', max_length=20)),
                ('color', models.CharField(default='#701f1f', max_length=7)),
                ('is_active', models.BooleanField(default=True)),
                ('order', models.PositiveIntegerField(default=0)),
            ],
            options={
                'ordering': ['code_type', 'order', 'code'],
            },
        ),
        migrations.CreateModel(
            name='DefaultMeeting',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('title', models.CharField(max_length=140)),
                ('recurrence', models.CharField(choices=[('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly')], default='daily', max_length=20)),
                ('day_of_week', models.PositiveSmallIntegerField(blank=True, help_text='Monday is 0, Sunday is 6.', null=True)),
                ('day_of_month', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('start_time', models.TimeField()),
                ('end_time', models.TimeField()),
                ('color', models.CharField(default='#151515', max_length=7)),
                ('is_active', models.BooleanField(default=True)),
                ('order', models.PositiveIntegerField(default=0)),
            ],
            options={
                'ordering': ['order', 'start_time', 'title'],
            },
        ),
        migrations.CreateModel(
            name='ScheduleAssignment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('schedule_date', models.DateField()),
                ('lane', models.CharField(choices=[('planned_flow', 'Planned Flow'), ('airspace', 'Airspace'), ('flights', 'Flights'), ('simulator', 'Simulator'), ('meeting', 'Meeting')], default='flights', max_length=30)),
                ('start_time', models.TimeField()),
                ('end_time', models.TimeField()),
                ('title', models.CharField(blank=True, max_length=160)),
                ('notes', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='schedule_assignments', to='events.schedulecode')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_schedule_assignments', to=settings.AUTH_USER_MODEL)),
                ('pilot', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='schedule_assignments', to='events.pilot')),
            ],
            options={
                'ordering': ['schedule_date', 'start_time', 'lane'],
            },
        ),
        migrations.RunPython(create_default_schedule_items, migrations.RunPython.noop),
    ]
