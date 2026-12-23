from datetime import date, time

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .forms import PilotRosterForm
from .models import Pilot, PilotQualification, ScheduleAssignment
from .units import unit_scope
from .views import SECTION_LEAD_QUALIFICATIONS, find_best_group_lead_assignment


class PilotQualificationTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='qualification-admin')
        self.client.force_login(self.admin)
        self.url = reverse('events:roster')

    def create_qualification(self, name='Instrument Instructor', **extra):
        response = self.client.post(self.url, {'form_type': 'pilot_qualification', 'section': 'pilots', 'name': name, **extra})
        self.assertEqual(response.status_code, 302)
        return PilotQualification.objects.get(name=name)

    def test_table_and_pilot_options_include_defaults_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                response = self.client.get(reverse(f'{namespace}:roster'))
                self.assertContains(response, 'id="pilot-qualifications"')
                self.assertContains(response, 'pilot-qualifications.css')
                self.assertContains(response, 'id="pilot_qualification_name"')
                self.assertContains(response, 'for="pilot_qualification_name"')
                with unit_scope(slug):
                    for key, name in Pilot.QUALIFICATION_CHOICES:
                        definition = PilotQualification.objects.get(key=key)
                        self.assertContains(response, name)
                        self.assertContains(response, f'<option value="{definition.pk}" data-color="{definition.color}">{name}</option>')
                self.assertNotContains(response, 'currency_valid_until')
                other = self.client.get(reverse(f'{namespace}:roster'), {'section': 'airspace'})
                self.assertNotContains(other, 'id="pilot-qualifications"')

    def test_admin_can_create_and_assign_a_custom_qualification(self):
        qualification = self.create_qualification(unit='vmfa-121', key='wti', is_active='0')
        self.assertEqual(qualification.unit, 'vmfa-242')
        self.assertNotEqual(qualification.key, 'wti')
        self.assertTrue(qualification.is_active)
        response = self.client.post(self.url, {
            'form_type': 'pilot', 'section': 'pilots', 'name': 'Qualified Pilot',
            'qualification': qualification.pk, 'color': '#123456',
        })
        self.assertEqual(response.status_code, 302)
        pilot = Pilot.objects.get(name='Qualified Pilot')
        self.assertEqual(pilot.qualification_id, qualification.pk)
        self.assertEqual(pilot.get_qualification_display(), qualification.name)
        self.assertEqual(pilot.qualification_rank, 0)
        response = self.client.get(self.url)
        row = next(item for item in response.context['pilot_qualifications'] if item.pk == qualification.pk)
        self.assertEqual(row.pilot_count, 1)

    def test_admin_can_rename_without_losing_assignments_or_lead_rank(self):
        qualification = PilotQualification.objects.get(key=Pilot.SECTION_LEAD)
        pilot = Pilot.objects.create(name='Lead Pilot', qualification=qualification)
        response = self.client.post(self.url, {
            'form_type': 'pilot_qualification', 'section': 'pilots', 'qualification_id': qualification.pk,
            'name': 'Section Leader', 'key': 'wti',
        })
        self.assertEqual(response.status_code, 302)
        pilot.refresh_from_db()
        self.assertEqual(pilot.get_qualification_display(), 'Section Leader')
        self.assertEqual(pilot.qualification_rank, 1)
        self.assertEqual(pilot.qualification_key, Pilot.SECTION_LEAD)
        page = self.client.get(self.url, {'qualification': qualification.pk})
        self.assertContains(page, 'Save Qualification')
        self.assertContains(page, 'value="Section Leader"')

    def test_blank_and_case_insensitive_duplicates_are_rejected(self):
        for name in ('', '   ', 'section lead', ' Section Lead '):
            with self.subTest(name=name):
                response = self.client.post(self.url, {'form_type': 'pilot_qualification', 'section': 'pilots', 'name': name})
                self.assertEqual(response.status_code, 200)
                self.assertIn('name', response.context['qualification_form'].errors)
        self.assertEqual(PilotQualification.objects.count(), 5)

    def test_remove_and_restore_preserve_existing_pilot_assignments(self):
        qualification = self.create_qualification()
        pilot = Pilot.objects.create(name='Existing Pilot', qualification=qualification)
        values = {'form_type': 'pilot_qualification_status', 'qualification_id': qualification.pk}
        self.assertEqual(self.client.post(self.url, {**values, 'action': 'remove'}).status_code, 302)
        qualification.refresh_from_db()
        self.assertFalse(qualification.is_active)
        self.assertNotIn(qualification, PilotRosterForm().fields['qualification'].queryset)
        self.assertIn(qualification, PilotRosterForm(instance=pilot).fields['qualification'].queryset)
        response = self.client.post(self.url, {
            'form_type': 'pilot', 'section': 'pilots', 'name': 'New Pilot',
            'qualification': qualification.pk, 'color': '#123456',
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('qualification', response.context['pilot_form'].errors)
        pilot.refresh_from_db()
        self.assertEqual(pilot.qualification_id, qualification.pk)
        self.assertEqual(pilot.get_qualification_display(), qualification.name)
        self.assertEqual(self.client.post(self.url, {**values, 'action': 'restore'}).status_code, 302)
        self.assertIn(qualification, PilotRosterForm().fields['qualification'].queryset)

    def test_unit_definitions_and_pilot_validation_remain_separate(self):
        qualification = self.create_qualification()
        other_url = reverse('vmfa-121:roster')
        self.assertEqual(self.client.post(other_url, {
            'form_type': 'pilot_qualification', 'section': 'pilots', 'name': qualification.name,
        }).status_code, 302)
        with unit_scope('vmfa-121'):
            other = PilotQualification.objects.get(name=qualification.name)
            self.assertNotEqual(other.pk, qualification.pk)
        self.assertEqual(self.client.get(other_url, {'qualification': qualification.pk}).status_code, 404)
        for form_type in ('pilot_qualification', 'pilot_qualification_status'):
            self.assertEqual(self.client.post(other_url, {
                'form_type': form_type, 'qualification_id': qualification.pk, 'name': 'Cannot edit', 'action': 'remove',
            }).status_code, 404)
        response = self.client.post(other_url, {
            'form_type': 'pilot', 'name': 'Cross Unit Pilot', 'qualification': qualification.pk, 'color': '#123456',
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('qualification', response.context['pilot_form'].errors)

    def test_only_approved_unit_admins_can_manage_qualifications(self):
        viewer = get_user_model().objects.create_user(username='qualification-viewer')
        values = {'form_type': 'pilot_qualification', 'section': 'pilots', 'name': 'New Qualification'}
        self.client.force_login(viewer)
        self.assertEqual(self.client.post(self.url, values).status_code, 403)
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status=UnitAdminAccess.APPROVED)
        self.assertEqual(self.client.post(self.url, values).status_code, 403)
        self.assertEqual(self.client.post(reverse('vmfa-121:roster'), values).status_code, 302)
        self.assertFalse(PilotQualification.objects.filter(name='New Qualification').exists())

    def test_legacy_lead_eligibility_and_ordering_are_preserved(self):
        assignments = []
        for rank, key in enumerate((Pilot.SECTION_LEAD, Pilot.DIVISION_LEAD, Pilot.LTI, Pilot.MISSION_COMMANDER, Pilot.WTI), 1):
            pilot = Pilot.objects.create(name=key, qualification=PilotQualification.objects.get(key=key))
            self.assertEqual(pilot.qualification_rank, rank)
            assignments.append(ScheduleAssignment.objects.create(
                schedule_date=date(2026, 10, 17), lane=ScheduleAssignment.FLIGHTS,
                pilot=pilot, start_time=time(8), end_time=time(9),
            ))
        self.assertEqual(find_best_group_lead_assignment(assignments, SECTION_LEAD_QUALIFICATIONS).pilot.qualification_key, Pilot.WTI)
        custom = Pilot.objects.create(name='Custom Pilot', qualification=self.create_qualification())
        assignment = ScheduleAssignment.objects.create(
            schedule_date=date(2026, 10, 17), lane=ScheduleAssignment.FLIGHTS,
            pilot=custom, start_time=time(8), end_time=time(9),
        )
        self.assertIsNone(find_best_group_lead_assignment([assignment], SECTION_LEAD_QUALIFICATIONS))


class PilotQualificationMigrationTests(TransactionTestCase):
    def test_existing_pilot_fields_and_qualifications_survive_migration(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        before = [('events', '0047_auto_sniv_until_1630')]
        executor.migrate(before)
        old_apps = executor.loader.project_state(before).apps
        OldPilot = old_apps.get_model('events', 'Pilot')
        saved = []
        for unit in ('vmfa-242', 'vmfa-121'):
            for key, _ in Pilot.QUALIFICATION_CHOICES:
                pilot = OldPilot.objects.create(unit=unit, name=f'{unit} {key}', qualification=key,
                                               color='#123456', currency_valid_until=date(2026, 10, 17))
                saved.append((pilot.pk, unit, key))
            pilot = OldPilot.objects.create(unit=unit, name='No Qualification', qualification='')
            saved.append((pilot.pk, unit, ''))
        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        for pk, unit, key in saved:
            pilot = Pilot.all_units.select_related('qualification').get(pk=pk)
            self.assertEqual(pilot.unit, unit)
            self.assertEqual(pilot.qualification_key, key)
            if key:
                self.assertEqual(pilot.qualification.unit, unit)
                self.assertEqual(pilot.color, '#123456')
                self.assertEqual(pilot.currency_valid_until, date(2026, 10, 17))
            else:
                self.assertIsNone(pilot.qualification_id)
