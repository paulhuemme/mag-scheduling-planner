from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Pilot, ScheduleAssignment, ScheduleCode
from .units import unit_scope
from .views import build_node_line


class FlightNodeLabelTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='flight-label-admin'))

    def test_dropped_flight_code_displays_once_live_and_after_reload_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug), unit_scope(slug):
                code = ScheduleCode.objects.create(code='F201', label='Training Flight', code_type=ScheduleCode.EVENT)
                response = self.client.post(reverse(f'{namespace}:schedule-drop'), {
                    'node_type': 'code', 'node_id': code.pk, 'lane': ScheduleAssignment.FLIGHTS,
                    'date': '2026-10-17', 'time': '08:00',
                })
                self.assertEqual(response.status_code, 200)
                item = response.json()['item']
                self.assertEqual(item['node_line'], 'F201')
                assignment = ScheduleAssignment.objects.get(pk=item['id'])
                self.assertIsNone(assignment.pilot_id)
                self.assertEqual(assignment.title, 'F201')
                page = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-10-17'})
                self.assertContains(page, 'data-node-line="F201"')
                self.assertNotContains(page, 'F201 | F201')

    def test_unassigned_flights_with_or_without_stored_titles_use_one_code(self):
        code = ScheduleCode.objects.create(code='F202', code_type=ScheduleCode.EVENT)
        for title in ('', 'F202'):
            with self.subTest(title=title):
                assignment = ScheduleAssignment(
                    schedule_date=date(2026, 10, 17), start_time=time(8), end_time=time(9),
                    lane=ScheduleAssignment.FLIGHTS, code=code, title=title,
                )
                self.assertEqual(build_node_line(assignment), 'F202')

    def test_pilot_names_and_custom_flight_titles_remain_unchanged(self):
        code = ScheduleCode.objects.create(code='F203', code_type=ScheduleCode.EVENT)
        pilot = Pilot.objects.create(name='Lead')
        wing = Pilot.objects.create(name='Wing')
        assignment = ScheduleAssignment(lane=ScheduleAssignment.FLIGHTS, code=code, pilot=pilot)
        self.assertEqual(build_node_line(assignment), 'Lead | F203')
        assignment.secondary_pilot = wing
        self.assertEqual(build_node_line(assignment), 'Wing | Lead | F203')
        assignment.pilot = None
        self.assertEqual(build_node_line(assignment), 'Wing | F203')
        assignment.secondary_pilot = None
        assignment.title = 'Custom Flight'
        self.assertEqual(build_node_line(assignment), 'Custom Flight | F203')
        assignment.title = ''
        assignment.pilot = Pilot(name='F203')
        self.assertEqual(build_node_line(assignment), 'F203 | F203')

    def test_nonflight_node_labels_keep_their_existing_behavior(self):
        mx = ScheduleCode(code='MX', label='Inspection', code_type=ScheduleCode.MX)
        self.assertEqual(build_node_line(ScheduleAssignment(lane=ScheduleAssignment.MAINTENANCE, code=mx)), 'MX')
        self.assertEqual(build_node_line(ScheduleAssignment(lane=ScheduleAssignment.FLIGHTS, title='No Code')), 'No Code')
        self.assertEqual(build_node_line(ScheduleAssignment(lane=ScheduleAssignment.FLIGHTS, title='Notes', notes='Quiet hours')), 'Quiet hours')
