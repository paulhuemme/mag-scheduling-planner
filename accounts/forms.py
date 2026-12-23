from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import PasswordResetForm, UserCreationForm

from events.units import ACTIVE_UNIT_CHOICES

from .models import AccountProfile, SiteSecuritySettings


def site_password_field(required=True):
    return forms.CharField(label='Site Password', required=required, strip=False, widget=forms.PasswordInput(attrs={'autocomplete': 'off'}))


def validate_site_password(value, registration=False):
    security = SiteSecuritySettings.current()
    if not security.password_hash:
        if registration:
            raise forms.ValidationError('Registration is unavailable until the superuser sets the site password.')
        return security
    if (registration or not security.registration_only) and not security.check_password(value):
        raise forms.ValidationError('The site password is incorrect.')
    return security


class RegistrationForm(UserCreationForm):
    email = forms.EmailField(label='Email')
    unit = forms.ChoiceField(label='Unit / Admin Access Request', choices=(('', 'View only - no unit'), *ACTIVE_UNIT_CHOICES), required=False)
    site_password = site_password_field()

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ('username', 'email', 'unit', 'password1', 'password2', 'site_password')

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if get_user_model().objects.filter(email__iexact=email).exists() or AccountProfile.objects.filter(recovery_email=email).exists():
            raise forms.ValidationError('An account already uses this email address.')
        return email

    def clean_site_password(self):
        value = self.cleaned_data['site_password']
        validate_site_password(value, registration=True)
        return value


class UsernameChangeForm(forms.ModelForm):
    current_password = forms.CharField(label='Current Password', strip=False, widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}))

    class Meta:
        model = get_user_model()
        fields = ('username',)

    def clean_current_password(self):
        if not self.instance.check_password(self.cleaned_data['current_password']):
            raise forms.ValidationError('The current password is incorrect.')
        return self.cleaned_data['current_password']

    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        if get_user_model().objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('This username is already in use.')
        return username


class UnitRequestForm(forms.Form):
    unit = forms.ChoiceField(label='Unit', choices=(('', 'View only - no unit'), *ACTIVE_UNIT_CHOICES), required=False)


class SitePasswordSettingsForm(forms.Form):
    current_password = forms.CharField(label='Your Account Password', strip=False, widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}))
    site_password = forms.CharField(label='New Site Password', strip=False, min_length=12, widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    confirm_password = forms.CharField(label='Confirm Site Password', strip=False, widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    registration_only = forms.BooleanField(label='Require site password only when registering', required=False)

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_current_password(self):
        value = self.cleaned_data['current_password']
        if not self.user.check_password(value):
            raise forms.ValidationError('Your account password is incorrect.')
        return value

    def clean_site_password(self):
        value = self.cleaned_data['site_password']
        password_validation.validate_password(value)
        return value

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('site_password') != cleaned.get('confirm_password'):
            self.add_error('confirm_password', 'The site passwords do not match.')
        return cleaned


class SiteAccessForm(forms.Form):
    site_password = site_password_field()

    def clean_site_password(self):
        value = self.cleaned_data['site_password']
        validate_site_password(value)
        return value


class RecoverySitePasswordMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        security = SiteSecuritySettings.current()
        if security.password_hash and not security.registration_only:
            self.fields['site_password'] = site_password_field()

    def clean(self):
        cleaned = super().clean()
        validate_site_password(cleaned.get('site_password', ''))
        return cleaned


class PlannerPasswordResetForm(RecoverySitePasswordMixin, PasswordResetForm):
    pass


class UsernameRecoveryForm(RecoverySitePasswordMixin, forms.Form):
    email = forms.EmailField(label='Email')


class UsernameResetForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ('username',)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, instance=user, **kwargs)

    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        if get_user_model().objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('This username is already in use.')
        return username
