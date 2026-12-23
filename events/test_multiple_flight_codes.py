from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import CurrencyRule, Pilot, PilotQualification, ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell
from .schedule_docx import code_label
from .units import unit_scope
from .views import build_currency_check, build_node_line, build_working_flight_rows


class MultipleFlightCodeTests(TestCase):
    units = (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121'))
    day = date(2026, 10, 17)

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='multiple-codes-admin'))
        self.enterContext(patch('events.views.build_current_sun_events', return_value=[]))
        self.enterContext(patch('events.views.build_current_flight_weather_rows', return_value=[]))

    def make_codes(self):
        return [ScheduleCode.objects.create(code=value, code_type=ScheduleCode.EVENT) for value in ('2201', '10', '2')]

    def flight(self, code=None, **extra):
        return ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS, start_time=time(9), end_time=time(10),
            code=code, **extra,
        )

    def apply(self, flight, codes, namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:schedule-apply-node'), {
            'assignment_id': flight.pk, 'code_ids': ','.join(str(code.pk) for code in codes), **extra,
        })

    def test_multiple_codes_sort_numerically_deduplicate_and_reload_in_both_units(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                codes = self.make_codes()
                flight = self.flight(codes[0], title='2201')
                response = self.apply(flight, [*codes, codes[0]], namespace)
                self.assertEqual(response.status_code, 200)
                item = response.json()['item']
                self.assertEqual(item['node_line'], '2, 10, 2201')
                self.assertEqual(item['code_ids'], [str(code.pk) for code in reversed(codes)])
                flight.refresh_from_db()
                self.assertEqual(flight.code_id, codes[2].pk)
                self.assertEqual(set(flight.additional_codes.all()), set(codes[:2]))
                self.assertEqual([code.code for code in flight.get_assigned_codes()], ['2', '10', '2201'])
                response = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                self.assertContains(response, 'data-node-line="2, 10, 2201"')
                self.assertContains(response, 'data-code-ids="' + ','.join(item['code_ids']) + '"')
                self.assertContains(response, 'data-flight-codes="')
                self.assertContains(response, 'pilot-detail-flight-codes')

    def test_remove_codes_and_clear_all_without_changing_times_or_pilot(self):
        codes = self.make_codes()
        pilot = Pilot.objects.create(name='Pilot')
        flight = self.flight(codes[0], pilot=pilot, brief_hours_override=Decimal('1.5'))
        self.assertEqual(self.apply(flight, codes).status_code, 200)
        self.assertEqual(self.apply(flight, [codes[1]]).json()['item']['node_line'], 'Pilot | 10')
        self.assertEqual(self.apply(flight, []).json()['item']['code_ids'], [])
        flight.refresh_from_db()
        self.assertIsNone(flight.code_id)
        self.assertFalse(flight.additional_codes.exists())
        self.assertEqual((flight.pilot_id, flight.start_time, flight.end_time, flight.brief_hours_override),
                         (pilot.pk, time(9), time(10), Decimal('1.5')))

    def test_inactive_selected_codes_are_preserved_but_new_inactive_codes_are_rejected(self):
        codes = self.make_codes()
        flight = self.flight(codes[0])
        codes[0].is_active = False
        codes[0].save()
        self.assertEqual(self.apply(flight, codes).status_code, 200)
        codes[1].is_active = False
        codes[1].save()
        self.assertEqual(self.apply(flight, codes).status_code, 200)
        self.assertEqual(self.apply(flight, [codes[2]]).status_code, 200)
        self.assertEqual(self.apply(flight, codes).status_code, 400)

    def test_invalid_and_cross_unit_codes_do_not_partially_save(self):
        codes = self.make_codes()
        flight = self.flight(codes[0])
        self.apply(flight, codes)
        original = ScheduleAssignment.objects.filter(pk=flight.pk).values().get()
        simulator = ScheduleCode.objects.create(code='SIM', code_type=ScheduleCode.SIMULATOR)
        with unit_scope('vmfa-121'):
            other = ScheduleCode.objects.create(code='121', code_type=ScheduleCode.EVENT)
        for value in (str(simulator.pk), str(other.pk), 'not-a-code', '99999999', ',1', '1,', '-1', '9' * 5000):
            response = self.client.post(reverse('events:schedule-apply-node'), {
                'assignment_id': flight.pk, 'code_ids': value, 'brief_hours': '2',
            })
            self.assertEqual(response.status_code, 400)
            self.assertEqual(ScheduleAssignment.objects.filter(pk=flight.pk).values().get(), original)
            self.assertEqual(set(flight.additional_codes.all()), set(codes[:2]))

    def test_multiple_codes_are_not_accepted_for_simulators_or_notes(self):
        code = self.make_codes()[0]
        simulator = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.SIMULATOR, start_time=time(9), end_time=time(10),
        )
        self.assertEqual(self.apply(simulator, [code]).status_code, 400)
        note = self.flight(title='Notes', notes='Quiet hours')
        self.assertEqual(self.apply(note, [code]).status_code, 400)

    def test_dragging_codes_adds_instead_of_replacing_and_deduplicates(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                codes = self.make_codes()
                flight = self.flight(codes[0])
                for code in [codes[1], codes[2], codes[1]]:
                    response = self.client.post(reverse(f'{namespace}:schedule-connect'), {
                        'assignment_id': flight.pk, 'node_type': 'code', 'node_id': code.pk,
                    })
                    self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['item']['node_line'], '2, 10, 2201')
                flight.refresh_from_db()
                self.assertEqual(len(flight.get_assigned_codes()), 3)

    def test_adding_a_lower_code_preserves_existing_brief_and_debrief_windows(self):
        for endpoint in ('schedule-apply-node', 'schedule-connect'):
            with self.subTest(endpoint=endpoint):
                codes = self.make_codes()
                codes[0].brief_hours, codes[0].debrief_hours = Decimal('1.5'), Decimal('0.5')
                codes[0].save()
                codes[2].brief_hours, codes[2].debrief_hours = Decimal('3'), Decimal('2')
                codes[2].save()
                flight = self.flight(codes[0])
                values = {'code_ids': f'{codes[0].pk},{codes[2].pk}'} if endpoint == 'schedule-apply-node' else {
                    'node_type': 'code', 'node_id': codes[2].pk,
                }
                response = self.client.post(reverse(f'events:{endpoint}'), {'assignment_id': flight.pk, **values})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['item']['brief_hours'], '1.5')
                self.assertEqual(response.json()['item']['debrief_hours'], '0.5')
                flight.refresh_from_db()
                self.assertEqual((flight.start_time, flight.end_time), (time(9), time(10)))

    def test_grouped_flights_keep_individual_codes_and_lead_rehack_is_sorted_once(self):
        codes = self.make_codes()
        pilot = Pilot.objects.create(name='Lead', qualification=PilotQualification.objects.get(key=Pilot.SECTION_LEAD))
        lead = self.flight(codes[0], pilot=pilot, group_key='group')
        wing = self.flight(codes[0], pilot=Pilot.objects.create(name='Wing'), group_key='group')
        response = self.apply(wing, codes)
        self.assertEqual(response.status_code, 200)
        wing.refresh_from_db()
        lead.refresh_from_db()
        self.assertEqual(build_node_line(wing), 'Wing | 2, 10, 2201')
        self.assertEqual(build_node_line(lead), 'Lead | 2201, 6117')
        self.assertFalse(lead.additional_codes.exists())
        explicit_rehack = ScheduleCode.objects.create(code='6117', code_type=ScheduleCode.EVENT)
        self.assertEqual(self.apply(lead, [codes[0], explicit_rehack]).status_code, 200)
        lead.refresh_from_db()
        self.assertEqual(build_node_line(lead), 'Lead | 2201, 6117')

    def test_failed_group_validation_leaves_code_selection_unchanged(self):
        codes = self.make_codes()
        flight = self.flight(codes[0], pilot=Pilot.objects.create(name='Pilot'), group_key='invalid-group')
        self.flight(codes[0], pilot=Pilot.objects.create(name='Wing'), group_key='invalid-group')
        self.assertEqual(self.apply(flight, codes).status_code, 400)
        flight.refresh_from_db()
        self.assertEqual(flight.code_id, codes[0].pk)
        self.assertFalse(flight.additional_codes.exists())

    def test_copy_paste_preserves_the_snapshot_of_all_codes_in_both_units(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                codes = self.make_codes()
                flight = self.flight(codes[0])
                self.apply(flight, codes, namespace)
                response = self.client.post(reverse(f'{namespace}:schedule-copy-flights'), {'assignment_ids': flight.pk})
                self.assertEqual(response.status_code, 200)
                token = response.json()['token']
                self.apply(flight, [codes[0]], namespace)
                response = self.client.post(reverse(f'{namespace}:schedule-paste-flights'), {
                    'token': token, 'date': self.day.isoformat(), 'time': '10:00',
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['items'][0]['node_line'], '2, 10, 2201')
                flight.refresh_from_db()
                self.assertEqual(len(flight.get_assigned_codes()), 1)

    def test_document_and_working_schedule_labels_include_all_codes(self):
        codes = self.make_codes()
        flight = self.flight(codes[0])
        self.apply(flight, codes)
        flight.refresh_from_db()
        self.assertEqual(code_label(flight), '2, 10, 2201')
        row = build_working_flight_rows([flight], self.day)[0]['values']
        self.assertEqual(row['tr'], '2, 10, 2201')
        self.assertEqual(row['callsign'], 'Profane 11')

    def test_currency_checks_include_additional_event_and_prior_codes(self):
        codes = self.make_codes()
        pilot = Pilot.objects.create(name='Pilot')
        flight = self.flight(codes[2], pilot=pilot)
        flight.additional_codes.add(codes[0])
        CurrencyRule.objects.create(event_code=codes[0], required_code=codes[1], lookback_days=30)
        result = build_currency_check(self.day)
        self.assertFalse(result['ok'])
        self.assertEqual(len([item for item in result['violations'] if '2201:' in item['message']]), 1)
        prior = self.flight(codes[2], pilot=pilot)
        prior.schedule_date = self.day - timedelta(days=1)
        prior.save()
        prior.additional_codes.add(codes[1])
        WorkingFlightScheduleCell.objects.create(schedule_date=prior.schedule_date, section='flights', row_key=f'flight-{prior.pk}',
                                                field_name='completed', value='yes')
        self.assertFalse(any('2201:' in item['message'] for item in build_currency_check(self.day)['violations']))

    def test_viewers_cannot_change_codes_and_legacy_single_code_requests_still_work(self):
        codes = self.make_codes()
        flight = self.flight(codes[0])
        self.apply(flight, codes)
        response = self.client.post(reverse('events:schedule-apply-node'), {'assignment_id': flight.pk, 'code_id': codes[1].pk})
        self.assertEqual(response.status_code, 200)
        flight.refresh_from_db()
        self.assertEqual([code.code for code in flight.get_assigned_codes()], ['10'])
        self.client.force_login(get_user_model().objects.create_user(username='multiple-codes-viewer'))
        self.assertEqual(self.apply(flight, codes).status_code, 403)
