from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .forms import SimulatorSpinsForm
from .models import ScheduleAssignment, ScheduleCode, SimulatorSpins
from .units import unit_scope


class SimulatorSpinsTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='spins-admin')
        self.client.force_login(self.admin)
        for name, value in (('get_tafs', ({}, '')), ('build_current_sun_events', []), ('build_current_flight_weather_rows', [])):
            self.enterContext(patch('events.views.' + name, return_value=value))

    def simulator(self, **extra):
        return ScheduleAssignment.objects.create(schedule_date=date(2026, 12, 19), lane='simulator',
            start_time=time(8), end_time=time(9, 30), **extra)

    def create(self, namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:roster'), {
            'form_type': 'simulator_spins', 'section': 'simulators', 'title': 'Instrument training', **extra,
        })

    def select(self, node, spins, namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:schedule-apply-node'), {
            'assignment_id': node.pk, 'simulator_spins_id': spins, **extra,
        })

    def test_title_only_library_and_selection_work_in_both_units(self):
        self.assertEqual(list(SimulatorSpinsForm().fields), ['title'])
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                response = self.create(namespace)
                self.assertRedirects(response, reverse(f'{namespace}:roster') + '?section=simulators#simulator-spins')
                spins = SimulatorSpins.objects.get()
                code = ScheduleCode.objects.create(code='SIM01', code_type='simulator', brief_hours=1, debrief_hours=.5)
                node, peer = self.simulator(code=code, group_key='sim-group'), self.simulator(code=code, group_key='sim-group')
                before = ScheduleAssignment.objects.filter(pk=node.pk).values().get()
                response = self.select(node, spins.pk, namespace)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(response.json()['item']['simulator_spins_title'], spins.title)
                node.refresh_from_db()
                peer.refresh_from_db()
                self.assertEqual(node.simulator_spins_id, spins.pk)
                self.assertIsNone(peer.simulator_spins_id)
                for field in before.keys() - {'simulator_spins_id', 'updated_at'}:
                    self.assertEqual(getattr(node, field), before[field])
                page = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-12-19'})
                self.assertContains(page, f'data-simulator-spins-id="{spins.pk}"')
                self.assertContains(page, 'pilot-detail-simulator-spins')
                self.assertEqual(self.select(node, '', namespace).status_code, 200)
                node.refresh_from_db()
                self.assertIsNone(node.simulator_spins_id)

    def test_edit_remove_and_validation_preserve_existing_selections(self):
        self.create()
        spins = SimulatorSpins.objects.get()
        node = self.simulator(simulator_spins=spins)
        self.assertEqual(self.create(spins_id=spins.pk, title='Updated title').status_code, 302)
        for title in ('Updated title', '', ' ', 'A' * 121):
            self.assertEqual(self.create(title=title).status_code, 200)
        self.assertEqual(SimulatorSpins.objects.count(), 1)
        self.assertEqual(self.client.post(reverse('events:roster'), {
            'form_type': 'simulator_spins_remove', 'section': 'simulators', 'spins_id': spins.pk,
        }).status_code, 302)
        node.refresh_from_db()
        self.assertEqual(node.simulator_spins_id, spins.pk)
        self.assertEqual(node.simulator_spins.title, 'Updated title')
        self.assertFalse(node.simulator_spins.is_active)
        self.assertEqual(self.select(self.simulator(), spins.pk).status_code, 400)
        self.assertEqual(self.select(node, '').status_code, 200)

    def test_units_have_separate_libraries_and_foreign_ids_are_rejected(self):
        self.create(title='242 SPINS')
        self.create('vmfa-121', title='121 SPINS')
        with unit_scope('vmfa-121'):
            foreign = SimulatorSpins.objects.get()
            foreign_node = self.simulator()
        node = self.simulator()
        self.assertEqual(self.select(node, foreign.pk).status_code, 400)
        self.assertEqual(self.select(foreign_node, '').status_code, 404)
        self.assertEqual(self.create(spins_id=foreign.pk).status_code, 404)
        self.assertEqual(self.client.get(reverse('events:roster'), {'section': 'simulators', 'spins': foreign.pk}).status_code, 404)
        self.assertEqual(self.client.post(reverse('events:roster'), {
            'form_type': 'simulator_spins_remove', 'section': 'simulators', 'spins_id': foreign.pk,
        }).status_code, 404)
        for namespace, own, other in (('events', '242 SPINS', '121 SPINS'), ('vmfa-121', '121 SPINS', '242 SPINS')):
            page = self.client.get(reverse(f'{namespace}:roster'), {'section': 'simulators'})
            self.assertContains(page, own)
            self.assertNotContains(page, other)

    def test_selection_rejects_invalid_values_non_simulators_and_combined_edits(self):
        spins = SimulatorSpins.objects.create(title='Training')
        node = self.simulator()
        for value in ('bad', '-1', '9' * 25, '999999'):
            self.assertEqual(self.select(node, value).status_code, 400)
        self.assertEqual(self.select(node, spins.pk, brief_hours='0').status_code, 400)
        for lane in ('flights', 'planned_flow', 'airspace', 'maintenance'):
            node.lane = lane
            node.save()
            self.assertEqual(self.select(node, spins.pk).status_code, 400)
        node.lane, node.title, node.notes = 'simulator', 'Notes', '[NOTE_NODE]\nKeep note'
        node.save()
        self.assertEqual(self.select(node, spins.pk).status_code, 400)
        node.refresh_from_db()
        self.assertIsNone(node.simulator_spins_id)

    def test_viewers_and_other_unit_admins_cannot_edit_but_own_unit_admins_can(self):
        node = self.simulator()
        spins = SimulatorSpins.objects.create(title='Training')
        viewer = get_user_model().objects.create_user(username='spins-viewer')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        self.assertEqual(self.create().status_code, 403)
        self.assertEqual(self.select(node, spins.pk).status_code, 403)
        self.assertEqual(self.create('vmfa-121').status_code, 302)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        self.assertEqual(csrf.post(reverse('events:roster'), {'form_type': 'simulator_spins', 'title': 'Training'}).status_code, 403)
        self.assertEqual(csrf.post(reverse('events:schedule-apply-node'), {'assignment_id': node.pk, 'simulator_spins_id': spins.pk}).status_code, 403)

    def test_spins_title_is_escaped_and_other_code_pages_do_not_show_spins_editor(self):
        self.create(title='<script>title</script>')
        page = self.client.get(reverse('events:roster'), {'section': 'simulators'})
        self.assertContains(page, '&lt;script&gt;title&lt;/script&gt;')
        self.assertNotContains(page, '<script>title</script>')
        self.assertNotContains(self.client.get(reverse('events:roster'), {'section': 'codes'}), 'id="simulator-spins"')
