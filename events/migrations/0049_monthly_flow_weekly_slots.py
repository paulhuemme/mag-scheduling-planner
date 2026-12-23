from django.db import migrations, models


def remember_existing_slots(apps, schema_editor):
    Flow = apps.get_model('events', 'MonthlyFlightFlow')
    Assignment = apps.get_model('events', 'ScheduleAssignment')
    alias = schema_editor.connection.alias
    flows = {
        (flow.unit, flow.pk): flow
        for flow in Flow.objects.using(alias).filter(node_type='flight_window')
    }
    prefix = 'MONTHLY_FLOW_FLIGHT:'
    for assignment in Assignment.objects.using(alias).filter(notes__contains=prefix).iterator():
        marker = next((line.strip() for line in assignment.notes.splitlines() if line.strip().startswith(prefix)), '')
        parts = marker[len(prefix):].split(':')
        if len(parts) != 3 or not all(part.isdigit() for part in parts):
            continue
        flow = flows.get((assignment.unit, int(parts[0])))
        if flow is None:
            continue
        # Also remember the monthly date if a weekly writer moved this flight.
        for day in {flow.flow_date, assignment.schedule_date}:
            slots = flow.weekly_generated_slots.setdefault(day.isoformat(), [])
            if marker not in slots:
                slots.append(marker)
    for flow in flows.values():
        if flow.weekly_generated_slots:
            Flow.objects.using(alias).filter(pk=flow.pk).update(weekly_generated_slots=flow.weekly_generated_slots)


class Migration(migrations.Migration):
    dependencies = [('events', '0048_pilot_qualifications')]

    operations = [
        migrations.AddField(
            model_name='monthlyflightflow', name='weekly_generated_slots',
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
        migrations.RunPython(remember_existing_slots, migrations.RunPython.noop),
    ]
