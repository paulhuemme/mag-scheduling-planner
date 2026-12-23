from django.db import migrations


def copy_planning_templates(apps, schema_editor):
    model_names = (
        'PersonnelCategory', 'PersonnelSubCategory', 'PersonnelQualification',
        'MonthlyNodeCategory', 'ScheduleCode', 'AirspaceSubSelection', 'CurrencyRule',
        'FlightAirportLocation', 'ExternalAgencyStatus', 'MonthlyFlowPreset',
        'MaintenancePlanTemplate',
    )
    database = schema_editor.connection.alias
    for unit in ('mwss-171', 'mals-12', 'vmfa-121', 'vmgr-152'):
        copied_ids = {}
        for model_name in model_names:
            model = apps.get_model('events', model_name)
            copied_ids[model._meta.label_lower] = {}
            for source in model.objects.using(database).filter(unit='vmfa-242'):
                values = {'unit': unit}
                for field in model._meta.concrete_fields:
                    if field.primary_key or field.name == 'unit' or getattr(field, 'auto_now', False) or getattr(field, 'auto_now_add', False):
                        continue
                    value = getattr(source, field.attname)
                    if field.is_relation and value is not None:
                        value = copied_ids[field.related_model._meta.label_lower][value]
                    values[field.attname] = value
                clone = model.objects.using(database).create(**values)
                copied_ids[model._meta.label_lower][source.pk] = clone.pk


class Migration(migrations.Migration):
    dependencies = [('events', '0042_unit_scheduling')]
    operations = [migrations.RunPython(copy_planning_templates)]
