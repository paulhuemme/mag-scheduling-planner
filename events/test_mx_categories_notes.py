from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .forms import MaintenancePlanTemplateForm
from .models import MaintenanceAircraft, MaintenancePlanCategory, MaintenancePlanNode, MaintenancePlanTemplate
from .units import unit_scope


class MxCategoriesAndNotesTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='mx-categories-admin')
        self.client.force_login(self.admin)
        self.day = date(2026, 12, 18)
        localdate = patch('events.views.timezone.localdate', return_value=self.day)
        localdate.start()
        self.addCleanup(localdate.stop)

    def create_aircraft(self):
        return MaintenanceAircraft.objects.create(side_number='101')

    def test_categories_and_repair_templates_work_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                url = reverse(f'{namespace}:maintenance-plan-nodes')
                self.assertEqual(self.client.post(url, {'action': 'save_category', 'name': 'Inspections'}).status_code, 302)
                category = MaintenancePlanCategory.objects.get(name='Inspections')
                response = self.client.post(url, {
                    'title': 'Daily inspection', 'category': category.pk, 'notes': 'Inspect panels',
                    'duration_hours': '2', 'duration_minutes': '15', 'color': '#f0c04c',
                })
                self.assertEqual(response.status_code, 302)
                template = MaintenancePlanTemplate.objects.get(title='Daily inspection')
                self.assertEqual((template.category_id, template.default_duration_minutes), (category.pk, 135))
                page = self.client.get(reverse(f'{namespace}:maintenance-control'), {'week': self.day})
                groups = page.context['maintenance_mx_template_groups']
                self.assertEqual(next(group for group in groups if group['name'] == 'Inspections')['templates'], [template])
                self.assertContains(page, 'data-node-kind="notes"')
                aircraft = self.create_aircraft()
                drop = self.client.post(reverse(f'{namespace}:maintenance-plan-drop'), {
                    'aircraft_id': aircraft.pk, 'template_id': template.pk, 'plan_date': self.day, 'start_time': '08:00',
                })
                self.assertEqual(drop.status_code, 200)
                node = MaintenancePlanNode.objects.get(pk=drop.json()['node']['id'])
                self.assertEqual((node.template_id, node.title, node.notes, node.end_time),
                                 (template.pk, 'Daily inspection', 'Inspect panels', time(10, 15)))
                self.assertFalse(node.is_note)

    def test_rename_and_remove_category_preserve_templates_and_scheduled_nodes(self):
        category = MaintenancePlanCategory.objects.create(name='Inspections')
        template = MaintenancePlanTemplate.objects.create(title='Daily', category=category)
        node = MaintenancePlanNode.objects.create(
            aircraft=self.create_aircraft(), template=template, plan_date=self.day,
            start_time=time(8), end_time=time(9), title='Scheduled Daily', notes='Keep this',
        )
        original = MaintenancePlanNode.objects.filter(pk=node.pk).values().get()
        url = reverse('events:maintenance-plan-nodes')
        self.assertEqual(self.client.post(url, {'action': 'save_category', 'category_id': category.pk, 'name': 'Checks'}).status_code, 302)
        category.refresh_from_db()
        self.assertEqual(category.name, 'Checks')
        self.assertEqual(self.client.post(url, {'action': 'delete_category', 'category_id': category.pk}).status_code, 302)
        template.refresh_from_db()
        self.assertIsNone(template.category_id)
        self.assertTrue(template.is_active)
        self.assertEqual(MaintenancePlanNode.objects.filter(pk=node.pk).values().get(), original)
        page = self.client.get(reverse('events:maintenance-control'), {'week': self.day})
        self.assertIn(template, page.context['maintenance_mx_template_groups'][0]['templates'])

    def test_duplicate_and_blank_categories_are_rejected(self):
        MaintenancePlanCategory.objects.create(name='Checks')
        for name in ('Checks', '   '):
            response = self.client.post(reverse('events:maintenance-plan-nodes'), {'action': 'save_category', 'name': name})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context['category_form'].errors)
        self.assertEqual(MaintenancePlanCategory.objects.count(), 1)

    def test_foreign_categories_and_templates_cannot_be_used_or_changed(self):
        with unit_scope('vmfa-121'):
            category = MaintenancePlanCategory.objects.create(name='Other unit')
            template = MaintenancePlanTemplate.objects.create(title='Other repair', category=category)
        form = MaintenancePlanTemplateForm(data={
            'title': 'Invalid', 'category': category.pk, 'duration_hours': '1',
            'duration_minutes': '0', 'color': '#f0c04c',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('category', form.errors)
        url = reverse('events:maintenance-plan-nodes')
        for action in ('save_category', 'delete_category'):
            self.assertEqual(self.client.post(url, {'action': action, 'category_id': category.pk, 'name': 'Changed'}).status_code, 404)
        self.assertEqual(self.client.post(url, {'template_id': template.pk, 'title': 'Changed'}).status_code, 404)

    def test_notes_drop_edit_resize_move_render_and_delete_in_both_units(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                aircraft = self.create_aircraft()
                response = self.client.post(reverse(f'{namespace}:maintenance-plan-drop'), {
                    'node_kind': 'notes', 'aircraft_id': aircraft.pk, 'plan_date': self.day, 'start_time': '08:00',
                })
                self.assertEqual(response.status_code, 200)
                payload = response.json()['node']
                self.assertTrue(payload['is_note'])
                self.assertFalse(payload['is_readiness'])
                node = MaintenancePlanNode.objects.get(pk=payload['id'])
                self.assertEqual((node.title, node.notes, node.end_time), ('Notes', '', time(9)))
                notes = 'Awaiting parts\nCheck with supply <pending>'
                self.assertEqual(self.client.post(reverse(f'{namespace}:maintenance-plan-update'), {'node_id': node.pk, 'notes': notes}).status_code, 200)
                self.assertEqual(self.client.post(reverse(f'{namespace}:maintenance-plan-resize'), {'node_id': node.pk, 'end_time': '10:00'}).status_code, 200)
                moved = self.client.post(reverse(f'{namespace}:maintenance-plan-drop'), {
                    'node_id': node.pk, 'aircraft_id': aircraft.pk, 'plan_date': self.day, 'start_time': '11:00',
                })
                self.assertEqual(moved.status_code, 200)
                node.refresh_from_db()
                self.assertTrue(node.is_note)
                self.assertEqual((node.notes, node.start_time, node.end_time), (notes, time(11), time(13)))
                page = self.client.get(reverse(f'{namespace}:maintenance-control'), {'week': self.day})
                self.assertContains(page, 'data-note-node="true"')
                self.assertContains(page, 'Check with supply &lt;pending&gt;')
                self.assertContains(page, 'aria-label="Delete Notes"')
                self.assertContains(page, 'aria-label="Resize Notes"')
                self.assertEqual(self.client.post(reverse(f'{namespace}:maintenance-plan-delete'), {'node_id': node.pk}).status_code, 200)
                self.assertFalse(MaintenancePlanNode.objects.filter(pk=node.pk).exists())

    def test_viewers_and_other_unit_admins_cannot_modify_categories_or_drop_notes(self):
        user = get_user_model().objects.create_user(username='mx-categories-viewer')
        UnitAdminAccess.objects.create(user=user, unit='vmfa-121', status=UnitAdminAccess.APPROVED)
        self.client.force_login(user)
        aircraft = self.create_aircraft()
        self.assertEqual(self.client.post(reverse('events:maintenance-plan-nodes'), {'action': 'save_category', 'name': 'Denied'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('events:maintenance-plan-drop'), {
            'node_kind': 'notes', 'aircraft_id': aircraft.pk, 'plan_date': self.day, 'start_time': '08:00',
        }).status_code, 403)
        self.assertFalse(MaintenancePlanCategory.objects.exists())
        self.assertFalse(MaintenancePlanNode.objects.exists())
        self.assertEqual(self.client.post(reverse('vmfa-121:maintenance-plan-nodes'), {'action': 'save_category', 'name': 'Allowed'}).status_code, 302)

    def test_existing_uncategorized_templates_remain_usable(self):
        template = MaintenancePlanTemplate.objects.create(title='Existing repair', notes='Existing notes')
        page = self.client.get(reverse('events:maintenance-control'), {'week': self.day})
        self.assertIn(template, page.context['maintenance_mx_template_groups'][0]['templates'])
        form = MaintenancePlanTemplateForm(instance=template)
        self.assertFalse(form.fields['category'].required)

