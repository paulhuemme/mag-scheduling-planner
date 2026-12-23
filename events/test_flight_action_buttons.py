from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class FlightActions(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.stack = []
        self.buttons = []
        self.active = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'button' and attrs.get('id') in {
            'scheduleGroupSelectedButton', 'scheduleUngroupSelectedButton',
            'flightMultiSelect', 'flightCopy', 'flightPaste',
        }:
            self.active = {'attrs': attrs, 'text': [], 'parents': list(self.stack)}
        if tag not in {'input', 'img', 'br', 'hr', 'meta', 'link', 'source', 'wbr'}:
            self.stack.append((tag, attrs))

    def handle_data(self, data):
        if self.active:
            self.active['text'].append(data)

    def handle_endtag(self, tag):
        if tag == 'button' and self.active:
            self.buttons.append(self.active)
            self.active = None
        if self.stack:
            self.stack.pop()


class FlightActionButtonTests(TestCase):
    def test_labeled_clipboard_buttons_share_the_group_action_row_in_both_units(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='flight-action-admin'))
        for namespace in ('events', 'vmfa-121'):
            with self.subTest(unit=namespace):
                page = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-10-17'})
                actions = FlightActions(page.content.decode()).buttons
                self.assertEqual([button['attrs']['id'] for button in actions], [
                    'scheduleGroupSelectedButton', 'scheduleUngroupSelectedButton',
                    'flightMultiSelect', 'flightCopy', 'flightPaste',
                ])
                self.assertEqual([' '.join(''.join(button['text']).split()) for button in actions],
                                 ['Group', 'Ungroup', 'Select', 'Copy', 'Paste'])
                for button in actions:
                    self.assertTrue(any(attrs.get('data-lane-section') == 'flights' for _, attrs in button['parents']))
                    self.assertIn('flight-clipboard-tools', button['parents'][-1][1]['class'])
                    self.assertFalse(any(attrs.get('aria-label') == 'Schedule view controls' for _, attrs in button['parents']))
                for button in actions[-3:]:
                    self.assertIn('flight-clipboard-button', button['attrs']['class'])
                    self.assertTrue(button['attrs']['title'])
                self.assertEqual(actions[-3]['attrs']['aria-pressed'], 'false')
                self.assertIn('disabled', actions[-2]['attrs'])
                self.assertIn('disabled', actions[-1]['attrs'])
                self.assertContains(page, 'flight-clipboard.css?v=11')

    def test_viewers_do_not_receive_flight_editing_buttons(self):
        self.client.force_login(get_user_model().objects.create_user(username='flight-action-viewer'))
        for namespace in ('events', 'vmfa-121'):
            page = self.client.get(reverse(f'{namespace}:home'), {'week': '2026-10-17'})
            self.assertEqual(FlightActions(page.content.decode()).buttons, [])
            self.assertNotContains(page, 'pilot-lane-heading-with-actions')
