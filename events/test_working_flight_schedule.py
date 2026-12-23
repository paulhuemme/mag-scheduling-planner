from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from accounts.models import UnitAdminAccess

from .models import ScheduleAssignment, WorkingFlightScheduleCell


class WorkingFlightCompletionTests(TestCase):
    def setUp(self):
        self.schedule_date = date(2026, 9, 19)
        self.user = get_user_model().objects.create_user(username='working-flight-test', password='test')
        UnitAdminAccess.objects.create(user=self.user, unit='vmfa-242', status=UnitAdminAccess.APPROVED)
        self.client.force_login(self.user)
        self.flight = ScheduleAssignment.objects.create(
            schedule_date=self.schedule_date,
            lane=ScheduleAssignment.FLIGHTS,
            start_time=time(9),
            end_time=time(10),
            title='Flight 1',
        )
        self.other_flight = ScheduleAssignment.objects.create(
            schedule_date=self.schedule_date,
            lane=ScheduleAssignment.FLIGHTS,
            start_time=time(11),
            end_time=time(12),
            title='Flight 2',
        )
        self.url = reverse('events:working-flight-schedule-cell-update')

    def update_completion(self, assignment, value):
        return self.client.post(self.url, {
            'date': self.schedule_date.isoformat(),
            'section': WorkingFlightScheduleCell.FLIGHTS,
            'row_key': f'flight-{assignment.id}',
            'field': 'completed',
            'original_value': '',
            'value': value,
        })

    def test_completion_is_saved_per_flight_and_can_be_cleared(self):
        self.assertEqual(self.update_completion(self.flight, 'yes').json()['value'], 'yes')
        self.assertEqual(self.update_completion(self.other_flight, 'no').json()['value'], 'no')
        self.assertEqual(self.update_completion(self.flight, 'no').json()['value'], 'no')

        edits = WorkingFlightScheduleCell.objects.filter(
            schedule_date=self.schedule_date, section=WorkingFlightScheduleCell.FLIGHTS, field_name='completed'
        )
        self.assertEqual(dict(edits.values_list('row_key', 'value')), {
            f'flight-{self.flight.id}': 'no',
            f'flight-{self.other_flight.id}': 'no',
        })

        self.assertFalse(self.update_completion(self.flight, '').json()['edited'])
        self.assertEqual(list(edits.values_list('row_key', 'value')), [(f'flight-{self.other_flight.id}', 'no')])

    def test_completion_rejects_invalid_values_and_nonflight_rows(self):
        self.assertEqual(self.update_completion(self.flight, 'maybe').status_code, 400)
        simulator = ScheduleAssignment.objects.create(
            schedule_date=self.schedule_date,
            lane=ScheduleAssignment.SIMULATOR,
            start_time=time(13),
            end_time=time(14),
        )
        self.assertEqual(self.update_completion(simulator, 'yes').status_code, 400)
        self.assertFalse(WorkingFlightScheduleCell.objects.filter(field_name='completed').exists())

    def test_working_sheet_renders_completion_controls_for_each_flight(self):
        self.update_completion(self.flight, 'yes')
        self.update_completion(self.other_flight, 'no')
        response = self.client.get(reverse('events:working-flight-schedule'), {
            'week': self.schedule_date.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<th>Completed</th>', html=True)
        self.assertEqual(response.content.count(b'class="working-completion-options"'), 2)
        completion_by_row = {
            row['key']: next(cell['value'] for cell in row['cells'] if cell['field'] == 'completed')
            for row in response.context['working_sections'][0]['rows']
        }
        self.assertEqual(completion_by_row, {
            f'flight-{self.flight.id}': 'yes',
            f'flight-{self.other_flight.id}': 'no',
        })
