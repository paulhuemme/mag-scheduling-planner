from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class PageHeadings(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.headings = []
        self.active = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in ('h1', 'h2'):
            self.active = {'tag': tag, 'attrs': dict(attrs), 'text': []}

    def handle_data(self, data):
        if self.active:
            self.active['text'].append(data)

    def handle_endtag(self, tag):
        if self.active and tag == self.active['tag']:
            self.active['text'] = ''.join(self.active['text']).strip()
            self.headings.append(self.active)
            self.active = None


class CompactPageTitleTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='compact-page-titles-admin'))

    def test_all_planner_page_titles_are_accessibility_only_in_both_units(self):
        pages = [
            ('home', {}), ('month', {}), ('working-flight-schedule', {}),
            ('maintenance-control', {}), ('maintenance-month', {}),
            ('maintenance-parking-plan', {}), ('maintenance-status-board', {}),
            ('weekly-summary', {}), ('archive', {}), ('roster-archive', {}),
            ('links', {}), ('create', {}), ('roster', {'section': 'pilots'}),
            ('roster', {'section': 'codes'}), ('external-agencies', {}),
            ('currency-rules', {}), ('battle-rhythm', {}),
            ('maintenance-plan-nodes', {}), ('month-nodes', {}),
            ('month-flows', {}), ('rosters', {}),
        ]
        for namespace in ('events', 'vmfa-121'):
            for name, query in pages:
                with self.subTest(unit=namespace, page=name, query=query):
                    response = self.client.get(reverse(f'{namespace}:{name}'), {
                        'week': '2026-10-17', 'month': '2026-10', **query,
                    })
                    self.assertEqual(response.status_code, 200)
                    headings = PageHeadings(response.content.decode()).headings
                    titles = [heading for heading in headings if heading['tag'] == 'h1']
                    self.assertTrue(titles)
                    for title in titles:
                        classes = set(title['attrs'].get('class', '').split())
                        self.assertTrue(classes.intersection({'planner-page-title', 'node-editor-title'}))
                    if name in ('maintenance-control', 'maintenance-status-board'):
                        repeated = [heading for heading in headings if heading['tag'] == 'h2' and (
                            heading['text'] == 'Maintenance Scheduling Dashboard'
                            or 'Maintenance Control Status Board' in heading['text']
                        )]
                        self.assertEqual(len(repeated), 1)
                        self.assertIn('planner-page-title', repeated[0]['attrs']['class'])
                    self.assertContains(response, 'style.css?v=247')
                    if namespace == 'vmfa-121':
                        self.assertContains(response, 'vmfa-121-theme.css')

    def test_dates_clocks_navigation_and_forms_remain_visible(self):
        for namespace in ('events', 'vmfa-121'):
            for page in ('home', 'month', 'working-flight-schedule', 'maintenance-month'):
                response = self.client.get(reverse(f'{namespace}:{page}'), {'week': '2026-10-17', 'month': '2026-10'})
                label = response.context.get('month_label') or response.context['selected_day_label']
                heading = next(item for item in PageHeadings(response.content.decode()).headings if item['text'] == label)
                self.assertNotIn('planner-page-title', heading['attrs'].get('class', ''))
                if page in ('home', 'working-flight-schedule'):
                    self.assertContains(response, 'Time Hack current Japan and Zulu time')
                if page != 'home':
                    self.assertContains(response, 'Back to')
            editor = self.client.get(reverse(f'{namespace}:roster'), {'section': 'pilots'})
            self.assertContains(editor, 'name="name"')
            self.assertContains(editor, 'csrfmiddlewaretoken')
            self.assertContains(editor, 'Save Pilot')

    def test_schedule_checks_heading_is_removed_but_check_buttons_remain(self):
        for namespace in ('events', 'vmfa-121'):
            with self.subTest(unit=namespace):
                response = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-10-17'})
                self.assertNotContains(response, 'Schedule Checks')
                self.assertNotContains(response, '<span>Schedule checks</span>')
                self.assertNotIn('schedule checks', response.content.decode().lower())
                self.assertContains(response, 'id="scheduleConflictCheckButton"')
                self.assertContains(response, 'id="scheduleCurrencyCheckButton"')
                self.assertContains(response, 'id="crewDayRestCheckButton"')
                self.assertContains(response, 'id="scheduleActionResults"')

    def test_selected_node_has_no_repeated_heading_or_description_above_time(self):
        for namespace in ('events', 'vmfa-121'):
            with self.subTest(unit=namespace):
                response = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-10-17'})
                self.assertContains(response, '<span>Selected Node</span>')
                self.assertContains(response, '<dt>Time</dt>')
                self.assertContains(response, 'id="pilotNodeDetailTime"')
                self.assertContains(response, 'id="pilotNodeDetailControls"')
                self.assertNotContains(response, '<h3 class="planner-page-title">Selected Node</h3>')
                self.assertNotContains(response, 'pilot-node-detail-description')
                self.assertNotContains(response, 'nodeDetailTitle')
                self.assertNotContains(response, 'nodeDetailDescription')

    def test_account_management_pages_use_compact_titles_without_removing_section_labels(self):
        for name, section in (('account-settings', 'Username'), ('access-review', 'Website Access')):
            response = self.client.get(reverse(name))
            self.assertContains(response, '<h1 class="planner-page-title">')
            heading = next(item for item in PageHeadings(response.content.decode()).headings if item['text'] == section)
            self.assertEqual(heading['tag'], 'h2')
            self.assertNotIn('planner-page-title', heading['attrs'].get('class', ''))
