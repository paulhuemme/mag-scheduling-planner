from datetime import date, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Pilot, ScheduleAssignment, ScheduleCode
from .units import unit_scope
from .views import ensure_next_day_sniv


class SnivMovementTests(TestCase):
    day = date(2026, 12, 19)

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='sniv-movement-admin')
        self.client.force_login(self.admin)

    def move(self, node, namespace, lane='planned_flow'):
        return self.client.post(reverse(f'{namespace}:schedule-drop'), {
            'assignment_id': node.pk, 'node_type': 'assignment', 'lane': lane,
            'date': (self.day + timedelta(days=2)).isoformat(), 'time': '09:15', 'vertical_row': 2,
        })

    def test_manual_and_post_duty_snivs_move_without_a_preset_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                pilot = Pilot.objects.create(name='Duty Pilot')
                duty = ScheduleAssignment.objects.create(schedule_date=self.day, lane='planned_flow',
                    title='Duty', start_time=time(8), end_time=time(16))
                automatic = ensure_next_day_sniv(duty, pilot, self.admin)
                response = self.client.post(reverse(f'{namespace}:schedule-drop'), {
                    'node_type': 'sniv', 'lane': 'planned_flow', 'date': self.day.isoformat(), 'time': '10:00',
                })
                self.assertEqual(response.status_code, 200)
                manual = ScheduleAssignment.objects.get(pk=response.json()['assignment_id'])
                for node in (automatic, manual):
                    with self.subTest(automatic=node == automatic):
                        before = ScheduleAssignment.objects.filter(pk=node.pk).values().get()
                        response = self.move(node, namespace)
                        self.assertEqual(response.status_code, 200, response.content)
                        self.assertTrue(response.json()['item']['is_sniv'])
                        node.refresh_from_db()
                        self.assertEqual(node.schedule_date, self.day + timedelta(days=2))
                        self.assertEqual(node.start_time, time(9, 15))
                        self.assertEqual(node.end_time, time(17, 45) if node == automatic else time(10, 15))
                        self.assertEqual(node.vertical_row, 2)
                        for field in before.keys() - {'schedule_date', 'start_time', 'end_time', 'vertical_row', 'updated_at'}:
                            self.assertEqual(getattr(node, field), before[field])

    def test_saved_duty_and_sniv_types_still_move_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with unit_scope(unit):
                for kind in (ScheduleCode.DUTY, ScheduleCode.SNIV):
                    with self.subTest(unit=unit, kind=kind):
                        code = ScheduleCode.objects.create(code=kind.upper(), code_type=kind)
                        node = ScheduleAssignment.objects.create(schedule_date=self.day, lane='planned_flow',
                            code=code, start_time=time(8), end_time=time(9))
                        self.assertEqual(self.move(node, namespace).status_code, 200)

    def test_untyped_sniv_cannot_move_into_other_lanes_and_flights_cannot_enter_duties(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with unit_scope(unit):
                sniv = ScheduleAssignment.objects.create(schedule_date=self.day, lane='planned_flow',
                    title='SNIV', start_time=time(8), end_time=time(9))
                for lane in ('flights', 'simulator', 'airspace', 'maintenance', 'meeting'):
                    with self.subTest(unit=unit, lane=lane):
                        self.assertEqual(self.move(sniv, namespace, lane).status_code, 400)
                        sniv.refresh_from_db()
                        self.assertEqual((sniv.lane, sniv.schedule_date, sniv.start_time), ('planned_flow', self.day, time(8)))
                flight = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights',
                    title='Flight', start_time=time(8), end_time=time(9))
                self.assertEqual(self.move(flight, namespace).status_code, 400)
