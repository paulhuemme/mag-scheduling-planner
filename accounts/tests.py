import re
from datetime import date, time

from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from events.models import ScheduleAssignment, WorkingFlightScheduleCell
from events.units import SCHEDULING_UNITS, unit_scope

from .models import AccountProfile, SiteSecuritySettings, UnitAdminAccess
from .tokens import username_reset_token


class AccountAccessTests(TestCase):
    def setUp(self):
        cache.clear()
        self.password = 'Strong-account-password-31!'
        self.site_password = 'Private-MAG-site-password-92!'
        self.superuser = get_user_model().objects.create_superuser(
            username='administrator', email='admin@example.com', password=self.password,
        )
        self.viewer = get_user_model().objects.create_user(
            username='viewer', email='viewer@example.com', password=self.password,
        )
        self.unit_admin = get_user_model().objects.create_user(
            username='unit-admin', email='unit-admin@example.com', password=self.password,
        )
        self.security = SiteSecuritySettings()
        self.security.set_password(self.site_password)
        self.security.save()
        self.day = date(2026, 10, 15)

    def sign_in(self, user):
        self.client.force_login(user)
        session = self.client.session
        session['site_password_revision'] = self.security.revision
        session.save()

    def registration(self, **extra):
        return self.client.post(reverse('register'), {
            'username': 'new-planner', 'email': 'new-planner@example.com',
            'password1': self.password, 'password2': self.password,
            'unit': '', 'site_password': self.site_password, **extra,
        })

    def test_registration_has_active_units_and_can_create_a_view_only_user(self):
        response = self.client.get(reverse('register'))
        for unit in SCHEDULING_UNITS:
            self.assertContains(response, f'value="{unit.slug}"')
        self.assertContains(response, 'View only - no unit')
        self.assertEqual(self.registration(is_staff='1', is_superuser='1').status_code, 302)
        user = get_user_model().objects.get(username='new-planner')
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.unit_access_requests.exists())
        self.assertEqual(user.planner_profile.unit, '')
        self.assertEqual(user.planner_profile.access_status, AccountProfile.PENDING)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_unit_selection_creates_pending_not_approved_access(self):
        self.assertEqual(self.registration(unit='vmfa-121', status='approved').status_code, 302)
        user = get_user_model().objects.get(username='new-planner')
        access = UnitAdminAccess.objects.get(user=user)
        self.assertEqual(access.unit, 'vmfa-121')
        self.assertEqual(access.status, UnitAdminAccess.PENDING)
        self.assertEqual(user.planner_profile.unit, 'vmfa-121')
        response = self.client.post(reverse('vmfa-121:schedule-drop'), {
            'node_type': 'notes', 'lane': 'roster', 'date': self.day.isoformat(), 'time': '08:00',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse('login')))

    def test_registration_requires_configured_correct_site_password(self):
        for value in ('', 'wrong'):
            self.assertEqual(self.registration(site_password=value).status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username='new-planner').exists())
        SiteSecuritySettings.objects.all().delete()
        self.assertEqual(self.registration().status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username='new-planner').exists())

    def test_registration_rejects_invalid_units_and_duplicate_email(self):
        self.assertEqual(self.registration(unit='not-a-unit').status_code, 200)
        self.assertEqual(self.registration(email='VIEWER@example.com').status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username='new-planner').exists())

    def test_retired_units_cannot_be_selected_or_requested(self):
        response = self.client.get(reverse('register'))
        for unit in ('mals-12', 'mwss-171', 'vmgr-152'):
            self.assertNotContains(response, f'value="{unit}"')
            self.assertEqual(self.registration(unit=unit).status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username='new-planner').exists())
        self.sign_in(self.viewer)
        profile = AccountProfile.objects.create(user=self.viewer, unit='mals-12', access_status=AccountProfile.APPROVED)
        for unit in ('mals-12', 'mwss-171', 'vmgr-152'):
            response = self.client.post(reverse('account-settings'), {'form_type': 'unit', 'unit': unit})
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, f'value="{unit}"')
        profile.refresh_from_db()
        self.assertEqual(profile.unit, 'mals-12')
        self.assertFalse(UnitAdminAccess.objects.filter(user=self.viewer).exists())

    def test_login_requires_site_password_and_records_the_gate(self):
        values = {'username': self.viewer.username, 'password': self.password}
        self.assertEqual(self.client.post(reverse('login'), values).status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)
        response = self.client.post(reverse('login'), {**values, 'site_password': self.site_password})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session['site_password_revision'], self.security.revision)

    def test_existing_sessions_need_new_site_password_after_rotation(self):
        self.sign_in(self.viewer)
        self.security.set_password('Rotated-shared-password-55!')
        self.security.save()
        response = self.client.get(reverse('events:home'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse('site-access')))
        response = self.client.post(reverse('site-access') + '?next=//example.com/', {
            'site_password': 'Rotated-shared-password-55!',
        })
        self.assertRedirects(response, '/', fetch_redirect_response=False)

    def test_registration_only_option_does_not_gate_login_or_existing_sessions(self):
        self.security.registration_only = True
        self.security.save()
        response = self.client.post(reverse('login'), {'username': self.viewer.username, 'password': self.password})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(reverse('events:home')).status_code, 200)
        self.assertEqual(self.registration(site_password='wrong').status_code, 200)

    def test_superuser_can_approve_and_revoke_only_the_requested_unit(self):
        access = UnitAdminAccess.objects.create(user=self.unit_admin, unit='vmfa-121')
        self.sign_in(self.superuser)
        self.assertEqual(self.client.post(reverse('access-review'), {'request_id': access.pk, 'action': 'approve'}).status_code, 302)
        access.refresh_from_db()
        self.assertEqual(access.reviewed_by_id, self.superuser.pk)
        self.assertEqual(access.status, UnitAdminAccess.APPROVED)
        self.sign_in(self.unit_admin)
        post = {'node_type': 'notes', 'lane': 'roster', 'date': self.day.isoformat(), 'time': '08:00'}
        response = self.client.post(reverse('vmfa-121:schedule-drop'), post)
        self.assertEqual(response.status_code, 200)
        for unit in ('events',):
            self.assertEqual(self.client.post(reverse(f'{unit}:schedule-drop'), post).status_code, 403)
        self.sign_in(self.superuser)
        self.client.post(reverse('access-review'), {'request_id': access.pk, 'action': 'revoke'})
        self.sign_in(self.unit_admin)
        self.assertEqual(self.client.post(reverse('vmfa-121:schedule-drop'), post).status_code, 403)
        self.assertFalse(get_user_model().objects.get(pk=self.unit_admin.pk).is_staff)

    def test_non_superuser_cannot_approve_requests_or_set_site_password(self):
        self.sign_in(self.unit_admin)
        access = UnitAdminAccess.objects.create(user=self.unit_admin, unit='vmfa-121')
        self.assertEqual(self.client.get(reverse('access-review')).status_code, 403)
        self.assertEqual(self.client.post(reverse('access-review'), {'request_id': access.pk, 'action': 'approve'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('account-settings'), {'form_type': 'site-password'}).status_code, 403)
        access.refresh_from_db()
        self.assertEqual(access.status, UnitAdminAccess.PENDING)

    def test_viewer_can_read_every_unit_but_cannot_call_any_write_endpoint(self):
        from events.urls import urlpatterns
        self.sign_in(self.viewer)
        for unit in SCHEDULING_UNITS:
            pages = ['home', 'month', 'rosters', 'working-flight-schedule']
            if unit.flies_aircraft:
                pages.append('maintenance-control')
            for page in pages:
                response = self.client.get(reverse(f'{unit.namespace}:{page}'))
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.context['can_manage_unit'])
            for pattern in urlpatterns:
                if not unit.flies_aircraft and pattern.name.startswith('maintenance-'):
                    continue
                arguments = {'pk': 123456} if '<int:pk>' in str(pattern.pattern) else {}
                url = reverse(f'{unit.namespace}:{pattern.name}', kwargs=arguments)
                with self.subTest(unit=unit.slug, endpoint=pattern.name):
                    self.assertEqual(self.client.post(url, {}).status_code, 403)

    def test_view_only_working_sheet_has_no_editable_cells(self):
        ScheduleAssignment.objects.create(schedule_date=self.day, start_time=time(8), end_time=time(9), title='Test flight')
        self.sign_in(self.viewer)
        response = self.client.get(reverse('events:working-flight-schedule'), {'week': self.day.isoformat()})
        self.assertNotContains(response, 'contenteditable="true"')
        self.assertContains(response, 'title="Completed as written" disabled')
        self.assertEqual(self.client.post(reverse('events:working-flight-schedule-cell-update'), {}).status_code, 403)
        self.assertFalse(WorkingFlightScheduleCell.objects.exists())

    def test_unit_admin_controls_are_visible_only_for_approved_unit(self):
        UnitAdminAccess.objects.create(user=self.unit_admin, unit='vmfa-121', status='approved')
        self.sign_in(self.unit_admin)
        editable = self.client.get(reverse('vmfa-121:home'))
        readonly = self.client.get(reverse('events:home'))
        self.assertContains(editable, 'id="scheduleCurrencyCheckButton"')
        self.assertNotContains(readonly, 'id="scheduleCurrencyCheckButton"')
        self.assertNotContains(readonly, 'draggable="true"')

    def test_settings_change_username_with_current_password(self):
        self.sign_in(self.viewer)
        response = self.client.post(reverse('account-settings'), {
            'form_type': 'username', 'username': 'renamed', 'current_password': self.password,
        })
        self.assertEqual(response.status_code, 302)
        self.viewer.refresh_from_db()
        self.assertEqual(self.viewer.username, 'renamed')
        self.assertEqual(self.client.session[SESSION_KEY], str(self.viewer.pk))
        response = self.client.post(reverse('account-settings'), {
            'form_type': 'username', 'username': 'hijacked', 'current_password': 'wrong',
        })
        self.assertEqual(response.status_code, 200)
        self.viewer.refresh_from_db()
        self.assertEqual(self.viewer.username, 'renamed')

    def test_settings_change_password_and_preserve_session(self):
        self.sign_in(self.viewer)
        new = 'Different-account-password-63!'
        response = self.client.post(reverse('account-settings'), {
            'form_type': 'password', 'old_password': self.password,
            'new_password1': new, 'new_password2': new,
        })
        self.assertEqual(response.status_code, 302)
        self.viewer.refresh_from_db()
        self.assertTrue(self.viewer.check_password(new))
        self.assertEqual(self.client.get(reverse('account-settings')).status_code, 200)

    def test_request_from_settings_does_not_self_approve(self):
        self.sign_in(self.viewer)
        self.assertEqual(self.client.post(reverse('account-settings'), {'form_type': 'unit', 'unit': 'vmfa-121', 'status': 'approved'}).status_code, 302)
        self.assertEqual(UnitAdminAccess.objects.get(user=self.viewer).status, 'pending')
        self.assertEqual(AccountProfile.objects.get(user=self.viewer).unit, 'vmfa-121')

    def test_site_password_is_hashed_and_requires_current_superuser_password(self):
        self.sign_in(self.superuser)
        response = self.client.post(reverse('account-settings'), {
            'form_type': 'site-password', 'current_password': self.password,
            'site_password': 'Replacement-site-password-42!', 'confirm_password': 'Replacement-site-password-42!',
        })
        self.assertEqual(response.status_code, 302)
        self.security.refresh_from_db()
        self.assertNotEqual(self.security.password_hash, 'Replacement-site-password-42!')
        self.assertTrue(self.security.check_password('Replacement-site-password-42!'))
        self.assertEqual(self.client.session['site_password_revision'], self.security.revision)
        self.assertEqual(self.client.get(reverse('account-settings')).status_code, 200)

    def test_site_password_cannot_be_bypassed_by_admin_login(self):
        self.assertRedirects(self.client.get('/admin/login/'), '/login/?next=%2Fadmin%2Flogin%2F', fetch_redirect_response=False)
        self.client.force_login(self.superuser)
        self.assertTrue(self.client.get('/admin/').url.startswith('/site-access/'))

    def test_registration_is_csrf_protected(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse('register'), {}).status_code, 403)

    def test_account_endpoints_are_rate_limited(self):
        for _ in range(20):
            self.client.post(reverse('login'), {})
        self.assertEqual(self.client.post(reverse('login'), {}).status_code, 429)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', RECOVERY_EMAIL_ENABLED=True)
class RecoveryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username='recover-me', email='recover@example.com', password='Original-password-51!')

    def emailed_path(self):
        return re.search(r'http://testserver([^\s]+)', mail.outbox[-1].body).group(1)

    def test_password_reset_email_link_changes_password_and_is_single_use(self):
        self.assertEqual(self.client.post(reverse('password_reset'), {'email': self.user.email}).status_code, 302)
        link = self.emailed_path()
        response = self.client.get(link)
        self.assertEqual(response.status_code, 302)
        reset = response.url
        self.assertEqual(self.client.post(reset, {'new_password1': 'Reset-password-92!', 'new_password2': 'Reset-password-92!'}).status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Reset-password-92!'))
        self.assertFalse(self.client.get(link).context['validlink'])

    def test_username_reset_email_link_changes_username_and_is_single_use(self):
        self.assertEqual(self.client.post(reverse('username_reset'), {'email': self.user.email}).status_code, 302)
        link = self.emailed_path()
        response = self.client.get(link)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.post(response.url, {'username': 'recovered-name'}).status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, 'recovered-name')
        self.assertFalse(self.client.get(link).context['validlink'])

    def test_username_and_password_tokens_cannot_be_used_interchangeably(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        for page, token in (
            ('username_reset_confirm', default_token_generator.make_token(self.user)),
            ('password_reset_confirm', username_reset_token.make_token(self.user)),
        ):
            response = self.client.get(reverse(page, kwargs={'uidb64': uid, 'token': token}))
            self.assertFalse(response.context['validlink'])

    def test_recovery_does_not_reveal_whether_an_account_exists(self):
        for page in ('password_reset', 'username_reset'):
            for email in (self.user.email, 'unknown@example.com'):
                response = self.client.post(reverse(page), {'email': email}, follow=True)
                self.assertContains(response, 'If an active account uses that email')

    @override_settings(RECOVERY_EMAIL_ENABLED=False)
    def test_unconfigured_email_reports_the_limitation(self):
        for page in ('password_reset', 'username_reset'):
            response = self.client.post(reverse(page), {'email': self.user.email})
            self.assertContains(response, 'Recovery email is not configured')

    def test_recovery_requires_the_shared_site_password_when_enabled(self):
        security = SiteSecuritySettings()
        security.set_password('Required-site-password-31!')
        security.save()
        for page in ('password_reset', 'username_reset'):
            self.assertEqual(self.client.post(reverse(page), {'email': self.user.email}).status_code, 200)
            self.assertEqual(self.client.post(reverse(page), {'email': self.user.email, 'site_password': 'Required-site-password-31!'}).status_code, 302)
