from datetime import datetime, time, timedelta

from dateutil.rrule import DAILY, MONTHLY, WEEKLY, rrule, weekday
from django import forms
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import ExternalAgency, RosterEvent, ScheduleAssignment, ScheduleCode, ScheduleRecurrence, WorkingFlightScheduleCell


class ScheduleRecurrenceForm(forms.Form):
    frequency = forms.ChoiceField(choices=ScheduleRecurrence.FREQUENCIES)
    interval = forms.IntegerField(min_value=1, max_value=52, initial=1)
    start_date = forms.DateField(input_formats=['%Y-%m-%d'])
    until_date = forms.DateField(input_formats=['%Y-%m-%d'])
    start_time = forms.TimeField(input_formats=['%H:%M'])
    end_time = forms.TimeField(input_formats=['%H:%M'])
    weekdays = forms.TypedMultipleChoiceField(choices=[(day, day) for day in range(7)], coerce=int, required=False)

    def clean(self):
        data = super().clean()
        first, last = data.get('start_date'), data.get('until_date')
        if first and last:
            if last < first:
                self.add_error('until_date', 'End date must be on or after the start date.')
            elif last - first > timedelta(days=366):
                self.add_error('until_date', 'Choose an end date within one year of the start date.')
        start, end = data.get('start_time'), data.get('end_time')
        if start and end and start == end:
            self.add_error('end_time', 'Start and end times must differ.')
        if data.get('frequency') == 'weekly' and not data.get('weekdays') and first:
            data['weekdays'] = [first.weekday()]
        if data.get('frequency') != 'weekly':
            data['weekdays'] = []
        if not self.errors and not recurrence_dates(data):
            self.add_error('until_date', 'No occurrences fall within these dates. Choose a later end date.')
        return data


def recurrence_dates(values):
    rule = rrule(
        {'daily': DAILY, 'weekly': WEEKLY, 'monthly': MONTHLY}[values['frequency']],
        dtstart=datetime.combine(values['start_date'], time.min),
        until=datetime.combine(values['until_date'], time.max),
        interval=values['interval'],
        byweekday=values['weekdays'] or None,
        wkst=0,
    )
    return [value.date() for value in rule]


COPY_EXCLUDED = {
    'id', 'schedule_date', 'start_time', 'end_time', 'recurrence', 'recurrence_date',
    'recurrence_snapshot', 'created_at', 'updated_at', 'created_by',
}


def assignment_snapshot(node):
    fields = {
        field.attname: field.value_to_string(node)
        for field in node._meta.concrete_fields
        if field.name not in {'id', 'recurrence', 'recurrence_date', 'recurrence_snapshot', 'created_at', 'updated_at', 'created_by'}
    }
    fields['additional_codes'] = sorted(node.additional_codes.values_list('pk', flat=True))
    fields['airspace_subselections'] = sorted(node.airspace_subselections.values_list('pk', flat=True))
    return fields


def serialize_recurrence(rule):
    if not rule:
        return None
    return {
        'active': rule.is_active, 'frequency': rule.frequency, 'interval': rule.interval,
        'start_date': rule.start_date.isoformat(), 'until_date': rule.until_date.isoformat() if rule.until_date else '',
        'start_time': rule.start_time.strftime('%H:%M'), 'end_time': rule.end_time.strftime('%H:%M'),
        'weekdays': rule.weekdays,
    }


@transaction.atomic
def save_recurrence(source, values, user, stop=False):
    # Lock the source and rule so double submissions cannot duplicate occurrences.
    source = ScheduleAssignment.objects.select_for_update().get(pk=source.pk)
    rule = ScheduleRecurrence.objects.select_for_update().get(pk=source.recurrence_id) if source.recurrence_id else None
    if stop and not rule:
        return source, [], []
    if not rule:
        rule = ScheduleRecurrence.objects.create(**values)
        source.recurrence = rule
        source.save(update_fields=['recurrence'])
    for name, value in values.items():
        setattr(rule, name, value)
    rule.is_active = not stop
    wanted = set() if stop else set(recurrence_dates(values))
    ledger = set(rule.generated_dates)
    existing = list(rule.occurrences.select_for_update().all())
    occupied = {node.recurrence_date: node for node in existing if node.recurrence_date}
    overrides = set(WorkingFlightScheduleCell.objects.filter(
        row_key__in=[f'flight-{node.pk}' for node in existing],
    ).values_list('row_key', flat=True))
    prototype = {field.attname: getattr(source, field.attname) for field in source._meta.concrete_fields if field.name not in COPY_EXCLUDED}
    prototype.update(group_key='', group_label='', group_order=0, group_display=ScheduleAssignment.STACKED,
                     start_weather='', end_weather='')
    extra_codes = list(source.additional_codes.all())
    airspaces = list(source.airspace_subselections.all())
    changed, deleted = [], []
    today = timezone.localdate()
    for nominal_date, node in occupied.items():
        if node.pk == source.pk or node.schedule_date < today:
            continue
        if node.recurrence_snapshot != assignment_snapshot(node) or f'flight-{node.pk}' in overrides:
            continue
        if nominal_date not in wanted:
            deleted.append(node.pk)
            node.delete()
            ledger.discard(nominal_date.isoformat())
        elif not stop:
            for name, value in prototype.items():
                setattr(node, name, value)
            node.start_time, node.end_time = values['start_time'], values['end_time']
            node.save()
            node.additional_codes.set(extra_codes)
            node.airspace_subselections.set(airspaces)
            node.recurrence_snapshot = assignment_snapshot(node)
            node.save(update_fields=['recurrence_snapshot'])
            changed.append(node)
    for day in sorted(wanted):
        key = day.isoformat()
        if key in ledger:
            continue
        # The original is retained, not moved or overwritten by the recurrence form.
        if day == source.schedule_date and source.start_time == values['start_time'] and source.end_time == values['end_time']:
            ledger.add(key)
            continue
        node = ScheduleAssignment.objects.create(
            **prototype, schedule_date=day, start_time=values['start_time'], end_time=values['end_time'],
            recurrence=rule, recurrence_date=day, created_by=user,
        )
        node.additional_codes.set(extra_codes)
        node.airspace_subselections.set(airspaces)
        node.recurrence_snapshot = assignment_snapshot(node)
        node.save(update_fields=['recurrence_snapshot'])
        ledger.add(key)
        changed.append(node)
    rule.generated_dates = sorted(ledger)
    rule.save()
    source.recurrence = rule
    return source, changed, deleted


def rule_matches_day(rule, day):
    if not rule.is_active or day < rule.start_date or (rule.until_date and day > rule.until_date):
        return False
    options = {}
    if rule.frequency == 'weekly':
        options['byweekday'] = rule.weekdays or [rule.start_date.weekday()]
    elif rule.frequency == 'monthly':
        if rule.monthly_pattern == 'weekday' and rule.monthly_week and rule.monthly_weekday is not None:
            options['byweekday'] = weekday(rule.monthly_weekday, -1 if rule.monthly_week == 5 else rule.monthly_week)
        else:
            options['bymonthday'] = rule.day_of_month or rule.start_date.day
    matches = rrule(
        {'daily': DAILY, 'weekly': WEEKLY, 'monthly': MONTHLY}[rule.frequency],
        dtstart=datetime.combine(rule.start_date, time.min), until=datetime.combine(day, time.max),
        interval=rule.interval, wkst=0, **options,
    ).between(datetime.combine(day, time.min), datetime.combine(day, time.max), inc=True)
    return bool(matches)


def template_assignment_values(rule):
    if rule.code_id:
        code = rule.code
        if code.code_type == ScheduleCode.NOTE:
            return {'lane': code.note_lane, 'code': code, 'title': code.label, 'notes': '[NOTE_NODE]\n' + code.notes}
        lanes = {
            ScheduleCode.EVENT: ScheduleAssignment.FLIGHTS, ScheduleCode.SIMULATOR: ScheduleAssignment.SIMULATOR,
            ScheduleCode.AIRSPACE: ScheduleAssignment.AIRSPACE, ScheduleCode.DUTY: ScheduleAssignment.PLANNED_FLOW,
            ScheduleCode.SNIV: ScheduleAssignment.PLANNED_FLOW, ScheduleCode.MX: ScheduleAssignment.MAINTENANCE,
            ScheduleCode.S2: 'roster_s_2', ScheduleCode.S4: 'roster_s_4', ScheduleCode.S5: 'roster_s_5', ScheduleCode.S6: 'roster_s_6',
        }
        return {'lane': lanes[code.code_type], 'code': code, 'notes': code.notes,
                'title': '' if code.code_type in (ScheduleCode.EVENT, ScheduleCode.SIMULATOR, ScheduleCode.AIRSPACE) else code.label}
    if rule.agency_id:
        agency = rule.agency
        return {'lane': 'roster_s_4' if agency.shop == 's4' else ScheduleAssignment.FLIGHTS,
                'external_agency': agency, 'title': agency.name, 'notes': ''}
    if rule.roster_event_id:
        roster = rule.roster_event
        return {'lane': ScheduleAssignment.ROSTER, 'title': roster.title,
                'notes': f'ROSTER_EVENT:{roster.pk}\n{roster.description}'.strip()}
    return None


@transaction.atomic
def configure_template_recurrence(template, values):
    target = 'code' if isinstance(template, ScheduleCode) else 'agency' if isinstance(template, ExternalAgency) else 'roster_event'
    rule = ScheduleRecurrence.objects.select_for_update().filter(**{target: template}).first()
    if not rule and not values:
        return
    if not rule:
        rule = ScheduleRecurrence.objects.create(unit=template.unit, **{target: template}, **values)
    if values:
        for name, value in values.items():
            setattr(rule, name, value)
    rule.is_active = values is not None
    rule.save()
    prototype = template_assignment_values(rule)
    ledger = set(rule.generated_dates)
    nodes = list(rule.occurrences.select_for_update().filter(schedule_date__gte=timezone.localdate()))
    working_edits = set(WorkingFlightScheduleCell.objects.filter(
        row_key__in=[f'flight-{node.pk}' for node in nodes],
    ).values_list('row_key', flat=True))
    for node in nodes:
        if not node.recurrence_date or node.recurrence_snapshot != assignment_snapshot(node) or f'flight-{node.pk}' in working_edits:
            continue
        if not rule_matches_day(rule, node.recurrence_date):
            ledger.discard(node.recurrence_date.isoformat())
            node.delete()
            continue
        for name, value in prototype.items():
            setattr(node, name, value)
        node.start_time, node.end_time = rule.start_time, rule.end_time
        node.save()
        node.recurrence_snapshot = assignment_snapshot(node)
        node.save(update_fields=['recurrence_snapshot'])
    rule.generated_dates = sorted(ledger)
    rule.save(update_fields=['generated_dates'])


def ensure_recurring_template_assignments(day, user=None):
    rules = ScheduleRecurrence.objects.filter(is_active=True, start_date__lte=day).filter(
        Q(until_date__isnull=True) | Q(until_date__gte=day),
    ).filter(
        Q(code__is_active=True) | Q(agency__is_active=True) | Q(roster_event__is_active=True),
    ).select_related('code', 'agency', 'roster_event')
    created = []
    for candidate in rules:
        if day.isoformat() in candidate.generated_dates or not rule_matches_day(candidate, day):
            continue
        with transaction.atomic():
            rule = ScheduleRecurrence.objects.select_for_update().get(pk=candidate.pk)
            key = day.isoformat()
            if key in rule.generated_dates or not rule_matches_day(rule, day):
                continue
            prototype = template_assignment_values(rule)
            if not prototype:
                continue
            # Remember a generated date even after its occurrence is edited, moved, or deleted.
            if not rule.occurrences.filter(recurrence_date=day).exists():
                try:
                    with transaction.atomic():
                        node = ScheduleAssignment.objects.create(
                            **prototype, unit=rule.unit, schedule_date=day, start_time=rule.start_time, end_time=rule.end_time,
                            recurrence=rule, recurrence_date=day,
                            created_by=user if getattr(user, 'is_authenticated', False) else None,
                        )
                        node.recurrence_snapshot = assignment_snapshot(node)
                        node.save(update_fields=['recurrence_snapshot'])
                        created.append(node)
                except IntegrityError:
                    if not rule.occurrences.filter(recurrence_date=day).exists():
                        raise
            rule.generated_dates = sorted(set(rule.generated_dates) | {key})
            rule.save(update_fields=['generated_dates'])
    return created
