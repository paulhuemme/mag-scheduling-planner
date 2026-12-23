from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import signing
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import SCLConfiguration, ScheduleAssignment, ScheduleCode
from .schedule_docx import build_flight_rows
from .units import unit_scope
from .views import FLIGHT_CLIPBOARD_SALT


class FlightSclTests(TestCase):
    day = date(2026, 12, 18)

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='flight-scl-admin')
        self.client.force_login(self.admin)
        for name, result in (('get_tafs', ({}, '')), ('build_current_sun_events', []), ('build_current_flight_weather_rows', [])):
            self.enterContext(patch('events.views.' + name, return_value=result))

    def flight(self, **values):
        return ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(8), end_time=time(9, 30), **values)

    def configuration(self, code='P/Q', **values):
        return SCLConfiguration.objects.create(code=code, description='Saved configuration', **values)

    def select(self, node, value, namespace='events'):
        return self.client.post(reverse(f'{namespace}:schedule-apply-node'), {'assignment_id': node.pk, 'scl_configuration_id': value})

    def select_multiple(self, node, values, namespace='events'):
        return self.client.post(reverse(f'{namespace}:schedule-apply-node'), {
            'assignment_id': node.pk, 'scl_configuration_ids': ','.join(str(value) for value in values),
        })

    def test_multiple_scls_save_remove_and_clear_per_flight_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                first, second = self.configuration('P/Q'), self.configuration('M24')
                node, peer = self.flight(scl_configuration=first, group_key='section'), self.flight(group_key='section')
                before = ScheduleAssignment.objects.filter(pk=node.pk).values().get()
                response = self.select_multiple(node, [first.pk, second.pk, first.pk], namespace)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(response.json()['item']['scl_configuration_ids'], f'{second.pk},{first.pk}')
                node.refresh_from_db()
                peer.refresh_from_db()
                self.assertEqual([item.code for item in node.get_assigned_scls()], ['M24', 'P/Q'])
                self.assertEqual(peer.get_assigned_scls(), [])
                for field in before.keys() - {'scl_configuration_id', 'updated_at'}:
                    self.assertEqual(getattr(node, field), before[field])
                page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                self.assertContains(page, 'data-scl-configurations="[[&quot;')
                self.assertEqual(build_flight_rows([node], self.day)[0][-2], 'M24, P/Q')
                self.assertEqual(self.select_multiple(node, [second.pk], namespace).status_code, 200)
                node.refresh_from_db()
                self.assertEqual([item.pk for item in node.get_assigned_scls()], [second.pk])
                self.assertEqual(self.select_multiple(node, [], namespace).status_code, 200)
                node.refresh_from_db()
                self.assertEqual(node.get_assigned_scls(), [])

    def test_multi_scl_validation_is_atomic_and_retains_only_existing_removed_selections(self):
        first, second = self.configuration('P/Q'), self.configuration('M24')
        node = self.flight(scl_configuration=first)
        first.is_active = False
        first.save()
        self.assertEqual(self.select_multiple(node, [first.pk, second.pk]).status_code, 200)
        self.assertEqual(self.select_multiple(self.flight(), [first.pk]).status_code, 400)
        with unit_scope('vmfa-121'):
            foreign = self.configuration('FOREIGN')
        for values in ([foreign.pk], [second.pk, foreign.pk], ['bad'], ['1,'], ['9' * 25]):
            self.assertEqual(self.select_multiple(node, values).status_code, 400)
        node.refresh_from_db()
        self.assertEqual({item.pk for item in node.get_assigned_scls()}, {first.pk, second.pk})
        self.assertEqual(self.select_multiple(node, [second.pk]).status_code, 200)
        self.assertEqual(self.select_multiple(node, [first.pk, second.pk]).status_code, 400)

    def test_multi_scl_bulk_updates_only_selected_flights_and_leaves_other_fields_untouched(self):
        first, second = self.configuration('P/Q'), self.configuration('M24')
        nodes = [self.flight(group_key='section') for _ in range(3)]
        values = {'assignment_ids': ','.join(str(node.pk) for node in nodes[:2]), 'date': self.day.isoformat()}
        url = reverse('events:schedule-flight-bulk-update')
        self.assertEqual(self.client.post(url, {**values, 'scl_configuration_ids': f'{first.pk},{second.pk}'}).status_code, 200)
        for node in nodes[:2]:
            node.refresh_from_db()
            self.assertEqual({item.pk for item in node.get_assigned_scls()}, {first.pk, second.pk})
        self.assertEqual(nodes[2].get_assigned_scls(), [])
        self.assertEqual(self.client.post(url, {**values, 'scl_configuration_ids': 'bad', 'brief_hours': '0.5'}).status_code, 400)
        self.assertFalse(ScheduleAssignment.objects.filter(brief_hours_override__isnull=False).exists())
        self.assertEqual(self.client.post(url, {**values, 'scl_configuration_ids': ''}).status_code, 200)
        for node in nodes[:2]:
            node.refresh_from_db()
            self.assertEqual(node.get_assigned_scls(), [])

    def test_copy_and_paste_preserve_all_scls_and_legacy_single_selection_replaces_them(self):
        first, second = self.configuration('P/Q'), self.configuration('M24')
        node = self.flight(scl_configuration=first)
        node.additional_scl_configurations.add(second)
        copied = self.client.post(reverse('events:schedule-copy-flights'), {'assignment_ids': node.pk}).json()
        response = self.client.post(reverse('events:schedule-paste-flights'), {'token': copied['token'], 'date': '2026-12-19', 'time': '10:00'})
        self.assertEqual(response.status_code, 200)
        copy = ScheduleAssignment.objects.get(pk=response.json()['items'][0]['id'])
        self.assertEqual({item.pk for item in copy.get_assigned_scls()}, {first.pk, second.pk})
        previous = signing.loads(copied['token'], salt=FLIGHT_CLIPBOARD_SALT)
        for row in previous['rows']:
            row.pop('additional_scls')
        response = self.client.post(reverse('events:schedule-paste-flights'), {
            'token': signing.dumps(previous, salt=FLIGHT_CLIPBOARD_SALT), 'date': '2026-12-19', 'time': '12:00',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.select(node, second.pk).status_code, 200)
        node.refresh_from_db()
        self.assertEqual([item.pk for item in node.get_assigned_scls()], [second.pk])

    def test_single_selection_is_saved_per_flight_and_can_be_cleared_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                configuration = self.configuration()
                node, peer = self.flight(group_key='section'), self.flight(group_key='section', group_order=1)
                before = ScheduleAssignment.objects.filter(pk=node.pk).values().get()
                response = self.select(node, configuration.pk, namespace)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['item']['scl_configuration_code'], 'P/Q')
                node.refresh_from_db()
                peer.refresh_from_db()
                self.assertEqual(node.scl_configuration_id, configuration.pk)
                self.assertIsNone(peer.scl_configuration_id)
                for field in before.keys() - {'scl_configuration_id', 'updated_at'}:
                    self.assertEqual(getattr(node, field), before[field])
                page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                self.assertContains(page, f'data-scl-configuration-id="{configuration.pk}"')
                self.assertContains(page, 'pilot-detail-flight-scl')
                self.assertEqual(self.select(node, '', namespace).status_code, 200)
                node.refresh_from_db()
                self.assertIsNone(node.scl_configuration_id)

    def test_only_active_configurations_from_the_selected_unit_can_be_used(self):
        node = self.flight()
        inactive = self.configuration('REMOVED', is_active=False)
        with unit_scope('vmfa-121'):
            foreign = self.configuration('OTHER UNIT')
            foreign_node = self.flight()
        for value in (inactive.pk, foreign.pk, '99999999999999999999999', 'bad'):
            self.assertEqual(self.select(node, value).status_code, 400)
        self.assertEqual(self.select(foreign_node, '').status_code, 404)
        self.assertEqual(self.client.post(reverse('events:schedule-apply-node'), {
            'assignment_id': node.pk, 'scl_configuration_id': foreign.pk, 'brief_hours': '0.2',
        }).status_code, 400)
        node.refresh_from_db()
        self.assertIsNone(node.scl_configuration_id)
        self.assertIsNone(node.brief_hours_override)

    def test_bulk_selection_changes_only_selected_flights_and_invalid_scl_is_atomic(self):
        configuration = self.configuration()
        nodes = [self.flight(group_key='section') for _ in range(3)]
        values = {'assignment_ids': ','.join(str(node.pk) for node in nodes[:2]), 'date': self.day.isoformat()}
        url = reverse('events:schedule-flight-bulk-update')
        self.assertEqual(self.client.post(url, {**values, 'scl_configuration_id': configuration.pk}).status_code, 200)
        self.assertEqual(list(ScheduleAssignment.objects.order_by('pk').values_list('scl_configuration_id', flat=True)), [configuration.pk, configuration.pk, None])
        self.assertEqual(self.client.post(url, {**values, 'scl_configuration_id': 'bad', 'brief_hours': '0.5'}).status_code, 400)
        self.assertFalse(ScheduleAssignment.objects.filter(brief_hours_override__isnull=False).exists())
        self.assertEqual(self.client.post(url, {**values, 'scl_configuration_id': ''}).status_code, 200)
        self.assertFalse(ScheduleAssignment.objects.filter(scl_configuration__isnull=False).exists())

    def test_word_ord_column_uses_selected_scl_and_retains_soft_removed_selections(self):
        configuration = self.configuration('P/Q')
        node = self.flight(scl_configuration=configuration)
        self.assertEqual(build_flight_rows([node], self.day)[0][-2], 'P/Q')
        configuration.is_active = False
        configuration.save()
        node.refresh_from_db()
        self.assertEqual(build_flight_rows([node], self.day)[0][-2], 'P/Q')
        self.assertEqual(self.select(self.flight(), configuration.pk).status_code, 400)
        self.assertEqual(self.select(node, '').status_code, 200)

    def test_copy_paste_preserves_scl_and_older_clipboards_still_work(self):
        configuration = self.configuration()
        node = self.flight(scl_configuration=configuration)
        copied = self.client.post(reverse('events:schedule-copy-flights'), {'assignment_ids': node.pk}).json()
        def paste(token):
            return self.client.post(reverse('events:schedule-paste-flights'), {'token': token, 'date': '2026-12-19', 'time': '10:00'})
        response = paste(copied['token'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ScheduleAssignment.objects.get(pk=response.json()['items'][0]['id']).scl_configuration_id, configuration.pk)
        previous = signing.loads(copied['token'], salt=FLIGHT_CLIPBOARD_SALT)
        for row in previous['rows']:
            row['values'].pop('scl_configuration')
        self.assertEqual(paste(signing.dumps(previous, salt=FLIGHT_CLIPBOARD_SALT)).status_code, 200)

    def test_nonflights_viewers_other_unit_admins_and_csrf_are_rejected(self):
        configuration = self.configuration()
        node = self.flight()
        node.lane = 'simulator'
        node.save()
        self.assertEqual(self.select(node, configuration.pk).status_code, 400)
        self.assertEqual(self.select_multiple(node, [configuration.pk]).status_code, 400)
        node.lane, node.title, node.notes = 'flights', 'Notes', '[NOTE_NODE]\nKeep note'
        node.save()
        self.assertEqual(self.select(node, configuration.pk).status_code, 400)
        node = self.flight()
        viewer = get_user_model().objects.create_user(username='flight-scl-viewer')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        self.assertEqual(self.select(node, configuration.pk).status_code, 403)
        self.assertEqual(self.select_multiple(node, [configuration.pk]).status_code, 403)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin)
        self.assertEqual(csrf_client.post(reverse('events:schedule-apply-node'), {'assignment_id': node.pk, 'scl_configuration_id': configuration.pk}).status_code, 403)

