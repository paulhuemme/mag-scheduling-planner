from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import AccountProfile
from .models import DefaultMeeting, ScheduleAssignment
from .units import current_unit_slug, unit_scope
from .views import S3_DASHBOARD_LANES


class OtherUnitScheduleTests(TestCase):
    day = date(2026, 12, 18)

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='overlay-viewer')
        self.client.force_login(self.user)
        for unit in ('vmfa-242', 'vmfa-121'):
            with unit_scope(unit):
                DefaultMeeting.objects.all().delete()
                for lane in (*S3_DASHBOARD_LANES, 'roster', 'roster_s_2', 'roster_s_4'):
                    ScheduleAssignment.objects.create(schedule_date=self.day, lane=lane,
                        start_time=time(8), end_time=time(9), title=f'{unit} {lane}')

    def snapshot(self, namespace='events', **params):
        return self.client.get(reverse(f'{namespace}:schedule-other-unit'), {'date': self.day.isoformat(), **params})

    def test_each_unit_sees_only_the_other_units_s3_lanes(self):
        for namespace, source in (('events', 'vmfa-121'), ('vmfa-121', 'vmfa-242')):
            with self.subTest(namespace=namespace):
                response = self.snapshot(namespace)
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual(data['unit'], source.upper())
                self.assertEqual(data['date'], self.day.isoformat())
                self.assertEqual({lane['key'] for lane in data['lanes']}, set(S3_DASHBOARD_LANES))
                for lane in data['lanes']:
                    self.assertEqual(len(lane['items']), 1)
                    item = lane['items'][0]
                    self.assertIn(source, item['text'])
                    self.assertEqual((item['start'], item['span']), (13, 4))
                    self.assertNotIn('id', item)
                    self.assertNotIn('assignment_id', item)
        self.assertEqual(current_unit_slug(), 'vmfa-242')

    def test_snapshot_is_fresh_and_uncached_and_does_not_change_existing_nodes(self):
        before = list(ScheduleAssignment.objects.values())
        response = self.snapshot()
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('private', response['Cache-Control'])
        self.assertIn('captured_at', response.json())
        self.assertEqual(before, list(ScheduleAssignment.objects.values()))
        with unit_scope('vmfa-121'):
            node = ScheduleAssignment.objects.get(lane='flights')
            node.title = 'Updated just now'
            node.save()
        flights = next(lane for lane in self.snapshot().json()['lanes'] if lane['key'] == 'flights')
        self.assertEqual(flights['items'][0]['text'], 'Updated just now')
        node.delete()
        flights = next(lane for lane in self.snapshot().json()['lanes'] if lane['key'] == 'flights')
        self.assertEqual(flights['items'], [])

    def test_other_dates_do_not_leak_the_selected_days_nodes(self):
        self.assertTrue(all(not lane['items'] for lane in self.snapshot(date='2026-12-20').json()['lanes']))

    def test_invalid_dates_return_a_validation_error(self):
        for value in ('', 'garbage', '2026-02-30'):
            self.assertEqual(self.snapshot(date=value).status_code, 400)

    def test_generated_meetings_and_multiline_notes_are_included(self):
        with unit_scope('vmfa-121'):
            DefaultMeeting.objects.create(title='Source meeting', recurrence='daily', start_time=time(10), end_time=time(11))
            ScheduleAssignment.objects.create(schedule_date=self.day, lane='airspace', title='Notes',
                notes='[NOTE_NODE]\nLine one\nLine two', start_time=time(11), end_time=time(12))
        lanes = {lane['key']: lane['items'] for lane in self.snapshot().json()['lanes']}
        self.assertIn('Source meeting', [item['text'] for item in lanes['meeting']])
        self.assertIn('Line one\nLine two', [item['text'] for item in lanes['airspace']])

    def test_unauthenticated_and_pending_users_cannot_read_snapshot(self):
        self.client.logout()
        self.assertEqual(self.snapshot().status_code, 302)
        AccountProfile.objects.create(user=self.user, access_status='pending')
        self.client.force_login(self.user)
        self.assertEqual(self.snapshot().status_code, 302)

    def test_endpoint_does_not_accept_writes(self):
        admin = get_user_model().objects.create_superuser(username='overlay-admin')
        self.client.force_login(admin)
        self.assertEqual(self.client.post(reverse('events:schedule-other-unit')).status_code, 405)

    def test_toggle_is_available_to_viewers_on_both_dashboards(self):
        for namespace, label in (('events', 'VMFA-121'), ('vmfa-121', 'VMFA-242')):
            response = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
            self.assertContains(response, 'data-other-unit-toggle aria-pressed="false"')
            self.assertContains(response, f'data-unit="{label}"')
            self.assertContains(response, 'pilot-lane-title pilot-s3-dashboard-title other-unit-toolbar')
            self.assertContains(response, 'class="other-unit-actions"')
            self.assertContains(response, reverse(f'{namespace}:schedule-other-unit'))
            for lane in S3_DASHBOARD_LANES:
                self.assertContains(response, f'data-other-unit-lane="{lane}"')
