from datetime import date, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Pilot, ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell
from .units import unit_scope


class GroupedFlightNoteTests(TestCase):
    day = date(2026, 12, 19)

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='flight-note-admin')
        self.client.force_login(self.admin)
        for name, value in (('get_tafs', ({}, '')), ('build_current_sun_events', []), ('build_current_flight_weather_rows', [])):
            self.enterContext(patch('events.views.' + name, return_value=value))

    def flight(self, **extra):
        return ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(10), end_time=time(11, 30), **extra)

    def note(self, text='Quiet hours', **extra):
        return ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(8), end_time=time(9),
            title='Notes', notes='[NOTE_NODE]\n' + text, display_height_rows=3, **extra)

    def group(self, nodes, namespace='events'):
        return self.client.post(reverse(f'{namespace}:schedule-group-selected'), {'assignment_ids': ','.join(str(node.pk) for node in nodes)})

    def page(self, namespace='events'):
        return self.client.get(reverse(f'{namespace}:working-flight-schedule'), {'week': self.day.isoformat()})

    def cells(self, response):
        return {row['key']: {cell['field']: cell for cell in row['cells']} for row in response.context['working_sections'][0]['rows']}

    def test_flight_and_note_group_without_changing_size_timing_or_pilot_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                flight = self.flight(pilot=Pilot.objects.create(name='Robo'))
                note = self.note()
                originals = {node.pk: ScheduleAssignment.objects.filter(pk=node.pk).values().get() for node in (flight, note)}
                response = self.group([flight, note], namespace)
                self.assertEqual(response.status_code, 200, response.content)
                flight.refresh_from_db()
                note.refresh_from_db()
                self.assertTrue(flight.group_key)
                self.assertEqual(flight.group_key, note.group_key)
                for node in (flight, note):
                    for field in originals[node.pk].keys() - {'group_key', 'group_label', 'group_display', 'group_order', 'updated_at'}:
                        self.assertEqual(getattr(node, field), originals[node.pk][field])
                page = self.page(namespace)
                self.assertEqual(page.context['working_footer']['grouped_flight_notes'], '1. Quiet hours')
                cells = self.cells(page)[f'flight-{flight.pk}']
                self.assertEqual(cells['note_references']['value'], '1')
                self.assertTrue(cells['note_references']['read_only'])
                columns = [column['key'] for column in page.context['working_sections'][0]['columns']]
                self.assertEqual(columns[columns.index('tac') + 1:columns.index('tac') + 3], ['note_references', 'scl'])

    def test_group_includes_existing_flight_airspace_members_and_notes_do_not_count_as_aircraft(self):
        lead, wing = self.flight(group_key='section'), self.flight(group_key='section', group_order=1)
        area_code = ScheduleCode.objects.create(code='AREA', code_type='airspace')
        area = ScheduleAssignment.objects.create(schedule_date=self.day, lane='airspace', start_time=time(9), end_time=time(12), code=area_code, group_key='section')
        notes = [self.note(f'Note {number}') for number in range(5)]
        response = self.group([wing, *notes])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual({item['id'] for item in response.json()['items']}, {lead.pk, wing.pk, area.pk, *(note.pk for note in notes)})
        page = self.page()
        cells = self.cells(page)
        for flight in (lead, wing):
            self.assertEqual(cells[f'flight-{flight.pk}']['note_references']['value'], '1, 2, 3, 4, 5')
        self.assertEqual(len(cells), 2)

    def test_numbering_is_per_day_and_deduplicated_and_note_edits_appear_without_overwriting_manual_notes(self):
        first, second, unrelated = self.flight(), self.flight(), self.flight()
        late = self.note('Later note')
        late.start_time, late.end_time = time(12), time(13)
        late.save()
        early = self.note('First note\nSecond line')
        self.assertEqual(self.group([first, late]).status_code, 200)
        self.assertEqual(self.group([second, early]).status_code, 200)
        self.note('Unlinked note')
        WorkingFlightScheduleCell.objects.create(schedule_date=self.day, section='performance', row_key='daily', field_name='flight_notes', value='Manual daily note')
        WorkingFlightScheduleCell.objects.create(schedule_date=self.day, section='flights', row_key=f'flight-{first.pk}', field_name='notes', value='Manual flight remark')
        page = self.page()
        self.assertEqual(page.context['working_footer']['grouped_flight_notes'], '1. First note\nSecond line\n2. Later note')
        cells = self.cells(page)
        self.assertEqual(cells[f'flight-{first.pk}']['note_references']['value'], '2')
        self.assertEqual(cells[f'flight-{second.pk}']['note_references']['value'], '1')
        self.assertEqual(cells[f'flight-{unrelated.pk}']['note_references']['value'], '')
        self.assertEqual(cells[f'flight-{first.pk}']['notes']['value'], 'Manual flight remark')
        self.assertContains(page, 'Manual daily note')
        response = self.client.post(reverse('events:schedule-apply-node'), {'assignment_id': late.pk, 'notes': 'Updated note'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('2. Updated note', self.page().context['working_footer']['grouped_flight_notes'])
        self.assertEqual(self.client.post(reverse('events:working-flight-schedule-cell-update'), {
            'date': self.day.isoformat(), 'section': 'flights', 'row_key': f'flight-{first.pk}', 'field': 'note_references', 'value': '99',
        }).status_code, 400)

    def test_moving_and_resizing_linked_flights_preserves_note_duration_height_and_offset(self):
        first, wing, note = self.flight(), self.flight(), self.note()
        self.assertEqual(self.group([first, wing, note]).status_code, 200)
        response = self.client.post(reverse('events:schedule-drop'), {
            'assignment_id': first.pk, 'date': '2026-12-20', 'time': '11:00', 'lane': 'flights', 'vertical_row': '1',
        })
        self.assertEqual(response.status_code, 200)
        note.refresh_from_db()
        self.assertEqual((note.schedule_date, note.start_time, note.end_time, note.display_height_rows), (self.day + timedelta(days=1), time(9), time(10), 3))
        response = self.client.post(reverse('events:schedule-resize'), {'assignment_id': first.pk, 'end_time': '13:00'})
        self.assertEqual(response.status_code, 200)
        for node in (first, wing):
            node.refresh_from_db()
            self.assertEqual(node.end_time, time(13))
        note.refresh_from_db()
        self.assertEqual(note.end_time, time(10))
        self.assertEqual(self.client.post(reverse('events:schedule-resize'), {'assignment_id': note.pk, 'end_time': '10:30', 'display_height_rows': '4'}).status_code, 200)
        first.refresh_from_db()
        self.assertEqual(first.end_time, time(13))

    def test_copy_paste_keeps_linked_note_and_ungrouping_from_note_removes_working_references(self):
        flight, note = self.flight(), self.note()
        self.group([flight, note])
        copied = self.client.post(reverse('events:schedule-copy-flights'), {'assignment_ids': flight.pk}).json()
        self.assertEqual(copied['count'], 1)
        response = self.client.post(reverse('events:schedule-paste-flights'), {'token': copied['token'], 'date': '2026-12-20', 'time': '11:00'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()['items']), 2)
        clone = ScheduleAssignment.objects.get(pk=next(item['id'] for item in response.json()['items'] if item['is_note']))
        self.assertEqual((clone.start_time, clone.end_time, clone.display_height_rows, clone.notes), (time(9), time(10), 3, note.notes))
        response = self.client.post(reverse('events:schedule-ungroup-selected'), {'assignment_ids': note.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.page().context['working_footer']['grouped_flight_notes'], '')
        self.assertEqual(self.cells(self.page())[f'flight-{flight.pk}']['note_references']['value'], '')

    def test_other_lanes_dates_units_and_viewers_cannot_group_notes_with_flights(self):
        flight, note = self.flight(), self.note()
        with unit_scope('vmfa-121'):
            foreign = self.note()
        self.assertEqual(self.group([flight, foreign]).status_code, 400)
        self.assertEqual(self.group([note, self.note()]).status_code, 400)
        note.schedule_date += timedelta(days=1)
        note.save()
        self.assertEqual(self.group([flight, note]).status_code, 400)
        note.schedule_date, note.lane = self.day, 'simulator'
        note.save()
        self.assertEqual(self.group([flight, note]).status_code, 400)
        note.lane = 'flights'
        note.save()
        self.client.force_login(get_user_model().objects.create_user(username='note-group-viewer'))
        self.assertEqual(self.group([flight, note]).status_code, 403)
