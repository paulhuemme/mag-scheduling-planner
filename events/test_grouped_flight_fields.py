from datetime import date, time
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import ExternalAgency, Pilot, PilotQualification, ScheduleAssignment, ScheduleCode
from .units import unit_scope


class GroupedFlightFieldTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='group-flight-fields-admin')
        self.client.force_login(self.admin)
        self.day = date(2026, 10, 17)
        self.tafs = self.enterContext(patch('events.views.get_tafs', return_value=({}, '')))
        self.enterContext(patch('events.views.build_current_sun_events', return_value=[]))
        self.enterContext(patch('events.views.build_current_flight_weather_rows', return_value=[]))

    def group(self, count=2):
        nodes = []
        for index in range(count):
            pilot = Pilot.objects.create(
                name=f'Pilot {index}',
                qualification=PilotQualification.objects.get(key=Pilot.DIVISION_LEAD) if index == 0 else None,
            )
            code = ScheduleCode.objects.create(
                code=f'F{index}', label=f'Flight {index}', code_type=ScheduleCode.EVENT,
                brief_hours=Decimal('0.5'), debrief_hours=Decimal('0.2'),
            )
            nodes.append(ScheduleAssignment.objects.create(
                schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS, start_time=time(8), end_time=time(10),
                pilot=pilot, code=code, group_key='same-group-key', group_order=index,
                notes=f'LEAD_REHACK_CODE:{"6117" if count == 2 else "6118"}\nLead notes' if index == 0 else 'Wing notes',
                departure_airport='RJOI', arrival_airport='RODN', start_weather='fog', end_weather='fog',
            ))
        return nodes

    def post(self, node, values, namespace='events', endpoint='schedule-apply-node'):
        return self.client.post(reverse(f'{namespace}:{endpoint}'), {'assignment_id': node.pk, **values})

    def snapshot(self, ids):
        return list(ScheduleAssignment.all_units.filter(pk__in=ids).order_by('pk').values())

    def test_all_four_shared_fields_update_every_flight_from_any_group_member_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug), unit_scope(slug):
                nodes = self.group(4)
                before = self.snapshot([node.pk for node in nodes])
                response = self.post(nodes[-1], {
                    'brief_hours': '1.2', 'debrief_hours': '0.8',
                    'departure_airport': 'rjfn', 'arrival_airport': 'rjff',
                }, namespace)
                self.assertEqual(response.status_code, 200)
                self.assertEqual({item['id'] for item in response.json()['items']}, {node.pk for node in nodes})
                for node, original in zip(nodes, before):
                    node.refresh_from_db()
                    self.assertEqual(node.brief_hours_override, Decimal('1.2'))
                    self.assertEqual(node.debrief_hours_override, Decimal('0.8'))
                    self.assertEqual((node.departure_airport, node.arrival_airport), ('RJFN', 'RJFF'))
                    self.assertEqual((node.start_weather, node.end_weather), ('', ''))
                    for field in ('pilot_id', 'secondary_pilot_id', 'code_id', 'notes', 'start_time', 'end_time',
                                  'schedule_date', 'lane', 'group_key', 'group_order', 'vertical_row'):
                        self.assertEqual(getattr(node, field), original[field], field)
                for item in response.json()['items']:
                    self.assertEqual((item['brief_hours'], item['debrief_hours']), ('1.2', '0.8'))
                    self.assertEqual((item['departure_airport'], item['arrival_airport']), ('RJFN', 'RJFF'))

    def test_individual_field_edits_preserve_omitted_airports_and_other_group_fields(self):
        lead, wing = self.group()
        response = self.post(wing, {'brief_hours': '1.0'})
        self.assertEqual(response.status_code, 200)
        for node in (lead, wing):
            node.refresh_from_db()
            self.assertEqual(node.brief_hours_override, Decimal('1.0'))
            self.assertEqual((node.departure_airport, node.arrival_airport), ('RJOI', 'RODN'))
            self.assertIsNone(node.debrief_hours_override)
        self.assertEqual(self.post(lead, {'debrief_hours': '0.7'}).status_code, 200)
        wing.refresh_from_db()
        self.assertEqual(wing.debrief_hours_override, Decimal('0.7'))

    def test_clearing_values_and_zero_brief_or_debrief_match_even_with_different_code_defaults(self):
        lead, wing = self.group()
        ScheduleAssignment.objects.filter(pk__in=[lead.pk, wing.pk]).update(
            brief_hours_override=Decimal('1.0'), debrief_hours_override=Decimal('1.0'),
        )
        wing.code.brief_hours = Decimal('2.0')
        wing.code.save()
        response = self.post(lead, {'brief_hours': '', 'debrief_hours': '0', 'arrival_airport': ''})
        self.assertEqual(response.status_code, 200)
        lead.refresh_from_db()
        wing.refresh_from_db()
        self.assertIsNone(lead.brief_hours_override)
        self.assertEqual(wing.brief_hours_override, Decimal('0.5'))
        self.assertEqual((lead.debrief_hours_override, wing.debrief_hours_override), (Decimal('0'), Decimal('0')))
        self.assertEqual((lead.arrival_airport, wing.arrival_airport), ('', ''))
        self.assertEqual((lead.departure_airport, wing.departure_airport), ('RJOI', 'RJOI'))

    def test_unchanged_autosave_fields_do_not_overwrite_unedited_group_fields(self):
        lead, wing = self.group()
        wing.brief_hours_override = Decimal('1.5')
        wing.debrief_hours_override = Decimal('0.8')
        wing.save()
        response = self.post(lead, {
            'pilot_id': lead.pilot_id, 'code_id': lead.code_id,
            'brief_hours': '0.5', 'debrief_hours': '0.2',
            'departure_airport': 'RJFF', 'arrival_airport': 'RODN',
        })
        self.assertEqual(response.status_code, 200)
        wing.refresh_from_db()
        self.assertEqual(wing.brief_hours_override, Decimal('1.5'))
        self.assertEqual(wing.debrief_hours_override, Decimal('0.8'))
        self.assertEqual(wing.departure_airport, 'RJFF')

    def test_weather_endpoint_updates_the_whole_group_and_preserves_an_omitted_airport(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug), unit_scope(slug):
                lead, wing = self.group()
                for values in ({'departure_airport': 'RJFN'}, {'arrival_airport': 'RJFF'}, {'departure_airport': ''}):
                    response = self.post(wing, values, namespace, 'schedule-weather')
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(len(response.json()['items']), 2)
                    lead.refresh_from_db()
                    wing.refresh_from_db()
                    self.assertEqual(lead.departure_airport, wing.departure_airport)
                    self.assertEqual(lead.arrival_airport, wing.arrival_airport)
                self.assertEqual(lead.arrival_airport, 'RJFF')

    def test_other_groups_units_and_nonflight_nodes_are_untouched(self):
        lead, wing = self.group()
        others = [ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=lane, start_time=time(8), end_time=time(9),
            title=title, group_key='same-group-key', **extra,
        ) for lane, title, extra in (
            (ScheduleAssignment.MAINTENANCE, 'Attached MX', {'code': ScheduleCode.objects.create(code='MX', code_type=ScheduleCode.MX)}),
            (ScheduleAssignment.FLIGHTS, 'In-lane MX', {'code': ScheduleCode.objects.get(code='MX')}),
            (ScheduleAssignment.SIMULATOR, 'Simulator', {}),
            (ScheduleAssignment.FLIGHTS, 'Agency', {'external_agency': ExternalAgency.objects.create(name='Agency')}),
            (ScheduleAssignment.FLIGHTS, 'Notes', {'notes': 'Keep notes'}),
        )]
        others.append(ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS, start_time=time(8), end_time=time(9),
            group_key='different-group',
        ))
        with unit_scope('vmfa-121'):
            others.extend(self.group())
        before = self.snapshot([node.pk for node in others])
        response = self.post(wing, {'brief_hours': '1.1', 'debrief_hours': '0.6', 'departure_airport': 'RJFN'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual({item['id'] for item in response.json()['items']}, {lead.pk, wing.pk})
        self.assertEqual(self.snapshot([node.pk for node in others]), before)

    def test_ungrouped_flights_and_grouped_simulators_keep_independent_values(self):
        lead, wing = self.group()
        response = self.client.post(reverse('events:schedule-ungroup-selected'), {'assignment_ids': str(lead.pk)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.post(lead, {'brief_hours': '1.2'}).status_code, 200)
        wing.refresh_from_db()
        self.assertIsNone(wing.brief_hours_override)
        ScheduleAssignment.objects.filter(pk__in=[lead.pk, wing.pk]).update(lane=ScheduleAssignment.SIMULATOR, group_key='sim-group')
        self.assertEqual(self.post(lead, {'brief_hours': '1.5'}).status_code, 200)
        wing.refresh_from_db()
        self.assertIsNone(wing.brief_hours_override)

    def test_validation_and_lead_errors_leave_every_flight_unchanged(self):
        nodes = self.group()
        before = self.snapshot([node.pk for node in nodes])
        for endpoint, values in (
            ('schedule-apply-node', {'brief_hours': '-1', 'departure_airport': 'RJFF'}),
            ('schedule-apply-node', {'brief_hours': '1.2', 'debrief_hours': 'bad'}),
            ('schedule-apply-node', {'brief_hours': '1.2', 'arrival_airport': 'invalid!'}),
            ('schedule-weather', {'departure_airport': 'RJFN', 'arrival_airport': 'invalid!'}),
        ):
            self.assertEqual(self.post(nodes[0], values, endpoint=endpoint).status_code, 400)
            self.assertEqual(self.snapshot([node.pk for node in nodes]), before)
        nodes[0].pilot.qualification = None
        nodes[0].pilot.save()
        self.assertEqual(self.post(nodes[0], {'brief_hours': '1.2'}).status_code, 400)
        self.assertEqual(self.snapshot([node.pk for node in nodes]), before)

    def test_only_authorized_unit_admins_can_edit_the_group(self):
        nodes = self.group()
        before = self.snapshot([node.pk for node in nodes])
        user = get_user_model().objects.create_user(username='group-flight-viewer')
        self.client.force_login(user)
        for endpoint in ('schedule-apply-node', 'schedule-weather'):
            self.assertEqual(self.post(nodes[0], {'departure_airport': 'RJFN'}, endpoint=endpoint).status_code, 403)
        UnitAdminAccess.objects.create(user=user, unit='vmfa-121', status=UnitAdminAccess.APPROVED)
        self.assertEqual(self.post(nodes[0], {'departure_airport': 'RJFN'}).status_code, 403)
        self.assertEqual(self.post(nodes[0], {'departure_airport': 'RJFN'}, namespace='vmfa-121').status_code, 404)
        self.assertEqual(self.snapshot([node.pk for node in nodes]), before)

    def test_failed_group_save_is_atomic(self):
        nodes = self.group()
        before = self.snapshot([node.pk for node in nodes])
        original_save = ScheduleAssignment.save
        calls = 0

        def fail_second(instance, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise IntegrityError('Simulated failure')
            return original_save(instance, *args, **kwargs)

        with patch.object(ScheduleAssignment, 'save', fail_second):
            with self.assertRaises(IntegrityError):
                self.post(nodes[0], {'brief_hours': '1.5'})
        self.assertEqual(self.snapshot([node.pk for node in nodes]), before)
