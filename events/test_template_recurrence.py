from datetime import date, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .forms import AirspaceRosterForm, ExternalAgencyForm, ScheduleCodeRosterForm
from .models import RosterEvent, ScheduleAssignment, ScheduleCode, ScheduleRecurrence, WorkingFlightScheduleCell
from .recurrence import assignment_snapshot, ensure_recurring_template_assignments, rule_matches_day
from .units import unit_scope


class TemplateRecurrenceTests(TestCase):
    day = date(2026, 10, 18)

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='template-recurrence-admin')
        self.client.force_login(self.admin)
        self.enterContext(patch('events.recurrence.timezone.localdate', return_value=self.day))

    def repeat_values(self, **extra):
        return {'repeat': 'daily', 'repeat_start_date': '2026-10-18', 'repeat_until_date': '2026-11-30',
                'repeat_start_time': '08:00', 'repeat_end_time': '09:00', **extra}

    def code_form(self, code_type='event', instance=None, **extra):
        values = {'code': '2201', 'code_type': code_type, 'note_lane': 'roster', 'label': 'Planning node', 'notes': 'Keep these notes', 'color': '#f0c04c',
                  'brief_hours': '0', 'debrief_hours': '0', 'brief_debrief_transparency': '55',
                  'duration_hours': '1', 'duration_minutes': '0', **self.repeat_values(), **extra}
        return ScheduleCodeRosterForm(values, instance=instance, fixed_code_type=code_type)

    def save_code(self, code_type='event', instance=None, **extra):
        form = self.code_form(code_type, instance, **extra)
        self.assertTrue(form.is_valid(), form.errors)
        return form.save()

    def test_every_weekly_code_type_generates_in_the_correct_lane(self):
        lanes = {'event': 'flights', 'simulator': 'simulator', 'airspace': 'airspace', 'duty': 'planned_flow',
                 'sniv': 'planned_flow', 'mx': 'maintenance', 's2': 'roster_s_2', 's4': 'roster_s_4',
                 's5': 'roster_s_5', 's6': 'roster_s_6', 'note': 'roster'}
        codes = [self.save_code(kind, code=kind.upper()) for kind in lanes]
        created = ensure_recurring_template_assignments(self.day, self.admin)
        self.assertEqual(len(created), len(lanes))
        for node in created:
            self.assertEqual(node.lane, lanes[node.code.code_type])
            self.assertEqual((node.start_time, node.end_time), (time(8), time(9)))
            self.assertEqual(node.notes, '[NOTE_NODE]\nKeep these notes' if node.code.code_type == 'note' else 'Keep these notes')
            self.assertEqual(node.recurrence_snapshot, assignment_snapshot(node))
        self.assertEqual({node.code_id for node in created}, {code.pk for code in codes})
        self.assertEqual(ensure_recurring_template_assignments(self.day, self.admin), [])

    def test_weekly_day_and_date_bounds_are_respected(self):
        code = self.save_code(repeat='weekly', repeat_weekday='0', repeat_until_date='2026-10-26')
        for day, applies in ((date(2026, 10, 17), False), (self.day, False), (date(2026, 10, 19), True),
                             (date(2026, 10, 26), True), (date(2026, 11, 2), False)):
            with self.subTest(day=day):
                self.assertEqual(rule_matches_day(code.weekly_recurrence, day), applies)
                self.assertEqual(len(ensure_recurring_template_assignments(day)), int(applies))

    def test_monthly_date_skips_nonexistent_days(self):
        code = self.save_code(repeat='monthly', repeat_monthly_pattern='date', repeat_day_of_month='31', repeat_until_date='2027-03-31')
        for day, expected in ((date(2026, 10, 31), True), (date(2026, 11, 30), False),
                              (date(2027, 1, 31), True), (date(2027, 2, 28), False), (date(2027, 3, 31), True)):
            self.assertEqual(rule_matches_day(code.weekly_recurrence, day), expected)

    def test_monthly_ordinal_and_last_weekday_patterns(self):
        code = self.save_code(repeat='monthly', repeat_monthly_pattern='weekday', repeat_monthly_week='3', repeat_monthly_weekday='3')
        self.assertTrue(rule_matches_day(code.weekly_recurrence, date(2026, 11, 19)))
        self.assertFalse(rule_matches_day(code.weekly_recurrence, date(2026, 11, 12)))
        self.save_code(instance=code, repeat='monthly', repeat_monthly_pattern='weekday', repeat_monthly_week='5', repeat_monthly_weekday='0')
        rule = ScheduleRecurrence.objects.get(code=code)
        self.assertTrue(rule_matches_day(rule, date(2026, 11, 30)))
        self.assertFalse(rule_matches_day(rule, date(2026, 11, 23)))

    def test_blank_end_date_repeats_into_future_without_precreating_nodes(self):
        code = self.save_code(repeat_until_date='')
        self.assertIsNone(code.weekly_recurrence.until_date)
        self.assertEqual(ScheduleAssignment.objects.count(), 0)
        self.assertEqual(len(ensure_recurring_template_assignments(date(2027, 10, 18))), 1)
        self.assertEqual(ScheduleAssignment.objects.count(), 1)

    def test_nonrecurring_code_and_omitted_new_fields_do_not_change_existing_rules(self):
        code = self.save_code(repeat='none')
        self.assertFalse(ScheduleRecurrence.objects.exists())
        self.save_code(instance=code)
        rule = ScheduleRecurrence.objects.get(code=code)
        data = dict(self.code_form(instance=code).data)
        for name in list(data):
            if name == 'repeat' or name.startswith('repeat_'):
                del data[name]
        form = ScheduleCodeRosterForm(data, instance=code, fixed_code_type='event')
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        rule.refresh_from_db()
        self.assertTrue(rule.is_active)

    def test_deleted_and_moved_occurrences_do_not_reappear(self):
        code = self.save_code()
        node = ensure_recurring_template_assignments(self.day)[0]
        node.delete()
        self.assertEqual(ensure_recurring_template_assignments(self.day), [])
        tomorrow = self.day + timedelta(days=1)
        node = ensure_recurring_template_assignments(tomorrow)[0]
        node.schedule_date += timedelta(days=3)
        node.save()
        self.save_code(instance=code, repeat_end_time='11:00')
        self.assertEqual(ensure_recurring_template_assignments(tomorrow), [])
        node.refresh_from_db()
        self.assertEqual(node.start_time, time(8))
        self.assertEqual(node.end_time, time(9))

    def test_editing_template_preserves_edited_past_and_working_schedule_occurrences(self):
        code = self.save_code()
        first = ensure_recurring_template_assignments(self.day)[0]
        edited = ensure_recurring_template_assignments(self.day + timedelta(days=1))[0]
        flown = ensure_recurring_template_assignments(self.day + timedelta(days=2))[0]
        untouched = ensure_recurring_template_assignments(self.day + timedelta(days=3))[0]
        edited.notes = 'Local edit'
        edited.save()
        WorkingFlightScheduleCell.objects.create(schedule_date=flown.schedule_date, section='flights', row_key=f'flight-{flown.pk}', field_name='notes', value='Flown')
        with patch('events.recurrence.timezone.localdate', return_value=self.day + timedelta(days=1)):
            self.save_code(instance=code, repeat_start_time='10:00', repeat_end_time='12:00', notes='New template notes')
        for node in (first, edited, flown):
            node.refresh_from_db()
            self.assertEqual((node.start_time, node.end_time), (time(8), time(9)))
        untouched.refresh_from_db()
        self.assertEqual((untouched.start_time, untouched.end_time), (time(10), time(12)))
        self.assertEqual(untouched.notes, 'New template notes')

    def test_disabling_recurrence_removes_only_untouched_future_copies(self):
        code = self.save_code()
        node = ensure_recurring_template_assignments(self.day)[0]
        other = ensure_recurring_template_assignments(self.day + timedelta(days=1))[0]
        node.notes = 'Local edit'
        node.save()
        self.save_code(instance=code, repeat='none')
        self.assertTrue(ScheduleAssignment.objects.filter(pk=node.pk).exists())
        self.assertFalse(ScheduleAssignment.objects.filter(pk=other.pk).exists())
        self.assertEqual(ensure_recurring_template_assignments(self.day + timedelta(days=2)), [])

    def test_existing_manual_nodes_are_never_overwritten(self):
        code = self.save_code()
        manual = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', code=code,
            start_time=time(8), end_time=time(9), title='Keep this', notes='Manual flight', group_key='manual-group')
        before = assignment_snapshot(manual)
        ensure_recurring_template_assignments(self.day)
        self.save_code(instance=code, repeat_end_time='11:00')
        manual.refresh_from_db()
        self.assertEqual(assignment_snapshot(manual), before)

    def test_airspace_creation_form_saves_recurrence_and_subselections(self):
        form = AirspaceRosterForm({'name': 'North Area', 'sub_names': 'A, B', 'color': '#ffffff', **self.repeat_values()})
        self.assertTrue(form.is_valid(), form.errors)
        airspace = form.save()
        self.assertEqual(airspace.subselections.count(), 2)
        node = ensure_recurring_template_assignments(self.day)[0]
        self.assertEqual((node.code_id, node.lane), (airspace.pk, 'airspace'))

    def test_external_agencies_recur_in_their_own_shop(self):
        for shop in ('s3', 's4'):
            form = ExternalAgencyForm({'name': shop, 'shop': shop, **self.repeat_values()})
            self.assertTrue(form.is_valid(), form.errors)
            form.save()
        created = ensure_recurring_template_assignments(self.day)
        self.assertEqual({node.external_agency.shop: node.lane for node in created}, {'s3': 'flights', 's4': 'roster_s_4'})

    def test_roster_creation_page_saves_recurrence_and_keeps_live_roster_reference(self):
        response = self.client.post(reverse('events:rosters'), {'form_type': 'roster_event', 'title': 'ADVON',
            'description': 'Roster notes', 'color': '#f0c04c', **self.repeat_values()})
        self.assertEqual(response.status_code, 302)
        roster = RosterEvent.objects.get(title='ADVON')
        node = ensure_recurring_template_assignments(self.day)[0]
        self.assertEqual(node.lane, 'roster')
        self.assertEqual(node.recurrence.roster_event_id, roster.pk)
        self.assertIn(f'ROSTER_EVENT:{roster.pk}', node.notes)

    def test_legacy_recurring_duty_migrates_when_edited_without_double_generation(self):
        code = ScheduleCode.objects.create(code='DUTY', label='Duty', code_type='duty', recurrence='daily', default_start_time=time(8), default_end_time=time(9))
        form = ScheduleCodeRosterForm(instance=code, fixed_code_type='duty')
        self.assertEqual(form.initial['repeat'], 'daily')
        self.save_code('duty', instance=code)
        code.refresh_from_db()
        self.assertEqual(code.recurrence, 'none')
        self.client.get(reverse('events:home'), {'week': self.day.isoformat()})
        self.assertEqual(ScheduleAssignment.objects.filter(code=code, schedule_date=self.day).count(), 1)

    def test_rule_does_not_generate_for_inactive_templates(self):
        code = self.save_code()
        code.is_active = False
        code.save()
        self.assertEqual(ensure_recurring_template_assignments(self.day), [])

    def test_invalid_recurrence_settings_are_rejected_before_saving_template(self):
        cases = [
            {'repeat_start_date': ''}, {'repeat_start_time': ''}, {'repeat_end_time': '25:00'},
            {'repeat_until_date': '2026-10-17'}, {'repeat_end_time': '08:00'},
            {'repeat': 'weekly', 'repeat_weekday': ''}, {'repeat': 'monthly', 'repeat_day_of_month': '32'},
            {'repeat': 'monthly', 'repeat_monthly_pattern': 'weekday', 'repeat_monthly_week': '', 'repeat_monthly_weekday': '0'},
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                self.assertFalse(self.code_form(**extra).is_valid())
        self.assertEqual(ScheduleRecurrence.objects.count(), 0)
        self.assertEqual(ScheduleCode.objects.filter(code='2201').count(), 0)

    def test_weekly_word_and_working_views_generate_the_same_single_occurrence(self):
        code = self.save_code()
        for endpoint in ('home', 'working-flight-schedule', 'daily-word', 'home'):
            response = self.client.get(reverse(f'events:{endpoint}'), {'week': self.day.isoformat()})
            self.assertEqual(response.status_code, 200)
        self.assertEqual(ScheduleAssignment.objects.filter(code=code, schedule_date=self.day).count(), 1)

    def test_both_units_have_all_creation_controls_but_no_sidebar_repeat_ui(self):
        for namespace in ('events', 'vmfa-121'):
            for section in ('codes', 'simulators', 'airspace', 'duties', 'snivs', 'mx', 's2', 's4', 's5', 's6', 'notes'):
                page = self.client.get(reverse(f'{namespace}:roster'), {'section': section})
                self.assertContains(page, 'data-node-recurrence="repeat"')
                self.assertContains(page, 'name="repeat_start_time"')
            for endpoint in ('external-agencies', 'rosters'):
                self.assertContains(self.client.get(reverse(f'{namespace}:{endpoint}')), 'data-node-recurrence="repeat"')
            page = self.client.get(reverse(f'{namespace}:home'))
            self.assertNotContains(page, 'scheduleRecurrenceEditor')
            self.assertNotContains(page, 'schedule-recurrence.js')

    def test_rules_and_occurrences_are_unit_scoped(self):
        self.save_code()
        with unit_scope('vmfa-121'):
            other = self.save_code()
            created = ensure_recurring_template_assignments(self.day)
            self.assertEqual(len(created), 1)
            self.assertEqual(created[0].unit, 'vmfa-121')
            self.assertEqual(created[0].code_id, other.pk)
        self.assertEqual(ScheduleAssignment.objects.count(), 0)
        self.assertEqual(len(ensure_recurring_template_assignments(self.day)), 1)

    def test_viewers_and_other_unit_admins_cannot_create_recurring_templates(self):
        viewer = get_user_model().objects.create_user(username='recurrence-viewer')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        payload = {'form_type': 'code', 'section': 'codes', **self.code_form().data}
        self.client.post(reverse('events:roster'), payload)
        self.assertEqual(ScheduleRecurrence.objects.count(), 0)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(reverse('events:roster'), payload).status_code, 403)

    def test_existing_sidebar_series_are_preserved(self):
        rule = ScheduleRecurrence.objects.create(frequency='daily', start_date=self.day, until_date=self.day + timedelta(days=2), start_time=time(8), end_time=time(9))
        node = ScheduleAssignment.objects.create(recurrence=rule, schedule_date=self.day, lane='roster', start_time=time(8), end_time=time(9), notes='Keep this original node')
        before = assignment_snapshot(node)
        self.save_code()
        ensure_recurring_template_assignments(self.day)
        node.refresh_from_db()
        self.assertEqual(assignment_snapshot(node), before)

    def test_notes_can_be_created_recur_and_dragged_without_the_sidebar_editor(self):
        from .views import is_note_assignment

        code = self.save_code('note', label='Quiet hours', notes='Quiet hours for the hangar', note_lane='maintenance')
        node = ensure_recurring_template_assignments(self.day)[0]
        self.assertTrue(is_note_assignment(node))
        self.assertEqual(node.lane, 'maintenance')
        page = self.client.get(reverse('events:home'), {'week': self.day.isoformat()})
        self.assertContains(page, 'section=notes')
        self.assertContains(page, 'data-code-type="note" data-is-notes-node="true"')
        response = self.client.post(reverse('events:schedule-drop'), {
            'node_type': 'code', 'node_id': code.pk, 'lane': 'maintenance',
            'date': self.day.isoformat(), 'time': '10:00',
        })
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['item']['is_note'])

    def test_note_editor_starts_in_the_requested_section(self):
        page = self.client.get(reverse('events:roster'), {'section': 'notes', 'lane': 'roster_s_6'})
        self.assertEqual(page.context['active_section'], 'notes')
        self.assertEqual(page.context['code_form']['note_lane'].value(), 'roster_s_6')
        self.assertContains(page, '<option value="roster_s_6" selected>S-6</option>', html=True)

    def test_note_presets_can_only_be_dropped_in_their_selected_section(self):
        for lane, _label in ScheduleCode.NOTE_LANES:
            with self.subTest(lane=lane):
                code = self.save_code('note', note_lane=lane, repeat='none')
                payload = {'node_type': 'code', 'node_id': code.pk, 'lane': lane,
                           'date': self.day.isoformat(), 'time': '10:00'}
                response = self.client.post(reverse('events:schedule-drop'), payload)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(response.json()['item']['lane'], lane)
                payload['lane'] = 'flights' if lane != 'flights' else 'maintenance'
                response = self.client.post(reverse('events:schedule-drop'), payload)
                self.assertEqual(response.status_code, 400, response.content)
