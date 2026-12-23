import hashlib
import logging
import smtplib

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, logout, update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import PasswordResetConfirmView, PasswordResetView
from django.core.cache import cache
from django.core.mail import get_connection, send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_encode
from django.views import View
from django.views.generic import FormView

from events.units import ACTIVE_UNIT_CHOICES

from .forms import (
    PlannerPasswordResetForm, RegistrationForm, SiteAccessForm,
    SitePasswordSettingsForm, UnitRequestForm, UsernameChangeForm,
    UsernameRecoveryForm, UsernameResetForm,
)
from .models import AccountProfile, SiteSecuritySettings, UnitAdminAccess
from .permissions import has_site_access
from .tokens import username_reset_token


logger = logging.getLogger(__name__)


class AccountRateLimitMixin:
    def dispatch(self, request, *args, **kwargs):
        if request.method == 'POST':
            endpoint = request.resolver_match.url_name if request.resolver_match else request.path
            digest = hashlib.sha256((request.META.get('REMOTE_ADDR', '') + ':' + endpoint).encode()).hexdigest()
            key = 'planner-auth:' + digest
            cache.add(key, 0, timeout=900)
            if cache.incr(key) > 20:
                return render(request, 'accounts/message.html', {
                    'page_title': 'Please Try Again Later',
                    'account_message': 'Too many attempts. Please wait 15 minutes.',
                }, status=429)
        return super().dispatch(request, *args, **kwargs)


class RegistrationView(AccountRateLimitMixin, FormView):
    template_name = 'accounts/form.html'
    form_class = RegistrationForm
    extra_context = {'page_title': 'Register', 'submit_label': 'Register'}

    def form_valid(self, form):
        try:
            with transaction.atomic():
                user = form.save(commit=False)
                user.is_staff = False
                user.is_superuser = False
                user.save()
                unit = form.cleaned_data['unit']
                AccountProfile.objects.create(
                    user=user, unit=unit, recovery_email=user.email.lower(),
                    access_status=AccountProfile.PENDING,
                )
                if unit:
                    UnitAdminAccess.objects.create(user=user, unit=unit)
        except IntegrityError:
            form.add_error(None, 'This username or email is already registered.')
            return self.form_invalid(form)
        logout(self.request)
        messages.success(self.request, 'Registration submitted. You can log in once the site administrator approves your access.')
        return redirect('login')


class AccountSettingsView(AccountRateLimitMixin, LoginRequiredMixin, View):
    def get_context(self, request, **forms):
        profile = AccountProfile.objects.filter(user=request.user).first()
        security = SiteSecuritySettings.current()
        context = {
            'username_form': UsernameChangeForm(instance=request.user),
            'password_form': PasswordChangeForm(request.user),
            'unit_form': UnitRequestForm(initial={'unit': profile.unit if profile else ''}),
            'access_requests': UnitAdminAccess.objects.filter(user=request.user),
            'site_password_configured': bool(security.password_hash),
            'recovery_email_enabled': settings.RECOVERY_EMAIL_ENABLED,
        }
        if request.user.is_superuser:
            context['site_form'] = SitePasswordSettingsForm(user=request.user, initial={'registration_only': security.registration_only})
        context.update(forms)
        return context

    def get(self, request):
        return render(request, 'accounts/settings.html', self.get_context(request))

    def post(self, request):
        kind = request.POST.get('form_type')
        if kind == 'username':
            form = UsernameChangeForm(request.POST, instance=request.user)
            if form.is_valid():
                form.save()
                messages.success(request, 'Username updated.')
                return redirect('account-settings')
            return render(request, 'accounts/settings.html', self.get_context(request, username_form=form))
        if kind == 'password':
            form = PasswordChangeForm(request.user, request.POST)
            if form.is_valid():
                user = form.save()
                update_session_auth_hash(request, user)
                messages.success(request, 'Password updated.')
                return redirect('account-settings')
            return render(request, 'accounts/settings.html', self.get_context(request, password_form=form))
        if kind == 'unit':
            form = UnitRequestForm(request.POST)
            if form.is_valid():
                with transaction.atomic():
                    profile, _ = AccountProfile.objects.get_or_create(
                        user=request.user, defaults={'access_status': AccountProfile.APPROVED},
                    )
                    profile.unit = form.cleaned_data['unit']
                    profile.save(update_fields=['unit'])
                    if profile.unit:
                        access, created = UnitAdminAccess.objects.get_or_create(user=request.user, unit=profile.unit)
                        if not created and access.status == UnitAdminAccess.DENIED:
                            access.status = UnitAdminAccess.PENDING
                            access.reviewed_by = None
                            access.reviewed_at = None
                            access.requested_at = timezone.now()
                            access.save()
                messages.success(request, 'Unit selection saved. New admin requests require superuser approval.')
                return redirect('account-settings')
            return render(request, 'accounts/settings.html', self.get_context(request, unit_form=form))
        if kind == 'site-password':
            if not request.user.is_superuser:
                return HttpResponseForbidden('Only the superuser can change the site password.')
            form = SitePasswordSettingsForm(request.POST, user=request.user)
            if form.is_valid():
                with transaction.atomic():
                    security, _ = SiteSecuritySettings.objects.select_for_update().get_or_create(pk=1)
                    security.set_password(form.cleaned_data['site_password'])
                    security.registration_only = form.cleaned_data['registration_only']
                    security.save()
                request.session['site_password_revision'] = security.revision
                messages.success(request, 'Site password updated.')
                return redirect('account-settings')
            return render(request, 'accounts/settings.html', self.get_context(request, site_form=form))
        return HttpResponseForbidden('Unknown account setting.')


class AccessReviewView(LoginRequiredMixin, View):
    def get(self, request):
        if not request.user.is_superuser:
            return HttpResponseForbidden('Only the superuser can review access.')
        return render(request, 'accounts/access_review.html', {
            'accounts': AccountProfile.objects.filter(user__is_superuser=False).select_related(
                'user', 'access_reviewed_by',
            ).order_by('access_status', '-user__date_joined'),
            'requests': UnitAdminAccess.objects.filter(
                Q(user__planner_profile__access_status=AccountProfile.APPROVED)
                | Q(user__planner_profile__isnull=True),
            ).select_related('user', 'reviewed_by').order_by('status', '-requested_at'),
            'active_unit_slugs': {slug for slug, _ in ACTIVE_UNIT_CHOICES},
        })

    def post(self, request):
        if not request.user.is_superuser:
            return HttpResponseForbidden('Only the superuser can review access.')
        if 'account_id' in request.POST:
            return self.review_account(request)
        action = request.POST.get('action')
        if action not in ('approve', 'deny', 'revoke'):
            return HttpResponseForbidden('Unknown access action.')
        with transaction.atomic():
            access = get_object_or_404(UnitAdminAccess.objects.select_for_update(), pk=request.POST.get('request_id'))
            if not has_site_access(access.user):
                return HttpResponseForbidden('Approve website access before changing unit admin access.')
            access.status = UnitAdminAccess.APPROVED if action == 'approve' else UnitAdminAccess.DENIED
            access.reviewed_at = timezone.now()
            access.reviewed_by = request.user
            access.save(update_fields=['status', 'reviewed_at', 'reviewed_by'])
        messages.success(request, 'Unit admin access updated.')
        return redirect('access-review')

    def review_account(self, request):
        action = request.POST.get('action')
        if action not in ('approve-viewer', 'approve-admin', 'deny-account', 'revoke-account'):
            return HttpResponseForbidden('Unknown access action.')
        with transaction.atomic():
            profile = get_object_or_404(
                AccountProfile.objects.select_for_update().select_related('user'),
                pk=request.POST.get('account_id'), user__is_superuser=False,
            )
            if action == 'approve-admin' and profile.unit not in dict(ACTIVE_UNIT_CHOICES):
                return HttpResponseForbidden('An active unit request is required for admin access.')
            approved = action in ('approve-viewer', 'approve-admin')
            reviewed_at = timezone.now()
            profile.access_status = AccountProfile.APPROVED if approved else AccountProfile.DENIED
            profile.access_reviewed_at = reviewed_at
            profile.access_reviewed_by = request.user
            profile.save(update_fields=['access_status', 'access_reviewed_at', 'access_reviewed_by'])
            if action == 'approve-admin':
                UnitAdminAccess.objects.update_or_create(user=profile.user, unit=profile.unit, defaults={
                    'status': UnitAdminAccess.APPROVED, 'reviewed_at': reviewed_at, 'reviewed_by': request.user,
                })
            else:
                UnitAdminAccess.objects.filter(user=profile.user).update(
                    status=UnitAdminAccess.DENIED, reviewed_at=reviewed_at, reviewed_by=request.user,
                )
        messages.success(request, 'Website access updated.')
        return redirect('access-review')


class SiteAccessView(AccountRateLimitMixin, LoginRequiredMixin, FormView):
    template_name = 'accounts/form.html'
    form_class = SiteAccessForm
    extra_context = {'page_title': 'Site Password', 'submit_label': 'Continue'}

    def form_valid(self, form):
        self.request.session['site_password_revision'] = SiteSecuritySettings.current().revision
        target = self.request.GET.get('next', '/')
        if not url_has_allowed_host_and_scheme(target, allowed_hosts={self.request.get_host()}, require_https=self.request.is_secure()):
            target = '/'
        return redirect(target)


def recovery_available(form):
    if not settings.RECOVERY_EMAIL_ENABLED:
        form.add_error(None, 'Recovery email is not configured. Contact the site administrator.')
        return False
    try:
        with get_connection() as connection:
            connection.open()
    except (OSError, smtplib.SMTPException):
        form.add_error(None, 'Recovery email is unavailable. Please try again later.')
        return False
    return True


class PlannerPasswordResetView(AccountRateLimitMixin, PasswordResetView):
    form_class = PlannerPasswordResetForm
    template_name = 'accounts/form.html'
    email_template_name = 'accounts/password_reset_email.txt'
    subject_template_name = 'accounts/password_reset_subject.txt'
    extra_context = {'page_title': 'Reset Password', 'submit_label': 'Send Reset Link'}

    def form_valid(self, form):
        if not recovery_available(form):
            return self.form_invalid(form)
        try:
            return super().form_valid(form)
        except (OSError, smtplib.SMTPException):
            logger.warning('Password recovery delivery failed.')
            return redirect(self.success_url)


class UsernameRecoveryView(AccountRateLimitMixin, FormView):
    template_name = 'accounts/form.html'
    form_class = UsernameRecoveryForm
    success_url = reverse_lazy('username_reset_done')
    extra_context = {'page_title': 'Reset Username', 'submit_label': 'Send Reset Link'}

    def form_valid(self, form):
        if not recovery_available(form):
            return self.form_invalid(form)
        users = get_user_model().objects.filter(email__iexact=form.cleaned_data['email'], is_active=True)
        for user in users:
            if not user.has_usable_password():
                continue
            path = reverse('username_reset_confirm', kwargs={
                'uidb64': urlsafe_base64_encode(force_bytes(user.pk)),
                'token': username_reset_token.make_token(user),
            })
            link = self.request.build_absolute_uri(path)
            try:
                send_mail('Reset your MAG-12 Scheduling username',
                          f'Use this link to choose a new username:\n{link}\n\nThis link expires in one hour. If you did not request this, ignore this email.',
                          settings.DEFAULT_FROM_EMAIL, [user.email])
            except (OSError, smtplib.SMTPException):
                logger.warning('Username recovery delivery failed.')
        return super().form_valid(form)


class UsernameResetConfirmView(AccountRateLimitMixin, PasswordResetConfirmView):
    template_name = 'accounts/reset_confirm.html'
    form_class = UsernameResetForm
    token_generator = username_reset_token
    reset_url_token = 'set-username'
    success_url = reverse_lazy('username_reset_complete')
    extra_context = {'page_title': 'New Username', 'submit_label': 'Save Username'}
