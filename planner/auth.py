from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView

from accounts.forms import site_password_field, validate_site_password
from accounts.models import SiteSecuritySettings
from accounts.permissions import has_site_access
from accounts.views import AccountRateLimitMixin


class PlannerAuthenticationForm(AuthenticationForm):
    remember = forms.BooleanField(label='Remember me', required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].widget.attrs.update({
            'class': 'planner-login-input', 'autocomplete': 'username',
            'autocapitalize': 'none', 'spellcheck': 'false',
        })
        self.fields['password'].widget.attrs.update({
            'class': 'planner-login-input', 'autocomplete': 'current-password',
        })
        security = SiteSecuritySettings.current()
        if security.password_hash and not security.registration_only:
            self.fields['site_password'] = site_password_field()
            self.fields['site_password'].widget.attrs['class'] = 'planner-login-input'

    def clean(self):
        validate_site_password(self.cleaned_data.get('site_password', ''))
        return super().clean()

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not has_site_access(user):
            raise forms.ValidationError(
                'Your website access has not been approved. Contact the site administrator.',
                code='access_not_approved',
            )


class PlannerLoginView(AccountRateLimitMixin, LoginView):
    template_name = 'registration/login.html'
    authentication_form = PlannerAuthenticationForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        self.request.session.set_expiry(
            settings.SESSION_COOKIE_AGE if form.cleaned_data['remember'] else 0,
        )
        self.request.session['site_password_revision'] = SiteSecuritySettings.current().revision
        return response
