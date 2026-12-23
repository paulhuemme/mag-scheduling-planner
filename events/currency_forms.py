from django import forms
from django.forms import inlineformset_factory
from django.utils import timezone

from .models import (CurrencyCodeGroup, CurrencyPolicy, CurrencyPolicyRequirement, Pilot, PilotCurrencyProfile,
                     PilotTrainingRecord, ScheduleAssignment, ScheduleCode)


class CurrencyFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if hasattr(field, 'queryset') and field.queryset.model is ScheduleCode:
                field.label_from_instance = lambda code: code.code
            field.widget.attrs.setdefault('class', 'form-check-input' if isinstance(field.widget, forms.CheckboxInput)
                                          else 'form-select' if isinstance(field.widget, (forms.Select, forms.SelectMultiple)) else 'form-control')


class PolicyForm(CurrencyFormMixin, forms.ModelForm):
    class Meta:
        model = CurrencyPolicy
        fields = ['title', 'target', 'target_codes', 'environment', 'min_inactive_days', 'max_inactive_days', 'more_than_hours', 'at_most_hours', 'is_active']
        labels = {'target': 'Applies to', 'min_inactive_days': 'Inactive days: minimum', 'max_inactive_days': 'Inactive days: maximum',
                  'target_codes': 'Limit to codes (optional)',
                  'more_than_hours': 'More than flight hours', 'at_most_hours': 'At most flight hours'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['target_codes'].queryset = ScheduleCode.objects.filter(code_type='event', is_active=True).order_by('code')

    def clean(self):
        data = super().clean()
        for low, high in [('min_inactive_days', 'max_inactive_days'), ('more_than_hours', 'at_most_hours')]:
            if data.get(low) is not None and data.get(high) is not None and data[low] > data[high]:
                self.add_error(high, 'The maximum must be at least the minimum.')
        for name in ('more_than_hours', 'at_most_hours'):
            if data.get(name) is not None and data[name] < 0:
                self.add_error(name, 'Enter zero or more.')
        if data.get('max_inactive_days') is not None and data.get('min_inactive_days') is None:
            self.add_error('min_inactive_days', 'Enter the minimum inactive days.')
        return data


class RequirementForm(CurrencyFormMixin, forms.ModelForm):
    class Meta:
        model = CurrencyPolicyRequirement
        fields = ['activity', 'environment', 'code', 'code_text', 'count', 'lookback_days']
        labels = {'code': 'Specific code (optional)', 'code_text': 'Code text (before a code exists)',
                  'count': 'Minimum events', 'lookback_days': 'Within days (blank: inactivity period)'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['code'].queryset = ScheduleCode.objects.filter(code_type__in=('event', 'simulator'), is_active=True).order_by('code_type', 'code')
        self.fields['count'].min_value = 1
        self.fields['lookback_days'].min_value = 1

    def clean(self):
        data = super().clean()
        if data.get('code') and data.get('code_text') and data['code'].code.strip() != data['code_text'].strip():
            self.add_error('code_text', 'Use the selected code or matching code text.')
        if data.get('count') is not None and data['count'] < 1:
            self.add_error('count', 'Enter at least one.')
        if data.get('lookback_days') is not None and data['lookback_days'] < 1:
            self.add_error('lookback_days', 'Enter at least one day.')
        return data


RequirementFormSet = inlineformset_factory(CurrencyPolicy, CurrencyPolicyRequirement, form=RequirementForm, extra=1, can_delete=True,
                                           min_num=1, validate_min=True, max_num=20, validate_max=True)


class CodeGroupForm(CurrencyFormMixin, forms.ModelForm):
    class Meta:
        model = CurrencyCodeGroup
        fields = ['key', 'codes']
        labels = {'key': 'Event group', 'codes': 'Codes'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['codes'].queryset = ScheduleCode.objects.filter(code_type__in=('event', 'simulator'), is_active=True).order_by('code_type', 'code')
        self.fields['codes'].widget.attrs['size'] = 8

class PilotCurrencyProfileForm(CurrencyFormMixin, forms.ModelForm):
    class Meta:
        model = PilotCurrencyProfile
        fields = ['flight_hours', 'hours_as_of', 'instrument_completed', 'natops_completed']
        labels = {'flight_hours': 'Total flight hours', 'hours_as_of': 'Hours through date',
                  'instrument_completed': 'Last instrument check', 'natops_completed': 'Last NATOPS check'}
        widgets = {name: forms.DateInput(attrs={'type': 'date'}) for name in ('hours_as_of', 'instrument_completed', 'natops_completed')}

    def clean(self):
        data = super().clean()
        if (data.get('flight_hours') is None) != (data.get('hours_as_of') is None):
            raise forms.ValidationError('Enter both flight hours and the date they include.')
        if data.get('flight_hours') is not None and data['flight_hours'] < 0:
            self.add_error('flight_hours', 'Enter zero or more.')
        for name in ('hours_as_of', 'instrument_completed', 'natops_completed'):
            if data.get(name) and data[name] > timezone.localdate():
                self.add_error(name, 'A completion date cannot be in the future.')
        return data


class TrainingRecordForm(CurrencyFormMixin, forms.ModelForm):
    class Meta:
        model = PilotTrainingRecord
        fields = ['pilot', 'activity', 'completed_at', 'environment', 'duration_minutes', 'codes', 'assignment', 'notes']
        labels = {'completed_at': 'Completed', 'duration_minutes': 'Flight minutes', 'assignment': 'Scheduled node (optional)'}
        widgets = {'completed_at': forms.DateTimeInput(format='%Y-%m-%dT%H:%M', attrs={'type': 'datetime-local'}),
                   'notes': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['pilot'].queryset = Pilot.objects.filter(is_active=True)
        self.fields['codes'].queryset = ScheduleCode.objects.filter(code_type__in=('event', 'simulator'), is_active=True).order_by('code_type', 'code')
        self.fields['assignment'].queryset = ScheduleAssignment.objects.filter(lane__in=('flights', 'simulator'),
            schedule_date__lte=timezone.localdate()).exclude(pilot__isnull=True, secondary_pilot__isnull=True).order_by('-schedule_date', 'start_time')
        self.fields['assignment'].label_from_instance = lambda item: f'{item.schedule_date} {item.start_time:%H%M} — {item.display_title}'

    def clean(self):
        data = super().clean()
        if data.get('completed_at') and data['completed_at'] > timezone.now():
            self.add_error('completed_at', 'Record completed events only.')
        if data.get('activity') in ('flight', 'strafe', 'vl'):
            if not data.get('environment'):
                self.add_error('environment', 'Select Day or Night for a flight.')
            if not data.get('duration_minutes'):
                self.add_error('duration_minutes', 'Enter the flight duration.')
        assignment, pilot = data.get('assignment'), data.get('pilot')
        if assignment and pilot:
            if data.get('completed_at'):
                from .views import get_assignment_datetimes
                start, _end = get_assignment_datetimes(assignment)
                if data['completed_at'] < timezone.make_aware(start):
                    self.add_error('completed_at', 'A completion cannot precede the scheduled event start.')
            if pilot.pk not in (assignment.pilot_id, assignment.secondary_pilot_id):
                self.add_error('assignment', 'Select a node assigned to this pilot.')
            from .schedule_docx import is_export_flight, is_export_note
            is_flight = is_export_flight(assignment)
            if is_export_note(assignment) or (not is_flight and (not assignment.code or assignment.code.code_type != 'simulator')):
                self.add_error('assignment', 'Select a flight or simulator event.')
            if (data.get('activity') in ('flight', 'strafe', 'vl')) != is_flight:
                self.add_error('assignment', 'The record type must match the scheduled event.')
            if PilotTrainingRecord.objects.filter(pilot=pilot, assignment=assignment).exclude(pk=self.instance.pk).exists():
                self.add_error('assignment', 'This pilot already has a completion record for this node.')
        return data
