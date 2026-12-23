import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from accounts.models import AccountProfile, SiteSecuritySettings
from .models import Personnel, PersonnelCategory, PersonnelSubCategory, PersonnelQualification, Pilot, RosterEvent, RosterEventMember
from .roster_export import HEADERS
from .units import unit_scope


class RosterExcelTests(TestCase):
    def setUp(self):
        self.viewer = get_user_model().objects.create_user(username='roster-export-viewer')
        self.client.force_login(self.viewer)

    def roster(self, **extra):
        start = timezone.now()
        return RosterEvent.objects.create(title='Deployment', start_time=start, end_time=start + timedelta(days=1), **extra)

    def workbook(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('.xlsx', response['Content-Disposition'])
        self.assertEqual(response['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        return load_workbook(io.BytesIO(b''.join(response.streaming_content)))

    def test_card_exports_current_members_with_details_and_legacy_pilots_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                category = PersonnelCategory.objects.create(name='Maintenance')
                subcategory = PersonnelSubCategory.objects.create(category=category, name='Airframes')
                qualification = PersonnelQualification.objects.create(category=category, name='Inspector')
                person = Personnel.objects.create(name='García', category=category, subcategory=subcategory, qualification=qualification)
                roster = self.roster()
                RosterEventMember.objects.create(roster_event=roster, personnel=person, role='Lead', notes='Check in\n0800')
                RosterEventMember.objects.create(roster_event=roster, pilot=Pilot.objects.create(name='Robo'))
                unrelated = self.roster()
                RosterEventMember.objects.create(roster_event=unrelated, personnel=Personnel.objects.create(name='Not on this roster'))
                url = reverse(f'{namespace}:roster-excel', args=[roster.pk])
                sheet = self.workbook(url).active
                self.assertEqual(sheet['A1'].value, f'{unit.upper()} — Deployment')
                self.assertEqual(sheet['B2'].value, 2)
                self.assertEqual([cell.value for cell in sheet[4]], HEADERS)
                rows = list(sheet.iter_rows(min_row=5, values_only=True))
                self.assertIn(('García', 'Maintenance', 'Airframes', 'Inspector', 'Lead', 'Check in\n0800'), rows)
                self.assertIn(('Robo', 'Pilot', None, None, None, None), rows)
                self.assertEqual(sheet.freeze_panes, 'A5')
                RosterEventMember.objects.create(roster_event=roster, personnel=Personnel.objects.create(name='New member'))
                self.assertEqual(self.workbook(url).active['B2'].value, 3)
                other_namespace = 'vmfa-121' if namespace == 'events' else 'events'
                self.assertEqual(self.client.get(reverse(f'{other_namespace}:roster-excel', args=[roster.pk])).status_code, 404)

    def test_master_matches_active_personnel_and_buttons_keep_unit_namespace(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                Personnel.objects.create(name=f'{unit} Active')
                Personnel.objects.create(name='Inactive', is_active=False)
                roster = self.roster()
                sheet = self.workbook(reverse(f'{namespace}:roster-master-excel')).active
                self.assertEqual(sheet['B2'].value, 1)
                self.assertEqual(sheet['A5'].value, f'{unit} Active')
                page = self.client.get(reverse(f'{namespace}:rosters'))
                self.assertContains(page, f'href="{reverse(f"{namespace}:roster-master-excel")}"')
                self.assertContains(page, f'href="{reverse(f"{namespace}:roster-excel", args=[roster.pk])}"')

    def test_empty_rosters_and_literal_formula_like_names_and_notes(self):
        roster = self.roster()
        url = reverse('events:roster-excel', args=[roster.pk])
        sheet = self.workbook(url).active
        self.assertEqual(sheet['B2'].value, 0)
        self.assertEqual(sheet.auto_filter.ref, 'A4:F4')
        RosterEventMember.objects.create(roster_event=roster, personnel=Personnel.objects.create(name='=1+1'), notes='=HYPERLINK("https://example.com")\x01')
        sheet = self.workbook(url).active
        self.assertEqual((sheet['A5'].value, sheet['A5'].data_type), ('=1+1', 's'))
        self.assertEqual(sheet['F5'].data_type, 's')
        self.assertNotIn('\x01', sheet['F5'].value)

    def test_access_gates_and_archived_or_missing_rosters(self):
        archived = self.roster(is_active=False)
        self.assertEqual(self.client.get(reverse('events:roster-excel', args=[archived.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('events:roster-excel', args=[999999])).status_code, 404)
        url = reverse('events:roster-master-excel')
        self.client.logout()
        self.assertRedirects(self.client.get(url), f'/login/?next={url}', fetch_redirect_response=False)
        AccountProfile.objects.create(user=self.viewer, access_status='pending')
        self.client.force_login(self.viewer)
        self.assertRedirects(self.client.get(url), '/login/', fetch_redirect_response=False)
        AccountProfile.objects.filter(user=self.viewer).update(access_status='approved')
        self.client.force_login(self.viewer)
        security = SiteSecuritySettings.current()
        security.set_password('test-site-password')
        security.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/site-access/', response.url)
