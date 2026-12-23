from datetime import date, time, timedelta
from unittest.mock import patch
from importlib import import_module
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from accounts.models import UnitAdminAccess
from .models import MaintenanceAircraft, MaintenanceAircraftDailyStatus, ScheduleAssignment, WorkingFlightScheduleCell
from .units import unit_scope
from .views import ensure_maintenance_status_board_for_date


class WorkingAircraftDataTests(TestCase):
    day = date(2026, 12, 18)

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='aircraft-data-admin'))
        self.enterContext(patch('events.views.timezone.localdate', return_value=self.day))
        for unit in ('vmfa-242', 'vmfa-121'):
            with unit_scope(unit):
                for number in range(6):
                    aircraft = MaintenanceAircraft.objects.create(side_number=str(100 + number))
                    MaintenanceAircraftDailyStatus.objects.create(aircraft=aircraft, side_number=aircraft.side_number,
                        board_date=self.day, rit='001.20', ru='12.68', sdl='30P08', lrip='12')
                for number in range(7):
                    ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights',
                        start_time=time(8 + number), end_time=time(9 + number), title=f'Flight {number}')

    def select(self, flight, side, namespace='events'):
        return self.client.post(reverse(f'{namespace}:working-flight-schedule-cell-update'), {
            'date': self.day.isoformat(), 'section': 'flights', 'row_key': f'flight-{flight.pk}',
            'field': 'aircraft', 'original_value': '', 'value': side,
        })

    def test_status_fields_are_editable_and_snapshot_values_are_carried_forward(self):
        aircraft = MaintenanceAircraft.objects.get(side_number='100')
        old = MaintenanceAircraftDailyStatus.objects.create(aircraft=aircraft, side_number='100',
            board_date=self.day - timedelta(days=1), rit='Past')
        future = MaintenanceAircraftDailyStatus.objects.create(aircraft=aircraft, side_number='100',
            board_date=self.day + timedelta(days=1), rit='001.20', lrip='12')
        custom = MaintenanceAircraftDailyStatus.objects.create(aircraft=aircraft, side_number='100',
            board_date=self.day + timedelta(days=2), rit='Future custom', lrip='12')
        for field, value in (('rit', '1082.00'), ('ru', '12.68'), ('sdl', '30P08'), ('lrip', '012')):
            response = self.client.post(reverse('events:maintenance-aircraft-update'), {
                'aircraft_id': aircraft.pk, 'board_date': self.day.isoformat(), 'field': field, 'value': value,
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['aircraft'][field], value)
            self.assertEqual(getattr(MaintenanceAircraftDailyStatus.objects.get(aircraft=aircraft, board_date=self.day), field), value)
        for record in (aircraft, old, future, custom):
            record.refresh_from_db()
        self.assertEqual(aircraft.rit, '1082.00')
        self.assertEqual(old.rit, 'Past')
        self.assertEqual(future.rit, '1082.00')
        self.assertEqual(custom.rit, 'Future custom')
        statuses = ensure_maintenance_status_board_for_date(self.day + timedelta(days=3))
        self.assertEqual(next(item for item in statuses if item.aircraft_id == aircraft.pk).lrip, '012')

    def test_status_board_shows_fields_in_both_units_and_past_board_is_read_only(self):
        for namespace in ('events', 'vmfa-121'):
            page = self.client.get(reverse(f'{namespace}:maintenance-status-board'), {'week': self.day.isoformat()})
            for field in ('rit', 'ru', 'sdl', 'lrip'):
                self.assertContains(page, f'data-mx-aircraft-field="{field}"')
        aircraft = MaintenanceAircraft.objects.get(side_number='100')
        response = self.client.post(reverse('events:maintenance-aircraft-update'), {
            'aircraft_id': aircraft.pk, 'board_date': (self.day - timedelta(days=1)).isoformat(), 'field': 'rit', 'value': '999',
        })
        self.assertEqual(response.status_code, 403)

    def test_selection_immediately_returns_aircraft_data_and_page_keeps_it_on_reload(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with unit_scope(unit):
                flight = ScheduleAssignment.objects.first()
                response = self.select(flight, '100', namespace)
                self.assertEqual(response.status_code, 200)
                self.assertIn('001.20', response.json()['aircraft_rows_html'])
                page = self.client.get(reverse(f'{namespace}:working-flight-schedule'), {'week': self.day.isoformat()})
                row = {cell['field']: cell for cell in page.context['working_footer']['aircraft_rows'][0]}
                self.assertEqual([row[field]['value'] for field in ('ac', 'rit', 'ru', 'sdl', 'lrip')],
                                 ['100', '001.20', '12.68', '30P08', '12'])
                self.assertTrue(all(cell['read_only'] for cell in row.values()))
                self.assertContains(page, '<th scope="col">RIT</th>', html=True)
                self.assertContains(page, '<th scope="col">RU</th>', html=True)
                self.assertContains(page, '<th scope="col">LRIP</th>', html=True)

    def test_duplicate_assignments_do_not_duplicate_rows_and_clearing_removes_them(self):
        flights = list(ScheduleAssignment.objects.all()[:2])
        for flight in flights:
            self.select(flight, '100')
        page = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        self.assertEqual(sum(row[0]['value'] == '100' for row in page.context['working_footer']['aircraft_rows']), 1)
        self.select(flights[0], '')
        response = self.select(flights[1], '')
        self.assertNotIn('001.20', response.json()['aircraft_rows_html'])

    def test_selection_list_supports_more_than_four_aircraft(self):
        for flight, side in zip(ScheduleAssignment.objects.all(), range(100, 106)):
            self.select(flight, str(side))
        page = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        self.assertEqual(len(page.context['working_footer']['aircraft_rows']), 6)

    def test_footer_uses_the_selected_dates_snapshot_and_does_not_leak_other_unit_data(self):
        flight = ScheduleAssignment.objects.first()
        self.select(flight, '100')
        with unit_scope('vmfa-121'):
            MaintenanceAircraftDailyStatus.objects.filter(side_number='100').update(rit='Other unit')
        with patch('events.views.timezone.localdate', return_value=self.day + timedelta(days=1)):
            page = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        self.assertEqual(page.context['working_footer']['aircraft_rows'][0][1]['value'], '001.20')

    def test_viewers_and_other_unit_admins_cannot_change_aircraft_data(self):
        viewer = get_user_model().objects.create_user(username='aircraft-data-viewer')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        aircraft = MaintenanceAircraft.objects.first()
        self.assertEqual(self.client.post(reverse('events:maintenance-aircraft-update'), {
            'aircraft_id': aircraft.pk, 'board_date': self.day.isoformat(), 'field': 'ru', 'value': '20',
        }).status_code, 403)

    def test_status_data_is_escaped_in_live_footer_and_old_manual_rows_are_retained(self):
        MaintenanceAircraftDailyStatus.objects.filter(side_number='100').update(sdl='<script>alert(1)</script>')
        WorkingFlightScheduleCell.objects.create(schedule_date=self.day, section='performance',
            row_key='aircraft-1', field_name='rit', value='Saved manual RIT')
        response = self.select(ScheduleAssignment.objects.first(), '100')
        self.assertIn('&lt;script&gt;', response.json()['aircraft_rows_html'])
        self.assertNotIn('<script>', response.json()['aircraft_rows_html'])
        self.assertIn('Saved manual RIT', response.json()['aircraft_rows_html'])

    def test_header_correction_migration_keeps_legacy_values_in_both_units(self):
        for unit in ('vmfa-242', 'vmfa-121'):
            with unit_scope(unit):
                for field in ('pit', 'ril', 'llrp'):
                    WorkingFlightScheduleCell.objects.create(schedule_date=self.day, section='performance',
                        row_key='aircraft-1', field_name=field, value=f'{unit}-{field}')
        apps = MigrationExecutor(connection).loader.project_state([('events', '0056_aircraft_performance_fields')]).apps
        import_module('events.migrations.0057_correct_working_aircraft_headers').forwards(apps, SimpleNamespace(connection=connection))
        for unit in ('vmfa-242', 'vmfa-121'):
            with unit_scope(unit):
                for old, new in (('pit', 'rit'), ('ril', 'ru'), ('llrp', 'lrip')):
                    self.assertEqual(WorkingFlightScheduleCell.objects.get(field_name=new).value, f'{unit}-{old}')
