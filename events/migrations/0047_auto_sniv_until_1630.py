from datetime import datetime, time, timedelta

from django.db import migrations
from django.db.models import Q
from django.utils import timezone


def extend_automatic_snivs(apps, schema_editor):
    Assignment = apps.get_model('events', 'ScheduleAssignment')
    database = schema_editor.connection.alias
    nodes = Assignment.objects.using(database).filter(
        unit__in=('vmfa-242', 'vmfa-121'),
        schedule_date__gte=timezone.localdate(),
        lane='planned_flow',
        notes='Auto SNIV after duty.',
        start_time=time(8),
    ).filter(Q(title__iexact='SNIV') | Q(code__code_type='sniv')).select_related('code')
    for node in nodes:
        minutes = (node.code.default_duration_minutes or 60) if node.code else 60
        previous_end = (datetime.combine(node.schedule_date, time(8)) + timedelta(minutes=max(15, minutes))).time()
        # Preserve nodes whose hours were manually adjusted after generation.
        if node.end_time == previous_end and node.end_time != time(16, 30):
            Assignment.objects.using(database).filter(pk=node.pk).update(
                end_time=time(16, 30), updated_at=timezone.now(),
            )


class Migration(migrations.Migration):
    dependencies = [('events', '0046_website_links')]

    operations = [migrations.RunPython(extend_automatic_snivs, migrations.RunPython.noop)]
