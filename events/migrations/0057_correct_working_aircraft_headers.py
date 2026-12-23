from django.db import migrations


def rename_fields(apps, schema_editor, names):
    Cell = apps.get_model('events', 'WorkingFlightScheduleCell')
    cells = Cell.objects.using(schema_editor.connection.alias)
    for old, new in names:
        for cell in cells.filter(section='performance', field_name=old).iterator():
            if not cells.filter(unit=cell.unit, schedule_date=cell.schedule_date,
                                row_key=cell.row_key, field_name=new, section='performance').exists():
                cells.filter(pk=cell.pk).update(field_name=new)


def forwards(apps, schema_editor):
    rename_fields(apps, schema_editor, [('pit', 'rit'), ('ril', 'ru'), ('llrp', 'lrip')])


def backwards(apps, schema_editor):
    rename_fields(apps, schema_editor, [('rit', 'pit'), ('ru', 'ril'), ('lrip', 'llrp')])


class Migration(migrations.Migration):
    dependencies = [('events', '0056_aircraft_performance_fields')]
    operations = [migrations.RunPython(forwards, backwards)]
