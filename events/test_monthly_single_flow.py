from datetime import date, time

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from .models import MonthlyFlightFlow, MonthlyFlowPreset


class MonthlySingleFlowTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='monthly-single-flow-test', password='test', is_staff=True, is_superuser=True,
        )
        self.client.force_login(self.user)
        self.day = date(2026, 9, 21)
        self.preset = MonthlyFlowPreset.objects.create(title='Morning flow', start_time=time(8))

    def make_flow(self, day=None, title='Morning flow'):
        day = day or self.day
        return MonthlyFlightFlow.objects.create(
            month=day.replace(day=1), flow_date=day, title=title, start_time=time(8),
            node_type=MonthlyFlightFlow.FLIGHT_WINDOW,
        )

    def test_drop_requires_deleting_existing_flow_first(self):
        drop_url = reverse('events:month-drop-node')
        payload = {
            'node_type': 'flight_window', 'preset_id': self.preset.pk,
            'flow_date': self.day.isoformat(),
        }
        self.assertEqual(self.client.post(drop_url, payload).status_code, 200)
        blocked = self.client.post(drop_url, payload)
        self.assertEqual(blocked.status_code, 409)
        self.assertIn('Delete it before adding another', blocked.json()['error'])
        self.assertEqual(MonthlyFlightFlow.objects.filter(flow_date=self.day, node_type='flight_window').count(), 1)

        existing = MonthlyFlightFlow.objects.get(flow_date=self.day)
        deleted = self.client.post(
            reverse('events:month-flow-delete', args=[existing.pk]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.post(drop_url, payload).status_code, 200)

    def test_form_rejects_second_flow_but_allows_editing_existing_one(self):
        existing = self.make_flow()
        form_url = f'{reverse("events:month-flows")}?month=2026-09&type=flight_window'
        payload = {
            'flow_date': self.day.isoformat(), 'title': 'Evening flow',
            'start_time': '18:00', 'duration_hours': '2', 'duration_minutes': '0',
            'wave_plan': '2 pit 2', 'color': '#d9d9d9',
        }
        blocked = self.client.post(form_url, payload)
        self.assertEqual(blocked.status_code, 200)
        self.assertContains(blocked, 'Delete it before adding another')
        self.assertEqual(MonthlyFlightFlow.objects.filter(flow_date=self.day, node_type='flight_window').count(), 1)

        updated = self.client.post(form_url, {**payload, 'flow_id': existing.pk})
        self.assertEqual(updated.status_code, 302)
        existing.refresh_from_db()
        self.assertEqual(existing.title, 'Evening flow')

    def test_moving_flow_to_occupied_day_is_rejected(self):
        self.make_flow()
        moving = self.make_flow(date(2026, 9, 22), 'Second flow')
        update_url = reverse('events:month-update-node')
        for payload in (
            {'flow_id': moving.pk, 'flow_date': self.day.isoformat(), 'move_only': '1'},
            {'flow_id': moving.pk, 'flow_date': self.day.isoformat(), 'title': 'Second flow'},
        ):
            response = self.client.post(update_url, payload)
            self.assertEqual(response.status_code, 409)
            self.assertIn('Delete it before moving another', response.json()['error'])
        moving.refresh_from_db()
        self.assertEqual(moving.flow_date, date(2026, 9, 22))

    def test_other_monthly_nodes_can_share_day_and_database_enforces_rule(self):
        self.make_flow()
        event_preset = MonthlyFlowPreset.objects.create(
            title='Exercise node', node_type=MonthlyFlowPreset.EVENT, start_time=time(9),
        )
        placed = self.client.post(reverse('events:month-drop-node'), {
            'node_type': 'event', 'preset_id': event_preset.pk,
            'flow_date': self.day.isoformat(),
        })
        self.assertEqual(placed.status_code, 200)
        self.assertEqual(MonthlyFlightFlow.objects.filter(flow_date=self.day).count(), 2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_flow(title='Duplicate flow')
