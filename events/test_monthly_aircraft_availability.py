from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import MaintenanceAircraft, MaintenanceAircraftDailyStatus, MaintenancePlanNode, MonthlyFlightFlow
from .views import build_monthly_day_availability


class MonthlyAircraftAvailabilityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='monthly-aircraft-test', password='test', is_staff=True, is_superuser=True,
        )
        self.client.force_login(self.user)
        self.day = timezone.localdate() + timedelta(days=2)
        self.aircraft = [
            MaintenanceAircraft.objects.create(side_number=str(number), state=MaintenanceAircraft.GOOD)
            for number in (101, 102, 103)
        ]

    def add_flow(self, start_hour, wave_plan='2 pit 2'):
        return MonthlyFlightFlow.objects.create(
            month=self.day.replace(day=1), flow_date=self.day,
            node_type=MonthlyFlightFlow.FLIGHT_WINDOW, title='Flight',
            start_time=time(start_hour), duration_minutes=60, wave_plan=wave_plan,
        )

    def test_each_day_shows_a_tally_and_shortage_without_creating_future_boards(self):
        self.aircraft[2].state = MaintenanceAircraft.DOWN
        self.aircraft[2].save(update_fields=['state'])
        self.add_flow(8, '3 pit 3')

        response = self.client.get(reverse('events:month'), {
            'month': self.day.strftime('%Y-%m'),
        })

        self.assertEqual(response.status_code, 200)
        day = next(day for week in response.context['calendar_weeks'] for day in week if day['date'] == self.day)
        self.assertEqual(day['aircraft_availability']['pmc'], 2)
        self.assertEqual(day['aircraft_availability']['fmc'], 0)
        self.assertEqual(day['aircraft_availability']['down'], 1)
        self.assertEqual(day['aircraft_availability']['flyable'], 2)
        self.assertEqual(day['aircraft_availability']['required'], 3)
        self.assertTrue(day['aircraft_availability']['shortage'])
        self.assertContains(response, 'events-month-day-aircraft-shortage')
        self.assertContains(response, 'data-aircraft-count="down">1</b>')
        self.assertNotContains(response, 'Flyable')
        self.assertNotContains(response, 'maintenance-availability-tally-hero')
        self.assertFalse(MaintenanceAircraftDailyStatus.objects.filter(board_date=self.day).exists())

        availability = self.client.get(reverse('events:month-day-availability'), {
            'date': self.day.isoformat(),
        })
        self.assertEqual(availability.json()['required'], 3)
        self.assertEqual(availability.json()['down'], 1)
        self.assertTrue(availability.json()['shortage'])

    def test_sequential_waves_reuse_aircraft_and_larger_wave_adds_demand(self):
        flow = self.add_flow(8)
        availability = build_monthly_day_availability(self.day, self.day)[self.day]
        self.assertEqual(availability['required'], 2)
        self.assertFalse(availability['shortage'])

        flow.wave_plan = '4'
        flow.save(update_fields=['wave_plan'])
        availability = build_monthly_day_availability(self.day, self.day)[self.day]
        self.assertEqual(availability['required'], 4)
        self.assertTrue(availability['shortage'])

    def test_future_status_and_readiness_changes_affect_that_day(self):
        self.add_flow(8, '3')
        MaintenanceAircraftDailyStatus.objects.create(
            board_date=self.day, aircraft=self.aircraft[2],
            side_number=self.aircraft[2].side_number, state=MaintenanceAircraft.DOWN,
        )
        availability = build_monthly_day_availability(self.day, self.day)[self.day]
        self.assertEqual(availability['flyable'], 2)
        self.assertTrue(availability['shortage'])

        MaintenancePlanNode.objects.create(
            plan_date=self.day, aircraft=self.aircraft[2], title='PMC',
            start_time=time(7), end_time=time(8),
        )
        availability = build_monthly_day_availability(self.day, self.day)[self.day]
        self.assertEqual(availability['flyable'], 3)
        self.assertFalse(availability['shortage'])
