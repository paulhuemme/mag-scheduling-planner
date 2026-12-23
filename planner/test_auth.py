from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.test import Client, TestCase
from django.urls import reverse


class PlannerLoginTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='scheduler', password='planner-test-password',
        )

    def login(self, **extra):
        return self.client.post(reverse('login'), {
            'username': self.user.username,
            'password': 'planner-test-password',
            **extra,
        })

    def test_login_page_is_public_and_has_no_schedule_navigation(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'registration/login.html')
        self.assertContains(response, 'MAG-12 Scheduling')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, 'autocomplete="current-password"')
        self.assertContains(response, 'data-time-hack-clock')
        self.assertNotContains(response, 'class="mag-unit-navigation"')

    def test_all_unit_schedules_redirect_anonymous_users_to_login(self):
        for prefix in ('', 'units/vmfa-121/'):
            for suffix in ('', 'month/', 'maintenance-control/'):
                path = f'/{prefix}{suffix}'
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertRedirects(response, reverse('login') + '?next=' + path, fetch_redirect_response=False)

    def test_existing_non_staff_account_can_log_in(self):
        response = self.login()
        self.assertRedirects(response, '/', fetch_redirect_response=False)
        self.assertEqual(self.client.session[SESSION_KEY], str(self.user.pk))
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_login_returns_to_the_requested_unit_and_date(self):
        target = '/units/vmfa-121/month/?month=2026-10'
        response = self.login(next=target)
        self.assertRedirects(response, target, fetch_redirect_response=False)

    def test_remember_me_uses_the_normal_session_lifetime(self):
        self.login(remember='on')
        self.assertFalse(self.client.session.get_expire_at_browser_close())
        self.assertEqual(self.client.session.get_expiry_age(), settings.SESSION_COOKIE_AGE)

    def test_invalid_password_shows_error_and_does_not_authenticate(self):
        response = self.login(password='wrong-password')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'role="alert"')
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertNotContains(response, 'value="wrong-password"')

    def test_inactive_account_cannot_log_in(self):
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        self.assertEqual(self.login().status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_external_next_url_cannot_redirect_outside_the_planner(self):
        for target in ('https://example.com/', '//example.com/'):
            response = self.login(next=target)
            self.assertRedirects(response, '/', fetch_redirect_response=False)

    def test_authenticated_users_skip_login_and_can_log_out_by_post(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse('login')), '/', fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('logout')).status_code, 405)
        self.assertIn(SESSION_KEY, self.client.session)
        response = self.client.post(reverse('logout'))
        self.assertRedirects(response, reverse('login'), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_login_and_logout_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse('login'), {
            'username': self.user.username, 'password': 'planner-test-password',
        }).status_code, 403)
        client.force_login(self.user)
        self.assertEqual(client.post(reverse('logout')).status_code, 403)
