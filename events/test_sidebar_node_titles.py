from datetime import date, datetime, time, timedelta
from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import AirspaceSubSelection, DefaultMeeting, ExternalAgency, Pilot, RosterEvent, ScheduleAssignment, ScheduleCode
from .units import unit_scope


class SidebarNodes(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.depth = 0
        self.sidebar_depth = None
        self.active = None
        self.strong_depth = None
        self.nodes = []
        self.secondary_tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in {'input', 'img', 'br', 'hr', 'meta', 'link', 'source', 'wbr'}:
            return
        self.depth += 1
        attrs = dict(attrs)
        if attrs.get('id') == 'pilotDailySummary':
            self.sidebar_depth = self.depth
        if self.sidebar_depth is None:
            return
        if tag == 'small' or 'pilot-airspace-option-list' in attrs.get('class', '') or 'pilot-node-schedule-status' in attrs.get('class', ''):
            self.secondary_tags.append(tag)
        if attrs.get('data-node-type'):
            self.active = {'depth': self.depth, 'attrs': attrs, 'text': [], 'title': []}
        if self.active and tag == 'strong':
            self.strong_depth = self.depth

    def handle_data(self, data):
        if self.active:
            self.active['text'].append(data)
            if self.strong_depth is not None:
                self.active['title'].append(data)

    def handle_endtag(self, tag):
        if self.depth == self.strong_depth:
            self.strong_depth = None
        if self.active and self.depth == self.active['depth']:
            self.nodes.append(self.active)
            self.active = None
        if self.depth == self.sidebar_depth:
            self.sidebar_depth = None
        self.depth -= 1


class SidebarNodeTitleTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='sidebar-title-admin')
        self.viewer = get_user_model().objects.create_user(username='sidebar-title-viewer')
        self.day = date(2026, 10, 17)
        for slug in ('vmfa-242', 'vmfa-121'):
            with unit_scope(slug):
                pilot = Pilot.objects.create(name='Sidebar Pilot')
                ScheduleAssignment.objects.create(
                    schedule_date=self.day, start_time=time(8), end_time=time(9),
                    lane=ScheduleAssignment.FLIGHTS, pilot=pilot,
                )
                for code_type in (ScheduleCode.S2, ScheduleCode.S4, ScheduleCode.S5, ScheduleCode.S6,
                                  ScheduleCode.DUTY, ScheduleCode.SNIV, ScheduleCode.MX, ScheduleCode.AIRSPACE):
                    code = ScheduleCode.objects.create(
                        code=code_type.upper(), label=f'{code_type} Title', code_type=code_type,
                        notes=f'Extra {code_type} description', default_duration_minutes=120,
                    )
                    if code_type == ScheduleCode.AIRSPACE:
                        AirspaceSubSelection.objects.create(airspace=code, name='Airspace option details')
                for shop in (ExternalAgency.SHOP_S3, ExternalAgency.SHOP_S4):
                    ExternalAgency.objects.create(name=f'{shop} Agency Title', shop=shop)
                DefaultMeeting.objects.create(title='Meeting Title', start_time=time(9), end_time=time(10))
                start = timezone.make_aware(datetime.combine(self.day, time(8)))
                RosterEvent.objects.create(title='Roster Title', description='Extra roster description',
                                           start_time=start, end_time=start + timedelta(hours=1))

    def test_all_sidebar_nodes_contain_only_their_titles_for_admins_and_viewers_in_both_units(self):
        for user in (self.admin, self.viewer):
            self.client.force_login(user)
            for namespace in ('events', 'vmfa-121'):
                with self.subTest(user=user.username, unit=namespace):
                    page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                    self.assertEqual(page.status_code, 200)
                    sidebar = SidebarNodes(page.content.decode())
                    self.assertGreaterEqual(len(sidebar.nodes), 20)
                    self.assertEqual(sidebar.secondary_tags, [])
                    titles = set()
                    for node in sidebar.nodes:
                        title = ' '.join(''.join(node['title']).split())
                        text = ' '.join(''.join(node['text']).split())
                        self.assertTrue(title)
                        self.assertEqual(text, title)
                        titles.add(title)
                    for title in ('Notes', 'Sidebar Pilot', 's2 Title', 's4 Title', 's5 Title', 's6 Title',
                                  'duty Title', 'SNIV', 'AIRSPACE', 'mx Title', 'Flight Event', 'Simulator Event',
                                  'Meeting Title', 'One Time Meeting', 'Roster Title', 's3 Agency Title', 's4 Agency Title'):
                        self.assertIn(title, titles)

    def test_note_nodes_keep_lane_and_drag_attributes_without_the_schedule_note_description(self):
        self.client.force_login(self.admin)
        for namespace in ('events', 'vmfa-121'):
            page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
            sidebar = SidebarNodes(page.content.decode())
            notes = [node for node in sidebar.nodes if node['attrs']['data-node-type'] == 'notes']
            self.assertGreaterEqual(len(notes), 12)
            self.assertIn('roster_s_2', {node['attrs']['data-note-lane'] for node in notes})
            for node in notes:
                self.assertEqual(node['attrs']['draggable'], 'true')
                self.assertEqual(''.join(node['title']).strip(), 'Notes')
                self.assertNotIn('Schedule note', ''.join(node['text']))

    def test_hidden_sidebar_details_remain_available_in_the_editor_and_database(self):
        self.client.force_login(self.admin)
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with unit_scope(slug):
                page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
                self.assertContains(page, 'Airspace option details')
                editor = self.client.get(reverse(f'{namespace}:roster'), {'section': 'mx'})
                self.assertContains(editor, 'Extra mx description')
                self.assertContains(editor, '120 min')
                self.assertEqual(ScheduleCode.objects.get(code_type=ScheduleCode.MX).notes, 'Extra mx description')
