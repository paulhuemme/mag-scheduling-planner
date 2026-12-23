from datetime import date, datetime, time, timedelta

from django.test import TestCase

from .models import ScheduleAssignment
from .schedule_docx import build_flight_rows
from .units import unit_scope
from .views import build_working_flight_rows, format_working_sbtp


class SbtpRoundingTests(TestCase):
    def test_requested_values_match_working_schedule_word_and_time_entries_in_both_units(self):
        for unit in ('vmfa-242', 'vmfa-121'):
            with unit_scope(unit):
                for minutes, expected in ((60, '1.0'), (65, '1.1'), (75, '1.3'), (90, '1.5')):
                    with self.subTest(unit=unit, minutes=minutes):
                        start = datetime(2026, 12, 18, 8)
                        flight = ScheduleAssignment.objects.create(schedule_date=date(2026, 12, 18), lane='flights',
                            start_time=time(8), end_time=(start + timedelta(minutes=minutes)).time())
                        self.assertEqual(build_working_flight_rows([flight], flight.schedule_date)[0]['values']['sbtp'], expected)
                        self.assertEqual(build_flight_rows([flight], flight.schedule_date)[0][10], expected)
                        self.assertEqual(format_working_sbtp(f'{minutes // 60}:{minutes % 60:02d}'), expected)
