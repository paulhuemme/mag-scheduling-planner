"""Currency is assessed against completed history, never planned event credit."""
from datetime import datetime, time, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.db.models import Q
from django.utils import timezone

from .models import (CurrencyCodeGroup, CurrencyPolicy, CurrencyPolicyRequirement, CurrencyRule, Pilot, PilotCurrencyProfile,
                     PilotTrainingRecord, ScheduleAssignment, WorkingFlightScheduleCell)
from .schedule_docx import is_export_flight, is_export_note


FLIGHT_ACTIVITIES = {'flight', 'strafe', 'vl'}


def install_standard_policies():
    """Idempotent initial setup; never replace an administrator's edited policies."""
    for key, _label in CurrencyCodeGroup.GROUPS:
        CurrencyCodeGroup.objects.get_or_create(key=key)
    specs = []
    for low, high, activities in [(16, 30, ['flight']), (31, 60, ['flight', 'ep_exam', 'ep_sim']),
                                  (61, 90, ['flight', 'ep_exam', 'natops']), (91, 365, ['co_syllabus'])]:
        specs.append((f'inactive-{low}-{high}', f'{low}–{high} days without flying',
                      {'min_inactive_days': low, 'max_inactive_days': high},
                      [dict(activity=activity, environment='day' if activity == 'flight' else '') for activity in activities]))
    specs.extend([
        ('bfm-750-or-less', 'BFM: 750 hours or less', {'target': 'bfm', 'at_most_hours': 750},
         [dict(activity='flight', count=1, lookback_days=6), dict(activity='flight', count=2, lookback_days=14)]),
        ('bfm-over-750', 'BFM: more than 750 hours', {'target': 'bfm', 'more_than_hours': 750},
         [dict(activity='flight', count=1, lookback_days=14), dict(activity='flight', count=2, lookback_days=30)]),
        ('day-strafe', 'Day strafe', {'target': 'strafe', 'environment': 'day'}, [dict(activity='flight', lookback_days=30)]),
        ('night-strafe', 'Night strafe', {'target': 'strafe', 'environment': 'night'},
         [dict(activity='flight', code_text='2203', lookback_days=30)]),
        ('night-vl', 'Night VL', {'target': 'vl', 'environment': 'night'}, [dict(activity='vl', environment='day', lookback_days=30)]),
        ('night-flight', 'Night flight', {'environment': 'night'}, [dict(activity='flight', lookback_days=15)]),
    ])
    for key, title, fields, requirements in specs:
        policy, created = CurrencyPolicy.objects.get_or_create(key=key, defaults={'title': title, **fields})
        if created:
            for requirement in requirements:
                CurrencyPolicyRequirement.objects.create(policy=policy, **requirement)


def local_naive(value):
    return timezone.localtime(value).replace(tzinfo=None) if timezone.is_aware(value) else value


def assignment_environment(assignment):
    """Explicit code environment takes precedence over airport daylight data."""
    values = {(code.environment or '').strip().casefold() for code in assignment.get_assigned_codes()}
    night = bool(values & {'n', 'night', 'night flight'})
    day = bool(values & {'d', 'day', 'day flight'})
    if night and day:
        return ''
    if night or day:
        return 'night' if night else 'day'
    from .views import get_assignment_datetimes, get_daylight_window
    airport = assignment.departure_airport or assignment.arrival_airport
    if not airport:
        return ''
    start, end = get_assignment_datetimes(assignment)
    current = start.date()
    while current <= end.date():
        sunrise, sunset = get_daylight_window(current, airport.upper())
        portion_start = max(start, datetime.combine(current, time.min))
        portion_end = min(end, datetime.combine(current + timedelta(days=1), time.min))
        if portion_start < portion_end and (portion_start < sunrise or portion_end > sunset):
            return 'night'
        current += timedelta(days=1)
    return 'day'


def code_groups():
    return {group.key: {code.pk for code in group.codes.all()} for group in CurrencyCodeGroup.objects.prefetch_related('codes')}


def tags_for(activity, codes, groups):
    ids = {code.pk for code in codes}
    tags = {activity}
    if activity in FLIGHT_ACTIVITIES:
        tags.add('flight')
    if activity == 'ep_sim':
        tags.add('simulator')
    tags.update(key for key, group_ids in groups.items() if ids & group_ids)
    if any(code.code.strip() == '2203' for code in codes):
        tags.add('strafe')
    return tags


def completed_history(pilot_ids, before, groups):
    from .views import get_assignment_datetimes
    cutoff = min(before, local_naive(timezone.now()))
    result = {pk: [] for pk in pilot_ids}
    records = list(PilotTrainingRecord.objects.filter(pilot_id__in=pilot_ids, completed_at__lte=timezone.make_aware(cutoff))
                   .select_related('assignment__code').prefetch_related('codes', 'assignment__additional_codes'))
    linked = {(record.pilot_id, record.assignment_id) for record in records if record.assignment_id}
    for record in records:
        codes = list(record.codes.all())
        if not codes and record.assignment:
            codes = record.assignment.get_assigned_codes()
        end = local_naive(record.completed_at)
        result[record.pilot_id].append({'start': end - timedelta(minutes=record.duration_minutes), 'end': end, 'tags': tags_for(record.activity, codes, groups),
            'codes': {code.pk for code in codes}, 'code_texts': {code.code.strip() for code in codes},
            'environment': record.environment, 'minutes': record.duration_minutes, 'assignment_id': record.assignment_id,
            'activity_label': record.get_activity_display(), 'notes': record.notes, 'record_id': record.pk, 'source': 'Manual'})
    edits = list(WorkingFlightScheduleCell.objects.filter(section='flights', field_name__in=('completed', 'taxi', 'land'), schedule_date__lte=cutoff.date()))
    cells = {(cell.schedule_date, cell.row_key, cell.field_name): cell.value for cell in edits}
    completed_ids = [int(cell.row_key[7:]) for cell in edits if cell.field_name == 'completed' and cell.value == 'yes'
                     and cell.row_key.startswith('flight-') and cell.row_key[7:].isdigit()]
    assignments = ScheduleAssignment.objects.filter(pk__in=completed_ids).filter(Q(pilot_id__in=pilot_ids) | Q(secondary_pilot_id__in=pilot_ids))
    for assignment in assignments.select_related('code').prefetch_related('additional_codes'):
        if not is_export_flight(assignment):
            continue
        start, end = get_assignment_datetimes(assignment)
        # Prefer recorded landing/taxi times when supplied on the working schedule.
        key = (assignment.schedule_date, f'flight-{assignment.pk}')
        for field in ('taxi', 'land'):
            raw = cells.get((*key, field), '').strip().replace(':', '')
            if len(raw) == 4 and raw.isdigit():
                try:
                    value = datetime.combine(assignment.schedule_date, time(int(raw[:2]), int(raw[2:])))
                except ValueError:
                    continue
                if field == 'taxi':
                    start = value
                else:
                    end = value if value > start else value + timedelta(days=1)
        if end > cutoff:
            continue
        codes = assignment.get_assigned_codes()
        from .views import get_assignment_lead_rehack_code
        code_texts = {code.code.strip() for code in codes}
        rehack = get_assignment_lead_rehack_code(assignment)
        if rehack:
            code_texts.add(rehack)
        entry = {'start': start, 'end': end, 'tags': tags_for('flight', codes, groups), 'codes': {code.pk for code in codes},
                 'code_texts': code_texts, 'environment': assignment_environment(assignment),
                 'minutes': max(0, int((end - start).total_seconds() / 60)), 'assignment_id': assignment.pk,
                 'activity_label': 'Flight', 'notes': '', 'record_id': None, 'source': 'Working Schedule'}
        for pilot_id in {assignment.pilot_id, assignment.secondary_pilot_id} & set(pilot_ids):
            if (pilot_id, assignment.pk) not in linked:
                result[pilot_id].append(entry)
    for entries in result.values():
        entries.sort(key=lambda item: item['end'])
    return result


def annual_due(completed):
    return completed + relativedelta(years=1) if completed else None


def annual_status(pilot, profile, history, selected_date):
    result = []
    for key, label in [('instrument', 'Instrument'), ('natops', 'NATOPS')]:
        dates = [item['end'].date() for item in history if key in item['tags'] and item['end'].date() <= selected_date]
        baseline = getattr(profile, f'{key}_completed', None)
        if baseline and baseline <= selected_date:
            dates.append(baseline)
        due = annual_due(max(dates)) if dates else None
        due_month = bool(due and (due.year, due.month) <= (selected_date.year, selected_date.month))
        result.append({'key': key, 'label': label, 'due': due, 'flag': due_month,
                       'status': 'Not recorded' if not due else 'Overdue' if due < selected_date else 'Due this month' if due_month else 'Current'})
    return result


def total_hours(profile, history, when):
    if not profile or profile.flight_hours is None or not profile.hours_as_of or profile.hours_as_of > when.date():
        return None
    minutes = sum(item['minutes'] for item in history if 'flight' in item['tags'] and profile.hours_as_of < item['end'].date() <= when.date())
    return profile.flight_hours + Decimal(minutes) / 60


def matches_requirement(entry, requirement):
    return (requirement.activity in entry['tags'] and (not requirement.environment or entry['environment'] == requirement.environment)
            and (not requirement.code_id or requirement.code_id in entry['codes'])
            and (not requirement.code_text or requirement.code_text in entry['code_texts']))


def inactivity_origins(history, when, policy):
    """Keep unfinished return requirements after the first flight back."""
    flights = [entry for entry in history if 'flight' in entry['tags']]
    origins = []
    for index, flight in enumerate(flights):
        next_time = flights[index + 1]['start'] if index + 1 < len(flights) else when
        gap = (next_time.date() - flight['end'].date()).days
        if gap >= policy.min_inactive_days and (policy.max_inactive_days is None or gap <= policy.max_inactive_days):
            origins.append(flight['end'])
    return origins


def build_currency_assessment(selected_date):
    from .views import get_assignment_datetimes
    groups = code_groups()
    policies = list(CurrencyPolicy.objects.filter(is_active=True).prefetch_related('requirements__code', 'target_codes'))
    legacy = list(CurrencyRule.objects.filter(is_active=True).select_related('event_code', 'required_code'))
    assignments = list(ScheduleAssignment.objects.filter(schedule_date=selected_date, lane__in=('flights', 'simulator'))
                       .select_related('code', 'pilot', 'secondary_pilot').prefetch_related('additional_codes'))
    assignments = [item for item in assignments if is_export_flight(item) or (item.lane == 'simulator' and not is_export_note(item)
                   and not item.external_agency_id and item.code and item.code.code_type == 'simulator')]
    pilots = list(Pilot.objects.filter(is_active=True))
    profiles = {item.pilot_id: item for item in PilotCurrencyProfile.objects.all()}
    end_of_day = datetime.combine(selected_date + timedelta(days=1), time.min)
    histories = completed_history([pilot.pk for pilot in pilots], end_of_day, groups)
    violations, seen = [], set()

    def flag(pilot, message, assignment=None, kind='Currency'):
        signature = (pilot.pk, message, assignment.pk if assignment else None)
        if signature not in seen:
            seen.add(signature)
            violations.append({'pilot': pilot.name, 'type': kind, 'node_keys': [f'assignment-{assignment.pk}'] if assignment else [],
                               'message': f'{pilot.name}: {message}'})

    for pilot in pilots:
        for status in annual_status(pilot, profiles.get(pilot.pk), histories[pilot.pk], selected_date):
            if not status['due']:
                flag(pilot, f'{status["label"]} completion date is not recorded.', kind='Check Tracking')
            elif status['flag']:
                flag(pilot, f'{status["label"]} check {status["status"].lower()} (due {status["due"]:%d %b %Y}).', kind='Annual Check')
    # Unmapped event families cannot silently report a complete check.
    for target in ('bfm', 'strafe', 'vl'):
        if any(policy.target == target for policy in policies) and not groups.get(target):
            violations.append({'pilot': '', 'type': 'Configuration', 'message': f'{target.upper()}: assign codes on the Currency Rules page.', 'node_keys': []})
    for assignment in assignments:
        start, _end = get_assignment_datetimes(assignment)
        codes = assignment.get_assigned_codes()
        target_tags = tags_for('flight' if is_export_flight(assignment) else 'simulator', codes, groups)
        environment = assignment_environment(assignment)
        for pilot in {p.pk: p for p in (assignment.pilot, assignment.secondary_pilot) if p}.values():
            full_history = histories.get(pilot.pk, [])
            history = [entry for entry in full_history if entry['end'] <= start and entry['assignment_id'] != assignment.pk]
            profile = profiles.get(pilot.pk)
            for activity in ('natops', 'instrument'):
                completed = getattr(profile, f'{activity}_completed', None)
                if completed and completed < min(start.date(), timezone.localdate() + timedelta(days=1)):
                    history.append({'end': datetime.combine(completed, time.max), 'tags': {activity}, 'codes': set(), 'code_texts': set(),
                                    'environment': '', 'minutes': 0, 'assignment_id': None})
            history.sort(key=lambda entry: entry['end'])
            if is_export_flight(assignment):
                if not environment:
                    flag(pilot, 'Day/night is unknown. Set the flight code Environment to Day or Night, or select an airfield.', assignment, 'Missing Data')
                flights = [entry for entry in history if 'flight' in entry['tags']]
                if not flights:
                    flag(pilot, 'No completed flight history; inactivity requirements cannot be determined.', assignment, 'Missing Data')
                elif (start.date() - flights[-1]['end'].date()).days > 365:
                    flag(pilot, 'More than 365 days without flying; return requirements need review.', assignment)
                hours = total_hours(profiles.get(pilot.pk), history, start)
                if 'bfm' in target_tags and hours is None:
                    flag(pilot, 'Enter total flight hours and the hours-through date before checking BFM currency.', assignment, 'Missing Data')
                for policy in policies:
                    targets = {code.pk for code in policy.target_codes.all()}
                    if targets and not targets & {code.pk for code in codes}:
                        continue
                    if policy.target not in target_tags or (policy.environment and policy.environment != environment):
                        continue
                    if policy.more_than_hours is not None or policy.at_most_hours is not None:
                        if hours is None or (policy.more_than_hours is not None and hours <= policy.more_than_hours) or (policy.at_most_hours is not None and hours > policy.at_most_hours):
                            continue
                    origins = inactivity_origins(history, start, policy) if policy.min_inactive_days is not None else [None]
                    for origin in origins:
                        for requirement in policy.requirements.all():
                            lower = datetime.combine(start.date() - timedelta(days=requirement.lookback_days), time.min) if requirement.lookback_days else origin
                            eligible = [entry for entry in history if (lower is None or entry['end'] >= lower)
                                        and (origin is None or entry['end'] > origin) and matches_requirement(entry, requirement)]
                            if len(eligible) < requirement.count:
                                label = dict(PilotTrainingRecord.ACTIVITIES)[requirement.activity]
                                label = f'{requirement.environment} {label}' if requirement.environment else label
                                code_label = requirement.code.code if requirement.code_id else requirement.code_text
                                if code_label:
                                    label += f' ({code_label})'
                                window = f'within {requirement.lookback_days} days' if requirement.lookback_days else f'after {origin:%d %b %Y}'
                                flag(pilot, f'{policy.title}: needs {requirement.count} {label} {window}; {len(eligible)} completed.', assignment)
            for rule in legacy:
                if rule.event_code_id not in {code.pk for code in codes}:
                    continue
                lower = datetime.combine(start.date() - timedelta(days=rule.lookback_days), time.min)
                if not any(lower <= entry['end'] <= start and (rule.required_code_id in entry['codes'] or rule.required_code.code in entry['code_texts']) for entry in history):
                    flag(pilot, f'{rule.event_code.code}: {rule.required_code.code} required within {rule.lookback_days} days.', assignment)
    return {'ok': not violations, 'selected_date': selected_date.isoformat(), 'violations': violations}
