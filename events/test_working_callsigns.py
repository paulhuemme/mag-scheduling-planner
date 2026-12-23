from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell
from .units import unit_scope
from .views import build_working_flight_rows, working_callsign_for_event


class WorkingCallsignTests(TestCase):
    day = date(2026, 10, 17)
    units = (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121'))

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='working-callsigns-admin'))

    def flights(self):
        codes = [ScheduleCode.objects.create(code=code, code_type=ScheduleCode.EVENT) for code in ('2201', '2203', '3101')]
        rows = []
        for index in range(3):
            rows.append(ScheduleAssignment.objects.create(
                schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS,
                start_time=time(9 if index < 2 else 11), end_time=time(10 if index < 2 else 12),
                code=codes[0], group_key='first-event' if index < 2 else '', group_order=index,
            ))
        rows[0].additional_codes.add(codes[2], codes[1])
        return rows

    def cells(self, response):
        return {row['key']: {cell['field']: cell for cell in row['cells']}
                for row in response.context['working_sections'][0]['rows']}

    def test_event_callsigns_and_sorted_flight_codes_render_in_separate_columns_in_both_units(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                flights = self.flights()
                before = list(ScheduleAssignment.objects.filter(pk__in=[flight.pk for flight in flights]).values())
                response = self.client.get(reverse(f'{namespace}:working-flight-schedule'), {'week': self.day.isoformat()})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, '<th>C/S</th>', html=True)
                self.assertContains(response, '<th>T&amp;R</th>', html=True)
                cells = self.cells(response)
                self.assertEqual(len(cells), 3)
                for flight, event, callsign in zip(flights, ('1-1', '1-2', '2-1'), ('Profane 11', 'Profane 12', 'Profane 21')):
                    row = cells[f'flight-{flight.pk}']
                    self.assertEqual(row['event']['value'], event)
                    self.assertEqual(row['callsign']['value'], callsign)
                    self.assertEqual(row['tr']['value'], '2201, 2203, 3101' if flight == flights[0] else '2201')
                self.assertEqual(list(ScheduleAssignment.objects.filter(pk__in=[flight.pk for flight in flights]).values()), before)

    def test_codes_follow_each_flight_without_becoming_callsigns(self):
        flights = self.flights()
        flights[0].notes = 'LEAD_REHACK_CODE:6117'
        flights[0].save()
        rows = build_working_flight_rows(list(reversed(flights)), self.day)
        self.assertEqual(rows[0]['values']['tr'], '2201, 2203, 3101, 6117')
        self.assertEqual(rows[0]['values']['callsign'], 'Profane 11')
        self.assertEqual(rows[1]['values']['tr'], '2201')
        self.assertEqual(rows[1]['values']['callsign'], 'Profane 12')

    def test_flights_without_codes_have_blank_tr_and_still_get_callsigns(self):
        flight = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS, start_time=time(9), end_time=time(10),
            title='Uncoded Flight',
        )
        row = build_working_flight_rows([flight], self.day)[0]['values']
        self.assertEqual(row['tr'], '')
        self.assertEqual(row['callsign'], 'Profane 11')

    def test_nonflight_nodes_do_not_change_event_numbering(self):
        flights = self.flights()
        note = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS,
            start_time=time(8), end_time=time(9), title='Notes', notes='Quiet hours',
        )
        simulator = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.SIMULATOR, start_time=time(8), end_time=time(9),
        )
        rows = build_working_flight_rows([note, simulator, *flights], self.day)
        self.assertEqual([row['values']['callsign'] for row in rows], ['Profane 11', 'Profane 12', 'Profane 21'])

    def test_event_edits_update_generated_callsign_immediately_and_after_reload(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                flight = self.flights()[0]
                values = {
                    'date': self.day.isoformat(), 'section': 'flights', 'row_key': f'flight-{flight.pk}',
                    'field': 'event', 'original_value': '1-1', 'value': '3-2',
                }
                url = reverse(f'{namespace}:working-flight-schedule-cell-update')
                response = self.client.post(url, values)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['related_cells']['callsign'], {
                    'value': 'Profane 32', 'original_value': 'Profane 32', 'edited': False,
                })
                page = self.client.get(reverse(f'{namespace}:working-flight-schedule'), {'week': self.day.isoformat()})
                row = self.cells(page)[f'flight-{flight.pk}']
                self.assertEqual(row['event']['value'], '3-2')
                self.assertEqual(row['callsign']['value'], 'Profane 32')
                self.assertEqual(row['tr']['value'], '2201, 2203, 3101')
                reset = self.client.post(url, {**values, 'value': '1-1'})
                self.assertEqual(reset.json()['related_cells']['callsign']['value'], 'Profane 11')

    def test_existing_explicit_working_edits_are_preserved(self):
        flight = self.flights()[0]
        key = f'flight-{flight.pk}'
        for field, value in (('callsign', 'Custom 41'), ('notes', 'Actual flight notes'), ('completed', 'yes')):
            WorkingFlightScheduleCell.objects.create(
                schedule_date=self.day, section='flights', row_key=key, field_name=field, value=value,
            )
        response = self.client.post(reverse('events:working-flight-schedule-cell-update'), {
            'date': self.day.isoformat(), 'section': 'flights', 'row_key': key,
            'field': 'event', 'original_value': '1-1', 'value': '4-1',
        })
        self.assertEqual(response.json()['related_cells']['callsign']['value'], 'Custom 41')
        response = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        row = self.cells(response)[key]
        self.assertEqual(row['callsign']['value'], 'Custom 41')
        self.assertEqual(row['notes']['value'], 'Actual flight notes')
        self.assertEqual(row['completed']['value'], 'yes')

    def test_call_numbers_are_derived_from_the_entire_event_label(self):
        for event, expected in (('1-1', 'Profane 11'), ('1-2', 'Profane 12'), ('2-1', 'Profane 21'),
                                ('10-2', 'Profane 102'), ('', ''), ('Alert', '')):
            self.assertEqual(working_callsign_for_event(event), expected)

    def test_viewers_can_see_codes_and_callsigns_but_cannot_edit_them(self):
        self.flights()
        self.client.force_login(get_user_model().objects.create_user(username='working-callsigns-viewer'))
        response = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        self.assertContains(response, 'Profane 11')
        self.assertContains(response, '2201, 2203, 3101')
        self.assertNotContains(response, 'contenteditable="true"')
        response = self.client.post(reverse('events:working-flight-schedule-cell-update'), {
            'date': self.day.isoformat(), 'section': 'flights', 'row_key': 'flight-1', 'field': 'tr', 'value': '2203',
        })
        self.assertEqual(response.status_code, 403)
