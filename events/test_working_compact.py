from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell
from .units import unit_scope
from .views import build_working_flight_rows


class WorkingCompactTests(TestCase):
    day = date(2026, 12, 18)

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='compact-working-admin'))

    def flight(self, start=time(8), end=time(9, 30)):
        code = ScheduleCode.objects.create(code='2103', stage='FAM', event='Old event description')
        return ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', code=code,
            start_time=start, end_time=end, notes='Long mission notes ' * 100)

    def test_msn_uses_stage_and_sbtp_uses_flight_duration_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                flight = self.flight()
                page = self.client.get(reverse(f'{namespace}:working-flight-schedule'), {'week': self.day.isoformat()})
                cells = {cell['field']: cell for cell in page.context['working_sections'][0]['rows'][0]['cells']}
                self.assertEqual(cells['mission']['value'], 'FAM')
                self.assertEqual(cells['sbtp']['value'], '1.5')
                self.assertEqual(cells['tr']['value'], '2103')
                self.assertContains(page, 'working-schedule-compact.css')
                self.assertContains(page, 'class="working-schedule-cell-content" contenteditable="true"')
                self.assertContains(page, flight.notes.strip())

    def test_duration_handles_short_and_overnight_missions_without_brief_debrief(self):
        for start, end, duration in ((time(8), time(8, 5), '0.1'), (time(8), time(8, 15), '0.3'),
                                     (time(23, 30), time(1), '1.5'), (time(8), time(9), '1.0'),
                                     (time(8), time(9, 5), '1.1'), (time(8), time(9, 15), '1.3'),
                                     (time(8), time(10, 45), '2.8')):
            flight = self.flight(start, end)
            flight.code.brief_hours = 1
            flight.code.debrief_hours = 1
            flight.code.save()
            self.assertEqual(build_working_flight_rows([flight], self.day)[0]['values']['sbtp'], duration)

    def test_uncoded_flight_still_has_duration(self):
        flight = self.flight()
        flight.code = None
        flight.save()
        row = build_working_flight_rows([flight], self.day)[0]['values']
        self.assertEqual((row['mission'], row['sbtp']), ('', '1.5'))

    def test_saved_overrides_are_not_rewritten(self):
        flight = self.flight()
        for field, value in (('mission', 'Custom MSN'), ('sbtp', '2:15')):
            WorkingFlightScheduleCell.objects.create(schedule_date=self.day, section='flights',
                row_key=f'flight-{flight.pk}', field_name=field, value=value)
        page = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        cells = {cell['field']: cell for cell in page.context['working_sections'][0]['rows'][0]['cells']}
        self.assertEqual(cells['mission']['value'], 'Custom MSN')
        self.assertEqual(cells['mission']['original_value'], 'FAM')
        self.assertEqual(cells['sbtp']['value'], '2.3')
        self.assertEqual(cells['sbtp']['original_value'], '1.5')
        self.assertEqual(WorkingFlightScheduleCell.objects.get(field_name='sbtp').value, '2:15')

    def test_sbtp_time_edits_use_decimal_hours_rounded_to_one_place(self):
        flight = self.flight()
        response = self.client.post(reverse('events:working-flight-schedule-cell-update'), {
            'date': self.day.isoformat(), 'section': 'flights', 'row_key': f'flight-{flight.pk}',
            'field': 'sbtp', 'original_value': '1.5', 'value': '2:30',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['value'], '2.5')
        self.assertEqual(WorkingFlightScheduleCell.objects.get(field_name='sbtp').value, '2.5')

    def test_viewer_can_focus_and_scroll_cells_but_cannot_edit(self):
        self.flight()
        self.client.force_login(get_user_model().objects.create_user(username='compact-working-viewer'))
        page = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        self.assertContains(page, 'class="working-schedule-cell-content" tabindex="0"')
        self.assertContains(page, 'aria-readonly="true"')
        self.assertNotContains(page, 'contenteditable="true"')
