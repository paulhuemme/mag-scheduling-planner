from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import WebsiteLink
from .units import unit_scope


class WebsiteLinksTests(TestCase):
    def setUp(self):
        self.superuser = get_user_model().objects.create_superuser(username='links-superuser')
        self.admin = get_user_model().objects.create_user(username='links-unit-admin')
        self.viewer = get_user_model().objects.create_user(username='links-viewer')
        UnitAdminAccess.objects.create(user=self.admin, unit='vmfa-242', status=UnitAdminAccess.APPROVED)
        self.link = WebsiteLink.objects.create(title='242 Reference', url='https://example.com/reference', order=1)
        with unit_scope('vmfa-121'):
            self.other_link = WebsiteLink.objects.create(title='121 Reference', url='https://example.org/reference')
        self.url = reverse('events:links')
        self.other_url = reverse('vmfa-121:links')

    def values(self, **extra):
        return {'title': 'New Reference', 'url': 'https://example.com/new', 'category': 'general', 'order': 2, **extra}

    def test_anonymous_users_must_log_in(self):
        for url in (self.url, self.other_url):
            self.assertRedirects(self.client.get(url), reverse('login') + '?next=' + url, fetch_redirect_response=False)

    def test_viewers_can_read_links_in_both_units_without_editor_controls(self):
        self.client.force_login(self.viewer)
        for url, included, excluded in ((self.url, self.link, self.other_link), (self.other_url, self.other_link, self.link)):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, included.title)
                self.assertNotContains(response, excluded.title)
                self.assertContains(response, 'target="_blank" rel="noopener noreferrer"')
                self.assertNotContains(response, 'id="websiteLinkEditor"')
                self.assertNotContains(response, 'Save Link')
                self.assertNotContains(response, 'title="Edit link"')
                self.assertNotContains(response, 'title="Remove link"')

    def test_unit_admin_can_add_and_edit_links_only_in_their_unit(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url), 'id="websiteLinkEditor"')
        self.assertNotContains(self.client.get(self.other_url), 'id="websiteLinkEditor"')
        response = self.client.post(self.url, self.values(unit='vmfa-121', is_active='0'))
        self.assertRedirects(response, self.url)
        created = WebsiteLink.objects.get(title='New Reference')
        self.assertEqual(created.unit, 'vmfa-242')
        self.assertTrue(created.is_active)
        response = self.client.post(self.url, self.values(link_id=created.pk, title='Updated Reference'))
        self.assertRedirects(response, self.url)
        created.refresh_from_db()
        self.assertEqual(created.title, 'Updated Reference')
        self.assertEqual(WebsiteLink.objects.filter(pk=created.pk).count(), 1)
        self.assertEqual(self.client.post(self.other_url, self.values()).status_code, 403)
        self.assertEqual(self.client.post(reverse('vmfa-121:link-remove', args=[self.other_link.pk])).status_code, 403)

    def test_superuser_can_manage_both_units_and_redirects_stay_in_the_unit(self):
        self.client.force_login(self.superuser)
        for url, unit in ((self.url, 'vmfa-242'), (self.other_url, 'vmfa-121')):
            with self.subTest(unit=unit):
                response = self.client.post(url, self.values(title=f'{unit} New'))
                self.assertRedirects(response, url)
                self.assertTrue(WebsiteLink.all_units.filter(unit=unit, title=f'{unit} New').exists())

    def test_viewers_unapproved_users_and_staff_cannot_modify_links(self):
        staff = get_user_model().objects.create_user(username='links-staff', is_staff=True)
        pending = get_user_model().objects.create_user(username='links-pending')
        UnitAdminAccess.objects.create(user=pending, unit='vmfa-242')
        original = WebsiteLink.objects.filter(pk=self.link.pk).values().get()
        for user in (self.viewer, staff, pending):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.post(self.url, self.values()).status_code, 403)
                self.assertEqual(self.client.post(self.url, self.values(link_id=self.link.pk)).status_code, 403)
                self.assertEqual(self.client.post(reverse('events:link-remove', args=[self.link.pk])).status_code, 403)
        self.assertEqual(WebsiteLink.objects.filter(pk=self.link.pk).values().get(), original)

    def test_invalid_urls_and_inputs_do_not_save(self):
        self.client.force_login(self.admin)
        for url in ('javascript:alert(1)', 'data:text/html,hello', 'file:///C:/private.txt', 'ftp://example.com/file', 'ftps://example.com/file', 'https://'):
            with self.subTest(url=url):
                response = self.client.post(self.url, self.values(url=url))
                self.assertEqual(response.status_code, 200)
                self.assertIn('url', response.context['form'].errors)
        for values, field in (({'title': ''}, 'title'), ({'order': -1}, 'order'), ({'url': 'https://example.com/' + 'x' * 2048}, 'url')):
            response = self.client.post(self.url, self.values(**values))
            self.assertEqual(response.status_code, 200)
            self.assertIn(field, response.context['form'].errors)
        self.assertEqual(WebsiteLink.objects.count(), 1)

    def test_remove_is_post_only_and_preserves_the_stored_link(self):
        self.client.force_login(self.admin)
        url = reverse('events:link-remove', args=[self.link.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), self.url)
        self.link.refresh_from_db()
        self.assertFalse(self.link.is_active)
        self.assertNotContains(self.client.get(self.url), self.link.title)
        self.assertEqual(self.client.get(self.url, {'link': self.link.pk}).status_code, 404)

    def test_cross_unit_and_invalid_edit_ids_do_not_create_or_change_links(self):
        self.client.force_login(self.superuser)
        original = WebsiteLink.all_units.filter(pk=self.other_link.pk).values().get()
        for value in (self.other_link.pk, 999999, 'not-a-number'):
            with self.subTest(value=value):
                self.assertEqual(self.client.get(self.url, {'link': value}).status_code, 404)
                self.assertEqual(self.client.post(self.url, self.values(link_id=value)).status_code, 404)
        self.assertEqual(self.client.post(reverse('events:link-remove', args=[self.other_link.pk])).status_code, 404)
        self.assertEqual(WebsiteLink.all_units.filter(pk=self.other_link.pk).values().get(), original)
        self.assertEqual(WebsiteLink.all_units.count(), 2)

    def test_links_are_ordered_and_titles_are_escaped(self):
        self.client.force_login(self.viewer)
        first = WebsiteLink.objects.create(title='<script>unsafe</script>', url='https://example.com/first', order=0)
        response = self.client.get(self.url)
        self.assertEqual(list(response.context['website_links']), [first, self.link])
        self.assertContains(response, '&lt;script&gt;unsafe&lt;/script&gt;')
        self.assertNotContains(response, '<script>unsafe</script>')

    def test_navigation_and_unit_switching_include_links(self):
        self.client.force_login(self.admin)
        for namespace, url in (('events', self.url), ('vmfa-121', self.other_url)):
            for page in ('home', 'month', 'maintenance-control', 'links'):
                with self.subTest(namespace=namespace, page=page):
                    response = self.client.get(reverse(f'{namespace}:{page}'))
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, f'<a href="{url}">Links</a>', html=True)
            response = self.client.get(url)
            self.assertEqual({choice['url'] for choice in response.context['scheduling_units']}, {self.url, self.other_url})

    def test_link_mutations_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(self.url, self.values()).status_code, 403)
        self.assertEqual(client.post(reverse('events:link-remove', args=[self.link.pk])).status_code, 403)

    def test_empty_links_page(self):
        self.client.force_login(self.viewer)
        self.link.is_active = False
        self.link.save(update_fields=['is_active'])
        self.assertContains(self.client.get(self.url), 'No links yet.')

    def test_links_are_grouped_by_category_and_ordered_within_each_group(self):
        self.client.force_login(self.viewer)
        second = WebsiteLink.objects.create(title='Second Flight Link', url='https://example.com/second', category='flight_operations', order=2)
        first = WebsiteLink.objects.create(title='First Flight Link', url='https://example.com/first', category='flight_operations', order=1)
        removed = WebsiteLink.objects.create(title='Removed Mx Link', url='https://example.com/removed', category='maintenance', is_active=False)
        response = self.client.get(self.url)
        groups = response.context['website_link_categories']
        self.assertEqual([group['key'] for group in groups], ['general', 'flight_operations'])
        self.assertEqual(groups[0]['links'], [self.link])
        self.assertEqual(groups[1]['links'], [first, second])
        self.assertContains(response, '<h2 id="link-category-flight_operations">Flight Operations</h2>', html=True)
        self.assertNotContains(response, removed.title)
        self.assertNotContains(response, self.other_link.title)

    def test_category_can_be_selected_and_changed_in_both_units(self):
        self.client.force_login(self.superuser)
        for namespace, unit in (('events', 'vmfa-242'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=unit):
                url = reverse(f'{namespace}:links')
                response = self.client.post(url, self.values(title=f'{unit} categorized', category='s3'))
                self.assertRedirects(response, url)
                link = WebsiteLink.all_units.get(unit=unit, title=f'{unit} categorized')
                self.assertEqual(link.category, 's3')
                page = self.client.get(url, {'link': link.pk})
                self.assertEqual(page.context['form'].initial['category'], 's3')
                self.assertContains(page, '<option value="s3" selected>S-3</option>', html=True)
                self.assertRedirects(self.client.post(url, self.values(link_id=link.pk, category='maintenance')), url)
                link.refresh_from_db()
                self.assertEqual(link.category, 'maintenance')

    def test_invalid_category_does_not_change_existing_link(self):
        self.client.force_login(self.admin)
        for category in ('unknown', '', '<script>bad</script>'):
            with self.subTest(category=category):
                response = self.client.post(self.url, self.values(link_id=self.link.pk, category=category))
                self.assertEqual(response.status_code, 200)
                self.assertIn('category', response.context['form'].errors)
        self.link.refresh_from_db()
        self.assertEqual(self.link.category, 'general')
        self.assertEqual(WebsiteLink.objects.count(), 1)

    def test_category_choices_include_shops_and_operational_groups(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(list(response.context['form'].fields['category'].choices), WebsiteLink.CATEGORY_CHOICES)
        self.assertEqual(response.context['form']['category'].value(), 'general')
