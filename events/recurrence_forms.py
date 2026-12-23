from django import forms
from django.db import transaction
from django.utils import timezone

from .models import DefaultMeeting, ScheduleCode, ScheduleRecurrence
from .recurrence import configure_template_recurrence


class RecurringNodeFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        select = lambda: forms.Select(attrs={'class': 'form-select'})
        self.fields.update({
            'repeat': forms.ChoiceField(label='Recurring Event', required=False, initial='none',
                choices=[('none', 'Not Recurring'), *ScheduleRecurrence.FREQUENCIES], widget=select()),
            'repeat_start_date': forms.DateField(label='Start Date', required=False, initial=timezone.localdate,
                widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}, format='%Y-%m-%d')),
            'repeat_until_date': forms.DateField(label='End Date', required=False,
                widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}, format='%Y-%m-%d')),
            'repeat_weekday': forms.TypedChoiceField(label='Weekly Day', choices=[('', '---------'), *DefaultMeeting.WEEKDAY_CHOICES],
                coerce=int, empty_value=None, required=False, widget=select()),
            'repeat_monthly_pattern': forms.ChoiceField(label='Monthly Pattern', choices=DefaultMeeting.MONTHLY_PATTERN_TYPES,
                initial='date', required=False, widget=select()),
            'repeat_day_of_month': forms.IntegerField(label='Day of Month', required=False, min_value=1, max_value=31,
                widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 31})),
            'repeat_monthly_week': forms.TypedChoiceField(label='Week of Month', choices=[('', '---------'), *DefaultMeeting.WEEK_ORDINAL_CHOICES],
                coerce=int, empty_value=None, required=False, widget=select()),
            'repeat_monthly_weekday': forms.TypedChoiceField(label='Monthly Weekday', choices=[('', '---------'), *DefaultMeeting.WEEKDAY_CHOICES],
                coerce=int, empty_value=None, required=False, widget=select()),
            'repeat_start_time': forms.TimeField(label='Start Time', required=False,
                widget=forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'step': 60}, format='%H:%M')),
            'repeat_end_time': forms.TimeField(label='End Time', required=False,
                widget=forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'step': 60}, format='%H:%M')),
        })
        for name, field in self.fields.items():
            if name == 'repeat' or name.startswith('repeat_'):
                field.widget.attrs['data-node-recurrence'] = name
        rule = getattr(self.instance, 'weekly_recurrence', None) if self.instance.pk else None
        if rule:
            self.initial.update({
                'repeat': rule.frequency if rule.is_active else 'none', 'repeat_start_date': rule.start_date,
                'repeat_until_date': rule.until_date, 'repeat_weekday': rule.weekdays[0] if rule.weekdays else None,
                'repeat_monthly_pattern': rule.monthly_pattern, 'repeat_day_of_month': rule.day_of_month,
                'repeat_monthly_week': rule.monthly_week, 'repeat_monthly_weekday': rule.monthly_weekday,
                'repeat_start_time': rule.start_time, 'repeat_end_time': rule.end_time,
            })
        elif getattr(self.instance, 'recurrence', 'none') in ('daily', 'weekly'):
            self.initial.update({
                'repeat': self.instance.recurrence, 'repeat_weekday': self.instance.recurrence_day_of_week,
                'repeat_start_time': self.instance.default_start_time, 'repeat_end_time': self.instance.default_end_time,
            })

    def clean(self):
        data = super().clean()
        if self.add_prefix('repeat') not in self.data or data.get('repeat') in ('', 'none', None):
            return data
        for name in ('repeat_start_date', 'repeat_start_time', 'repeat_end_time'):
            if data.get(name) is None:
                self.add_error(name, 'This field is required for a recurring node.')
        first, last = data.get('repeat_start_date'), data.get('repeat_until_date')
        if first and last and last < first:
            self.add_error('repeat_until_date', 'End date must be on or after the start date.')
        if data.get('repeat_start_time') and data.get('repeat_start_time') == data.get('repeat_end_time'):
            self.add_error('repeat_end_time', 'Start and end times must differ.')
        if data.get('repeat') == 'weekly' and data.get('repeat_weekday') is None:
            self.add_error('repeat_weekday', 'Choose the weekly day.')
        if data.get('repeat') == 'monthly':
            names = ('repeat_monthly_week', 'repeat_monthly_weekday') if data.get('repeat_monthly_pattern') == 'weekday' else ('repeat_day_of_month',)
            for name in names:
                if data.get(name) is None:
                    self.add_error(name, 'Choose the monthly pattern.')
        return data

    def save_recurrence(self, instance):
        if self.add_prefix('repeat') not in self.data:
            return
        data = self.cleaned_data
        frequency = data.get('repeat') or 'none'
        values = None if frequency == 'none' else {
            'frequency': frequency, 'interval': 1, 'start_date': data['repeat_start_date'],
            'until_date': data.get('repeat_until_date'), 'start_time': data['repeat_start_time'], 'end_time': data['repeat_end_time'],
            'weekdays': [data['repeat_weekday']] if frequency == 'weekly' else [],
            'monthly_pattern': data.get('repeat_monthly_pattern') or 'date',
            'day_of_month': data.get('repeat_day_of_month'), 'monthly_week': data.get('repeat_monthly_week'),
            'monthly_weekday': data.get('repeat_monthly_weekday'),
        }
        configure_template_recurrence(instance, values)
        if isinstance(instance, ScheduleCode):
            instance.recurrence = ScheduleCode.RECURRENCE_NONE
            instance.recurrence_day_of_week = None
            instance.save(update_fields=['recurrence', 'recurrence_day_of_week'])

    @transaction.atomic
    def save(self, commit=True):
        instance = super().save(commit=commit)
        if commit:
            self.save_recurrence(instance)
        return instance
