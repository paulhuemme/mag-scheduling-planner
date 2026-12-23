from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import MaintenanceAircraft, MaintenancePlanNode


class MaintenanceMonthReadinessTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='maintenance-month-readiness', password='test', is_staff=True, is_superuser=True,
        )
        self.client.force_login(user)
        self.day = timezone.localdate() + timedelta(days=2)
        self.aircraft = MaintenanceAircraft.objects.create(side_number='101')

    def test_readiness_marker_has_one_display_time_and_short_internal_slot(self):
        for readiness_key in ('pmc', 'fmc', 'down'):
            with self.subTest(readiness_key=readiness_key):
                response = self.client.post(reverse('events:maintenance-plan-drop'), {
                    'plan_date': self.day.isoformat(),
                    'aircraft_id': self.aircraft.id,
                    'start_time': '09:30',
                    'readiness_key': readiness_key,
                })

                self.assertEqual(response.status_code, 200)
                node = MaintenancePlanNode.objects.get(pk=response.json()['node']['id'])
                self.assertEqual(node.start_time, time(9, 30))
                self.assertEqual(node.end_time, time(9, 45))
                self.assertTrue(response.json()['node']['is_readiness'])

        page = self.client.get(reverse('events:maintenance-month'), {
            'month': self.day.strftime('%Y-%m'),
        })
        day = next(day for week in page.context['calendar_weeks'] for day in week if day['date'] == self.day)
        self.assertEqual([node['time'] for node in day['nodes']], ['0930'] * 3)
        self.assertContains(page, 'id="mxMonthStartTime"')
        self.assertContains(page, '101 | 0930')
        self.assertNotContains(page, '101 | 0930-0945')

    def test_other_maintenance_nodes_keep_time_ranges(self):
        MaintenancePlanNode.objects.create(
            plan_date=self.day, aircraft=self.aircraft, title='Inspect engine',
            start_time=time(10), end_time=time(11),
        )

        page = self.client.get(reverse('events:maintenance-month'), {
            'month': self.day.strftime('%Y-%m'),
        })
        day = next(day for week in page.context['calendar_weeks'] for day in week if day['date'] == self.day)
        self.assertEqual(day['nodes'][0]['time'], '1000-1100')
        self.assertContains(page, '101 | 1000-1100')
