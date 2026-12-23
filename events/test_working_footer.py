from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import WorkingFlightScheduleCell
from .units import unit_scope
from .views import WORKING_FOOTER_AIRCRAFT, WORKING_FOOTER_CONDITIONS, WORKING_FOOTER_NOTES, WORKING_FOOTER_PERFORMANCE


class WorkingFooterTests(TestCase):
    day = date(2026, 12, 18)

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='working-footer-admin')
        self.client.force_login(self.admin)

    def save(self, field='wt', value='Manual value', row='daily', namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:working-flight-schedule-cell-update'), {
            'date': self.day.isoformat(), 'section': 'performance', 'row_key': row,
            'field': field, 'value': value, 'original_value': '', **extra,
        })

    def test_footer_is_below_flights_with_every_reference_label_and_no_sample_values(self):
        for namespace in ('events', 'vmfa-121'):
            response = self.client.get(reverse(f'{namespace}:working-flight-schedule'), {'week': self.day.isoformat()})
            self.assertEqual(response.status_code, 200)
            for _key, label in (*WORKING_FOOTER_CONDITIONS, *WORKING_FOOTER_PERFORMANCE, *WORKING_FOOTER_NOTES, *WORKING_FOOTER_AIRCRAFT):
                self.assertContains(response, label)
            for label in ('Common SCL', 'AME-3', 'Training Missiles', 'Expendables', 'working-scl-select', 'CA Net / ATC App Status'):
                self.assertNotContains(response, label)
            self.assertEqual(len(response.context['working_footer']['aircraft_rows']), 4)
            for group in ('conditions', 'performance', 'notes'):
                self.assertTrue(all(cell['value'] == '' for cell in response.context['working_footer'][group]))
            html = response.content.decode()
            self.assertGreater(html.index('class="working-schedule-footer"'), html.index('class="working-schedule-table"'))
            self.assertEqual(html.count('id="workingAircraftFooterRows"'), 1)
            self.assertGreater(html.index('class="working-footer-aircraft-table"'), html.index('class="working-footer-aircraft"'))
            self.assertNotIn('working-footer-briefing', html)

    def test_removed_status_is_hidden_without_deleting_saved_notes_or_aircraft_data(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with unit_scope(unit):
                old_status = WorkingFlightScheduleCell.objects.create(schedule_date=self.day, section='performance',
                    row_key='daily', field_name='ca_atc_status', value='Saved status')
                self.assertEqual(self.save('rit', '1082', 'aircraft-1', namespace).status_code, 200)
                self.assertEqual(self.save('flight_notes', 'Flight note', namespace=namespace).status_code, 200)
                page = self.client.get(reverse(f'{namespace}:working-flight-schedule'), {'week': self.day.isoformat()})
                self.assertNotContains(page, 'CA Net / ATC App Status')
                self.assertNotContains(page, 'Saved status')
                self.assertContains(page, '1082')
                self.assertContains(page, 'Flight note')
                old_status.refresh_from_db()
                self.assertEqual(old_status.value, 'Saved status')

    def test_every_footer_field_saves_and_restores_on_its_own_row(self):
        for field, _label in (*WORKING_FOOTER_CONDITIONS, *WORKING_FOOTER_PERFORMANCE, *WORKING_FOOTER_NOTES):
            self.assertEqual(self.save(field).status_code, 200)
        for number in range(1, 5):
            for field, _label in WORKING_FOOTER_AIRCRAFT:
                self.assertEqual(self.save(field, value=f'Row {number}', row=f'aircraft-{number}').status_code, 200)
        response = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        footer = response.context['working_footer']
        self.assertTrue(all(cell['value'] == 'Manual value' for cell in footer['conditions']))
        self.assertTrue(all(cell['value'] == 'Manual value' for cell in footer['performance']))
        for number, cells in enumerate(footer['aircraft_rows'], start=1):
            self.assertTrue(all(cell['value'] == f'Row {number}' for cell in cells))

    def test_dates_and_units_are_independent(self):
        self.save(value='242 data')
        self.save(value='121 data', namespace='vmfa-121')
        self.save(value='Next day', date='2026-12-19')
        for unit, value in (('vmfa-242', '242 data'), ('vmfa-121', '121 data')):
            with unit_scope(unit):
                self.assertEqual(WorkingFlightScheduleCell.objects.get(schedule_date=self.day, field_name='wt').value, value)

    def test_notes_keep_multiple_lines_and_clear_without_affecting_other_fields(self):
        self.save()
        self.assertEqual(self.save('flight_notes', 'First line\nSecond line').json()['value'], 'First line\nSecond line')
        self.assertEqual(self.save('flight_notes', '').json()['edited'], False)
        self.assertTrue(WorkingFlightScheduleCell.objects.filter(field_name='wt').exists())
        self.assertFalse(WorkingFlightScheduleCell.objects.filter(field_name='flight_notes').exists())

    def test_original_value_cannot_prevent_saving_a_manual_footer_value(self):
        self.save(value='Manual value', original_value='Manual value')
        self.assertEqual(WorkingFlightScheduleCell.objects.get(field_name='wt').original_value, '')

    def test_invalid_field_and_row_combinations_are_rejected(self):
        for field, row in (('unknown', 'daily'), ('wt', 'aircraft-1'), ('ac', 'daily'), ('ac', 'aircraft-5'), ('wt', 'flight-1')):
            self.assertEqual(self.save(field, row=row).status_code, 400)
        self.assertFalse(WorkingFlightScheduleCell.objects.filter(section='performance').exists())

    def test_viewers_and_other_unit_admins_cannot_write_but_can_read(self):
        user = get_user_model().objects.create_user(username='footer-other-admin')
        UnitAdminAccess.objects.create(user=user, unit='vmfa-121', status='approved')
        self.client.force_login(user)
        self.assertEqual(self.save().status_code, 403)
        self.assertEqual(self.save(namespace='vmfa-121').status_code, 200)
        page = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        self.assertContains(page, 'Daily performance and notes')
        self.assertNotContains(page, 'contenteditable="true"')

    def test_footer_updates_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        response = client.post(reverse('events:working-flight-schedule-cell-update'), {
            'date': self.day.isoformat(), 'section': 'performance', 'row_key': 'daily', 'field': 'wt', 'value': 'test',
        })
        self.assertEqual(response.status_code, 403)
