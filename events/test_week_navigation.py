from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class WeekNavigationParser(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.group = None
        self.links = {'days': [], 'actions': []}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        if tag == 'div' and 'pilot-week-day-tabs' in classes:
            self.group = 'days'
        elif tag == 'div' and 'pilot-week-action-tabs' in classes:
            self.group = 'actions'
        elif tag == 'a' and self.group:
            self.links[self.group].append(attrs)

    def handle_endtag(self, tag):
        if tag == 'div':
            self.group = None


class WeekNavigationTests(TestCase):
    def test_weekdays_and_unit_links_are_separate_groups_for_both_units(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='week-nav-admin'))
        for namespace in ('events', 'vmfa-121'):
            with self.subTest(unit=namespace):
                response = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-10-18'})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'pilot-week-tabs pilot-week-dashboard-nav')
                links = WeekNavigationParser(response.content.decode()).links
                self.assertEqual(len(links['days']), 10)
                self.assertEqual([link['href'].split('?')[0] for link in links['actions']], [
                    reverse(f'{namespace}:maintenance-control'),
                    reverse(f'{namespace}:working-flight-schedule'),
                    reverse(f'{namespace}:weekly-summary'),
                ])
                for link in links['actions'][:2]:
                    self.assertTrue(link['href'].endswith('?week=2026-10-18'))
