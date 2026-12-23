from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import SCLConfiguration, ScheduleAssignment
from .units import unit_scope


class FlightSclEditorTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='flight-code-scl-admin')
        self.client.force_login(self.admin)
        for name, value in (('get_tafs', ({}, '')), ('build_current_sun_events', []), ('build_current_flight_weather_rows', [])):
            self.enterContext(patch('events.views.' + name, return_value=value))

    def save(self, namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:roster') + '?section=codes', {
            'form_type': 'scl_configuration', 'section': 'codes',
            'scl-code': 'P/Q', 'scl-description': 'No Ord/No Exp', **extra,
        })

    def test_creating_scl_on_flight_codes_adds_it_to_the_list_and_flight_dropdown_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                node = ScheduleAssignment.objects.create(schedule_date=date(2026, 12, 19), lane='flights',
                    start_time=time(8), end_time=time(9), title='Flight')
                before = ScheduleAssignment.objects.filter(pk=node.pk).values().get()
                response = self.save(namespace, **{'scl-code': ' P/Q '})
                self.assertRedirects(response, reverse(f'{namespace}:roster') + '?section=codes#flight-code-scl')
                configuration = SCLConfiguration.objects.get()
                self.assertEqual((configuration.code, configuration.description), (' P/Q ', 'No Ord/No Exp'))
                page = self.client.get(reverse(f'{namespace}:roster'), {'section': 'codes'})
                self.assertContains(page, 'aria-label="SCL editor"')
                self.assertContains(page, '<strong> P/Q </strong>', html=True)
                self.assertEqual(page.content.count(b'id="id_code"'), 1)
                self.assertEqual(page.content.count(b'id="id_scl-code"'), 1)
                self.assertEqual(ScheduleAssignment.objects.filter(pk=node.pk).values().get(), before)
                dashboard = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-12-19'})
                self.assertEqual(list(dashboard.context['flight_scl_configurations']), [configuration])
                self.assertContains(dashboard, 'pilot-detail-flight-scl')
                self.assertNotContains(dashboard, 'FlightSclEditor')
                self.assertNotContains(dashboard, 'flight-scl-editor.js')
                self.assertNotContains(dashboard, 'data-scl-builder')
                self.assertEqual(self.client.post(reverse(f'{namespace}:schedule-apply-node'), {
                    'assignment_id': node.pk, 'scl_configuration_id': configuration.pk,
                }).status_code, 200)
                node.refresh_from_db()
                self.assertEqual(node.scl_configuration_id, configuration.pk)

    def test_edit_remove_and_invalid_input_preserve_saved_flight_selections(self):
        self.save()
        configuration = SCLConfiguration.objects.get()
        node = ScheduleAssignment.objects.create(schedule_date=date(2026, 12, 19), lane='flights',
            start_time=time(8), end_time=time(9), scl_configuration=configuration)
        self.assertEqual(self.save(scl_id=configuration.pk, **{'scl-code': 'M24', 'scl-description': 'Updated loadout'}).status_code, 302)
        configuration.refresh_from_db()
        self.assertEqual((configuration.code, configuration.description), ('M24', 'Updated loadout'))
        for values in ({'scl-code': 'M24'}, {'scl-code': ''}, {'scl-code': 'A' * 121}, {'scl-description': ''}):
            self.assertEqual(self.save(**values).status_code, 200)
        self.assertEqual(SCLConfiguration.objects.count(), 1)
        self.assertEqual(self.client.post(reverse('events:roster'), {
            'form_type': 'scl_configuration_remove', 'section': 'codes', 'scl_id': configuration.pk,
        }).status_code, 302)
        node.refresh_from_db()
        self.assertEqual(node.scl_configuration_id, configuration.pk)
        self.assertFalse(node.scl_configuration.is_active)
        self.assertEqual(node.scl_configuration.code, 'M24')
        self.assertEqual(self.save(**{'scl-code': 'M24'}).status_code, 302)

    def test_squadron_libraries_and_edit_remove_ids_stay_separate(self):
        self.save()
        self.save('vmfa-121', **{'scl-code': 'R1'})
        with unit_scope('vmfa-121'):
            foreign = SCLConfiguration.objects.get()
        self.assertEqual(self.save(scl_id=foreign.pk).status_code, 404)
        self.assertEqual(self.client.get(reverse('events:roster'), {'section': 'codes', 'scl': foreign.pk}).status_code, 404)
        self.assertEqual(self.client.post(reverse('events:roster'), {
            'form_type': 'scl_configuration_remove', 'section': 'codes', 'scl_id': foreign.pk,
        }).status_code, 404)
        for namespace, own, other in (('events', 'P/Q', 'R1'), ('vmfa-121', 'R1', 'P/Q')):
            page = self.client.get(reverse(f'{namespace}:roster'), {'section': 'codes'})
            self.assertContains(page, f'<strong>{own}</strong>', html=True)
            self.assertNotContains(page, f'<strong>{other}</strong>', html=True)

    def test_only_approved_current_unit_admins_can_save_and_csrf_is_required(self):
        viewer = get_user_model().objects.create_user(username='flight-code-scl-viewer')
        UnitAdminAccess.objects.create(user=viewer, unit='vmfa-121', status='approved')
        self.client.force_login(viewer)
        self.assertEqual(self.save().status_code, 403)
        self.assertEqual(self.save('vmfa-121').status_code, 302)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(reverse('events:roster'), {'form_type': 'scl_configuration'}).status_code, 403)
        self.client.logout()
        self.assertEqual(self.save().status_code, 302)

    def test_editor_only_appears_on_flight_codes_and_escapes_saved_configuration(self):
        self.save(**{'scl-code': '<b>P/Q</b>', 'scl-description': '<script>loadout</script>'})
        page = self.client.get(reverse('events:roster'), {'section': 'codes'})
        self.assertContains(page, '&lt;b&gt;P/Q&lt;/b&gt;')
        self.assertContains(page, '&lt;script&gt;loadout&lt;/script&gt;')
        self.assertNotContains(page, '<script>loadout</script>')
        self.assertNotContains(self.client.get(reverse('events:roster'), {'section': 'simulators'}), 'id="flight-code-scl"')
