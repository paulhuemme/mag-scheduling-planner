import io
import zipfile
from datetime import date, time
from xml.etree import ElementTree as ET

from django.test import TestCase

from .models import DefaultMeeting, Pilot, SCLConfiguration, ScheduleAssignment, ScheduleCode, SimulatorSpins, WorkingFlightScheduleCell
from .schedule_docx import (ENVIRONMENTAL_HEADERS, ENVIRONMENTAL_WIDTHS, SIMULATOR_HEADERS, SIMULATOR_WIDTHS, TABLE_WIDTH,
    build_daily_schedule_docx, build_environmental_rows, build_flight_notes, build_flight_rows, build_meeting_rows, build_ordnance_notes, build_simulator_rows)
from .units import unit_scope

NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}


class WordSimulatorTests(TestCase):
    day = date(2026, 12, 19)

    def simulator(self, start=time(8), end=time(9, 30), **extra):
        return ScheduleAssignment.objects.create(schedule_date=self.day, lane='simulator', start_time=start, end_time=end, **extra)

    def document(self, assignments, meetings=()):
        with zipfile.ZipFile(io.BytesIO(build_daily_schedule_docx(self.day, assignments, meetings))) as package:
            return ET.fromstring(package.read('word/document.xml'))

    def test_simulators_number_each_node_like_flights_and_export_all_fields_in_both_units(self):
        for unit in ('vmfa-242', 'vmfa-121'):
            with self.subTest(unit=unit), unit_scope(unit):
                code = ScheduleCode.objects.create(code='2101', code_type='simulator', device='FMS', stage='FAM',
                    event='Other mission', tmr='A', brief_hours=1, notes='Code notes')
                spins = SimulatorSpins.objects.create(title='Instrument SPINS')
                trainee, operator = Pilot.objects.create(name='Robo'), Pilot.objects.create(name='Gump')
                first = self.simulator(code=code, pilot=trainee, group_key='pair', simulator_spins=spins,
                    simulator_console_operator=operator, notes='Individual note')
                second = self.simulator(code=code, group_key='pair', group_order=1)
                same_time = self.simulator(code=code)
                staggered = self.simulator(start=time(10), end=time(11), code=code)
                rows = build_simulator_rows([staggered, same_time, second, first], self.day)
                self.assertEqual([row[0] for row in rows], ['1-1', '1-2', '2-1', '3-1'])
                self.assertEqual(rows[0], ['1-1', 'FMS', '0700', '0800/0930', 'Robo', '2101', 'A', 'FAM', '1/1.5', 'Instrument SPINS', 'Gump', 'Individual note'])
                self.assertEqual(rows[1][10:], ['CIP', 'Code notes'])
                self.assertEqual(rows[-1][8], '1/1.0')
                self.assertEqual(len(SIMULATOR_HEADERS), 12)
                self.assertEqual(sum(SIMULATOR_WIDTHS), TABLE_WIDTH)

    def test_simulator_overnight_duration_brief_override_and_non_simulator_nodes(self):
        code = ScheduleCode.objects.create(code='2101', code_type='simulator', event='SIM-FAM')
        sim = self.simulator(start=time(23), end=time(0, 15), code=code, brief_hours_override=.5)
        note = self.simulator(title='Notes', notes='[NOTE_NODE]\nDo not export as a simulator')
        mx = self.simulator(code=ScheduleCode.objects.create(code='MX', code_type='mx'))
        rows = build_simulator_rows([sim, note, mx], self.day)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0][2], rows[0][3], rows[0][7], rows[0][8]), ('2230', '2300/0015', 'SIM-FAM', '1/1.3'))

    def test_notes_columns_are_left_center_right_with_native_numbered_paragraphs(self):
        flight = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(10), end_time=time(11),
            group_key='flight', notes='Flight remark')
        note = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(8), end_time=time(9),
            group_key='flight', title='Notes', notes='[NOTE_NODE]\nQuiet hours\nSecond line')
        area = ScheduleAssignment.objects.create(schedule_date=self.day, lane='airspace', start_time=time(9), end_time=time(11),
            group_key='flight', code=ScheduleCode.objects.create(code='ITRA-S', code_type='airspace'))
        flight.scl_configuration = SCLConfiguration.objects.create(code='P/Q', description='Not shown in ordnance notes')
        flight.save()
        flight.additional_scl_configurations.add(SCLConfiguration.objects.create(code='Q/R', description='Also not shown'))
        WorkingFlightScheduleCell.objects.create(schedule_date=self.day, section='performance', row_key='daily', field_name='flight_notes', value='Daily flight note')
        assignments = [flight, note, area]
        notes, references = build_flight_notes(assignments, self.day)
        self.assertEqual(notes, ['1. Quiet hours\nSecond line', '2. Flight remark', '3. Daily flight note'])
        self.assertEqual(references[flight.pk], [1, 2])
        self.assertEqual(build_flight_rows(assignments, self.day)[0][13], '1, 2')
        self.assertEqual(build_ordnance_notes(assignments), ['1. P', '2. Q', '3. R'])
        root = self.document(assignments)
        notes_table = root.findall('w:body/w:tbl', NS)[2]
        cells = notes_table.findall('w:tr/w:tc', NS)
        self.assertEqual([''.join(cell.find('w:p', NS).itertext()) for cell in cells], ['FLIGHT NOTES', 'ORDNANCE NOTES', 'RANGE NOTES'])
        self.assertIn('Quiet hours', ''.join(cells[0].itertext()))
        self.assertIn('1. P', ''.join(cells[1].itertext()))
        self.assertNotIn('Not shown', ''.join(cells[1].itertext()))
        self.assertIn('1. ITRA-S: 0900-1100', ''.join(cells[2].itertext()))

    def test_environmental_data_lists_unique_departure_arrival_icaos_with_other_cells_blank(self):
        flight = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(10), end_time=time(11),
            departure_airport='RJOI', arrival_airport='RJFN')
        other = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', start_time=time(12), end_time=time(13),
            departure_airport='RJFN', arrival_airport='RJOI')
        self.assertEqual(build_environmental_rows([flight, other]), [['RJOI', *[''] * 9], ['RJFN', *[''] * 9]])
        self.assertEqual(sum(ENVIRONMENTAL_WIDTHS), TABLE_WIDTH)
        table = self.document([flight, other]).findall('w:body/w:tbl', NS)[-1]
        rows = [[''.join(cell.itertext()) for cell in row.findall('w:tc', NS)] for row in table.findall('w:tr', NS)]
        self.assertEqual(rows[0], ENVIRONMENTAL_HEADERS)
        self.assertEqual(rows[1:], [['RJOI', *[''] * 9], ['RJFN', *[''] * 9]])
        self.assertEqual(build_environmental_rows([]), [[''] * 10])

    def test_legacy_meeting_override_fills_personnel_and_poc_from_its_meeting(self):
        meeting = DefaultMeeting.objects.create(title='Ops', start_time=time(8), end_time=time(9), attendees='Robo, Gump, Decaf', poc='Capt Ops')
        override = ScheduleAssignment.objects.create(schedule_date=self.day, lane='meeting', start_time=time(8), end_time=time(9), title='Ops today',
            notes=f'recurring_meeting_override:{meeting.pk}\nMeeting details')
        self.assertEqual(build_meeting_rows([override], [], self.day)[0][3:], ['Robo, Gump, Decaf', 'Capt Ops'])
        override.meeting_attendees, override.meeting_poc = 'Sicario', 'New POC'
        self.assertEqual(build_meeting_rows([override], [], self.day)[0][3:], ['Sicario', 'New POC'])
