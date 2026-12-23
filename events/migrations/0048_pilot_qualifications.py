from django.db import migrations, models
import django.db.models.deletion
import django.db.models.functions.text
import events.models
import events.units


DEFAULTS = (
    ('section_lead', 'Section Lead'), ('division_lead', 'Division Lead'),
    ('lti', 'LTI'), ('mission_commander', 'Mission Commander'), ('wti', 'WTI'),
)


def copy_qualifications(apps, schema_editor):
    Pilot = apps.get_model('events', 'Pilot')
    Qualification = apps.get_model('events', 'PilotQualification')
    database = schema_editor.connection.alias
    units = {'vmfa-242', 'vmfa-121'} | set(
        Pilot.objects.using(database).order_by().values_list('unit', flat=True).distinct()
    )
    for unit in units:
        for order, (key, name) in enumerate(DEFAULTS):
            Qualification.objects.using(database).get_or_create(
                unit=unit, key=key, defaults={'name': name, 'order': order},
            )
    for pilot in Pilot.objects.using(database).exclude(legacy_qualification=''):
        qualification, _ = Qualification.objects.using(database).get_or_create(
            unit=pilot.unit, key=pilot.legacy_qualification,
            defaults={'name': pilot.legacy_qualification},
        )
        Pilot.objects.using(database).filter(pk=pilot.pk).update(qualification_id=qualification.pk)


def restore_legacy_qualifications(apps, schema_editor):
    Pilot = apps.get_model('events', 'Pilot')
    database = schema_editor.connection.alias
    for pilot in Pilot.objects.using(database).select_related('qualification'):
        Pilot.objects.using(database).filter(pk=pilot.pk).update(
            legacy_qualification=pilot.qualification.key if pilot.qualification_id else '',
        )


class Migration(migrations.Migration):
    dependencies = [('events', '0047_auto_sniv_until_1630')]

    operations = [
        migrations.CreateModel(
            name='PilotQualification',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('unit', models.CharField(choices=events.units.UNIT_CHOICES, db_index=True,
                                         default=events.units.current_unit_slug, editable=False, max_length=16)),
                ('name', models.CharField(max_length=120)),
                ('key', models.CharField(default=events.models.pilot_qualification_key, editable=False, max_length=40)),
                ('is_active', models.BooleanField(default=True)),
                ('order', models.PositiveIntegerField(default=0)),
            ],
            options={'ordering': ['order', 'name', 'pk']},
        ),
        migrations.AddConstraint(
            model_name='pilotqualification',
            constraint=models.UniqueConstraint(fields=('unit', 'key'), name='unique_unit_pilot_qualification_key'),
        ),
        migrations.AddConstraint(
            model_name='pilotqualification',
            constraint=models.UniqueConstraint(django.db.models.functions.text.Lower('name'), models.F('unit'),
                                               name='unique_unit_pilot_qualification_name'),
        ),
        migrations.RenameField(model_name='pilot', old_name='qualification', new_name='legacy_qualification'),
        migrations.AddField(
            model_name='pilot', name='qualification',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='pilots', to='events.pilotqualification'),
        ),
        migrations.RunPython(copy_qualifications, restore_legacy_qualifications),
        migrations.RemoveField(model_name='pilot', name='legacy_qualification'),
    ]
