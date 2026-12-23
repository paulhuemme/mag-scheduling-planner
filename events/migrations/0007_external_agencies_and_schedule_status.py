from django.db import migrations, models
import django.db.models.deletion


def seed_external_agency_statuses(apps, schema_editor):
    ExternalAgencyStatus = apps.get_model('events', 'ExternalAgencyStatus')
    defaults = [
        ('Not Requested', '#6c757d', 0),
        ('Requested', '#f0c04c', 1),
        ('Approved', '#198754', 2),
        ('Denied', '#dc3545', 3),
    ]
    for label, color, order in defaults:
        ExternalAgencyStatus.objects.get_or_create(
            label=label,
            defaults={'color': color, 'order': order, 'is_active': True},
        )


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0006_schedulecode_airspace_type'),
    ]

    operations = [
        migrations.CreateModel(
            name='ExternalAgency',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=140)),
                ('poc_name', models.CharField(blank=True, max_length=120)),
                ('poc_number', models.CharField(blank=True, max_length=60)),
                ('poc_email', models.EmailField(blank=True, max_length=254)),
                ('is_active', models.BooleanField(default=True)),
                ('order', models.PositiveIntegerField(default=0)),
            ],
            options={
                'verbose_name_plural': 'External agencies',
                'ordering': ['order', 'name'],
            },
        ),
        migrations.CreateModel(
            name='ExternalAgencyStatus',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('label', models.CharField(max_length=80)),
                ('color', models.CharField(default='#6c757d', max_length=7)),
                ('is_active', models.BooleanField(default=True)),
                ('order', models.PositiveIntegerField(default=0)),
            ],
            options={
                'verbose_name_plural': 'External agency statuses',
                'ordering': ['order', 'label'],
            },
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='external_agency',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='schedule_assignments', to='events.externalagency'),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='external_status',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='schedule_assignments', to='events.externalagencystatus'),
        ),
        migrations.RunPython(seed_external_agency_statuses, migrations.RunPython.noop),
    ]
