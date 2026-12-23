from datetime import date, time

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from .models import MonthlyFlightFlow, MonthlyFlowPreset, Pilot, ScheduleAssignment, ScheduleCode
from .units import unit_scope
from .views import build_monthly_flow_assignment_marker, sync_monthly_flow_flight_assignments


class MonthlyWeeklyPreservationTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='monthly-preservation-admin')
        self.client.force_login(self.admin)
        self.day = date(2026, 10, 17)

    def flow(self, **values):
        return MonthlyFlightFlow.objects.create(
            month=self.day.replace(day=1), flow_date=self.day,
            node_type=MonthlyFlightFlow.FLIGHT_WINDOW, title='Monthly Flow',
            start_time=time(8), duration_minutes=60, wave_plan=values.pop('wave_plan', '2 pit 2'),
            **values,
        )

    def node(self, **values):
        return ScheduleAssignment.objects.create(
            schedule_date=values.pop('schedule_date', self.day), lane=ScheduleAssignment.FLIGHTS,
            start_time=values.pop('start_time', time(9)), end_time=values.pop('end_time', time(11)),
            **values,
        )

    def snapshot(self, ids):
        return list(ScheduleAssignment.all_units.filter(pk__in=ids).order_by('pk').values())

    def test_new_monthly_flow_appends_without_altering_any_existing_weekly_nodes_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug), unit_scope(slug):
                pilot = Pilot.objects.create(name='Existing Pilot')
                code = ScheduleCode.objects.create(code='F1', code_type=ScheduleCode.EVENT)
                existing = [
                    self.node(title='Existing Flight', pilot=pilot, code=code, group_key='existing-group'),
                    self.node(title='Unassigned Flight', vertical_row=7, notes='Weekly notes'),
                    self.node(title='Old Flow', notes='MONTHLY_FLOW_FLIGHT:999999:1:1'),
                    self.node(title='Duplicate Flow Slot', notes='MONTHLY_FLOW_FLIGHT:999999:1:1'),
                ]
                before = self.snapshot([node.pk for node in existing])
                preset = MonthlyFlowPreset.objects.create(
                    title='New Flow', start_time=time(8), duration_minutes=60, wave_plan='2 pit 2',
                )
                response = self.client.post(reverse(f'{namespace}:month-drop-node'), {
                    'flow_date': self.day.isoformat(), 'preset_id': preset.pk,
                    'node_type': MonthlyFlightFlow.FLIGHT_WINDOW,
                })
                self.assertEqual(response.status_code, 200)
                for _ in range(2):
                    page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                    self.assertEqual(page.status_code, 200)
                    self.assertEqual(self.snapshot([node.pk for node in existing]), before)
                    self.assertEqual(ScheduleAssignment.objects.filter(lane=ScheduleAssignment.FLIGHTS).count(), 8)

    def test_monthly_edits_only_add_missing_new_slots_and_never_retime_or_remove_existing_nodes(self):
        flow = self.flow(wave_plan='2')
        self.assertTrue(sync_monthly_flow_flight_assignments(self.day, self.admin))
        original_ids = list(ScheduleAssignment.objects.values_list('pk', flat=True))
        before = self.snapshot(original_ids)
        flow.refresh_from_db()
        flow.start_time = time(16)
        flow.duration_minutes = 120
        flow.wave_plan = '3'
        flow.notes = 'New monthly notes'
        flow.save()
        self.assertTrue(sync_monthly_flow_flight_assignments(self.day, self.admin))
        self.assertEqual(self.snapshot(original_ids), before)
        added = ScheduleAssignment.objects.exclude(pk__in=original_ids).get()
        self.assertEqual((added.start_time, added.end_time), (time(16), time(18)))
        all_before = self.snapshot(list(ScheduleAssignment.objects.values_list('pk', flat=True)))
        flow.refresh_from_db()
        flow.wave_plan = '1'
        flow.save()
        self.assertFalse(sync_monthly_flow_flight_assignments(self.day, self.admin))
        self.assertEqual(self.snapshot([row['id'] for row in all_before]), all_before)
        self.assertEqual(ScheduleAssignment.objects.count(), 3)

    def test_weekly_deletions_stay_deleted_after_reload_and_monthly_edits(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug), unit_scope(slug):
                flow = self.flow(wave_plan='2')
                sync_monthly_flow_flight_assignments(self.day, self.admin)
                removed = ScheduleAssignment.objects.first()
                marker = removed.notes
                response = self.client.post(reverse(f'{namespace}:schedule-delete-node'), {'assignment_id': removed.pk})
                self.assertEqual(response.status_code, 200)
                for _ in range(2):
                    self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                    self.assertEqual(ScheduleAssignment.objects.filter(lane=ScheduleAssignment.FLIGHTS).count(), 1)
                    self.assertFalse(ScheduleAssignment.objects.filter(notes=marker).exists())
                flow.refresh_from_db()
                flow.wave_plan = '1'
                flow.save()
                sync_monthly_flow_flight_assignments(self.day, self.admin)
                flow.refresh_from_db()
                flow.wave_plan = '2'
                flow.save()
                sync_monthly_flow_flight_assignments(self.day, self.admin)
                self.assertEqual(ScheduleAssignment.objects.filter(lane=ScheduleAssignment.FLIGHTS).count(), 1)

    def test_deleting_and_replacing_monthly_flow_preserves_all_weekly_nodes(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug), unit_scope(slug):
                flow = self.flow(wave_plan='2')
                sync_monthly_flow_flight_assignments(self.day, self.admin)
                original_ids = list(ScheduleAssignment.objects.values_list('pk', flat=True))
                before = self.snapshot(original_ids)
                response = self.client.post(reverse(f'{namespace}:month-flow-delete', args=[flow.pk]))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.snapshot(original_ids), before)
                sync_monthly_flow_flight_assignments(self.day, self.admin)
                self.assertEqual(self.snapshot(original_ids), before)
                replacement = self.flow(wave_plan='3')
                sync_monthly_flow_flight_assignments(self.day, self.admin)
                self.assertEqual(ScheduleAssignment.objects.count(), 5)
                self.assertEqual(self.snapshot(original_ids), before)
                replacement.refresh_from_db()
                self.assertEqual(len(replacement.weekly_generated_slots[self.day.isoformat()]), 3)

    def test_moving_a_flow_keeps_original_weekly_nodes_and_adds_to_the_destination_only_once(self):
        flow = self.flow(wave_plan='2')
        sync_monthly_flow_flight_assignments(self.day, self.admin)
        before = self.snapshot(list(ScheduleAssignment.objects.values_list('pk', flat=True)))
        next_day = date(2026, 10, 18)
        response = self.client.post(reverse('events:month-update-node'), {
            'flow_id': flow.pk, 'flow_date': next_day.isoformat(), 'move_only': '1',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(sync_monthly_flow_flight_assignments(self.day, self.admin))
        self.assertTrue(sync_monthly_flow_flight_assignments(next_day, self.admin))
        self.assertFalse(sync_monthly_flow_flight_assignments(next_day, self.admin))
        self.assertEqual(self.snapshot([row['id'] for row in before]), before)
        self.assertEqual(ScheduleAssignment.objects.count(), 4)

    def test_weekly_moved_and_duplicate_generated_nodes_are_never_removed_or_restored(self):
        flow = self.flow(wave_plan='2')
        sync_monthly_flow_flight_assignments(self.day, self.admin)
        moved = ScheduleAssignment.objects.first()
        moved.schedule_date = date(2026, 10, 18)
        moved.start_time = time(14)
        moved.end_time = time(15)
        moved.save()
        duplicate = self.node(notes=build_monthly_flow_assignment_marker(flow.pk, 1, 2))
        before = self.snapshot(list(ScheduleAssignment.objects.values_list('pk', flat=True)))
        self.assertFalse(sync_monthly_flow_flight_assignments(self.day, self.admin))
        self.assertEqual(self.snapshot([row['id'] for row in before]), before)
        self.assertTrue(ScheduleAssignment.objects.filter(pk=duplicate.pk).exists())
        self.assertEqual(ScheduleAssignment.objects.count(), 3)


class MonthlyWeeklyPreservationMigrationTests(TransactionTestCase):
    def test_existing_flight_records_survive_and_moved_slots_are_remembered_for_both_units(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        before = [('events', '0048_pilot_qualifications')]
        executor.migrate(before)
        apps = executor.loader.project_state(before).apps
        OldFlow = apps.get_model('events', 'MonthlyFlightFlow')
        OldAssignment = apps.get_model('events', 'ScheduleAssignment')
        records = []
        flows = []
        for unit in ('vmfa-242', 'vmfa-121'):
            flow = OldFlow.objects.create(
                unit=unit, month=date(2026, 10, 1), flow_date=date(2026, 10, 17),
                start_time=time(8), wave_plan='2',
            )
            flows.append(flow)
            for index, day in enumerate((date(2026, 10, 17), date(2026, 10, 18)), 1):
                node = OldAssignment.objects.create(
                    unit=unit, schedule_date=day, lane='flights', start_time=time(10), end_time=time(11),
                    notes=f'MONTHLY_FLOW_FLIGHT:{flow.pk}:1:{index}', title='Keep this flight', vertical_row=5,
                )
                records.append(OldAssignment.objects.filter(pk=node.pk).values().get())
        MigrationExecutor(connection).migrate(latest)
        migrated = ScheduleAssignment.all_units.filter(pk__in=[r['id'] for r in records]).order_by('pk')
        self.assertEqual(list(migrated.values(*records[0])), records)
        self.assertEqual(list(migrated.values_list('recurrence_id', 'recurrence_date', 'recurrence_snapshot')),
                         [(None, None, {})] * len(records))
        for old in flows:
            flow = MonthlyFlightFlow.all_units.get(pk=old.pk)
            self.assertEqual(set(flow.weekly_generated_slots['2026-10-17']), {
                f'MONTHLY_FLOW_FLIGHT:{flow.pk}:1:1', f'MONTHLY_FLOW_FLIGHT:{flow.pk}:1:2',
            })
            with unit_scope(flow.unit):
                self.assertFalse(sync_monthly_flow_flight_assignments(date(2026, 10, 17)))
