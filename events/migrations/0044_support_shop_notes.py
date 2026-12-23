from datetime import time

from django.db import migrations


def add_support_shop_notes(apps, schema_editor):
    Category = apps.get_model('events', 'MonthlyNodeCategory')
    Preset = apps.get_model('events', 'MonthlyFlowPreset')
    database = schema_editor.connection.alias
    for unit in ('mals-12', 'mwss-171'):
        for number in range(1, 7):
            category, _ = Category.objects.using(database).get_or_create(
                unit=unit, name=f'S-{number}', defaults={'color': '#f0c04c'},
            )
            Preset.objects.using(database).get_or_create(
                unit=unit, category=category, node_type='custom', title=f'S-{number}',
                defaults={
                    'start_time': time(8), 'duration_minutes': 60,
                    'notes': '', 'wave_plan': '', 'color': '#f0c04c', 'order': number,
                },
            )


class Migration(migrations.Migration):
    dependencies = [('events', '0043_unit_planning_templates')]
    operations = [migrations.RunPython(add_support_shop_notes, migrations.RunPython.noop)]
