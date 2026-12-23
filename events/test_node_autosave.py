from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import AirspaceSubSelection, Pilot, ScheduleAssignment, ScheduleCode
from .units import unit_scope


class NodeAutoSaveTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='node-autosave-admin')
        self.client.force_login(self.admin)
        self.day = timezone.localdate() + timedelta(days=1)

    def test_simulator_inputs_save_without_an_apply_action(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug), unit_scope(slug):
                pilot = Pilot.objects.create(name='Simulator Pilot')
                code = ScheduleCode.objects.create(code='SIM', label='Simulator Training', code_type=ScheduleCode.SIMULATOR)
                node = ScheduleAssignment.objects.create(
                    schedule_date=self.day, lane=ScheduleAssignment.SIMULATOR,
                    title='Simulator', start_time=time(8), end_time=time(9),
                )
            response = self.client.post(reverse(f'{namespace}:schedule-apply-node'), {
                'assignment_id': node.pk, 'pilot_id': pilot.pk, 'code_id': code.pk,
                'brief_hours': '0.5', 'debrief_hours': '0.2',
            })
            self.assertEqual(response.status_code, 200)
            node.refresh_from_db()
            self.assertEqual(node.pilot_id, pilot.pk)
            self.assertEqual(node.code_id, code.pk)
            self.assertEqual(float(node.brief_hours_override), 0.5)
            self.assertEqual(float(node.debrief_hours_override), 0.2)

    def test_meeting_inputs_save_without_an_apply_action(self):
        node = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.MEETING,
            title='One Time Meeting', start_time=time(8), end_time=time(9),
        )
        response = self.client.post(reverse('events:schedule-apply-node'), {
            'assignment_id': node.pk, 'title': 'Planning', 'start_time': '10:00', 'end_time': '11:30',
            'meeting_attendees': 'Person One, Person Two', 'meeting_poc': 'Person One', 'notes': 'Agenda',
        })
        self.assertEqual(response.status_code, 200)
        node.refresh_from_db()
        self.assertEqual(node.title, 'Planning')
        self.assertEqual((node.start_time, node.end_time), (time(10), time(11, 30)))
        self.assertEqual(node.meeting_attendees, 'Person One, Person Two')
        self.assertEqual(node.meeting_poc, 'Person One')
        self.assertEqual(node.notes, 'Agenda')

    def test_airspace_status_and_options_save_and_can_be_cleared(self):
        code = ScheduleCode.objects.create(code='AREA', label='Training Area', code_type=ScheduleCode.AIRSPACE)
        options = [AirspaceSubSelection.objects.create(airspace=code, name=name) for name in ('North', 'South')]
        node = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.AIRSPACE,
            code=code, start_time=time(8), end_time=time(9),
        )
        url = reverse('events:schedule-airspace-subselection')
        for status, selected in (('reserved', options), ('approved', options[1:]), ('', [])):
            response = self.client.post(url, {
                'assignment_id': node.pk, 'airspace_status': status or 'unreserved',
                'subselection_ids': ','.join(str(option.pk) for option in selected),
            })
            self.assertEqual(response.status_code, 200)
            node.refresh_from_db()
            self.assertEqual(node.airspace_status, status or 'unreserved')
            self.assertEqual(set(node.airspace_subselections.values_list('pk', flat=True)), {option.pk for option in selected})

    def test_editors_have_no_apply_buttons_and_viewers_cannot_autosave(self):
        for namespace in ('events', 'vmfa-121'):
            response = self.client.get(reverse(f'{namespace}:home'))
            self.assertContains(response, 'js/schedule-node-autosave.js')
            for old_control in ('pilot-detail-node-apply', 'pilot-detail-airspace-apply', 'pilot-airspace-apply'):
                self.assertNotContains(response, old_control)
        self.client.force_login(get_user_model().objects.create_user(username='node-autosave-viewer'))
        for namespace in ('events', 'vmfa-121'):
            response = self.client.get(reverse(f'{namespace}:home'))
            self.assertNotContains(response, 'js/schedule-node-autosave.js')
            for page in ('schedule-apply-node', 'schedule-airspace-subselection'):
                self.assertEqual(self.client.post(reverse(f'{namespace}:{page}'), {}).status_code, 403)

    def test_airspace_notes_save_reload_and_clear_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    code = ScheduleCode.objects.create(
                        code='NOTES', label='Airspace Notes', code_type=ScheduleCode.AIRSPACE,
                        notes='Reusable definition',
                    )
                    option = AirspaceSubSelection.objects.create(airspace=code, name='North')
                    node = ScheduleAssignment.objects.create(
                        schedule_date=self.day, lane=ScheduleAssignment.AIRSPACE,
                        code=code, start_time=time(8), end_time=time(9),
                    )
                url = reverse(f'{namespace}:schedule-airspace-subselection')
                values = {'assignment_id': node.pk, 'subselection_ids': str(option.pk), 'airspace_status': 'reserved'}
                notes = 'Coordinate with control.\nCeiling < 15000; keep "North" clear.'
                response = self.client.post(url, {**values, 'notes': notes})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['item']['notes'], notes)
                node.refresh_from_db()
                self.assertEqual(node.notes, notes)
                self.assertEqual(node.airspace_status, 'reserved')
                with unit_scope(slug):
                    self.assertEqual(list(node.airspace_subselections.values_list('pk', flat=True)), [option.pk])
                code.refresh_from_db()
                self.assertEqual(code.notes, 'Reusable definition')
                page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                self.assertContains(page, 'pilot-detail-airspace-notes')
                self.assertContains(page, 'Coordinate with control.')
                self.assertContains(page, 'Ceiling &lt; 15000; keep &quot;North&quot; clear.')
                self.assertEqual(self.client.post(url, values).status_code, 200)
                node.refresh_from_db()
                self.assertEqual(node.notes, notes)
                self.assertEqual(self.client.post(url, {**values, 'notes': ''}).status_code, 200)
                node.refresh_from_db()
                self.assertEqual(node.notes, '')

    def test_airspace_notes_respect_validation_and_unit_access(self):
        code = ScheduleCode.objects.create(code='CHECK', label='Airspace Check', code_type=ScheduleCode.AIRSPACE)
        node = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.AIRSPACE,
            code=code, start_time=time(8), end_time=time(9), notes='Original',
        )
        values = {'assignment_id': node.pk, 'notes': 'Must not save'}
        url = reverse('events:schedule-airspace-subselection')
        self.assertEqual(self.client.post(url, {**values, 'airspace_status': 'invalid'}).status_code, 400)
        self.assertEqual(self.client.post(reverse('vmfa-121:schedule-airspace-subselection'), values).status_code, 404)
        viewer = get_user_model().objects.create_user(username='airspace-notes-viewer')
        self.client.force_login(viewer)
        self.assertEqual(self.client.post(url, values).status_code, 403)
        node.refresh_from_db()
        self.assertEqual(node.notes, 'Original')

    def test_airspace_notes_control_cannot_edit_other_node_types(self):
        node = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.SIMULATOR,
            start_time=time(8), end_time=time(9), notes='Original simulator notes',
        )
        response = self.client.post(reverse('events:schedule-airspace-subselection'), {
            'assignment_id': node.pk, 'notes': 'Must not save',
        })
        self.assertEqual(response.status_code, 400)
        node.refresh_from_db()
        self.assertEqual(node.notes, 'Original simulator notes')

    def test_sniv_notes_save_reload_and_clear_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    pilot = Pilot.objects.create(name='SNIV Pilot')
                    code = ScheduleCode.objects.create(
                        code='SNIV', label='Leave', code_type=ScheduleCode.SNIV, notes='Preset notes',
                    )
                    nodes = [ScheduleAssignment.objects.create(
                        schedule_date=self.day, lane=ScheduleAssignment.PLANNED_FLOW,
                        title=code.label if preset else 'SNIV', code=code if preset else None,
                        pilot=pilot, start_time=time(8), end_time=time(9), notes='Original',
                    ) for preset in (True, False)]
                url = reverse(f'{namespace}:schedule-planned-flow')
                for node in nodes:
                    notes = 'Leave request.\nContact < control > before return.'
                    response = self.client.post(url, {'assignment_id': node.pk, 'notes': notes})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()['item']['notes'], notes)
                    self.assertTrue(response.json()['item']['is_sniv'])
                    node.refresh_from_db()
                    self.assertEqual(node.notes, notes)
                    self.assertEqual(node.pilot_id, pilot.pk)
                    self.assertEqual((node.start_time, node.end_time), (time(8), time(9)))
                    page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                    self.assertContains(page, 'pilot-detail-sniv-notes')
                    self.assertContains(page, 'data-is-sniv="true"')
                    self.assertContains(page, 'Contact &lt; control &gt; before return.')
                    self.assertEqual(self.client.post(url, {'assignment_id': node.pk, 'notes': ''}).status_code, 200)
                    node.refresh_from_db()
                    self.assertEqual(node.notes, '')
                code.refresh_from_db()
                self.assertEqual(code.notes, 'Preset notes')

    def test_sniv_pilot_changes_preserve_custom_notes(self):
        code = ScheduleCode.objects.create(code='SNIV', label='Leave', code_type=ScheduleCode.SNIV, notes='Preset')
        pilot = Pilot.objects.create(name='New SNIV Pilot')
        node = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.PLANNED_FLOW, title='Leave', code=code,
            start_time=time(8), end_time=time(9), notes='Custom notes',
        )
        url = reverse('events:schedule-planned-flow')
        for values, expected in (({'pilot_id': pilot.pk, 'duty_code_id': code.pk}, 'Custom notes'),
                                 ({'pilot_id': '', 'notes': 'Revised notes'}, 'Revised notes')):
            self.assertEqual(self.client.post(url, {'assignment_id': node.pk, **values}).status_code, 200)
            node.refresh_from_db()
            self.assertEqual(node.notes, expected)
            self.assertEqual(node.pilot_id, pilot.pk if values['pilot_id'] else None)
            self.assertEqual(node.code_id, code.pk)

    def test_sniv_notes_cannot_change_other_node_types_or_units(self):
        url = reverse('events:schedule-planned-flow')
        pilot = Pilot.objects.create(name='Must Not Assign')
        for lane in (ScheduleAssignment.PLANNED_FLOW, ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
            node = ScheduleAssignment.objects.create(
                schedule_date=self.day, lane=lane, title='Other node',
                start_time=time(8), end_time=time(9), notes='Original',
            )
            self.assertEqual(self.client.post(url, {
                'assignment_id': node.pk, 'pilot_id': pilot.pk, 'notes': 'Must not save',
            }).status_code, 400)
            node.refresh_from_db()
            self.assertEqual(node.notes, 'Original')
            self.assertIsNone(node.pilot_id)
        sniv = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.PLANNED_FLOW, title='SNIV',
            start_time=time(8), end_time=time(9), notes='Original',
        )
        values = {'assignment_id': sniv.pk, 'notes': 'Must not save'}
        self.assertEqual(self.client.post(reverse('vmfa-121:schedule-planned-flow'), values).status_code, 404)
        self.client.force_login(get_user_model().objects.create_user(username='sniv-notes-viewer'))
        self.assertEqual(self.client.post(url, values).status_code, 403)
        sniv.refresh_from_db()
        self.assertEqual(sniv.notes, 'Original')
