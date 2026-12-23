from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import Pilot, ScheduleAssignment, ScheduleCode, SimulatorSpins
from .units import unit_scope
from .views import build_schedule_item, build_timeline


class SimulatorConsoleTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='console-admin')
        self.client.force_login(self.admin)
        for name, value in (('get_tafs', ({}, '')), ('build_current_sun_events', []), ('build_current_flight_weather_rows', [])):
            self.enterContext(patch('events.views.' + name, return_value=value))

    def simulator(self, **extra):
        return ScheduleAssignment.objects.create(schedule_date=date(2026, 12, 19), lane='simulator',
            start_time=time(8), end_time=time(9, 30), **extra)

    def select(self, node, operator='', namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:schedule-apply-node'), {
            'assignment_id': node.pk, 'simulator_console_operator_id': operator, **extra,
        })

    def test_cip_default_and_independent_console_selection_persist_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                trainee, operator = Pilot.objects.create(name='Robo'), Pilot.objects.create(name='Gump')
                code = ScheduleCode.objects.create(code='SIM01', code_type='simulator')
                spins = SimulatorSpins.objects.create(title='Training')
                node = self.simulator(pilot=trainee, code=code, simulator_spins=spins, group_key='section')
                peer = self.simulator(group_key='section')
                self.assertEqual(build_schedule_item(node, build_timeline())['simulator_console_operator_name'], 'CIP')
                before = ScheduleAssignment.objects.filter(pk=node.pk).values().get()
                response = self.select(node, operator.pk, namespace)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(response.json()['item']['simulator_console_operator_name'], 'Gump')
                node.refresh_from_db()
                peer.refresh_from_db()
                self.assertEqual(node.simulator_console_operator_id, operator.pk)
                self.assertIsNone(peer.simulator_console_operator_id)
                for field in before.keys() - {'simulator_console_operator_id', 'updated_at'}:
                    self.assertEqual(getattr(node, field), before[field])
                page = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-12-19'})
                self.assertContains(page, f'data-simulator-console-operator-id="{operator.pk}"')
                self.assertContains(page, 'pilot-detail-simulator-console')
                self.assertEqual(self.select(node, '', namespace).json()['item']['simulator_console_operator_name'], 'CIP')
                node.refresh_from_db()
                self.assertIsNone(node.simulator_console_operator_id)

    def test_operators_must_be_other_active_pilots_in_the_same_unit(self):
        trainee = Pilot.objects.create(name='Robo')
        secondary = Pilot.objects.create(name='Decaf')
        inactive = Pilot.objects.create(name='Inactive', is_active=False)
        node = self.simulator(pilot=trainee, secondary_pilot=secondary)
        with unit_scope('vmfa-121'):
            foreign = Pilot.objects.create(name='Other unit')
            foreign_node = self.simulator()
        for value in (trainee.pk, secondary.pk, inactive.pk, foreign.pk, 'bad', '9' * 25):
            self.assertEqual(self.select(node, value).status_code, 400)
        self.assertEqual(self.select(foreign_node, '').status_code, 404)
        node.refresh_from_db()
        self.assertIsNone(node.simulator_console_operator_id)

    def test_non_simulators_combined_edits_and_viewers_are_rejected(self):
        operator = Pilot.objects.create(name='Gump')
        node = self.simulator()
        self.assertEqual(self.select(node, operator.pk, brief_hours='0').status_code, 400)
        for lane in ('flights', 'airspace', 'planned_flow', 'maintenance'):
            node.lane = lane
            node.save()
            self.assertEqual(self.select(node, operator.pk).status_code, 400)
        node.lane, node.title, node.notes = 'simulator', 'Notes', '[NOTE_NODE]\nKeep note'
        node.save()
        self.assertEqual(self.select(node, operator.pk).status_code, 400)
        viewer = get_user_model().objects.create_user(username='console-viewer')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        self.assertEqual(self.select(node, operator.pk).status_code, 403)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        self.assertEqual(csrf.post(reverse('events:schedule-apply-node'), {'assignment_id': node.pk, 'simulator_console_operator_id': operator.pk}).status_code, 403)

    def test_removing_a_pilot_from_the_roster_preserves_an_existing_operator_and_cip_is_available(self):
        operator = Pilot.objects.create(name='Gump')
        node = self.simulator(simulator_console_operator=operator)
        operator.is_active = False
        operator.save()
        node.refresh_from_db()
        self.assertEqual(build_schedule_item(node, build_timeline())['simulator_console_operator_name'], 'Gump')
        self.assertEqual(self.select(node, '').status_code, 200)
        node.refresh_from_db()
        self.assertIsNone(node.simulator_console_operator_id)
