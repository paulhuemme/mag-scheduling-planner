from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import DefaultMeeting, ExternalAgency, Pilot, RosterEvent, RosterEventMember, ScheduleAssignment, ScheduleCode
from .units import unit_scope


class ConflictHighlightTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='conflict-admin'))
        self.day = timezone.localdate() + timedelta(days=2)
        self.pilot = Pilot.objects.create(name='Conflict Pilot')

    def node(self, start=time(8), end=time(9), **values):
        fields = {
            'schedule_date': self.day, 'lane': ScheduleAssignment.FLIGHTS,
            'pilot': self.pilot, 'title': 'Same Title', 'start_time': start, 'end_time': end,
        }
        fields.update(values)
        return ScheduleAssignment.objects.create(**fields)

    def check(self, namespace='events', day=None):
        response = self.client.get(reverse(f'{namespace}:schedule-conflicts'), {'date': (day or self.day).isoformat()})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def assert_nodes(self, result, *nodes):
        self.assertEqual(set(result['conflicting_node_keys']), {f'assignment:{node.pk}' for node in nodes})

    def test_duplicate_titles_identify_only_the_conflicting_nodes(self):
        first = self.node()
        second = self.node(time(8, 30), time(9, 30), lane=ScheduleAssignment.SIMULATOR)
        self.node(pilot=Pilot.objects.create(name='Different Pilot'))
        result = self.check()
        self.assertFalse(result['ok'])
        self.assert_nodes(result, first, second)
        self.assertEqual(result['violations'][0]['node_keys'], [f'assignment:{first.pk}', f'assignment:{second.pk}'])

    def test_nested_overlaps_include_every_affected_node(self):
        long = self.node(time(8), time(12))
        early = self.node(time(8, 30), time(9))
        late = self.node(time(10), time(11))
        result = self.check()
        self.assert_nodes(result, long, early, late)
        self.assertEqual(len(result['violations']), 2)

    def test_touching_time_boundaries_are_not_conflicts(self):
        self.node()
        self.node(time(9), time(10))
        result = self.check()
        self.assertTrue(result['ok'])
        self.assert_nodes(result)

    def test_secondary_pilots_are_included(self):
        first = self.node()
        second = self.node(pilot=None, secondary_pilot=self.pilot)
        self.assert_nodes(self.check(), first, second)

    def test_external_agency_overlaps_identify_their_nodes(self):
        agency = ExternalAgency.objects.create(name='Shared Agency')
        first = self.node(pilot=None, external_agency=agency)
        second = self.node(time(8, 30), time(9, 30), pilot=None, external_agency=agency)
        self.node(pilot=None, external_agency=ExternalAgency.objects.create(name='Other Agency'))
        result = self.check()
        self.assert_nodes(result, first, second)
        self.assertEqual(result['violations'][0]['type'], 'External Agency Conflict')

    def test_recurring_meetings_use_distinct_keys_even_with_the_same_numeric_id(self):
        flight = self.node(id=777)
        meeting = DefaultMeeting.objects.create(
            id=777, title='Pilot Meeting', start_time=time(8, 30), end_time=time(9, 30),
            attendees=self.pilot.name,
        )
        result = self.check()
        self.assertEqual(set(result['conflicting_node_keys']), {f'assignment:{flight.pk}', f'meeting:{meeting.pk}'})

    def test_the_same_person_in_multiple_fields_does_not_conflict_with_their_own_node(self):
        meeting = self.node(lane=ScheduleAssignment.MEETING, meeting_attendees=self.pilot.name, meeting_poc=self.pilot.name)
        self.assert_nodes(self.check())
        flight = self.node()
        result = self.check()
        self.assert_nodes(result, meeting, flight)
        self.assertEqual(len(result['violations']), 1)

    def test_roster_member_conflicts_identify_the_roster_node(self):
        roster = RosterEvent.objects.create(
            title='Roster', start_time=timezone.make_aware(datetime.combine(self.day, time(8))),
            end_time=timezone.make_aware(datetime.combine(self.day, time(9))),
        )
        RosterEventMember.objects.create(roster_event=roster, pilot=self.pilot)
        roster_node = self.node(lane=ScheduleAssignment.ROSTER, pilot=None, notes=f'ROSTER_EVENT:{roster.pk}')
        flight = self.node()
        self.assert_nodes(self.check(), roster_node, flight)

    def test_previous_day_duty_restrictions_identify_only_todays_node(self):
        code = ScheduleCode.objects.create(code='GDO', label='GDO', code_type=ScheduleCode.DUTY)
        self.node(schedule_date=self.day - timedelta(days=1), lane=ScheduleAssignment.PLANNED_FLOW, code=code)
        flight = self.node()
        result = self.check()
        self.assert_nodes(result, flight)
        self.assertEqual(result['violations'][0]['type'], 'GDO/SDO Next-Day Restriction')

    def test_brief_and_debrief_overlaps_are_included(self):
        code = ScheduleCode.objects.create(code='BRIEF', label='Flight', code_type=ScheduleCode.EVENT, brief_hours=1)
        flight = self.node(time(10), time(11), code=code)
        simulator = self.node(time(9), time(9, 30), lane=ScheduleAssignment.SIMULATOR)
        self.assert_nodes(self.check(), flight, simulator)

    def test_results_clear_when_resolved_and_remain_scoped_to_the_unit_and_date(self):
        first = self.node()
        second = self.node(time(8, 30), time(9, 30))
        self.assert_nodes(self.check(), first, second)
        second.start_time, second.end_time = time(10), time(11)
        second.save(update_fields=['start_time', 'end_time'])
        self.assert_nodes(self.check())
        with unit_scope('vmfa-121'):
            pilot = Pilot.objects.create(name='Conflict Pilot')
            other_first = self.node(pilot=pilot)
            other_second = self.node(pilot=pilot)
        self.assert_nodes(self.check('vmfa-121'), other_first, other_second)
        self.assert_nodes(self.check())
        self.assert_nodes(self.check('vmfa-121', self.day + timedelta(days=1)))
