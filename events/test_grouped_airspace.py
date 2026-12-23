from datetime import date, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Pilot, PilotQualification, ScheduleAssignment, ScheduleCode
from .units import unit_scope


class GroupedAirspaceTests(TestCase):
    day = date(2026, 12, 18)

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='grouped-airspace-admin')
        self.client.force_login(self.admin)
        for name, result in (('get_tafs', ({}, '')), ('build_current_sun_events', []), ('build_current_flight_weather_rows', [])):
            self.enterContext(patch('events.views.' + name, return_value=result))

    def flight(self, name='Robo', group='', order=0):
        pilot = Pilot.objects.create(name=name, qualification=PilotQualification.objects.get(key=Pilot.DIVISION_LEAD) if order == 0 else None)
        code = ScheduleCode.objects.create(code='3101', code_type='event', brief_hours=1, debrief_hours=0.5)
        return ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', code=code, pilot=pilot,
            start_time=time(8), end_time=time(10), group_key=group, group_order=order)

    def airspace(self):
        code = ScheduleCode.objects.create(code='W-174', code_type='airspace')
        return ScheduleAssignment.objects.create(schedule_date=self.day, lane='airspace', code=code,
            start_time=time(7), end_time=time(12), notes='Reservation notes', airspace_status='approved')

    def group(self, nodes, namespace='events'):
        return self.client.post(reverse(f'{namespace}:schedule-group-selected'), {'assignment_ids': ','.join(str(node.pk) for node in nodes)})

    def test_single_flight_and_airspace_group_in_both_units_without_changing_times_or_rows(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                flight, airspace = self.flight(), self.airspace()
                originals = {node.pk: ScheduleAssignment.objects.filter(pk=node.pk).values().get() for node in (flight, airspace)}
                response = self.group([airspace, flight], namespace)
                self.assertEqual(response.status_code, 200)
                self.assertEqual({item['id'] for item in response.json()['items']}, {flight.pk, airspace.pk})
                flight.refresh_from_db()
                airspace.refresh_from_db()
                self.assertTrue(flight.group_key)
                self.assertEqual(flight.group_key, airspace.group_key)
                for node in (flight, airspace):
                    for field in originals[node.pk].keys() - {'group_key', 'group_label', 'group_display', 'group_order', 'updated_at'}:
                        self.assertEqual(getattr(node, field), originals[node.pk][field])
                page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                self.assertNotContains(page, 'pilot-detail-flight-airspace')
                self.assertContains(page, f'data-group-key="{flight.group_key}"', count=2)

    def test_attach_to_any_member_includes_the_existing_group_and_preserves_pilot_order(self):
        lead = self.flight('Robo', 'existing', 0)
        wing = self.flight('Gump', 'existing', 1)
        third = self.flight('Sicario', 'existing', 2)
        airspace = self.airspace()
        response = self.group([wing, airspace])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['items']), 4)
        for node in (lead, wing, third, airspace):
            node.refresh_from_db()
            self.assertEqual(node.group_key, 'existing')
        self.assertEqual(list(ScheduleAssignment.objects.filter(lane='flights').order_by('group_order').values_list('pilot__name', flat=True)), ['Robo', 'Gump', 'Sicario'])
        self.assertEqual((airspace.start_time, airspace.end_time), (time(7), time(12)))

    def test_ungrouping_from_airspace_removes_the_group_in_both_rows(self):
        flight, airspace = self.flight(), self.airspace()
        self.assertEqual(self.group([flight, airspace]).status_code, 200)
        response = self.client.post(reverse('events:schedule-ungroup-selected'), {'assignment_ids': airspace.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['items']), 2)
        self.assertFalse(ScheduleAssignment.objects.exclude(group_key='').exists())
        airspace.refresh_from_db()
        self.assertEqual((airspace.lane, airspace.start_time, airspace.end_time), ('airspace', time(7), time(12)))

    def test_moving_a_linked_flight_preserves_airspace_lane_duration_and_offset(self):
        flight, airspace = self.flight(), self.airspace()
        self.assertEqual(self.group([flight, airspace]).status_code, 200)
        response = self.client.post(reverse('events:schedule-drop'), {'assignment_id': flight.pk, 'node_type': 'assignment',
            'date': self.day.isoformat(), 'time': '09:00', 'lane': 'flights', 'vertical_row': '3'})
        self.assertEqual(response.status_code, 200, response.content)
        flight.refresh_from_db()
        airspace.refresh_from_db()
        self.assertEqual((flight.lane, flight.start_time, flight.end_time), ('flights', time(9), time(11)))
        self.assertEqual((airspace.lane, airspace.start_time, airspace.end_time), ('airspace', time(8), time(13)))
        self.assertEqual(airspace.vertical_row, 1)
        self.assertEqual(self.client.post(reverse('events:schedule-drop'), {'assignment_id': flight.pk, 'node_type': 'assignment',
            'date': self.day.isoformat(), 'time': '09:00', 'lane': 'simulator'}).status_code, 400)

    def test_resizing_flights_does_not_resize_the_linked_airspace(self):
        lead, wing, airspace = self.flight(group='section'), self.flight('Gump', 'section', 1), self.airspace()
        self.assertEqual(self.group([lead, airspace]).status_code, 200)
        response = self.client.post(reverse('events:schedule-resize'), {'assignment_id': lead.pk, 'end_time': '11:00'})
        self.assertEqual(response.status_code, 200)
        for node in (lead, wing):
            node.refresh_from_db()
            self.assertEqual(node.end_time, time(11))
        airspace.refresh_from_db()
        self.assertEqual((airspace.start_time, airspace.end_time), (time(7), time(12)))

    def test_copy_paste_includes_linked_airspace_in_its_own_row(self):
        flight, airspace = self.flight(), self.airspace()
        self.assertEqual(self.group([flight, airspace]).status_code, 200)
        copied = self.client.post(reverse('events:schedule-copy-flights'), {'assignment_ids': flight.pk})
        self.assertEqual(copied.status_code, 200)
        response = self.client.post(reverse('events:schedule-paste-flights'), {'token': copied.json()['token'], 'date': '2026-12-19', 'time': '09:00'})
        self.assertEqual(response.status_code, 200)
        items = response.json()['items']
        self.assertEqual({item['lane'] for item in items}, {'flights', 'airspace'})
        self.assertEqual(len({item['group_key'] for item in items}), 1)
        clone = ScheduleAssignment.objects.get(pk=next(item['id'] for item in items if item['lane'] == 'airspace'))
        self.assertEqual((clone.start_time, clone.end_time), (time(8), time(13)))

    def test_other_dates_units_simulators_notes_and_viewers_cannot_form_mixed_groups(self):
        flight, airspace = self.flight(), self.airspace()
        with unit_scope('vmfa-121'):
            foreign = self.flight()
        self.assertEqual(self.group([flight, airspace, foreign]).status_code, 400)
        airspace.schedule_date += timedelta(days=1)
        airspace.save()
        self.assertEqual(self.group([flight, airspace]).status_code, 400)
        airspace.schedule_date = self.day
        airspace.save()
        flight.lane = 'simulator'
        flight.save()
        self.assertEqual(self.group([flight, airspace]).status_code, 400)
        flight.lane, flight.title, flight.notes = 'flights', 'Notes', '[NOTE_NODE]\nKeep this'
        flight.save()
        self.assertEqual(self.group([flight, airspace]).status_code, 400)
        self.assertFalse(ScheduleAssignment.objects.exclude(group_key='').exists())
        self.client.force_login(get_user_model().objects.create_user(username='airspace-group-viewer'))
        self.assertEqual(self.group([flight, airspace]).status_code, 403)

