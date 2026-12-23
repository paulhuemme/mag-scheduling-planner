import io
import zipfile
from datetime import date, time
from xml.etree import ElementTree as ET

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import AirspaceSubSelection, DefaultMeeting, FlightAirportLocation, MonthlyFlightFlow, Pilot, ScheduleAssignment, ScheduleCode
from .schedule_docx import FLIGHT_HEADERS, FLIGHT_WIDTHS, TABLE_WIDTH, build_daily_schedule_docx, build_flight_rows, build_meeting_rows, build_range_notes, get_meeting_override_ids
from .units import unit_scope

NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}


def word_schedule_fixture():
    day = date(2026, 12, 17)
    code = ScheduleCode.objects.create(code='2103', label='FAM', stage='FAM', tmr='A', ip='TAC1', brief_hours=1, hours=9.9)
    additional = ScheduleCode.objects.create(code='2201', label='Training')
    flights = []
    for index, name in enumerate(('Robo', 'Gump')):
        flight = ScheduleAssignment.objects.create(schedule_date=day, lane='flights', code=code,
            pilot=Pilot.objects.create(name=name), group_key='section', group_order=index,
            start_time=time(12), end_time=time(13, 30), departure_airport='RJOI', arrival_airport='RJFN', notes='Flight note')
        flight.additional_codes.add(additional)
        flights.append(flight)
    area = ScheduleCode.objects.create(code='ITRA-S', label='Training airspace', code_type='airspace')
    option = AirspaceSubSelection.objects.create(airspace=area, name='S-10-12')
    airspace = ScheduleAssignment.objects.create(schedule_date=day, lane='airspace', code=area,
        group_key='section', start_time=time(11, 15), end_time=time(12, 30))
    airspace.airspace_subselections.add(option)
    unused = ScheduleCode.objects.create(code='UNLINKED AREA', code_type='airspace')
    ScheduleAssignment.objects.create(schedule_date=day, lane='airspace', code=unused, start_time=time(14), end_time=time(16))
    duty = ScheduleCode.objects.create(code='ODO', code_type='duty')
    ScheduleAssignment.objects.create(schedule_date=day, lane='planned_flow', code=duty,
        pilot=flights[0].pilot, start_time=time(5), end_time=time(7))
    sniv = ScheduleCode.objects.create(code='SNIV', code_type='sniv')
    ScheduleAssignment.objects.create(schedule_date=day, lane='planned_flow', code=sniv,
        pilot=flights[1].pilot, start_time=time(5), end_time=time(16, 30))
    MonthlyFlightFlow.objects.create(month=day.replace(day=1), flow_date=day, title='4 pit 4 pit 4',
        start_time=time(8), duration_minutes=480, wave_plan='4 pit 4 pit 4')
    FlightAirportLocation.objects.create(icao='RJOI', name='Iwakuni airfield')
    FlightAirportLocation.objects.create(icao='RJFN', name='Training airfield')
    ScheduleAssignment.objects.create(schedule_date=day, lane='meeting', title='Operations meeting',
        start_time=time(15), end_time=time(16), meeting_attendees='Robo, Gump, Sicario, Decaf',
        meeting_poc='Capt Planner', notes='Meeting note stays out of the POC cell')
    meeting = DefaultMeeting.objects.create(title='Maintenance meeting', recurrence='daily', start_time=time(7), end_time=time(7, 30),
        attendees='Supply, Avionics, Maintenance', poc='MSgt Maint')
    return day, list(ScheduleAssignment.objects.select_related('code', 'pilot', 'secondary_pilot', 'airspace_subselection').prefetch_related('additional_codes', 'airspace_subselections')), [meeting]


class WordScheduleTests(TestCase):
    def setUp(self):
        self.day, self.assignments, self.meetings = word_schedule_fixture()

    def document(self):
        with zipfile.ZipFile(io.BytesIO(build_daily_schedule_docx(self.day, self.assignments, self.meetings))) as package:
            return ET.fromstring(package.read('word/document.xml'))

    def test_header_tables_are_side_by_side_in_requested_order_and_fit_page(self):
        root = self.document()
        outer = root.find('w:body/w:tbl', NS)
        cells = outer.findall('w:tr/w:tc', NS)
        self.assertEqual(len(cells), 5)
        headings = [''.join(cell.find('w:p', NS).itertext()) for cell in cells]
        self.assertEqual(headings, ['DUTIES AND SNIVS', '', 'AIRFIELD DATA', '', 'PLANNED FLOW'])
        self.assertIn('ODO', ''.join(cells[0].itertext()))
        self.assertIn('SNIV', ''.join(cells[0].itertext()))
        self.assertIn('Iwakuni airfield', ''.join(cells[2].itertext()))
        self.assertIn('4 pit 4 pit 4', ''.join(cells[4].itertext()))
        widths = [int(node.attrib['{' + NS['w'] + '}w']) for node in outer.findall('w:tblGrid/w:gridCol', NS)]
        self.assertEqual(sum(widths), TABLE_WIDTH)
        self.assertEqual(sum(FLIGHT_WIDTHS), TABLE_WIDTH)

    def test_flight_columns_values_and_numbered_grouped_ranges(self):
        rows = build_flight_rows(self.assignments, self.day)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], ['1-1', 'PROFN11', '1100', '1200/1330', 'RJOI / RJFN', '', 'Robo',
                                '2103, 2201', 'A', 'FAM', '1.5', '', 'TAC1', '1', '', '1'])
        self.assertEqual(rows[1][0:2], ['1-2', 'PROFN12'])
        root = self.document()
        flight_table = root.findall('w:body/w:tbl', NS)[1]
        headers = [''.join(cell.itertext()) for cell in flight_table.findall('w:tr', NS)[0].findall('w:tc', NS)]
        self.assertEqual(headers, FLIGHT_HEADERS)
        notes, references = build_range_notes(self.assignments, self.day)
        self.assertEqual(notes, ['1. ITRA-S, S-10-12: 1115-1230'])
        self.assertEqual(references, {'section': [1]})
        self.assertNotIn('UNLINKED AREA', ''.join(root.itertext()))
        paragraphs = [''.join(node.itertext()) for node in root.findall('w:body/w:p', NS)]
        self.assertNotIn('AIRSPACE', paragraphs)
        self.assertIn('RANGE NOTES', [''.join(node.itertext()) for node in root.findall('.//w:p', NS)])

    def test_multiple_airspaces_get_distinct_note_references_and_legacy_options_work(self):
        area = ScheduleCode.objects.get(code='ITRA-S')
        option = AirspaceSubSelection.objects.get(name='S-10-12')
        extra = ScheduleAssignment.objects.create(schedule_date=self.day, lane='airspace', code=area, group_key='section',
            start_time=time(14), end_time=time(15), airspace_subselection=option)
        notes, references = build_range_notes(self.assignments + [extra], self.day)
        self.assertEqual(notes[1], '2. ITRA-S, S-10-12: 1400-1500')
        self.assertEqual(references['section'], [1, 2])
        self.assertEqual(build_flight_rows(self.assignments + [extra], self.day)[0][-1], '1, 2')

    def test_meetings_export_all_entered_personnel_and_poc(self):
        rows = build_meeting_rows(self.assignments, self.meetings, self.day)
        self.assertEqual(rows[0][3:], ['Supply, Avionics, Maintenance', 'MSgt Maint'])
        self.assertEqual(rows[1][3:], ['Robo, Gump, Sicario, Decaf', 'Capt Planner'])
        header = self.document().findall('w:body/w:tbl', NS)[-2].findall('w:tr', NS)[0]
        self.assertEqual([''.join(cell.itertext()) for cell in header.findall('w:tc', NS)][-1], 'POC')
        self.assertNotIn('Meeting note stays out', ''.join(self.document().itertext()))

    def test_meeting_override_with_notes_is_not_duplicated(self):
        meeting = self.meetings[0]
        override = ScheduleAssignment.objects.create(schedule_date=self.day, lane='meeting', title='Updated meeting',
            start_time=time(7), end_time=time(8), meeting_attendees='Robo, Decaf', meeting_poc='New POC',
            notes=f'recurring_meeting_override:{meeting.pk}\nUpdated details')
        self.assertEqual(get_meeting_override_ids([override]), {meeting.pk})
        self.assignments.append(override)
        text = ''.join(self.document().itertext())
        self.assertNotIn('Maintenance meeting', text)
        self.assertIn('New POC', text)
        self.assertIn('Robo, Decaf', text)

    def test_notes_and_maintenance_are_excluded_and_brief_override_is_used(self):
        note = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', title='Notes',
            notes='[NOTE_NODE]\nQuiet hours', start_time=time(6), end_time=time(7))
        mx_code = ScheduleCode.objects.create(code='MX', code_type='mx')
        mx = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', code=mx_code, start_time=time(6), end_time=time(7))
        first = next(item for item in self.assignments if item.lane == 'flights')
        first.brief_hours_override = 0.5
        rows = build_flight_rows(self.assignments + [note, mx], self.day)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][2], '1130')

    def test_endpoint_exports_selected_units_data_and_header_identity(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='word-export-admin'))
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit):
                if unit == 'vmfa-121':
                    with unit_scope(unit):
                        word_schedule_fixture()
                response = self.client.get(reverse(f'{namespace}:daily-word'), {'week': self.day.isoformat()})
                self.assertEqual(response.status_code, 200)
                self.assertIn(unit.upper(), response['Content-Disposition'])
                with zipfile.ZipFile(io.BytesIO(response.content)) as package:
                    text = package.read('word/document.xml').decode()
                self.assertIn('PROFN11', text)
                self.assertIn('Capt Planner', text)
                self.assertIn('1. ITRA-S, S-10-12: 1115-1230', text)
