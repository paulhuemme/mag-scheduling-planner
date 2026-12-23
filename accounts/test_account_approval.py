from datetime import date

from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import AccountProfile, SiteSecuritySettings, UnitAdminAccess
from .permissions import can_manage_unit


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class AccountApprovalTests(TestCase):
    def setUp(self):
        cache.clear()
        self.password = 'Strong-account-password-31!'
        self.site_password = 'Private-site-password-92!'
        self.superuser = get_user_model().objects.create_superuser(username='approver', password=self.password)
        self.security = SiteSecuritySettings()
        self.security.set_password(self.site_password)
        self.security.save()
        self.reviewer = Client()
        self.reviewer.force_login(self.superuser)
        session = self.reviewer.session
        session['site_password_revision'] = self.security.revision
        session.save()

    def register(self, unit='', **extra):
        response = self.client.post(reverse('register'), {
            'username': 'new-user', 'email': 'new-user@example.com', 'unit': unit,
            'password1': self.password, 'password2': self.password,
            'site_password': self.site_password, **extra,
        })
        self.assertRedirects(response, reverse('login'), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        return get_user_model().objects.get(username='new-user')

    def login(self, **extra):
        return self.client.post(reverse('login'), {
            'username': 'new-user', 'password': self.password,
            'site_password': self.site_password, **extra,
        })

    def review(self, user, action):
        return self.reviewer.post(reverse('access-review'), {
            'account_id': user.planner_profile.pk, 'action': action,
        })

    def test_viewer_registration_redirects_to_login_with_pending_notice(self):
        user = self.register(access_status='approved', is_active='1', is_staff='1', is_superuser='1')
        self.assertEqual(user.planner_profile.access_status, AccountProfile.PENDING)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        page = self.client.get(reverse('login'))
        self.assertContains(page, 'Registration submitted.')
        self.assertContains(page, 'once the site administrator approves your access')
        response = self.login(next=reverse('vmfa-121:home'))
        self.assertContains(response, 'Your website access has not been approved.')
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_unit_admin_registration_also_requires_website_approval(self):
        user = self.register(unit='vmfa-121', status='approved')
        access = UnitAdminAccess.objects.get(user=user)
        self.assertEqual(access.status, UnitAdminAccess.PENDING)
        self.assertContains(self.login(), 'Your website access has not been approved.')
        self.assertFalse(can_manage_unit(user, 'vmfa-121'))
        page = self.reviewer.get(reverse('access-review'))
        self.assertContains(page, 'Approve Viewer')
        self.assertContains(page, 'Approve Admin')
        self.assertContains(page, 'name="account_id"')
        self.assertNotContains(page, f'name="request_id" value="{access.pk}"')

    def test_shared_password_registration_only_mode_does_not_bypass_approval(self):
        self.security.registration_only = True
        self.security.save()
        self.register()
        self.assertContains(self.login(site_password=''), 'Your website access has not been approved.')
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_approved_viewer_can_login_and_read_but_not_edit_either_unit(self):
        user = self.register()
        self.assertEqual(self.review(user, 'approve-viewer').status_code, 302)
        profile = AccountProfile.objects.get(user=user)
        self.assertEqual(profile.access_status, AccountProfile.APPROVED)
        self.assertEqual(profile.access_reviewed_by_id, self.superuser.pk)
        self.assertIsNotNone(profile.access_reviewed_at)
        self.assertFalse(UnitAdminAccess.objects.filter(user=user, status=UnitAdminAccess.APPROVED).exists())
        self.assertEqual(self.login().status_code, 302)
        for namespace in ('events', 'vmfa-121'):
            for page in ('home', 'month', 'maintenance-control', 'links'):
                self.assertEqual(self.client.get(reverse(f'{namespace}:{page}')).status_code, 200)
            self.assertEqual(self.client.post(reverse(f'{namespace}:schedule-drop'), {}).status_code, 403)

    def test_admin_approval_grants_only_the_requested_unit(self):
        user = self.register(unit='vmfa-121')
        self.assertEqual(self.review(user, 'approve-admin').status_code, 302)
        self.assertEqual(AccountProfile.objects.get(user=user).access_status, AccountProfile.APPROVED)
        self.assertEqual(UnitAdminAccess.objects.get(user=user).status, UnitAdminAccess.APPROVED)
        self.assertEqual(self.login().status_code, 302)
        values = {'node_type': 'notes', 'lane': 'roster', 'date': date(2026, 10, 17).isoformat(), 'time': '08:00'}
        self.assertEqual(self.client.post(reverse('vmfa-121:schedule-drop'), values).status_code, 200)
        self.assertEqual(self.client.post(reverse('events:schedule-drop'), values).status_code, 403)
        user.refresh_from_db()
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_approving_an_admin_request_as_viewer_does_not_grant_editing(self):
        user = self.register(unit='vmfa-242')
        self.assertEqual(self.review(user, 'approve-viewer').status_code, 302)
        self.assertEqual(UnitAdminAccess.objects.get(user=user).status, UnitAdminAccess.DENIED)
        self.assertEqual(self.login().status_code, 302)
        self.assertEqual(self.client.get(reverse('events:home')).status_code, 200)
        self.assertEqual(self.client.post(reverse('events:schedule-drop'), {}).status_code, 403)

    def test_denied_registration_cannot_login_and_can_be_reviewed_again(self):
        user = self.register()
        self.assertEqual(self.review(user, 'deny-account').status_code, 302)
        self.assertEqual(AccountProfile.objects.get(user=user).access_status, AccountProfile.DENIED)
        self.assertContains(self.login(), 'Your website access has not been approved.')
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(self.review(user, 'approve-viewer').status_code, 302)
        self.assertEqual(self.login().status_code, 302)

    def test_direct_sessions_cannot_bypass_pending_approval(self):
        user = self.register(unit='vmfa-121')
        for path in ('/', '/units/vmfa-121/', '/month/', '/links/', '/settings/', '/site-access/', '/admin/', '/login/'):
            for method in ('get', 'post'):
                with self.subTest(path=path, method=method):
                    self.client.force_login(user)
                    response = getattr(self.client, method)(path)
                    self.assertRedirects(response, reverse('login'), fetch_redirect_response=False)
                    self.assertNotIn(SESSION_KEY, self.client.session)

    def test_revoking_website_access_ends_existing_sessions_and_admin_rights(self):
        user = self.register(unit='vmfa-121')
        self.review(user, 'approve-admin')
        self.assertEqual(self.login().status_code, 302)
        self.assertEqual(self.review(user, 'revoke-account').status_code, 302)
        self.assertRedirects(self.client.get(reverse('vmfa-121:home')), reverse('login'), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(UnitAdminAccess.objects.get(user=user).status, UnitAdminAccess.DENIED)
        self.assertContains(self.login(), 'Your website access has not been approved.')

    def test_unit_admin_approval_cannot_bypass_pending_website_approval(self):
        user = self.register(unit='vmfa-121')
        access = UnitAdminAccess.objects.get(user=user)
        response = self.reviewer.post(reverse('access-review'), {'request_id': access.pk, 'action': 'approve'})
        self.assertEqual(response.status_code, 403)
        access.refresh_from_db()
        self.assertEqual(access.status, UnitAdminAccess.PENDING)
        self.assertEqual(AccountProfile.objects.get(user=user).access_status, AccountProfile.PENDING)

    def test_only_superuser_can_review_website_access(self):
        user = self.register()
        reviewer = get_user_model().objects.create_user(username='not-superuser', is_staff=True)
        self.client.force_login(reviewer)
        session = self.client.session
        session['site_password_revision'] = self.security.revision
        session.save()
        self.assertEqual(self.client.post(reverse('access-review'), {
            'account_id': user.planner_profile.pk, 'action': 'approve-viewer',
        }).status_code, 403)
        self.assertEqual(AccountProfile.objects.get(user=user).access_status, AccountProfile.PENDING)

    def test_admin_approval_requires_an_active_unit_and_preserves_superusers(self):
        user = self.register()
        self.assertEqual(self.review(user, 'approve-admin').status_code, 403)
        self.assertEqual(AccountProfile.objects.get(user=user).access_status, AccountProfile.PENDING)
        self.assertFalse(UnitAdminAccess.objects.filter(user=user).exists())
        profile = AccountProfile.objects.create(user=self.superuser, access_status=AccountProfile.APPROVED)
        self.assertEqual(self.reviewer.post(reverse('access-review'), {
            'account_id': profile.pk, 'action': 'revoke-account',
        }).status_code, 404)
        self.assertEqual(AccountProfile.objects.get(pk=profile.pk).access_status, AccountProfile.APPROVED)
