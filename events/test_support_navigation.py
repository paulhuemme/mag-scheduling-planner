from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from .models import MaintenanceAircraft, MaintenancePlanNode, MonthlyFlightFlow, ScheduleAssignment
from .units import unit_scope
from .urls import urlpatterns


RETIRED_UNITS = ('mals-12', 'mwss-171', 'vmgr-152')


class RetiredUnitNavigationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username='navigation-admin')
        self.client.force_login(self.user)
        self.day = date(2026, 10, 16)

    def test_all_retired_unit_pages_and_write_routes_are_removed(self):
        for unit in RETIRED_UNITS:
            for pattern in urlpatterns:
                with self.subTest(unit=unit, endpoint=pattern.name):
                    kwargs = {'pk': 1} if '<int:pk>' in str(pattern.pattern) else {}
                    with self.assertRaises(NoReverseMatch):
                        reverse(f'{unit}:{pattern.name}', kwargs=kwargs)
                    url = f'/units/{unit}/' + str(pattern.pattern).replace('<int:pk>', '1')
                    self.assertEqual(self.client.get(url).status_code, 404)
                    self.assertEqual(self.client.post(url, {}).status_code, 404)

    def test_remaining_pages_only_offer_vmfa_121_and_vmfa_242(self):
        for namespace in ('events', 'vmfa-121'):
            for page in ('home', 'month', 'weekly-summary', 'rosters', 'maintenance-control',
                         'maintenance-month', 'maintenance-status-board', 'maintenance-parking-plan'):
                with self.subTest(namespace=namespace, page=page):
                    response = self.client.get(reverse(f'{namespace}:{page}'), {'week': self.day.isoformat()})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(
                        {choice['name'] for choice in response.context['scheduling_units']},
                        {'VMFA-121', 'VMFA-242'},
                    )
                    for unit in RETIRED_UNITS:
                        self.assertNotContains(response, f'/units/{unit}/')

    def test_removed_pages_preserve_and_isolate_stored_schedules(self):
        for unit in RETIRED_UNITS:
            with self.subTest(unit=unit), unit_scope(unit):
                aircraft = MaintenanceAircraft.objects.create(side_number='PRESERVED')
                node = MaintenancePlanNode.objects.create(
                    aircraft=aircraft, plan_date=self.day, start_time=time(8),
                    end_time=time(9), title=f'{unit} existing maintenance',
                )
                flight = ScheduleAssignment.objects.create(
                    schedule_date=self.day, start_time=time(8), end_time=time(9),
                    title=f'{unit} existing weekly plan',
                )
                flow = MonthlyFlightFlow.objects.create(
                    month=self.day.replace(day=1), flow_date=self.day,
                    start_time=time(8), title=f'{unit} existing monthly plan',
                )
            self.assertEqual(self.client.post(f'/units/{unit}/schedule/delete-node/', {
                'assignment_id': flight.pk,
            }).status_code, 404)
            self.assertEqual(self.client.post(f'/units/{unit}/maintenance-control/plan/delete/', {
                'node_id': node.pk,
            }).status_code, 404)
            self.assertTrue(MaintenanceAircraft.all_units.filter(pk=aircraft.pk).exists())
            self.assertTrue(MaintenancePlanNode.all_units.filter(pk=node.pk).exists())
            self.assertTrue(ScheduleAssignment.all_units.filter(pk=flight.pk).exists())
            self.assertTrue(MonthlyFlightFlow.all_units.filter(pk=flow.pk).exists())
            for namespace in ('events', 'vmfa-121'):
                for page in ('home', 'month', 'maintenance-month'):
                    response = self.client.get(reverse(f'{namespace}:{page}'), {
                        'week': self.day.isoformat(), 'month': self.day.strftime('%Y-%m'),
                    })
                    for title in (node.title, flight.title, flow.title):
                        self.assertNotContains(response, title)
