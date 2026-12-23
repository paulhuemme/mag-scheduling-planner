import importlib
from datetime import date, time, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase
from django.urls import reverse

from .models import Pilot, ScheduleAssignment, ScheduleCode
from .units import unit_scope
from .views import ensure_next_day_sniv


class AutomaticSnivTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='auto-sniv-admin')
        self.client.force_login(self.admin)
        self.day = date(2026, 10, 17)

    def test_duty_assignment_creates_next_day_sniv_until_1630_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    pilot = Pilot.objects.create(name='Duty Pilot')
                    duty_code = ScheduleCode.objects.create(code='SDO', label='SDO', code_type=ScheduleCode.DUTY)
                    sniv_code = ScheduleCode.objects.create(
                        code='REST', label='Post Duty', code_type=ScheduleCode.SNIV, default_duration_minutes=30,
                    )
                    duty = ScheduleAssignment.objects.create(
                        schedule_date=self.day, lane=ScheduleAssignment.PLANNED_FLOW,
                        start_time=time(8), end_time=time(16), code=duty_code, title='SDO',
                    )
                url = reverse(f'{namespace}:schedule-planned-flow')
                for _ in range(2):
                    self.assertEqual(self.client.post(url, {'assignment_id': duty.pk, 'pilot_id': pilot.pk}).status_code, 200)
                with unit_scope(slug):
                    sniv = ScheduleAssignment.objects.get(schedule_date=self.day + timedelta(days=1), pilot=pilot)
                    self.assertEqual((sniv.start_time, sniv.end_time), (time(8), time(16, 30)))
                    self.assertEqual(sniv.code_id, sniv_code.pk)
                    self.assertEqual(sniv.notes, 'Auto SNIV after duty.')
                    self.assertEqual(sniv.created_by_id, self.admin.pk)
                sniv_code.refresh_from_db()
                self.assertEqual(sniv_code.default_duration_minutes, 30)

    def test_automatic_sniv_without_a_preset_also_ends_at_1630(self):
        pilot = Pilot.objects.create(name='Duty Pilot')
        duty = ScheduleAssignment.objects.create(
            schedule_date=self.day, start_time=time(8), end_time=time(16), title='Duty',
        )
        sniv = ensure_next_day_sniv(duty, pilot, self.admin)
        self.assertEqual((sniv.start_time, sniv.end_time), (time(8), time(16, 30)))
        self.assertIsNone(sniv.code_id)
        self.assertEqual(sniv.title, 'SNIV')

    def test_existing_manual_sniv_is_not_overwritten_or_duplicated(self):
        pilot = Pilot.objects.create(name='Duty Pilot')
        duty = ScheduleAssignment.objects.create(
            schedule_date=self.day, start_time=time(8), end_time=time(16), title='Duty',
        )
        sniv = ScheduleAssignment.objects.create(
            schedule_date=self.day + timedelta(days=1), lane=ScheduleAssignment.PLANNED_FLOW,
            pilot=pilot, title='SNIV', start_time=time(10), end_time=time(12), notes='Appointment',
        )
        self.assertIsNone(ensure_next_day_sniv(duty, pilot, self.admin))
        sniv.refresh_from_db()
        self.assertEqual((sniv.start_time, sniv.end_time, sniv.notes), (time(10), time(12), 'Appointment'))
        self.assertEqual(ScheduleAssignment.objects.count(), 2)

    def test_migration_only_extends_unmodified_current_and_future_auto_snivs(self):
        changed = []
        preserved = []
        for slug in ('vmfa-242', 'vmfa-121'):
            with unit_scope(slug):
                code = ScheduleCode.objects.create(code='REST', label='Rest', code_type=ScheduleCode.SNIV,
                                                   default_duration_minutes=90)
                defaults = dict(schedule_date=self.day, lane=ScheduleAssignment.PLANNED_FLOW,
                                title='SNIV', notes='Auto SNIV after duty.', start_time=time(8), end_time=time(9))
                changed.append(ScheduleAssignment.objects.create(**defaults))
                changed.append(ScheduleAssignment.objects.create(**{
                    **defaults, 'schedule_date': self.day + timedelta(days=1), 'title': 'REST',
                    'code': code, 'end_time': time(9, 30),
                }))
                for overrides in (
                    {'schedule_date': self.day - timedelta(days=1)},
                    {'notes': 'User notes'}, {'start_time': time(7)}, {'end_time': time(12)},
                    {'title': 'Other node'}, {'lane': ScheduleAssignment.FLIGHTS},
                ):
                    node = ScheduleAssignment.objects.create(**{**defaults, **overrides})
                    preserved.append((node, node.end_time))
        with unit_scope('mals-12'):
            node = ScheduleAssignment.objects.create(**defaults)
            preserved.append((node, node.end_time))
        historical_apps = MigrationExecutor(connection).loader.project_state().apps
        migration = importlib.import_module('events.migrations.0047_auto_sniv_until_1630')
        with patch.object(migration.timezone, 'localdate', return_value=self.day), unit_scope('vmfa-121'):
            migration.extend_automatic_snivs(historical_apps, SimpleNamespace(connection=connection))
            migration.extend_automatic_snivs(historical_apps, SimpleNamespace(connection=connection))
        for node in changed:
            node.refresh_from_db()
            self.assertEqual(node.end_time, time(16, 30))
        for node, original_end in preserved:
            node.refresh_from_db()
            self.assertEqual(node.end_time, original_end)
