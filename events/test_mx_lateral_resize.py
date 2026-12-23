from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import MaintenanceAircraft, MaintenancePlanNode
from .units import unit_scope


class MxLateralResizeTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='mx-resize-admin')
        self.viewer = get_user_model().objects.create_user(username='mx-resize-viewer')
        self.client.force_login(self.admin)
        self.day = date(2026, 10, 18)
        self.nodes = {}
        for unit in ('vmfa-242', 'vmfa-121'):
            with unit_scope(unit):
                aircraft = MaintenanceAircraft.objects.create(side_number='101')
                self.nodes[unit] = MaintenancePlanNode.objects.create(aircraft=aircraft, plan_date=self.day,
                    start_time=time(8), end_time=time(9), title='Inspection')

    def test_extending_and_shortening_persist_and_render_in_both_units(self):
        for namespace, unit in (('events', 'vmfa-242'), ('vmfa-121', 'vmfa-121')):
            node = self.nodes[unit]
            for end_time, expected_span in (('10:30', 10), ('08:15', 1), ('00:00', 64)):
                with self.subTest(unit=unit, end_time=end_time):
                    response = self.client.post(reverse(f'{namespace}:maintenance-plan-resize'),
                        {'node_id': node.pk, 'end_time': end_time, 'view_date': self.day.isoformat()})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()['node']['span'], expected_span)
                    node.refresh_from_db()
                    self.assertEqual(node.end_time.strftime('%H:%M'), end_time)
                    page = self.client.get(reverse(f'{namespace}:maintenance-control'), {'week': self.day.isoformat()})
                    self.assertContains(page, 'title="Drag to change end time"')
                    self.assertContains(page, f'data-end-time="{end_time}"')

    def test_resize_rejects_invalid_times_and_readiness_markers(self):
        node = self.nodes['vmfa-242']
        url = reverse('events:maintenance-plan-resize')
        for value in ('bad', '25:00', '08:00', '07:45', '08:05'):
            self.assertEqual(self.client.post(url, {'node_id': node.pk, 'end_time': value}).status_code, 400)
        node.refresh_from_db()
        self.assertEqual(node.end_time, time(9))
        node.title = 'FMC'
        node.save()
        self.assertEqual(self.client.post(url, {'node_id': node.pk, 'end_time': '10:00'}).status_code, 400)

    def test_viewers_cross_unit_admins_and_missing_csrf_cannot_resize(self):
        node = self.nodes['vmfa-242']
        url = reverse('events:maintenance-plan-resize')
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(url, {'node_id': node.pk, 'end_time': '10:00'}).status_code, 403)
        self.assertNotContains(self.client.get(reverse('events:maintenance-control')), 'class="pilot-schedule-resize-handle mx-plan-node-resize"')
        UnitAdminAccess.objects.create(user=self.viewer, unit='vmfa-121', status='approved')
        self.assertEqual(self.client.post(reverse('vmfa-121:maintenance-plan-resize'), {'node_id': node.pk, 'end_time': '10:00'}).status_code, 404)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(url, {'node_id': node.pk, 'end_time': '10:00'}).status_code, 403)
