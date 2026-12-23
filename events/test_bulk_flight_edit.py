from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from accounts.models import UnitAdminAccess
from .models import Pilot, ScheduleAssignment, ScheduleCode
from .units import unit_scope


class BulkFlightEditTests(TestCase):
    day = date(2026, 12, 18)

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='bulk-flight-admin')
        self.client.force_login(self.admin)
        for name, result in (('get_tafs', ({}, '')), ('build_current_sun_events', []), ('build_current_flight_weather_rows', [])):
            self.enterContext(patch('events.views.' + name, return_value=result))
        self.code = ScheduleCode.objects.create(code='2103', brief_hours=Decimal('1.0'), debrief_hours=Decimal('0.5'))
        self.target = ScheduleCode.objects.create(code='2201', brief_hours=Decimal('2.0'), debrief_hours=Decimal('2.0'))
        self.nodes = []
        for index, name in enumerate(('Robo', 'Gump', 'Sicario')):
            pilot = Pilot.objects.create(name=name)
            self.nodes.append(ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', code=self.code,
                pilot=pilot, start_time=time(8), end_time=time(9, 30), notes='Keep notes', group_key='one-group', group_order=index))

    def post(self, nodes=None, namespace='events', **values):
        return self.client.post(reverse(f'{namespace}:schedule-flight-bulk-update'), {
            'assignment_ids': ','.join(str(node.pk) for node in (self.nodes[:2] if nodes is None else nodes)),
            'date': self.day.isoformat(), **values,
        })

    def test_all_fields_change_only_on_selected_flights_including_partial_groups(self):
        before = list(ScheduleAssignment.objects.values())
        response = self.post(code_id=self.target.pk, brief_hours='0.5', debrief_hours='0.2', departure_airport='rjoi', arrival_airport='RJFN')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual({item['id'] for item in response.json()['items']}, {node.pk for node in self.nodes[:2]})
        for node in self.nodes[:2]:
            node.refresh_from_db()
            self.assertEqual(node.code_id, self.target.pk)
            self.assertEqual(node.brief_hours_override, Decimal('0.5'))
            self.assertEqual(node.debrief_hours_override, Decimal('0.2'))
            self.assertEqual((node.departure_airport, node.arrival_airport), ('RJOI', 'RJFN'))
            original = next(row for row in before if row['id'] == node.pk)
            for field in ('pilot_id', 'secondary_pilot_id', 'start_time', 'end_time', 'notes', 'group_key', 'group_order', 'vertical_row'):
                self.assertEqual(getattr(node, field), original[field])
        self.assertEqual(ScheduleAssignment.objects.filter(pk=self.nodes[2].pk).values().get(), before[2])

    def test_code_only_changes_use_predefined_hours_and_replace_old_codes(self):
        self.nodes[0].additional_codes.add(self.target)
        response = self.post(code_id=self.target.pk)
        self.assertEqual(response.status_code, 200)
        self.nodes[0].refresh_from_db()
        self.assertIsNone(self.nodes[0].brief_hours_override)
        self.assertIsNone(self.nodes[0].debrief_hours_override)
        for item in response.json()['items']:
            self.assertEqual((item['brief_hours'], item['debrief_hours']), ('2', '2'))
            self.assertTrue(item['has_brief_debrief'])
            self.assertEqual((item['brief_span'], item['debrief_span']), (8, 8))
        self.assertFalse(self.nodes[0].additional_codes.exists())
        self.assertEqual(self.post(brief_hours='0', arrival_airport='').status_code, 200)
        self.nodes[0].refresh_from_db()
        self.assertEqual(self.nodes[0].brief_hours_override, 0)
        self.assertEqual(self.nodes[0].code_id, self.target.pk)

    def test_bulk_code_restores_brief_debrief_for_uncoded_and_zero_override_flights_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                target = ScheduleCode.objects.create(code='3101', brief_hours=Decimal('1.5'), debrief_hours=Decimal('0.5'))
                nodes = [ScheduleAssignment.objects.create(
                    schedule_date=self.day, lane='flights', start_time=time(12), end_time=time(14),
                    brief_hours_override=Decimal('0'), debrief_hours_override=Decimal('0'),
                ) for _ in range(2)]
                untouched = ScheduleAssignment.objects.filter(pk=self.nodes[2].pk).values().first()
                response = self.post(nodes=nodes, namespace=namespace, code_id=target.pk)
                self.assertEqual(response.status_code, 200)
                for item in response.json()['items']:
                    self.assertTrue(item['has_brief_debrief'])
                    self.assertEqual((item['brief_hours'], item['debrief_hours']), ('1.5', '0.5'))
                    self.assertEqual((item['brief_span'], item['debrief_span']), (6, 2))
                for node in nodes:
                    node.refresh_from_db()
                    self.assertIsNone(node.brief_hours_override)
                    self.assertIsNone(node.debrief_hours_override)
                page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                self.assertContains(page, 'data-brief-hours="1.5"')
                self.assertContains(page, 'data-debrief-hours="0.5"')
                self.assertEqual(ScheduleAssignment.objects.filter(pk=self.nodes[2].pk).values().first(), untouched)

    def test_explicit_bulk_hours_override_defaults_including_zero_and_blank_resets(self):
        response = self.post(code_id=self.target.pk, brief_hours='0', debrief_hours='0.3')
        self.assertEqual(response.status_code, 200)
        for item in response.json()['items']:
            self.assertEqual((item['brief_hours'], item['debrief_hours']), ('0', '0.3'))
        response = self.post(brief_hours='', debrief_hours='')
        self.assertEqual(response.status_code, 200)
        for item in response.json()['items']:
            self.assertEqual((item['brief_hours'], item['debrief_hours']), ('2', '2'))

    def test_nonflight_other_date_or_unknown_nodes_reject_entire_batch(self):
        invalid = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', title='Notes',
            notes='[NOTE_NODE]\nDo not change', start_time=time(8), end_time=time(9))
        self.assertEqual(self.post(nodes=[self.nodes[0], invalid], code_id=self.target.pk).status_code, 400)
        invalid.lane = 'simulator'
        invalid.save()
        self.assertEqual(self.post(nodes=[self.nodes[0], invalid], brief_hours='1.5').status_code, 400)
        invalid.lane, invalid.notes, invalid.title = 'flights', '', 'Flight'
        invalid.schedule_date += timedelta(days=1)
        invalid.save()
        self.assertEqual(self.post(nodes=[self.nodes[0], invalid], brief_hours='1.5').status_code, 400)
        self.nodes[0].refresh_from_db()
        self.assertEqual(self.nodes[0].code_id, self.code.pk)
        self.assertIsNone(self.nodes[0].brief_hours_override)

    def test_invalid_fields_do_not_partially_update(self):
        simulator = ScheduleCode.objects.create(code='SIM', code_type='simulator')
        for values in ({}, {'code_id': simulator.pk}, {'brief_hours': '-1'}, {'brief_hours': 'NaN'},
                       {'debrief_hours': 'Infinity'}, {'brief_hours': '1000'}, {'departure_airport': 'bad code'},
                       {'arrival_airport': '<x>'}, {'pilot_id': '1'}, {'code_id': self.target.pk, 'brief_hours': 'bad'},
                       {'assignment_ids': '99999999999999999999999', 'brief_hours': '1'}):
            with self.subTest(values=values):
                self.assertEqual(self.post(**values).status_code, 400)
        self.nodes[0].refresh_from_db()
        self.assertEqual(self.nodes[0].code_id, self.code.pk)

    def test_unit_isolation_and_second_unit_update(self):
        with unit_scope('vmfa-121'):
            foreign = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(8), end_time=time(9))
            code = ScheduleCode.objects.create(code='9999')
        self.assertEqual(self.post(nodes=[self.nodes[0], foreign], brief_hours='1').status_code, 400)
        self.assertEqual(self.post(code_id=code.pk).status_code, 400)
        with unit_scope('vmfa-121'):
            response = self.post(nodes=[foreign], namespace='vmfa-121', code_id=code.pk)
            self.assertEqual(response.status_code, 200)
            foreign.refresh_from_db()
            self.assertEqual(foreign.code_id, code.pk)

    def test_permissions_and_csrf(self):
        viewer = get_user_model().objects.create_user(username='bulk-viewer')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        self.assertEqual(self.post(brief_hours='1').status_code, 403)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(reverse('events:schedule-flight-bulk-update'), {}).status_code, 403)

    def test_both_dashboards_have_select_all_and_bulk_editor(self):
        for namespace in ('events', 'vmfa-121'):
            page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
            self.assertContains(page, 'id="flightSelectAll"')
            self.assertContains(page, reverse(f'{namespace}:schedule-flight-bulk-update'))
            self.assertContains(page, 'data-bulk-field="brief_hours"')
