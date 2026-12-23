from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .forms import SCLConfigurationForm
from .models import SCLConfiguration, WorkingFlightScheduleCell
from .units import unit_scope


class SCLConfigurationTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='scl-admin')
        self.client.force_login(self.admin)

    def create(self, namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:scl-configurations'), {
            'code': 'P/Q', 'description': 'No Ord/No Exp', **extra,
        })

    def test_codes_are_saved_exactly_as_typed_with_descriptions(self):
        for code in ('P/Q', 'M24', 'p / Q-01', ' P/Q '):
            self.assertEqual(self.create(code=code).status_code, 302)
            self.assertEqual(SCLConfiguration.objects.get(code=code).description, 'No Ord/No Exp')

    def test_dropdowns_have_letters_and_numbers_but_do_not_override_freeform_code(self):
        form = SCLConfigurationForm({'letter': 'Z', 'number': '24', 'code': 'P/Q', 'description': 'No Ord/No Exp'})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().code, 'P/Q')
        self.assertIn(('P', 'P'), form.fields['letter'].choices)
        self.assertIn(('24', '24'), form.fields['number'].choices)

    def test_blank_duplicate_and_long_codes_are_rejected(self):
        self.create()
        for code in ('P/Q', '', '   ', 'A' * 121):
            self.assertEqual(self.create(code=code).status_code, 200)
        self.assertEqual(SCLConfiguration.objects.count(), 1)
        self.assertEqual(self.create(code='A', description='').status_code, 200)

    def test_edit_and_remove_do_not_rewrite_saved_daily_notes(self):
        self.create()
        scl = SCLConfiguration.objects.get()
        note = WorkingFlightScheduleCell.objects.create(schedule_date='2026-12-18', section='performance',
            row_key='daily', field_name='common_scl', value='P/Q\nNo Ord/No Exp')
        self.create(scl_id=scl.pk, code='P/R', description='Updated configuration')
        scl.refresh_from_db()
        self.assertEqual(scl.code, 'P/R')
        self.assertEqual(self.client.post(reverse('events:scl-configuration-remove', args=[scl.pk])).status_code, 302)
        scl.refresh_from_db()
        self.assertFalse(scl.is_active)
        note.refresh_from_db()
        self.assertEqual(note.value, 'P/Q\nNo Ord/No Exp')
        self.assertEqual(self.create(code='P/R').status_code, 302)

    def test_units_have_independent_libraries(self):
        self.create()
        self.create(namespace='vmfa-121', code='R1')
        for unit, namespace, code in (('vmfa-242', 'events', 'P/Q'), ('vmfa-121', 'vmfa-121', 'R1')):
            with unit_scope(unit):
                self.assertEqual(list(SCLConfiguration.objects.values_list('code', flat=True)), [code])
            page = self.client.get(reverse(f'{namespace}:scl-configurations'))
            self.assertContains(page, code)

    def test_cross_unit_edit_and_remove_ids_are_not_accessible(self):
        self.create(namespace='vmfa-121')
        with unit_scope('vmfa-121'):
            scl = SCLConfiguration.objects.get()
        self.assertEqual(self.create(scl_id=scl.pk).status_code, 404)
        self.assertEqual(self.client.get(reverse('events:scl-configurations'), {'scl': scl.pk}).status_code, 404)
        self.assertEqual(self.client.post(reverse('events:scl-configuration-remove', args=[scl.pk])).status_code, 404)

    def test_viewers_and_other_unit_admins_can_view_but_cannot_change_library(self):
        self.create()
        viewer = get_user_model().objects.create_user(username='scl-viewer')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        self.assertEqual(self.create().status_code, 403)
        page = self.client.get(reverse('events:scl-configurations'))
        self.assertContains(page, 'P/Q')
        self.assertNotContains(page, 'Save SCL')
        self.assertEqual(self.create(namespace='vmfa-121').status_code, 302)

    def test_csrf_and_login_are_required(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(reverse('events:scl-configurations'), {'code': 'P/Q', 'description': 'Test'}).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('events:scl-configurations')).status_code, 302)

    def test_code_and_configuration_markup_is_escaped(self):
        self.create(code='<b>P/Q</b>', description='<script>alert(1)</script>')
        page = self.client.get(reverse('events:scl-configurations'))
        self.assertContains(page, '&lt;b&gt;P/Q&lt;/b&gt;')
        self.assertNotContains(page, '<script>alert(1)</script>')
