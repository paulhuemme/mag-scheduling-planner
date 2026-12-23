import importlib
import io
import zipfile
from datetime import time, timedelta
from html.parser import HTMLParser
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.forms import modelform_factory
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .forms import MonthlyNodeCategoryForm
from .models import (
    MaintenanceAircraft, MaintenancePlanNode, MaintenancePlanTemplate,
    MonthlyFlightFlow, MonthlyFlowPreset, MonthlyNodeCategory, Personnel,
    Pilot, PilotQualification, ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell,
)
from .units import DEFAULT_UNIT, SCHEDULING_UNITS, current_unit_slug, unit_scope


class SidebarHeadingsParser(HTMLParser):
    void_tags = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self, html):
        super().__init__()
        self.stack = []
        self.headings = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in self.void_tags:
            return
        attrs = dict(attrs)
        self.stack.append((tag, attrs))
        if self.in_sidebar() and 'pilot-summary-heading' in attrs.get('class', '').split():
            self.headings.append([])

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def in_sidebar(self):
        return any(attrs.get('id') == 'pilotDailySummary' for _, attrs in self.stack)

    def handle_data(self, data):
        classes = {name for _, attrs in self.stack for name in attrs.get('class', '').split()}
        if self.in_sidebar() and 'pilot-summary-heading' in classes and 'pilot-summary-heading-actions' not in classes:
            self.headings[-1].append(data)

    @property
    def labels(self):
        return [' '.join(''.join(parts).split()) for parts in self.headings]


class UnitSchedulingTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='mag-scheduler', password='test', is_staff=True, is_superuser=True,
        )
        self.client.force_login(self.user)
        self.day = timezone.localdate() + timedelta(days=2)
        self.aircraft = MaintenanceAircraft.objects.create(side_number='101')
        self.pilot = Pilot.objects.create(name='VMFA-242 Pilot')
        self.assignment = ScheduleAssignment.objects.create(
            schedule_date=self.day, title='Original VMFA-242 Flight',
            start_time=time(9), end_time=time(10), pilot=self.pilot,
        )
        self.flow = MonthlyFlightFlow.objects.create(
            month=self.day.replace(day=1), flow_date=self.day,
            title='Original VMFA-242 Flow', start_time=time(8),
        )
        self.mx_node = MaintenancePlanNode.objects.create(
            plan_date=self.day, aircraft=self.aircraft, title='Original VMFA-242 MX',
            start_time=time(10), end_time=time(11),
        )
        self.preset = MonthlyFlowPreset.objects.create(title='VMFA-242 Preset', start_time=time(8))

    def unit_url(self, unit, page):
        return reverse(f'{unit}:{page}')

    def test_all_units_have_monthly_weekly_and_mx_pages_with_scoped_links(self):
        for unit in SCHEDULING_UNITS:
            if unit.slug == DEFAULT_UNIT:
                continue
            pages = ['month', 'home', 'rosters']
            if unit.flies_aircraft:
                pages += ['maintenance-control', 'maintenance-month', 'maintenance-status-board']
            for page in pages:
                with self.subTest(unit=unit.slug, page=page):
                    response = self.client.get(self.unit_url(unit.slug, page), {
                        'week': self.day.isoformat(), 'month': self.day.strftime('%Y-%m'),
                    })
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, f'aria-label="{unit.name} schedules"')
                    self.assertContains(response, f'href="/units/{unit.slug}/month/"')
                    self.assertNotContains(response, 'Original VMFA-242 Flight')
                    self.assertNotContains(response, 'Original VMFA-242 Flow')
                    self.assertNotContains(response, 'Original VMFA-242 MX')
                    self.assertNotContains(response, 'VMFA-242 Pilot')
            with unit_scope(unit.slug):
                self.assertFalse(MaintenanceAircraft.objects.exists())
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.title, 'Original VMFA-242 Flight')
        self.assertEqual(self.assignment.pilot_id, self.pilot.pk)
        self.assertEqual(current_unit_slug(), DEFAULT_UNIT)

    def test_flying_units_keep_flight_nodes_and_checks(self):
        for unit in ('events', 'vmfa-121'):
            response = self.client.get(self.unit_url(unit, 'home'), {'week': self.day.isoformat()})
            for text in ('data-node-type="flight_event"', 'id="scheduleCurrencyCheckButton"',
                         'id="crewDayRestCheckButton"', '>Currency Rules</a>'):
                self.assertContains(response, text)

    def test_sidebar_labels_are_concise_and_keep_the_expected_order(self):
        viewer = get_user_model().objects.create_user(username='node-menu-viewer')
        for user in (self.user, viewer):
            self.client.force_login(user)
            for namespace in ('events', 'vmfa-121'):
                with self.subTest(user=user.username, namespace=namespace):
                    response = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                    self.assertEqual(response.status_code, 200)
                    html = response.content.decode()
                    labels = SidebarHeadingsParser(html).labels
                    self.assertEqual([label.upper() for label in labels], [
                        'PILOT ROSTER', 'S-1', 'S-2', 'S-3', 'DUTIES & SNIVS', 'FLIGHTS',
                        'AIRSPACE', 'EXTERNAL AGENCIES', 'SIMULATOR', 'MAINTENANCE', 'MEETINGS',
                        'S-4', 'EXTERNAL AGENCIES', 'S-4', 'S-5', 'S-6',
                    ])
                    self.assertFalse(any('nodes' in label.lower() for label in labels))
                    self.assertNotContains(response, '<span>Nodes</span>')
                    self.assertContains(response, 'aria-label="Hide sidebar"')
                    self.assertContains(response, 'data-note-lane="airspace"')

    def test_airspace_editor_has_a_short_specific_heading(self):
        for namespace in ('events', 'vmfa-121'):
            with self.subTest(namespace=namespace):
                response = self.client.get(reverse(f'{namespace}:roster'), {'section': 'airspace'})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, '<h1 class="node-editor-title">Edit Airspace</h1>', html=True)
                self.assertNotContains(response, 'Edit Pilot, Airspace &amp; Code Roster')
                self.assertNotContains(response, 'Edit Pilot, Airspace & Code Roster')
                self.assertNotContains(response, 'Update pilots, airspace nodes, and drag-and-drop schedule codes used on the weekly board.')
                self.assertContains(response, 'id="airspace-roster-form"')
                other = self.client.get(reverse(f'{namespace}:roster'), {'section': 'pilots'})
                self.assertEqual(other.status_code, 200)
                self.assertContains(other, '<h1 class="node-editor-title">Edit Pilot Roster</h1>', html=True)

    def test_pilot_editor_has_a_specific_heading_and_preserves_pilot_cards(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    pilot = Pilot.objects.create(
                        name='Pilot Contrast', qualification=PilotQualification.objects.get(key=Pilot.SECTION_LEAD), currency_valid_until=self.day,
                    )
                for query in ({}, {'section': 'pilots'}, {'section': 'pilots', 'pilot': pilot.pk}):
                    response = self.client.get(reverse(f'{namespace}:roster'), query)
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, '<h1 class="node-editor-title">Edit Pilot Roster</h1>', html=True)
                    self.assertNotContains(response, 'Edit Pilot, Airspace & Code Roster')
                    self.assertContains(response, 'id="pilot-roster-form"')
                    self.assertContains(response, '<strong>Pilot Contrast</strong>', html=True)
                    self.assertContains(response, 'Section Lead')
                    self.assertNotContains(response, 'Current through')
                    self.assertNotContains(response, 'currency_valid_until')
                    self.assertNotContains(response, 'Currency valid until')

    def test_pilot_roster_saves_without_editing_legacy_currency_dates(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    pilot = Pilot.objects.create(name='Pilot With Existing Date', currency_valid_until=self.day)
                    qualification = PilotQualification.objects.get(key=Pilot.SECTION_LEAD)
                url = reverse(f'{namespace}:roster')
                values = {
                    'form_type': 'pilot', 'section': 'pilots', 'name': 'Updated Pilot',
                    'qualification': qualification.pk, 'color': '#123456',
                    'currency_valid_until': '2099-01-01',
                }
                self.assertEqual(self.client.post(url, {**values, 'pilot_id': pilot.pk}).status_code, 302)
                pilot.refresh_from_db()
                self.assertEqual(pilot.name, 'Updated Pilot')
                self.assertEqual(pilot.currency_valid_until, self.day)
                self.assertEqual(self.client.post(url, {**values, 'name': 'New Pilot Without Date'}).status_code, 302)
                with unit_scope(slug):
                    self.assertIsNone(Pilot.objects.get(name='New Pilot Without Date').currency_valid_until)

    def test_duties_editor_has_a_specific_heading(self):
        for namespace in ('events', 'vmfa-121'):
            with self.subTest(namespace=namespace):
                response = self.client.get(reverse(f'{namespace}:roster'), {'section': 'duties'})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, '<h1 class="node-editor-title">Edit Duties &amp; Snivs</h1>', html=True)
                self.assertContains(response, 'class="events-page events-node-editor-page duties-roster-page"')
                self.assertNotContains(response, 'Edit Pilot, Airspace & Code Roster')
                self.assertContains(response, 'id="code-roster-form"')
                other = self.client.get(reverse(f'{namespace}:roster'), {'section': 'pilots'})
                self.assertNotContains(other, 'duties-roster-page')

    def test_simulator_editor_has_a_specific_heading_and_card_contrast_scope(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    ScheduleCode.objects.create(code='SIM-VISUAL', label='Simulator Training', code_type=ScheduleCode.SIMULATOR)
                response = self.client.get(reverse(f'{namespace}:roster'), {'section': 'simulators'})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, '<h1 class="node-editor-title">Edit Simulator Codes</h1>', html=True)
                self.assertContains(response, 'class="events-page events-node-editor-page simulator-roster-page"')
                self.assertNotContains(response, 'Edit Pilot, Airspace & Code Roster')
                self.assertContains(response, 'SIM-VISUAL')
                self.assertContains(response, 'Simulator Training')
                self.assertContains(response, 'class="events-roster-item"')
                other = self.client.get(reverse(f'{namespace}:roster'), {'section': 'pilots'})
                self.assertNotContains(other, 'simulator-roster-page')

    def test_flight_code_editor_heading_and_card_contrast_scope(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    code = ScheduleCode.objects.create(
                        code='FLIGHT-VISUAL', label='Flight Training', code_type=ScheduleCode.EVENT,
                        stage='Training Stage', notes='Flight code notes',
                    )
                for query in ({'section': 'codes'}, {'section': 'codes', 'code': code.pk}):
                    response = self.client.get(reverse(f'{namespace}:roster'), query)
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, '<h1 class="node-editor-title">Edit Flight Codes</h1>', html=True)
                    self.assertContains(response, 'class="events-page events-node-editor-page flight-codes-roster-page"')
                    self.assertContains(response, '<strong>FLIGHT-VISUAL</strong>', html=True)
                    self.assertContains(response, 'Training Stage')
                    self.assertContains(response, 'Flight code notes')
                    self.assertNotContains(response, 'Edit Pilot, Airspace & Code Roster')
                other = self.client.get(reverse(f'{namespace}:roster'), {'section': 'pilots'})
                self.assertNotContains(other, 'flight-codes-roster-page')

    def test_s2_editor_has_a_specific_heading(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    code = ScheduleCode.objects.create(code='S2-TEST', label='Intel Brief', notes='Planning notes', code_type=ScheduleCode.S2)
                for query in ({'section': 's2'}, {'section': 's2', 'code': code.pk}):
                    response = self.client.get(reverse(f'{namespace}:roster'), query)
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, '<h1 class="node-editor-title">Edit S-2 Nodes</h1>', html=True)
                    self.assertNotContains(response, 'Edit Pilot, Airspace & Code Roster')
                    self.assertContains(response, '<strong>Intel Brief</strong>', html=True)
                    self.assertContains(response, 'Planning notes')

    def test_node_editors_share_card_contrast_without_restyling_schedules(self):
        editors = (
            ('roster', {'section': 's2'}), ('roster', {'section': 's4'}),
            ('roster', {'section': 's5'}), ('roster', {'section': 's6'}),
            ('external-agencies', {'shop': 's3'}), ('external-agencies', {'shop': 's4'}),
            ('maintenance-plan-nodes', {}), ('battle-rhythm', {}), ('currency-rules', {}),
            ('month-nodes', {'type': 'flight_window'}), ('month-nodes', {'type': 'event'}),
            ('month-flows', {'type': 'exercise'}), ('month-flows', {'type': 'frag'}), ('rosters', {}),
        )
        for namespace in ('events', 'vmfa-121'):
            for page, query in editors:
                with self.subTest(namespace=namespace, page=page, query=query):
                    self.assertContains(self.client.get(reverse(f'{namespace}:{page}'), query), 'events-node-editor-page')
            for page in ('home', 'month', 'maintenance-control', 'maintenance-month', 'maintenance-parking-plan', 'working-flight-schedule'):
                with self.subTest(namespace=namespace, schedule=page):
                    self.assertNotContains(self.client.get(reverse(f'{namespace}:{page}')), 'events-node-editor-page')

    def test_all_roster_editors_use_specific_headings_instead_of_generic_title(self):
        headings = {
            'pilots': 'Edit Pilot Roster', 'airspace': 'Edit Airspace',
            'airspace_options': 'Edit Airspace Options', 'airports': 'Edit Airports',
            'duties': 'Edit Duties &amp; Snivs', 'simulators': 'Edit Simulator Codes',
            'codes': 'Edit Flight Codes', 'snivs': 'Edit SNIV Types', 'mx': 'Edit MX Nodes',
            's2': 'Edit S-2 Nodes', 's4': 'Edit S-4 Nodes', 's5': 'Edit S-5 Nodes', 's6': 'Edit S-6 Nodes',
        }
        for namespace in ('events', 'vmfa-121'):
            for section, heading in headings.items():
                with self.subTest(namespace=namespace, section=section):
                    response = self.client.get(reverse(f'{namespace}:roster'), {'section': section})
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, f'<h1 class="node-editor-title">{heading}</h1>', html=True)
                    self.assertNotContains(response, 'Edit Pilot, Airspace & Code Roster')
                    self.assertNotContains(response, 'Edit Pilot, Airspace &amp; Code Roster')

    def test_node_editors_keep_controls_without_visible_page_banners(self):
        cases = (
            ('roster', {'section': 'mx'}), ('external-agencies', {}), ('battle-rhythm', {}),
            ('currency-rules', {}), ('maintenance-plan-nodes', {}),
            ('month-nodes', {'type': 'flight_window'}),
            ('month-flows', {'type': 'exercise'}), ('month-flows', {'type': 'flight_window'}),
            ('rosters', {}),
        )
        for namespace in ('events', 'vmfa-121'):
            for page, query in cases:
                with self.subTest(namespace=namespace, page=page, query=query):
                    response = self.client.get(reverse(f'{namespace}:{page}'), query)
                    self.assertContains(response, '<h1 class="node-editor-title">')
                    self.assertNotContains(response, 'class="events-kicker"')
                    self.assertNotContains(response, 'class="events-lead"')
                    self.assertContains(response, '<form')
                    self.assertContains(response, 'type="submit"')
                    self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_existing_routes_and_schedule_remain_vmfa_242(self):
        response = self.client.get(reverse('events:month'), {'month': self.day.strftime('%Y-%m')})
        self.assertContains(response, 'Original VMFA-242 Flow')
        self.assertContains(response, 'href="/maintenance-control/"')
        self.assertEqual(response.context['scheduling_unit'].slug, DEFAULT_UNIT)
        self.assertEqual(self.flow.unit, DEFAULT_UNIT)
        self.assertEqual(self.mx_node.unit, DEFAULT_UNIT)

    def test_other_units_can_use_same_aircraft_number_and_flow_day(self):
        with unit_scope('vmfa-121'):
            aircraft = MaintenanceAircraft.objects.create(side_number='101')
            flow = MonthlyFlightFlow.objects.create(
                month=self.day.replace(day=1), flow_date=self.day,
                title='VMFA-121 Flow', start_time=time(8),
            )
            self.assertEqual(aircraft.unit, 'vmfa-121')
            self.assertEqual(list(MaintenanceAircraft.objects.values_list('pk', flat=True)), [aircraft.pk])
            self.assertEqual(list(MonthlyFlightFlow.objects.values_list('pk', flat=True)), [flow.pk])
        self.assertEqual(list(MaintenanceAircraft.objects.values_list('pk', flat=True)), [self.aircraft.pk])
        self.assertEqual(list(MonthlyFlightFlow.objects.values_list('pk', flat=True)), [self.flow.pk])

    def test_monthly_creation_and_response_links_stay_in_selected_unit(self):
        with unit_scope('vmfa-121'):
            preset = MonthlyFlowPreset.objects.create(title='121 Flow', start_time=time(8))
        response = self.client.post(self.unit_url('vmfa-121', 'month-drop-node'), {
            'flow_date': self.day.isoformat(), 'preset_id': preset.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['flow']['edit_url'].startswith('/units/vmfa-121/'))
        flow = MonthlyFlightFlow.all_units.get(pk=response.json()['flow']['id'])
        self.assertEqual(flow.unit, 'vmfa-121')
        self.assertEqual(MonthlyFlightFlow.objects.count(), 1)
        self.assertEqual(self.client.post(self.unit_url('vmfa-121', 'month-drop-node'), {
            'flow_date': self.day.isoformat(), 'preset_id': self.preset.pk,
        }).status_code, 404)

    def test_mx_creation_uses_selected_units_aircraft(self):
        with unit_scope('vmfa-121'):
            aircraft = MaintenanceAircraft.objects.create(side_number='101')
        response = self.client.post(self.unit_url('vmfa-121', 'maintenance-plan-drop'), {
            'plan_date': self.day.isoformat(), 'start_time': '09:30',
            'aircraft_id': aircraft.pk, 'readiness_key': 'pmc',
        })
        self.assertEqual(response.status_code, 200)
        node = MaintenancePlanNode.all_units.get(pk=response.json()['node']['id'])
        self.assertEqual(node.unit, 'vmfa-121')
        self.assertEqual(node.aircraft_id, aircraft.pk)
        self.assertEqual(MaintenancePlanNode.objects.count(), 1)

    def test_weekly_creation_and_removal_stay_with_selected_unit(self):
        response = self.client.post(self.unit_url('vmfa-121', 'schedule-drop'), {
            'date': self.day.isoformat(), 'time': '08:00',
            'node_type': 'notes', 'lane': 'roster',
        })
        self.assertEqual(response.status_code, 200)
        assignment_id = response.json()['assignment_id']
        assignment = ScheduleAssignment.all_units.get(pk=assignment_id)
        self.assertEqual(assignment.unit, 'vmfa-121')
        self.assertEqual(ScheduleAssignment.objects.count(), 1)
        self.assertEqual(self.client.post(self.unit_url('vmfa-121', 'schedule-delete-node'), {
            'assignment_id': assignment_id,
        }).status_code, 200)
        self.assertFalse(ScheduleAssignment.all_units.filter(pk=assignment_id).exists())
        self.assertTrue(ScheduleAssignment.objects.filter(pk=self.assignment.pk).exists())

    def test_unit_cannot_move_resize_or_delete_other_units_nodes(self):
        requests = (
            ('schedule-drop', {'assignment_id': self.assignment.pk, 'date': self.day.isoformat(), 'time': '10:00', 'lane': 'roster'}),
            ('schedule-delete-node', {'assignment_id': self.assignment.pk}),
            ('month-update-node', {'flow_id': self.flow.pk, 'flow_date': self.day.isoformat()}),
            ('maintenance-plan-delete', {'node_id': self.mx_node.pk}),
            ('maintenance-plan-resize', {'node_id': self.mx_node.pk, 'end_time': '12:00'}),
            ('maintenance-plan-drop', {'aircraft_id': self.aircraft.pk, 'plan_date': self.day.isoformat(), 'start_time': '09:00', 'readiness_key': 'fmc'}),
        )
        for page, values in requests:
            with self.subTest(page=page):
                self.assertEqual(self.client.post(self.unit_url('vmfa-121', page), values).status_code, 404)
        self.assertTrue(ScheduleAssignment.objects.filter(pk=self.assignment.pk).exists())
        self.assertTrue(MonthlyFlightFlow.objects.filter(pk=self.flow.pk).exists())
        self.assertTrue(MaintenancePlanNode.objects.filter(pk=self.mx_node.pk).exists())

    def test_create_event_redirect_remains_in_unit_and_requests_do_not_leak_scope(self):
        response = self.client.post(self.unit_url('vmfa-121', 'create'), {
            'title': 'Support movement', 'description': '', 'location': '',
            'start_time': self.day.isoformat() + 'T08:00',
            'end_time': self.day.isoformat() + 'T09:00',
        })
        self.assertRedirects(response, '/units/vmfa-121/', fetch_redirect_response=False)
        self.assertEqual(current_unit_slug(), DEFAULT_UNIT)
        response = self.client.get(reverse('events:home'), {'week': self.day.isoformat()})
        self.assertEqual(response.context['scheduling_unit'].slug, DEFAULT_UNIT)
        self.assertContains(response, 'Original VMFA-242 Flight')

    def test_model_choice_querysets_resolve_for_the_current_unit(self):
        category = MonthlyNodeCategory.objects.create(name='Shared Name')
        choice_form = modelform_factory(MonthlyFlowPreset, fields=('category',))
        with unit_scope('vmfa-121'):
            other = MonthlyNodeCategory.objects.create(name='Shared Name')
            form = choice_form()
            choices = list(form.fields['category'].queryset.values_list('pk', flat=True))
            self.assertIn(other.pk, choices)
            self.assertNotIn(category.pk, choices)
            duplicate = MonthlyNodeCategoryForm(data={'name': 'Shared Name', 'color': '#123456'})
            self.assertFalse(duplicate.is_valid())
            with self.assertRaises(ValidationError):
                ScheduleAssignment.objects.create(
                    schedule_date=self.day, start_time=time(8), end_time=time(9), pilot=self.pilot,
                )
        self.assertEqual(MonthlyNodeCategory.objects.get(name='Shared Name').pk, category.pk)

    def test_working_edits_with_same_key_are_independent(self):
        for unit, value in ((DEFAULT_UNIT, '242 edit'), ('vmfa-121', '121 edit')):
            with unit_scope(unit):
                WorkingFlightScheduleCell.objects.create(
                    schedule_date=self.day, section='flights', row_key='manual-1',
                    field_name='notes', value=value,
                )
        self.assertEqual(WorkingFlightScheduleCell.objects.get(row_key='manual-1').value, '242 edit')
        with unit_scope('vmfa-121'):
            self.assertEqual(WorkingFlightScheduleCell.objects.get(row_key='manual-1').value, '121 edit')

    def test_document_exports_show_the_selected_unit(self):
        response = self.client.get(self.unit_url('vmfa-121', 'daily-word'), {'week': self.day.isoformat()})
        self.assertIn('VMFA-121-Daily-Schedule', response['Content-Disposition'])
        with zipfile.ZipFile(io.BytesIO(response.content)) as document:
            body = document.read('word/document.xml').decode()
            self.assertIn('MARINE FIGHTER ATTACK SQUADRON 121', body)
            self.assertNotIn('Original VMFA-242 Flight', body)

    def test_template_copy_keeps_existing_records_and_excludes_operational_data(self):
        category = MonthlyNodeCategory.objects.create(name='Planning')
        self.preset.category = category
        self.preset.save()
        template = MaintenancePlanTemplate.objects.create(title='Engine inspection')
        ScheduleCode.objects.create(code='TEST', label='Training', code_type='event')
        Personnel.objects.create(name='VMFA-242 Person')
        source = MonthlyFlowPreset.objects.filter(pk=self.preset.pk).values().get()
        historical_apps = MigrationExecutor(connection).loader.project_state().apps
        migration = importlib.import_module('events.migrations.0043_unit_planning_templates')
        migration.copy_planning_templates(historical_apps, SimpleNamespace(connection=connection))
        self.assertEqual(MonthlyFlowPreset.objects.filter(pk=self.preset.pk).values().get(), source)
        for unit in SCHEDULING_UNITS:
            if unit.slug == DEFAULT_UNIT:
                continue
            with unit_scope(unit.slug):
                clone = MonthlyFlowPreset.objects.get(title=self.preset.title)
                self.assertNotEqual(clone.pk, self.preset.pk)
                self.assertEqual(clone.category.unit, unit.slug)
                self.assertEqual(clone.category.name, category.name)
                self.assertEqual(MaintenancePlanTemplate.objects.get().title, template.title)
                self.assertFalse(Pilot.objects.exists())
                self.assertFalse(Personnel.objects.exists())
                self.assertFalse(ScheduleAssignment.objects.exists())
                self.assertFalse(MaintenanceAircraft.objects.exists())
