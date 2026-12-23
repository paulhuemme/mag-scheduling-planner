from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0007_external_agencies_and_schedule_status'),
    ]

    operations = [
        migrations.CreateModel(
            name='AirspaceSubSelection',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=120)),
                ('color', models.CharField(default='#701f1f', max_length=7)),
                ('is_active', models.BooleanField(default=True)),
                ('order', models.PositiveIntegerField(default=0)),
                ('airspace', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='subselections', to='events.schedulecode')),
            ],
            options={
                'ordering': ['airspace', 'order', 'name'],
            },
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='airspace_subselection',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='schedule_assignments', to='events.airspacesubselection'),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='end_weather',
            field=models.CharField(blank=True, choices=[('', 'No icon'), ('sun', 'Sunny'), ('partly_sunny', 'Partly Sunny'), ('cloudy', 'Cloudy'), ('rain', 'Rain / Clouds'), ('thunderstorms', 'Thunderstorms'), ('fog', 'Fog / Low Visibility')], max_length=30),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='group_display',
            field=models.CharField(choices=[('stacked', 'Stacked'), ('overlay', 'Overlay')], default='stacked', max_length=12),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='group_key',
            field=models.CharField(blank=True, db_index=True, max_length=36),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='group_order',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='start_weather',
            field=models.CharField(blank=True, choices=[('', 'No icon'), ('sun', 'Sunny'), ('partly_sunny', 'Partly Sunny'), ('cloudy', 'Cloudy'), ('rain', 'Rain / Clouds'), ('thunderstorms', 'Thunderstorms'), ('fog', 'Fog / Low Visibility')], max_length=30),
        ),
    ]
