from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import MaintenanceAircraft, MaintenancePlanNode, MaintenancePlanTemplate
from .units import unit_scope


class MaintenanceDateRangeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='mx-date-admin', is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        self.day = date(2026, 10, 15)
        localdate = patch('events.views.timezone.localdate', return_value=self.day)
        localdate.start()
        self.addCleanup(localdate.stop)
        self.aircraft = MaintenanceAircraft.objects.create(side_number='101')
        self.template = MaintenancePlanTemplate.objects.create(title='Inspection')
        self.node = MaintenancePlanNode.objects.create(
            plan_date=self.day, aircraft=self.aircraft, template=self.template,
            start_time=time(8), end_time=time(10), title='Inspection',
        )
        self.url = reverse('events:maintenance-plan-update')

    def update(self, **values):
        return self.client.post(self.url, {'node_id': self.node.pk, **values})

    def test_action_can_extend_and_shorten_by_end_date(self):
        response = self.update(end_date='2026-10-18')
        self.assertEqual(response.status_code, 200)
        self.node.refresh_from_db()
        self.assertEqual(self.node.end_date, date(2026, 10, 18))
        self.assertEqual(response.json()['node']['plan_date'], '2026-10-15')
        self.assertEqual(response.json()['node']['end_date'], '2026-10-18')
        self.assertEqual(self.update(end_date='2026-10-15').status_code, 200)
        self.node.refresh_from_db()
        self.assertIsNone(self.node.end_date)

    def test_manual_dates_times_and_notes_are_saved_together(self):
        response = self.update(plan_date='2026-10-30', end_date='2026-11-03', start_time='09:15', end_time='15:30', notes='Awaiting parts')
        self.assertEqual(response.status_code, 200)
        self.node.refresh_from_db()
        self.assertEqual((self.node.plan_date, self.node.end_date), (date(2026, 10, 30), date(2026, 11, 3)))
        self.assertEqual((self.node.start_time, self.node.end_time), (time(9, 15), time(15, 30)))
        self.assertEqual(self.node.notes, 'Awaiting parts')

    def test_invalid_ranges_do_not_partially_save(self):
        original = MaintenancePlanNode.objects.filter(pk=self.node.pk).values().get()
        for values in (
            {'end_date': '2026-10-14'}, {'plan_date': 'invalid'}, {'end_date': '2026-99-99'},
            {'end_time': '07:00'}, {'end_time': '08:05'}, {'start_time': 'not-a-time'},
        ):
            with self.subTest(values=values):
                self.assertEqual(self.update(notes='Must not save', **values).status_code, 400)
                self.assertEqual(MaintenancePlanNode.objects.filter(pk=self.node.pk).values().get(), original)

    def test_calendar_renders_the_same_node_on_every_day_and_across_months(self):
        self.node.plan_date = date(2026, 9, 29)
        self.node.end_date = date(2026, 10, 3)
        self.node.save()
        response = self.client.get(reverse('events:maintenance-month'), {'month': '2026-10'})
        self.assertEqual(response.status_code, 200)
        days = {day['date']: day for week in response.context['calendar_weeks'] for day in week}
        for day in (date(2026, 9, 29), date(2026, 9, 30), date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 3)):
            node = next(node for node in days[day]['nodes'] if node['id'] == self.node.pk)
            self.assertEqual(node['is_end_day'], day == date(2026, 10, 3))
        self.assertFalse(days[date(2026, 10, 4)]['nodes'])
        self.assertContains(response, 'class="mx-month-node-resize"', count=1)
        self.assertContains(response, 'name="plan_date"')
        self.assertContains(response, 'name="end_date"')

    def test_daily_schedule_clips_multiday_action_to_visible_day(self):
        self.node.end_date = date(2026, 10, 17)
        self.node.save()
        for day in ('2026-10-15', '2026-10-16', '2026-10-17'):
            response = self.client.get(reverse('events:maintenance-control'), {'week': day})
            self.assertEqual(response.status_code, 200)
            rows = response.context['maintenance_plan_rows']
            node = next(node for row in rows for node in row['nodes'] if node['id'] == self.node.pk)
            self.assertEqual(node['is_end_day'], day == '2026-10-17')
            if day == '2026-10-16':
                self.assertEqual(node['start_index'], 1)
                self.assertEqual(node['span'], response.context['maintenance_plan_slot_count'])
        self.assertEqual(self.client.get(reverse('events:maintenance-control'), {'week': '2026-10-18'}).status_code, 200)

    def test_moving_a_multiday_action_preserves_its_full_duration(self):
        self.node.end_date = date(2026, 10, 17)
        self.node.save()
        response = self.client.post(reverse('events:maintenance-plan-drop'), {
            'node_id': self.node.pk, 'aircraft_id': self.aircraft.pk,
            'plan_date': '2026-11-03', 'start_time': '09:00',
        })
        self.assertEqual(response.status_code, 200)
        self.node.refresh_from_db()
        self.assertEqual(self.node.end_date, date(2026, 11, 5))
        self.assertEqual(self.node.end_time, time(11))

    def test_overnight_action_does_not_draw_after_it_has_already_ended(self):
        self.assertEqual(self.update(end_date='2026-10-16', start_time='22:00', end_time='02:00').status_code, 200)
        response = self.client.get(reverse('events:maintenance-control'), {'week': '2026-10-16'})
        nodes = [node for row in response.context['maintenance_plan_rows'] for node in row['nodes']]
        self.assertNotIn(self.node.pk, [node['id'] for node in nodes])

    def test_existing_hourly_resize_still_works_on_final_day(self):
        self.node.end_date = date(2026, 10, 17)
        self.node.save()
        response = self.client.post(reverse('events:maintenance-plan-resize'), {
            'node_id': self.node.pk, 'end_time': '16:00', 'view_date': '2026-10-17',
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['node']['is_end_day'])
        self.node.refresh_from_db()
        self.assertEqual(self.node.end_date, date(2026, 10, 17))
        self.assertEqual(self.node.end_time, time(16))

    def test_readiness_markers_remain_start_date_and_time_only(self):
        self.node.template = None
        self.node.title = 'FMC'
        self.node.save()
        self.assertEqual(self.update(end_date='2026-10-20').status_code, 400)
        self.assertEqual(self.update(plan_date='2026-10-20', start_time='12:00').status_code, 200)
        self.node.refresh_from_db()
        self.assertEqual(self.node.plan_date, date(2026, 10, 20))
        self.assertIsNone(self.node.end_date)

    def test_viewer_cannot_edit_and_other_unit_cannot_access_node(self):
        user = get_user_model().objects.create_user(username='mx-viewer')
        self.client.force_login(user)
        self.assertEqual(self.update(end_date='2026-10-18').status_code, 403)
        page = self.client.get(reverse('events:maintenance-month'))
        self.assertNotContains(page, 'data-mx-node-editor')
        UnitAdminAccess.objects.create(user=user, unit='vmfa-121', status='approved')
        self.assertEqual(self.client.post(reverse('vmfa-121:maintenance-plan-update'), {'node_id': self.node.pk, 'end_date': '2026-10-18'}).status_code, 404)

    def test_other_flying_units_support_the_same_date_editor(self):
        for unit in ('vmfa-121',):
            with unit_scope(unit):
                aircraft = MaintenanceAircraft.objects.create(side_number='101')
                node = MaintenancePlanNode.objects.create(plan_date=self.day, aircraft=aircraft, start_time=time(8), end_time=time(9), title='Inspection')
            response = self.client.post(reverse(f'{unit}:maintenance-plan-update'), {'node_id': node.pk, 'end_date': '2026-10-18'})
            self.assertEqual(response.status_code, 200)
