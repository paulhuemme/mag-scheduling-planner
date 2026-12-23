from datetime import date, time, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .forms import AirspaceRosterForm, FlightClearanceForm
from .models import AirspaceSubSelection, FlightClearance, SCLConfiguration, ScheduleAssignment, ScheduleCode
from .units import unit_scope


class WorkingClearanceTests(TestCase):
    day = date(2026, 12, 19)
    units = (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121'))

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='clearance-admin')
        self.client.force_login(self.admin)

    def save_clearance(self, namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:roster') + '?section=airspace', {
            'form_type': 'flight_clearance', 'section': 'airspace', 'clearance-title': 'CLNC-A', **extra,
        })

    def area(self, name, start, end, status='reserved', group='', clearance=None, **extra):
        code = ScheduleCode.objects.create(code=name, label=name, code_type='airspace', flight_clearance=clearance)
        return ScheduleAssignment.objects.create(schedule_date=self.day, lane='airspace', start_time=start, end_time=end,
            code=code, airspace_status=status, group_key=group, **extra)

    def fixture(self):
        first = FlightClearance.objects.create(title='CLNC-A')
        second = FlightClearance.objects.create(title='CLNC-B')
        code = ScheduleCode.objects.create(code='2103', stage='FAM', code_type='event')
        flights = [ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(10),
            end_time=time(11, 30), code=code, group_key='section', group_order=index) for index in range(2)]
        scl = SCLConfiguration.objects.create(code='P/Q', description='No ordnance')
        flights[0].scl_configuration = scl
        flights[0].save()
        flights[0].additional_scl_configurations.add(SCLConfiguration.objects.create(code='M24', description='Training'))
        late = self.area('ITRA-S', time(11, 15), time(12, 30), status='approved', group='section', clearance=second)
        option = AirspaceSubSelection.objects.create(airspace=late.code, name='S-10-12')
        late.airspace_subselections.add(option)
        early = self.area('EARLY', time(8), time(9))
        middle = self.area('MIDDLE', time(10), time(11), group='section', clearance=first)
        self.area('UNRESERVED', time(7), time(8), status='unreserved')
        unrelated = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(13), end_time=time(14), code=code)
        return flights, early, middle, late, unrelated

    def page(self, namespace='events', **params):
        return self.client.get(reverse(f'{namespace}:working-flight-schedule'), {'week': self.day.isoformat(), **params})

    def rows(self, response):
        return {row['key']: {cell['field']: cell for cell in row['cells']} for row in response.context['working_sections'][0]['rows']}

    def test_title_only_clearances_are_created_and_linked_on_airspace_editor_in_both_units(self):
        self.assertEqual(list(FlightClearanceForm().fields), ['title'])
        for unit, namespace in self.units:
            with self.subTest(unit=unit), unit_scope(unit):
                self.assertRedirects(self.save_clearance(namespace), reverse(f'{namespace}:roster') + '?section=airspace#flight-clearances')
                clearance = FlightClearance.objects.get()
                response = self.client.post(reverse(f'{namespace}:roster'), {'form_type': 'airspace', 'section': 'airspace',
                    'name': 'ITRA-S', 'sub_names': 'S-10-12', 'flight_clearance': clearance.pk, 'color': '#123456'})
                self.assertEqual(response.status_code, 302)
                airspace = ScheduleCode.objects.get(code='ITRA-S')
                self.assertEqual(airspace.flight_clearance_id, clearance.pk)
                response = self.client.get(reverse(f'{namespace}:roster'), {'section': 'airspace', 'airspace': airspace.pk})
                self.assertContains(response, 'Flight Clearances')
                self.assertEqual(response.context['airspace_form']['flight_clearance'].value(), clearance.pk)

    def test_edit_remove_and_validation_preserve_airspace_links(self):
        self.save_clearance()
        clearance = FlightClearance.objects.get()
        area = self.area('AREA', time(8), time(9), clearance=clearance)
        self.assertEqual(self.save_clearance(clearance_id=clearance.pk, **{'clearance-title': 'Updated'}).status_code, 302)
        for title in ('Updated', '', ' ', 'A' * 121):
            self.assertEqual(self.save_clearance(**{'clearance-title': title}).status_code, 200)
        self.assertEqual(FlightClearance.objects.count(), 1)
        self.assertEqual(self.client.post(reverse('events:roster'), {'form_type': 'flight_clearance_remove',
            'section': 'airspace', 'clearance_id': clearance.pk}).status_code, 302)
        area.code.refresh_from_db()
        self.assertEqual(area.code.flight_clearance.title, 'Updated')
        self.assertFalse(area.code.flight_clearance.is_active)
        form = AirspaceRosterForm({'name': 'AREA', 'sub_names': '', 'color': '#123456', 'flight_clearance': clearance.pk}, instance=area.code)
        self.assertTrue(form.is_valid(), form.errors)
        new_form = AirspaceRosterForm({'name': 'NEW', 'sub_names': '', 'color': '#123456', 'flight_clearance': clearance.pk})
        self.assertFalse(new_form.is_valid())

    def test_working_columns_range_numbering_and_linked_clearances_scls_in_both_units(self):
        for unit, namespace in self.units:
            with self.subTest(unit=unit), unit_scope(unit):
                flights, early, middle, late, unrelated = self.fixture()
                response = self.page(namespace)
                self.assertEqual(response.status_code, 200)
                columns = [column['key'] for column in response.context['working_sections'][0]['columns']]
                self.assertEqual(columns[columns.index('sbtp') + 1], 'clearance')
                self.assertEqual(columns[columns.index('tac') + 1:columns.index('tac') + 6], ['note_references', 'scl', 'range', 'madl', 'l16'])
                rows = self.rows(response)
                for flight in flights:
                    row = rows[f'flight-{flight.pk}']
                    self.assertEqual(row['range']['value'], '2, 3')
                    self.assertEqual(row['clearance']['value'], 'CLNC-A, CLNC-B')
                    self.assertEqual((row['madl']['value'], row['l16']['value']), ('', ''))
                self.assertEqual(rows[f'flight-{flights[0].pk}']['scl']['value'], 'M24, P/Q')
                self.assertEqual(rows[f'flight-{unrelated.pk}']['range']['value'], '')
                self.assertEqual(rows[f'flight-{unrelated.pk}']['clearance']['value'], '')
                notes = response.context['working_footer']['range_notes']
                self.assertTrue(notes['read_only'])
                self.assertEqual(notes['value'], '1. EARLY: 0800-0900\n2. MIDDLE: 1000-1100\n3. ITRA-S, S-10-12: 1115-1230')
                self.assertNotIn('UNRESERVED', notes['value'])

    def test_range_numbers_recalculate_after_moving_or_unreserving_airspace(self):
        flights, early, middle, late, unrelated = self.fixture()
        early.start_time, early.end_time = time(14), time(15)
        early.save()
        middle.airspace_status = 'unreserved'
        middle.save()
        page = self.page()
        self.assertEqual(self.rows(page)[f'flight-{flights[0].pk}']['range']['value'], '1')
        self.assertEqual(page.context['working_footer']['range_notes']['value'], '1. ITRA-S, S-10-12: 1115-1230\n2. EARLY: 1400-1500')
        late.code.flight_clearance.title = 'New clearance'
        late.code.flight_clearance.save()
        self.assertEqual(self.rows(self.page())[f'flight-{flights[0].pk}']['clearance']['value'], 'CLNC-A, New clearance')

    def test_manual_values_are_saved_and_restored_without_changing_source_nodes(self):
        for unit, namespace in self.units:
            with unit_scope(unit):
                flights, *_ = self.fixture()
                flight = flights[0]
                before = ScheduleAssignment.objects.filter(pk=flight.pk).values().get()
                values = {'madl': 'MADL manual', 'l16': 'L16 manual', 'clearance': 'Actual clearance', 'scl': 'Actual SCL', 'range': 'Actual range'}
                for field, value in values.items():
                    response = self.client.post(reverse(f'{namespace}:working-flight-schedule-cell-update'), {
                        'date': self.day.isoformat(), 'section': 'flights', 'row_key': f'flight-{flight.pk}',
                        'field': field, 'value': value, 'original_value': '',
                    })
                    self.assertEqual(response.status_code, 200)
                row = self.rows(self.page(namespace))[f'flight-{flight.pk}']
                for field, value in values.items():
                    self.assertEqual(row[field]['value'], value)
                self.assertEqual(ScheduleAssignment.objects.filter(pk=flight.pk).values().get(), before)
                self.assertNotIn('MADL manual', self.page(namespace, week=(self.day + timedelta(days=1)).isoformat()).content.decode())

    def test_clearances_and_airspace_references_do_not_cross_units(self):
        self.save_clearance('vmfa-121', **{'clearance-title': 'Foreign clearance'})
        with unit_scope('vmfa-121'):
            foreign = FlightClearance.objects.get()
            self.fixture()
        self.assertEqual(self.save_clearance(clearance_id=foreign.pk).status_code, 404)
        self.assertEqual(self.client.get(reverse('events:roster'), {'section': 'airspace', 'clearance': foreign.pk}).status_code, 404)
        form = AirspaceRosterForm({'name': 'AREA', 'sub_names': '', 'flight_clearance': foreign.pk, 'color': '#123456'})
        self.assertFalse(form.is_valid())
        self.assertEqual(self.page().context['working_footer']['range_notes']['value'], '')

    def test_permissions_csrf_and_escaping(self):
        self.save_clearance(**{'clearance-title': '<b>Clearance</b>'})
        page = self.client.get(reverse('events:roster'), {'section': 'airspace'})
        self.assertContains(page, '&lt;b&gt;Clearance&lt;/b&gt;')
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(reverse('events:roster'), {'form_type': 'flight_clearance'}).status_code, 403)
        viewer = get_user_model().objects.create_user(username='clearance-other-admin')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        self.assertEqual(self.save_clearance().status_code, 403)
        self.assertEqual(self.save_clearance('vmfa-121').status_code, 302)
