from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import resolve, reverse

from .urls import urlpatterns


class PageAssetsParser(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.assets = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'link' and attrs.get('rel') == 'stylesheet':
            self.assets.append((tag, attrs['href']))
        elif tag == 'script' and attrs.get('src'):
            self.assets.append((tag, attrs['src']))


class UnitThemeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='theme-admin', is_staff=True, is_superuser=True)
        self.client.force_login(self.user)

    def test_both_units_share_templates_and_assets_except_unit_colors(self):
        pages = (
            'home', 'month', 'weekly-summary', 'working-flight-schedule', 'maintenance-control',
            'maintenance-month', 'maintenance-status-board', 'maintenance-parking-plan',
            'maintenance-plan-nodes', 'rosters', 'roster-archive', 'archive', 'month-flows',
            'month-nodes', 'battle-rhythm', 'currency-rules', 'external-agencies', 'links',
        )
        cases = [(page, {}) for page in pages]
        cases += [('roster', {'section': section}) for section in ('pilots', 'airspace', 'duties', 'simulators')]
        viewer = get_user_model().objects.create_user(username='design-viewer')
        for user in (self.user, viewer):
            self.client.force_login(user)
            for page, query in cases:
                with self.subTest(user=user.username, page=page, query=query):
                    responses = [self.client.get(reverse(f'{namespace}:{page}'), query, follow=True)
                                 for namespace in ('events', 'vmfa-121')]
                    self.assertEqual(responses[0].redirect_chain, [
                        (url.replace('/units/vmfa-121/', '/', 1), status)
                        for url, status in responses[1].redirect_chain
                    ])
                    for response, slug in zip(responses, ('vmfa-242', 'vmfa-121')):
                        self.assertEqual(response.status_code, 200)
                        self.assertContains(response, f'data-unit="{slug}"')
                        if slug == 'vmfa-121':
                            self.assertContains(response, 'vmfa-121-theme.css')
                            self.assertContains(response, 'name="theme-color" content="#243329"')
                        else:
                            self.assertNotContains(response, 'vmfa-121-theme.css')
                            self.assertContains(response, 'name="theme-color" content="#050505"')
                    self.assertEqual(responses[0].templates[0].name, responses[1].templates[0].name)
                    self.assertEqual(
                        PageAssetsParser(responses[0].content.decode()).assets,
                        [asset for asset in PageAssetsParser(responses[1].content.decode()).assets
                         if 'vmfa-121-theme.css' not in asset[1]],
                    )

    def test_all_unit_routes_use_the_same_views_and_controls(self):
        for pattern in urlpatterns:
            with self.subTest(page=pattern.name):
                kwargs = {'pk': 1} if '<int:pk>' in str(pattern.pattern) else {}
                matches = [resolve(reverse(f'{namespace}:{pattern.name}', kwargs=kwargs))
                           for namespace in ('events', 'vmfa-121')]
                self.assertIs(matches[0].func, matches[1].func)
                self.assertEqual(matches[1].namespace, 'vmfa-121')

    def test_account_pages_do_not_inherit_a_unit_theme(self):
        response = self.client.get(reverse('account-settings'))
        self.assertNotContains(response, 'vmfa-121-theme.css')
