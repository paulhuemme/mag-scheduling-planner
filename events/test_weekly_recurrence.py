from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import AirspaceSubSelection, ExternalAgency, Pilot, ScheduleAssignment, ScheduleCode, ScheduleRecurrence, WorkingFlightScheduleCell
from .recurrence import assignment_snapshot
from .units import unit_scope
from .views import build_note_assignment_notes


class WeeklyRecurrenceTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(username='recurrence-admin')
        self.viewer = get_user_model().objects.create_user(username='recurrence-viewer')
        self.superuser = get_user_model().objects.create_superuser(username='recurrence-superuser')
        UnitAdminAccess.objects.create(user=self.admin, unit='vmfa-242', status=UnitAdminAccess.APPROVED)
        self.client.force_login(self.admin)
        self.url = reverse('events:schedule-recurrence')
        self.node = ScheduleAssignment.objects.create(
            schedule_date=date(2026, 11, 2), lane=ScheduleAssignment.ROSTER,
            start_time=time(8), end_time=time(9), title='Notes',
            notes=build_note_assignment_notes('Quiet hours'), display_height_rows=3,
        )
        self.today = patch('events.recurrence.timezone.localdate', return_value=date(2026, 11, 2))
        self.today.start()
        self.addCleanup(self.today.stop)

    def values(self, **changes):
        return {
            'assignment_id': self.node.pk, 'frequency': 'daily', 'interval': 1,
            'start_date': '2026-11-02', 'until_date': '2026-11-05',
            'start_time': '08:00', 'end_time': '09:00', 'view_date': '2026-11-02', **changes,
        }

    def repeats(self):
        return ScheduleAssignment.objects.filter(recurrence_date__isnull=False).order_by('recurrence_date')

    def save(self, **changes):
        response = self.client.post(self.url, self.values(**changes))
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_daily_repeats_keep_original_and_copy_notes_dimensions_and_times(self):
        original = assignment_snapshot(self.node)
        data = self.save()
        self.node.refresh_from_db()
        self.assertEqual(assignment_snapshot(self.node), original)
        self.assertEqual(list(self.repeats().values_list('schedule_date', flat=True)), [date(2026, 11, day) for day in (3, 4, 5)])
        for node in self.repeats():
            self.assertEqual(node.notes, self.node.notes)
            self.assertEqual(node.display_height_rows, 3)
            self.assertEqual((node.start_time, node.end_time), (time(8), time(9)))
            self.assertEqual(node.unit, 'vmfa-242')
            self.assertEqual(node.recurrence_snapshot, assignment_snapshot(node))
        self.assertTrue(data['recurrence']['active'])
        self.assertEqual(data['items'], [])
        self.assertEqual(self.client.get(self.url, {'assignment_id': self.node.pk}).json()['recurrence'], data['recurrence'])

    def test_weekly_supports_multiple_weekdays_and_intervals(self):
        self.save(frequency='weekly', interval=2, weekdays=['0', '2'], until_date='2026-11-18')
        self.assertEqual(list(self.repeats().values_list('schedule_date', flat=True)), [date(2026, 11, 4), date(2026, 11, 16), date(2026, 11, 18)])

    def test_weekly_defaults_to_start_date_weekday(self):
        self.save(frequency='weekly', until_date='2026-11-16')
        self.assertEqual(list(self.repeats().values_list('schedule_date', flat=True)), [date(2026, 11, 9), date(2026, 11, 16)])

    def test_monthly_skips_nonexistent_dates_and_crosses_year(self):
        self.save(frequency='monthly', start_date='2026-12-31', until_date='2027-03-31')
        self.assertEqual(list(self.repeats().values_list('schedule_date', flat=True)), [date(2026, 12, 31), date(2027, 1, 31), date(2027, 3, 31)])

    def test_same_request_is_idempotent_and_unrelated_nodes_are_untouched(self):
        other = ScheduleAssignment.objects.create(schedule_date=date(2026, 11, 3), lane='flights', start_time=time(8), end_time=time(9), title='Existing')
        original = assignment_snapshot(other)
        self.save()
        ids = list(self.repeats().values_list('pk', flat=True))
        self.save()
        self.assertEqual(list(self.repeats().values_list('pk', flat=True)), ids)
        self.assertEqual(ScheduleRecurrence.objects.count(), 1)
        other.refresh_from_db()
        self.assertEqual(assignment_snapshot(other), original)

    def test_deleted_occurrence_is_not_recreated_by_resaving(self):
        self.save()
        deleted = self.repeats().first()
        deleted.delete()
        self.save()
        self.assertEqual(self.repeats().count(), 2)
        self.assertFalse(self.repeats().filter(schedule_date=date(2026, 11, 3)).exists())

    def test_rule_update_changes_only_unedited_occurrences(self):
        self.save()
        edited = self.repeats().first()
        edited.notes = build_note_assignment_notes('Local change')
        edited.schedule_date = date(2026, 11, 8)
        edited.save()
        self.save(start_time='10:00', end_time='11:00', until_date='2026-11-06')
        edited.refresh_from_db()
        self.assertEqual(edited.notes, build_note_assignment_notes('Local change'))
        self.assertEqual(edited.schedule_date, date(2026, 11, 8))
        self.assertEqual(edited.start_time, time(8))
        for node in self.repeats().exclude(pk=edited.pk):
            self.assertEqual((node.start_time, node.end_time), (time(10), time(11)))

    def test_stopping_preserves_original_past_edited_and_working_schedule_edits(self):
        self.save()
        nodes = list(self.repeats())
        nodes[1].notes = 'Edited'
        nodes[1].save()
        WorkingFlightScheduleCell.objects.create(schedule_date=nodes[2].schedule_date, section='flights', row_key=f'flight-{nodes[2].pk}', field_name='notes', value='Flown')
        with patch('events.recurrence.timezone.localdate', return_value=date(2026, 11, 4)):
            self.save(action='stop')
        self.assertEqual(self.repeats().count(), 3)
        self.assertTrue(ScheduleAssignment.objects.filter(pk=self.node.pk).exists())
        self.node.refresh_from_db()
        self.assertFalse(self.node.recurrence.is_active)

    def test_stopping_removes_unedited_repeats_only_and_can_resume(self):
        self.save()
        data = self.save(action='stop')
        self.assertEqual(len(data['deleted_ids']), 3)
        self.assertEqual(self.repeats().count(), 0)
        self.save()
        self.assertEqual(self.repeats().count(), 3)

    def test_every_assignment_lane_can_recur(self):
        for lane, _ in ScheduleAssignment.LANE_CHOICES:
            with self.subTest(lane=lane):
                node = ScheduleAssignment.objects.create(schedule_date=date(2026, 11, 2), lane=lane, start_time=time(8), end_time=time(9), title=lane)
                self.save(assignment_id=node.pk, until_date='2026-11-03')
                node.refresh_from_db()
                repeat = node.recurrence.occurrences.exclude(pk=node.pk).get()
                self.assertEqual((repeat.lane, repeat.title), (lane, lane))

    def test_flight_relations_and_details_are_copied_but_group_is_not(self):
        pilot = Pilot.objects.create(name='Pilot')
        first = ScheduleCode.objects.create(code='2201', code_type=ScheduleCode.EVENT)
        extra = ScheduleCode.objects.create(code='2202', code_type=ScheduleCode.EVENT)
        self.node.lane, self.node.pilot, self.node.code = 'flights', pilot, first
        self.node.group_key, self.node.group_label = 'old-group', 'Old Group'
        self.node.brief_hours_override = 2
        self.node.departure_airport = 'RJOI'
        self.node.save()
        self.node.additional_codes.add(extra)
        with patch('events.views.build_current_sun_events', return_value=[]), patch('events.views.build_current_flight_weather_rows', return_value=[]):
            self.save(until_date='2026-11-03')
        node = self.repeats().get()
        self.assertEqual((node.pilot_id, node.code_id), (pilot.pk, first.pk))
        self.assertEqual(list(node.additional_codes.all()), [extra])
        self.assertEqual(node.brief_hours_override, 2)
        self.assertEqual(node.departure_airport, 'RJOI')
        self.assertEqual(node.group_key, '')

    def test_airspace_options_and_agency_details_are_copied(self):
        airspace = ScheduleCode.objects.create(code='Area', code_type=ScheduleCode.AIRSPACE)
        option = AirspaceSubSelection.objects.create(airspace=airspace, name='North')
        agency = ExternalAgency.objects.create(name='Range Control')
        self.node.code, self.node.external_agency, self.node.airspace_status = airspace, agency, 'reserved'
        self.node.notes = 'POC details'
        self.node.save()
        self.node.airspace_subselections.add(option)
        self.save(until_date='2026-11-03')
        node = self.repeats().get()
        self.assertEqual(list(node.airspace_subselections.all()), [option])
        self.assertEqual((node.external_agency_id, node.airspace_status, node.notes), (agency.pk, 'reserved', 'POC details'))

    def test_overnight_repeat_is_returned_on_following_day(self):
        data = self.save(start_date='2026-11-03', until_date='2026-11-03', start_time='23:00', end_time='06:00', view_date='2026-11-04')
        self.assertEqual(len(data['items']), 1)
        self.assertEqual((self.repeats().get().start_time, self.repeats().get().end_time), (time(23), time(6)))

    def test_repeated_duties_create_the_normal_next_day_sniv_until_1630(self):
        pilot = Pilot.objects.create(name='Duty Pilot')
        duty = ScheduleCode.objects.create(code='Recurring Duty', code_type=ScheduleCode.DUTY)
        self.node.lane, self.node.code, self.node.pilot = 'planned_flow', duty, pilot
        self.node.save()
        self.save(until_date='2026-11-03')
        sniv = ScheduleAssignment.objects.get(schedule_date=date(2026, 11, 4), pilot=pilot)
        self.assertEqual(sniv.end_time, time(16, 30))
        self.assertEqual(sniv.notes, 'Auto SNIV after duty.')

    def test_a_repeat_can_update_its_series_without_duplicating_itself(self):
        self.save()
        node = self.repeats().first()
        self.save(assignment_id=node.pk, until_date='2026-11-06')
        self.assertEqual(ScheduleRecurrence.objects.count(), 1)
        self.assertEqual(self.repeats().count(), 4)
        self.assertEqual(self.repeats().filter(schedule_date=node.schedule_date).count(), 1)

    def test_invalid_rules_do_not_create_any_records(self):
        cases = [
            {'frequency': 'yearly'}, {'interval': 0}, {'interval': 53}, {'weekdays': ['7']},
            {'start_date': 'bad'}, {'until_date': '2026-11-01'}, {'until_date': '2030-01-01'},
            {'start_time': '25:00'}, {'end_time': '08:00'}, {'until_date': ''},
            {'frequency': 'weekly', 'weekdays': ['5'], 'until_date': '2026-11-02'},
        ]
        for values in cases:
            with self.subTest(values=values):
                self.assertEqual(self.client.post(self.url, self.values(**values)).status_code, 400)
        self.assertEqual(ScheduleRecurrence.objects.count(), 0)
        self.assertEqual(self.repeats().count(), 0)

    def test_cross_unit_and_invalid_ids_are_rejected(self):
        with unit_scope('vmfa-121'):
            other = ScheduleAssignment.objects.create(schedule_date=date(2026, 11, 2), lane='roster', start_time=time(8), end_time=time(9))
        for value in (other.pk, 'bad', 999999):
            self.assertEqual(self.client.get(self.url, {'assignment_id': value}).status_code, 404)
            self.assertEqual(self.client.post(self.url, self.values(assignment_id=value)).status_code, 404)
        self.assertEqual(self.client.post(reverse('vmfa-121:schedule-recurrence'), self.values(assignment_id=other.pk)).status_code, 403)

    def test_viewers_pending_admins_and_staff_cannot_manage_recurrence(self):
        staff = get_user_model().objects.create_user(username='recurrence-staff', is_staff=True)
        pending = get_user_model().objects.create_user(username='recurrence-pending')
        UnitAdminAccess.objects.create(user=pending, unit='vmfa-242')
        for user in (self.viewer, staff, pending):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url, {'assignment_id': self.node.pk}).status_code, 403)
            self.assertEqual(self.client.post(self.url, self.values()).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.post(self.url, self.values()).status_code, 302)

    def test_superuser_can_create_unit_scoped_repeats_in_121(self):
        self.client.force_login(self.superuser)
        with unit_scope('vmfa-121'):
            node = ScheduleAssignment.objects.create(schedule_date=date(2026, 11, 2), lane='roster', start_time=time(8), end_time=time(9))
        response = self.client.post(reverse('vmfa-121:schedule-recurrence'), self.values(assignment_id=node.pk))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ScheduleRecurrence.all_units.get().unit, 'vmfa-121')
        self.assertEqual(ScheduleAssignment.all_units.filter(unit='vmfa-121', recurrence_date__isnull=False).count(), 3)
        self.assertEqual(self.repeats().count(), 0)

    def test_legacy_api_requires_csrf_and_sidebar_editor_is_removed_in_both_themes(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(self.url, self.values()).status_code, 403)
        self.client.force_login(self.superuser)
        for namespace in ('events', 'vmfa-121'):
            response = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-11-02'})
            self.assertNotContains(response, 'id="scheduleRecurrenceEditor"')
            self.assertNotContains(response, 'js/schedule-recurrence.js')
        self.client.force_login(self.viewer)
        self.assertNotContains(self.client.get(reverse('events:home')), 'id="scheduleRecurrenceEditor"')
