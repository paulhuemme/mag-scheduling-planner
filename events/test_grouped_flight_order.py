from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Pilot, PilotQualification, ScheduleAssignment, ScheduleCode
from .schedule_docx import build_flight_row_entries
from .units import unit_scope
from .views import assign_stack_rows, build_schedule_item, build_timeline, build_working_flight_row_entries


class GroupedFlightOrderTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='group-order-admin')
        self.client.force_login(self.admin)
        self.day = date(2026, 10, 18)
        self.enterContext(patch('events.views.build_current_sun_events', return_value=[]))
        self.enterContext(patch('events.views.build_current_flight_weather_rows', return_value=[]))

    def flights(self, grouped=True, lane='flights'):
        qualifications = {qual.key: qual for qual in PilotQualification.objects.all()}
        pilots = [
            Pilot.objects.create(name='Robo', qualification=qualifications[Pilot.WTI]),
            Pilot.objects.create(name='Gump'),
            Pilot.objects.create(name='Sicario', qualification=qualifications[Pilot.DIVISION_LEAD]),
        ]
        code = ScheduleCode.objects.create(code='2201', code_type=ScheduleCode.EVENT if lane == 'flights' else ScheduleCode.SIMULATOR)
        nodes = [ScheduleAssignment.objects.create(
            schedule_date=self.day, start_time=time(8), end_time=time(10), lane=lane,
            code=code, group_key='manual-order' if grouped else '', group_order=index if grouped else 0,
            vertical_row=index + 1,
        ) for index in range(3)]
        return nodes, pilots

    def assert_visual_order(self, nodes):
        items = assign_stack_rows([build_schedule_item(node, build_timeline()) for node in reversed(nodes)])
        ordered = sorted(items, key=lambda item: item['stack_row'])
        self.assertEqual([item['id'] for item in ordered], [node.pk for node in nodes])

    def test_assigning_names_never_changes_group_positions_in_either_unit(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                nodes, pilots = self.flights()
                for index, (node, pilot) in enumerate(zip(nodes, pilots)):
                    response = self.client.post(reverse(f'{namespace}:schedule-apply-node'), {
                        'assignment_id': node.pk, 'pilot_id': pilot.pk,
                    })
                    self.assertEqual(response.status_code, 200, response.content)
                    for position, member in enumerate(nodes):
                        member.refresh_from_db()
                        self.assertEqual(member.group_order, position)
                        self.assertEqual(member.pilot_id, pilots[position].pk if position <= index else None)
                    self.assert_visual_order(nodes)
                for user in (self.admin, get_user_model().objects.create_user(username=f'{unit}-order-viewer')):
                    self.client.force_login(user)
                    page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                    flights = next(lane for lane in page.context['s3_schedule_lanes'] if lane['key'] == 'flights')
                    items = sorted([item for item in flights['items'] if item['id'] in {node.pk for node in nodes}], key=lambda item: item['stack_row'])
                    self.assertEqual([item['pilot_name'] for item in items], ['Robo', 'Gump', 'Sicario'])
                    self.assertContains(page, 'data-group-order="2"')
                self.client.force_login(self.admin)

    def test_grouping_and_overlay_do_not_promote_higher_qualifications(self):
        for unit, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit), unit_scope(unit):
                nodes, pilots = self.flights(grouped=False)
                for node, pilot in zip(nodes, pilots):
                    node.pilot = pilot
                    node.save()
                for endpoint in ('schedule-group-selected', 'schedule-overlay-selected', 'schedule-group-selected'):
                    response = self.client.post(reverse(f'{namespace}:{endpoint}'), {
                        'assignment_ids': ','.join(str(node.pk) for node in reversed(nodes)),
                    })
                    self.assertEqual(response.status_code, 200, response.content)
                    for position, node in enumerate(nodes):
                        node.refresh_from_db()
                        self.assertEqual(node.group_order, position)
                        self.assertEqual(node.pilot_id, pilots[position].pk)
                self.assert_visual_order(nodes)

    def test_changing_a_pilots_qualification_does_not_reorder_the_group(self):
        nodes, pilots = self.flights()
        for node, pilot in zip(nodes, pilots):
            node.pilot = pilot
            node.save()
        self.assert_visual_order(nodes)
        pilots[1].qualification = PilotQualification.objects.get(key=Pilot.WTI)
        pilots[1].save()
        for node in nodes:
            node.refresh_from_db()
        self.assert_visual_order(nodes)

    def test_stored_order_matches_working_schedule_and_word_export_order(self):
        nodes, pilots = self.flights()
        for node, pilot in zip(nodes, pilots):
            node.pilot = pilot
            node.save()
        nodes[0].group_order, nodes[2].group_order = 2, 0
        nodes[0].save()
        nodes[2].save()
        expected = [nodes[2], nodes[1], nodes[0]]
        self.assert_visual_order(expected)
        self.assertEqual([entry['assignment'].pilot.name for entry in build_flight_row_entries(nodes)], ['Sicario', 'Gump', 'Robo'])
        self.assertEqual([entry['assignment'].pilot.name for entry in build_working_flight_row_entries(nodes)], ['Sicario', 'Gump', 'Robo'])

    def test_simulator_group_uses_stored_order_too(self):
        nodes, pilots = self.flights(lane='simulator')
        for node, pilot in zip(nodes, pilots):
            node.pilot = pilot
            node.save()
        self.assert_visual_order(nodes)
