import re
from datetime import time

from django import forms
from django.db import transaction
from django.db.models import Q
from django.utils.text import slugify
from .recurrence_forms import RecurringNodeFormMixin

from .models import (
    AirspaceSubSelection,
    CurrencyRule,
    DefaultMeeting,
    Event,
    ExternalAgency,
    ExternalAgencyStatus,
    MaintenancePlanTemplate,
    MaintenancePlanCategory,
    MonthlyFlightFlow,
    MonthlyFlowPreset,
    MonthlyNodeCategory,
    Personnel,
    PersonnelCategory,
    PersonnelQualification,
    PersonnelSubCategory,
    Pilot,
    PilotQualification,
    RosterEvent,
    ScheduleAssignment,
    ScheduleCode,
    WebsiteLink,
    SCLConfiguration,
    SimulatorSpins,
    FlightClearance,
)

try:
    from .models import FlightAirportLocation
except ImportError:
    FlightAirportLocation = None

if not hasattr(ScheduleCode, 'DUTY'):
    ScheduleCode.DUTY = 'duty'
if not hasattr(ScheduleCode, 'SNIV'):
    ScheduleCode.SNIV = 'sniv'
if not hasattr(ScheduleCode, 'MX'):
    ScheduleCode.MX = 'mx'
if not hasattr(ScheduleCode, 'S2'):
    ScheduleCode.S2 = 's2'
if not hasattr(ScheduleCode, 'S4'):
    ScheduleCode.S4 = 's4'
if not hasattr(ScheduleCode, 'S5'):
    ScheduleCode.S5 = 's5'
if not hasattr(ScheduleCode, 'S6'):
    ScheduleCode.S6 = 's6'

S_SHOP_CODE_TYPES = (ScheduleCode.S2, ScheduleCode.S4, ScheduleCode.S5, ScheduleCode.S6)
S_SHOP_CODE_LABELS = {
    ScheduleCode.S2: 'S-2 Node',
    ScheduleCode.S4: 'S-4 Node',
    ScheduleCode.S5: 'S-5 Node',
    ScheduleCode.S6: 'S-6 Node',
}


class RosterExerciseChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.title


def get_roster_exercise_queryset():
    representative_ids = []
    seen_recurring_groups = set()
    exercises = MonthlyFlightFlow.objects.filter(
        node_type__in=(MonthlyFlightFlow.EVENT, MonthlyFlightFlow.EXERCISE),
    ).order_by('flow_date', 'start_time', 'order', 'id')

    for exercise in exercises:
        if exercise.recurrence_group_key:
            if exercise.recurrence_group_key in seen_recurring_groups:
                continue
            seen_recurring_groups.add(exercise.recurrence_group_key)
        representative_ids.append(exercise.id)

    return MonthlyFlightFlow.objects.filter(
        id__in=representative_ids,
    ).order_by('-flow_date', 'start_time', 'title')


def get_roster_exercise_representative(exercise):
    if not exercise or not exercise.recurrence_group_key:
        return exercise
    return MonthlyFlightFlow.objects.filter(
        node_type__in=(MonthlyFlightFlow.EVENT, MonthlyFlightFlow.EXERCISE),
        recurrence_group_key=exercise.recurrence_group_key,
    ).order_by('flow_date', 'start_time', 'order', 'id').first() or exercise


class EventForm(forms.ModelForm):
    class Meta:
        model = Event
        fields = ('title', 'description', 'location', 'start_time', 'end_time')
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 4}),
            'location': forms.TextInput(attrs={'class': 'form-control'}),
            'start_time': forms.DateTimeInput(
                attrs={'class': 'form-control', 'type': 'datetime-local', 'lang': 'en-GB'},
                format='%Y-%m-%dT%H:%M',
            ),
            'end_time': forms.DateTimeInput(
                attrs={'class': 'form-control', 'type': 'datetime-local', 'lang': 'en-GB'},
                format='%Y-%m-%dT%H:%M',
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['start_time'].input_formats = ['%Y-%m-%dT%H:%M']
        self.fields['end_time'].input_formats = ['%Y-%m-%dT%H:%M']


class SavedActiveModelForm(forms.ModelForm):
    def save(self, commit=True):
        instance = super().save(commit=False)
        if hasattr(instance, 'is_active'):
            instance.is_active = True
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class FlightClearanceForm(SavedActiveModelForm):
    class Meta:
        model = FlightClearance
        fields = ('title',)
        widgets = {'title': forms.TextInput(attrs={'class': 'form-control', 'autocomplete': 'off'})}

    def clean_title(self):
        title = self.cleaned_data['title']
        if FlightClearance.objects.filter(title=title, is_active=True).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('This clearance title already exists.')
        return title


class SimulatorSpinsForm(SavedActiveModelForm):
    class Meta:
        model = SimulatorSpins
        fields = ('title',)
        widgets = {'title': forms.TextInput(attrs={'class': 'form-control', 'autocomplete': 'off'})}

    def clean_title(self):
        title = self.cleaned_data['title']
        if SimulatorSpins.objects.filter(title=title, is_active=True).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('This SPINS title already exists.')
        return title


class SCLConfigurationForm(SavedActiveModelForm):
    letter = forms.ChoiceField(label='Letters', required=False, choices=[('', '---------'), *[(chr(n), chr(n)) for n in range(65, 91)]],
                               widget=forms.Select(attrs={'class': 'form-select', 'data-scl-insert': ''}))
    number = forms.ChoiceField(label='Numbers', required=False, choices=[('', '---------'), *[(str(n), str(n)) for n in range(100)]],
                               widget=forms.Select(attrs={'class': 'form-select', 'data-scl-insert': ''}))
    code = forms.CharField(label='SCL', max_length=120, strip=False,
                           widget=forms.TextInput(attrs={'class': 'form-control', 'data-scl-code': '', 'autocomplete': 'off'}))

    class Meta:
        model = SCLConfiguration
        fields = ('letter', 'number', 'code', 'description')
        labels = {'description': 'Configuration'}
        widgets = {'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 4})}

    def clean_code(self):
        value = self.cleaned_data['code']
        if not value.strip():
            raise forms.ValidationError('Enter an SCL code.')
        existing = SCLConfiguration.objects.filter(code=value, is_active=True).exclude(pk=self.instance.pk)
        if existing.exists():
            raise forms.ValidationError('This SCL already exists.')
        return value


class WebsiteLinkForm(SavedActiveModelForm):
    class Meta:
        model = WebsiteLink
        fields = ('title', 'url', 'category', 'order')
        labels = {'title': 'Title', 'url': 'Website URL', 'order': 'Order'}
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control'}),
            'url': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://'}),
            'category': forms.Select(attrs={'class': 'form-control'}),
            'order': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
        }


class RosterLinkedSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        instance = getattr(value, 'instance', None)
        if instance and getattr(instance, 'category_id', None):
            option['attrs']['data-category-id'] = str(instance.category_id)
        if instance and getattr(instance, 'subcategory_id', None):
            option['attrs']['data-subcategory-id'] = str(instance.subcategory_id)
        return option


class PilotQualificationSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        instance = getattr(value, 'instance', None)
        if instance:
            option['attrs']['data-color'] = instance.color
        return option


class PilotRosterForm(SavedActiveModelForm):
    class Meta:
        model = Pilot
        fields = ('name', 'qualification', 'color')
        labels = {
            'name': 'Pilot Name',
        }
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Pilot name'}),
            'qualification': PilotQualificationSelect(attrs={'class': 'form-select'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['qualification'].queryset = PilotQualification.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.qualification_id),
        )
        self.fields['qualification'].empty_label = 'No Qualification'
        self.fields['color'].required = False

    def clean_color(self):
        return self.cleaned_data.get('color') or self.instance.color or '#e60000'

    def clean(self):
        values = super().clean()
        qualification = values.get('qualification')
        if qualification and qualification.color:
            values['color'] = qualification.color
        return values


class PilotQualificationForm(forms.ModelForm):
    class Meta:
        model = PilotQualification
        fields = ('name', 'color')
        labels = {'name': 'Qualification'}
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Qualification name'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('auto_id', 'pilot_qualification_%s')
        super().__init__(*args, **kwargs)
        if not self.is_bound and not self.instance.color:
            self.initial['color'] = '#e60000'

    def clean_color(self):
        if 'color' not in self.data:
            return self.instance.color
        return self.cleaned_data.get('color', '')

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        if PilotQualification.objects.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('A qualification with this name already exists.')
        return name


class RosterEventForm(RecurringNodeFormMixin, SavedActiveModelForm):
    exercise = RosterExerciseChoiceField(
        queryset=MonthlyFlightFlow.objects.none(),
        required=False,
        label='Attached Exercise',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = RosterEvent
        fields = ('title', 'description', 'exercise', 'color')
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'UDP, DET, WTI support'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional notes'}),
            'exercise': forms.Select(attrs={'class': 'form-select'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['exercise'].queryset = get_roster_exercise_queryset()
        representative = get_roster_exercise_representative(getattr(self.instance, 'exercise', None))
        if representative:
            self.initial['exercise'] = representative.id


class PersonnelForm(SavedActiveModelForm):
    class Meta:
        model = Personnel
        fields = ('name', 'category', 'subcategory', 'qualification', 'color')
        labels = {
            'name': 'Personnel Name',
            'subcategory': 'Subcategory',
            'qualification': 'Qualification',
        }
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Name'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'subcategory': RosterLinkedSelect(attrs={'class': 'form-select'}),
            'qualification': RosterLinkedSelect(attrs={'class': 'form-select'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].queryset = PersonnelCategory.objects.filter(is_active=True)
        self.fields['category'].required = False
        self.fields['category'].empty_label = 'Uncategorized'
        self.fields['subcategory'].queryset = PersonnelSubCategory.objects.filter(is_active=True, category__is_active=True).select_related('category')
        self.fields['subcategory'].required = False
        self.fields['subcategory'].empty_label = 'No Subcategory'
        self.fields['qualification'].queryset = PersonnelQualification.objects.filter(is_active=True, category__is_active=True).select_related('category')
        self.fields['qualification'].required = False
        self.fields['qualification'].empty_label = 'No Qualification'

    def clean(self):
        cleaned_data = super().clean()
        category = cleaned_data.get('category')
        subcategory = cleaned_data.get('subcategory')
        qualification = cleaned_data.get('qualification')

        if subcategory and not category:
            cleaned_data['category'] = subcategory.category
            category = subcategory.category
        if subcategory and category and subcategory.category_id != category.id:
            self.add_error('subcategory', 'Choose a subcategory inside the selected category.')

        if qualification and not category:
            cleaned_data['category'] = qualification.category
            category = qualification.category
        if qualification and category and qualification.category_id != category.id:
            self.add_error('qualification', 'Choose a qualification inside the selected category.')
        return cleaned_data


class PersonnelCategoryForm(SavedActiveModelForm):
    class Meta:
        model = PersonnelCategory
        fields = ('name', 'color')
        labels = {
            'name': 'Category Name',
        }
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Category name'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }


class PersonnelSubCategoryForm(SavedActiveModelForm):
    class Meta:
        model = PersonnelSubCategory
        fields = ('category', 'name', 'color')
        labels = {
            'name': 'Subcategory Name',
        }
        widgets = {
            'category': forms.Select(attrs={'class': 'form-select'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Subcategory name'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].queryset = PersonnelCategory.objects.filter(is_active=True)


class PersonnelQualificationForm(SavedActiveModelForm):
    class Meta:
        model = PersonnelQualification
        fields = ('category', 'name')
        labels = {
            'name': 'Qualification Name',
        }
        widgets = {
            'category': forms.Select(attrs={'class': 'form-select'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Qualification name'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].queryset = PersonnelCategory.objects.filter(is_active=True)

    def clean(self):
        return super().clean()

    def save(self, commit=True):
        qualification = super().save(commit=False)
        qualification.subcategory = None
        if commit:
            qualification.save()
        return qualification


class ScheduleCodeRosterForm(RecurringNodeFormMixin, forms.ModelForm):
    duration_hours = forms.ChoiceField(
        choices=[(str(value), str(value)) for value in range(0, 13)],
        initial='1',
        label='Default Hours',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    duration_minutes = forms.ChoiceField(
        choices=[('0', '00'), ('15', '15'), ('30', '30'), ('45', '45')],
        initial='0',
        label='Default Minutes',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = ScheduleCode
        fields = (
            'code',
            'stage',
            'tmr',
            'event',
            'device',
            'proficiency',
            'environment',
            'ip',
            'prerequisite',
            'hours',
            'brief_hours',
            'debrief_hours',
            'brief_debrief_transparency',
            'label',
            'notes',
            'location',
            'default_start_time',
            'default_end_time',
            'recurrence',
            'recurrence_day_of_week',
            'code_type',
            'note_lane',
            'color',
        )
        labels = {
            'label': 'Label',
            'tmr': 'TMR',
            'ip': 'IP',
            'brief_hours': 'Brief Hours',
            'debrief_hours': 'Debrief Hours',
            'brief_debrief_transparency': 'Brief/Debrief Transparency',
            'default_start_time': 'Default Start Time',
            'default_end_time': 'Default End Time',
            'recurrence': 'Recurring Event',
            'recurrence_day_of_week': 'Weekly Day',
        }
        widgets = {
            'code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'T&R'}),
            'stage': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Stage'}),
            'tmr': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'TMR'}),
            'event': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Event'}),
            'device': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Device'}),
            'proficiency': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Proficiency'}),
            'environment': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Environment'}),
            'ip': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'IP'}),
            'prerequisite': forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'placeholder': 'Prerequisite'}),
            'hours': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1', 'placeholder': 'Hours'}),
            'brief_hours': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1', 'placeholder': 'Brief hours'}),
            'debrief_hours': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1', 'placeholder': 'Debrief hours'}),
            'brief_debrief_transparency': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'max': 90, 'step': 5, 'placeholder': '0 solid, 90 faint'}),
            'label': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Training and readiness'}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional notes'}),
            'location': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Location'}),
            'default_start_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'lang': 'en-GB'}),
            'default_end_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'lang': 'en-GB'}),
            'recurrence': forms.Select(attrs={'class': 'form-select'}),
            'recurrence_day_of_week': forms.Select(attrs={'class': 'form-select'}),
            'code_type': forms.Select(attrs={'class': 'form-select'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def clean_code(self):
        return self.cleaned_data.get('code', '').strip().upper()

    def __init__(self, *args, **kwargs):
        self.fixed_code_type = kwargs.pop('fixed_code_type', None)
        self.allowed_code_types = kwargs.pop('allowed_code_types', None)
        super().__init__(*args, **kwargs)
        choices = list(self.fields['code_type'].choices)
        self.fields.pop('recurrence', None)
        self.fields.pop('recurrence_day_of_week', None)
        self.fields['note_lane'].label = 'Section'
        self.fields['note_lane'].widget.attrs['class'] = 'form-select'
        for value, label in (
            (ScheduleCode.DUTY, 'Duty Type'),
            (ScheduleCode.SNIV, 'SNIV Type'),
            (ScheduleCode.MX, 'MX Node'),
            *S_SHOP_CODE_LABELS.items(),
        ):
            if value not in [choice[0] for choice in choices]:
                choices.append((value, label))
        self.fields['code_type'].choices = choices
        if self.allowed_code_types:
            self.allowed_code_types = tuple(self.allowed_code_types)
            self.fields['code_type'].choices = [
                choice for choice in self.fields['code_type'].choices
                if choice[0] in self.allowed_code_types
            ]
            selected_code_type = (
                self.data.get(self.add_prefix('code_type'))
                if self.is_bound
                else getattr(self.instance, 'code_type', None)
            ) or self.allowed_code_types[0]
            if selected_code_type not in self.allowed_code_types:
                selected_code_type = self.allowed_code_types[0]
            self.fields['code_type'].initial = selected_code_type
            self.effective_code_type = selected_code_type
        else:
            self.effective_code_type = self.fixed_code_type
        if self.fixed_code_type:
            self.fields['code_type'].initial = self.fixed_code_type
            self.fields['code_type'].widget = forms.HiddenInput()
            self.effective_code_type = self.fixed_code_type
        if self.effective_code_type != ScheduleCode.NOTE:
            self.fields.pop('note_lane', None)
        if self.effective_code_type not in (ScheduleCode.DUTY, ScheduleCode.SNIV):
            self.fields.pop('recurrence', None)
            self.fields.pop('recurrence_day_of_week', None)
        if self.uses_title_notes_duration:
            self.fields['code'].required = False
            self.fields['code'].widget = forms.HiddenInput()
            self.fields['label'].label = 'Title'
            self.fields['label'].widget.attrs['placeholder'] = 'Title'
            duration = self.instance.default_duration_minutes if self.instance and self.instance.pk else 60
            self.fields['duration_hours'].initial = str(duration // 60)
            self.fields['duration_minutes'].initial = str(duration % 60)
            if self.effective_code_type == ScheduleCode.DUTY:
                self.fields.pop('duration_hours', None)
                self.fields.pop('duration_minutes', None)
                self.fields.pop('location', None)
            elif self.effective_code_type == ScheduleCode.SNIV:
                self.fields['label'].label = 'SNIV Name'
                self.fields['label'].widget.attrs['placeholder'] = 'SNIV name'
                self.fields.pop('duration_hours', None)
                self.fields.pop('duration_minutes', None)
                self.fields.pop('location', None)
                self.fields.pop('default_start_time', None)
                self.fields.pop('default_end_time', None)
                self.fields.pop('recurrence', None)
                self.fields.pop('recurrence_day_of_week', None)
            elif self.effective_code_type in (ScheduleCode.MX, ScheduleCode.NOTE, *S_SHOP_CODE_TYPES):
                if self.effective_code_type == ScheduleCode.NOTE:
                    self.fields.pop('location', None)
                if self.effective_code_type not in (ScheduleCode.MX, ScheduleCode.NOTE):
                    self.fields.pop('duration_hours', None)
                    self.fields.pop('duration_minutes', None)
                self.fields.pop('default_start_time', None)
                self.fields.pop('default_end_time', None)
        else:
            self.fields.pop('duration_hours', None)
            self.fields.pop('duration_minutes', None)
            self.fields.pop('location', None)
            self.fields.pop('default_start_time', None)
            self.fields.pop('default_end_time', None)
            if self.effective_code_type in (ScheduleCode.EVENT, ScheduleCode.SIMULATOR):
                self.fields['label'].required = False
                self.fields['label'].widget = forms.HiddenInput()
        if self.effective_code_type in (ScheduleCode.DUTY, ScheduleCode.SNIV, ScheduleCode.MX, ScheduleCode.NOTE, *S_SHOP_CODE_TYPES):
            for field_name in ('stage', 'tmr', 'event', 'device', 'proficiency', 'environment', 'ip', 'prerequisite', 'hours', 'brief_hours', 'debrief_hours', 'brief_debrief_transparency'):
                self.fields.pop(field_name, None)
        if self.uses_title_notes_duration:
            self.order_fields([
                'label',
                'note_lane',
                'notes',
                'duration_hours',
                'duration_minutes',
                'location',
                'default_start_time',
                'default_end_time',
                'recurrence',
                'recurrence_day_of_week',
                'color',
                'code',
                'code_type',
            ])

    def clean_code_type(self):
        if self.fixed_code_type:
            return self.fixed_code_type
        code_type = self.cleaned_data.get('code_type')
        if self.allowed_code_types and code_type not in self.allowed_code_types:
            raise forms.ValidationError('Choose a valid node type.')
        return code_type

    @property
    def uses_title_notes_duration(self):
        return self.effective_code_type in (ScheduleCode.DUTY, ScheduleCode.SNIV, ScheduleCode.MX, ScheduleCode.NOTE, *S_SHOP_CODE_TYPES)

    def clean(self):
        cleaned_data = super().clean()
        if not self.uses_title_notes_duration:
            code = (cleaned_data.get('code') or '').strip().upper()
            event = (cleaned_data.get('event') or '').strip()
            label = (cleaned_data.get('label') or '').strip()
            cleaned_data['label'] = event or label or code
            return cleaned_data

        title = (cleaned_data.get('label') or '').strip()
        code = (cleaned_data.get('code') or '').strip().upper()
        if not code:
            generated = slugify(title).replace('-', '_').upper()
            code = (generated or self.fixed_code_type.upper())[:24]
        cleaned_data['code'] = code
        recurrence = cleaned_data.get('recurrence')
        if (
            'recurrence_day_of_week' in self.fields
            and recurrence == ScheduleCode.RECURRENCE_WEEKLY
            and cleaned_data.get('recurrence_day_of_week') is None
        ):
            self.add_error('recurrence_day_of_week', 'Choose the weekly day.')
        if 'recurrence_day_of_week' in self.fields and recurrence != ScheduleCode.RECURRENCE_WEEKLY:
            cleaned_data['recurrence_day_of_week'] = None
        if self.effective_code_type == ScheduleCode.SNIV:
            cleaned_data['default_duration_minutes'] = (
                self.instance.default_duration_minutes if self.instance and self.instance.pk else 60
            )
            return cleaned_data

        if self.effective_code_type in S_SHOP_CODE_TYPES:
            cleaned_data['default_duration_minutes'] = (
                self.instance.default_duration_minutes if self.instance and self.instance.pk else 60
            )
            return cleaned_data

        if self.effective_code_type == ScheduleCode.DUTY:
            start = cleaned_data.get('default_start_time') or cleaned_data.get('repeat_start_time')
            end = cleaned_data.get('default_end_time') or cleaned_data.get('repeat_end_time')
            cleaned_data['default_start_time'], cleaned_data['default_end_time'] = start, end
            if not start:
                self.add_error('default_start_time', 'Choose the default duty start time.')
            if not end:
                self.add_error('default_end_time', 'Choose the default duty end time.')
            if not start or not end:
                return cleaned_data
            start_minutes = (start.hour * 60) + start.minute
            end_minutes = (end.hour * 60) + end.minute
            if end_minutes <= start_minutes:
                end_minutes += 24 * 60
            total_minutes = end_minutes - start_minutes
        else:
            try:
                hours = int(cleaned_data.get('duration_hours') or 0)
                minutes = int(cleaned_data.get('duration_minutes') or 0)
            except (TypeError, ValueError):
                self.add_error('duration_minutes', 'Choose a valid default time length.')
                return cleaned_data
            total_minutes = (hours * 60) + minutes
        if total_minutes < 15:
            target_field = 'default_end_time' if self.effective_code_type == ScheduleCode.DUTY else 'duration_minutes'
            self.add_error(target_field, 'Default time length must be at least 15 minutes.')
        cleaned_data['default_duration_minutes'] = total_minutes
        return cleaned_data

    @transaction.atomic
    def save(self, commit=True):
        code = super().save(commit=False)
        code.is_active = True
        if self.uses_title_notes_duration:
            code.code = self.cleaned_data['code']
            code.default_duration_minutes = self.cleaned_data['default_duration_minutes']
        if self.effective_code_type == ScheduleCode.SNIV:
            code.recurrence = ScheduleCode.RECURRENCE_NONE
            code.recurrence_day_of_week = None
            code.default_start_time = None
            code.default_end_time = None
        if commit:
            code.save()
            self.save_m2m()
            self.save_recurrence(code)
        return code


class MaintenancePlanCategoryForm(forms.ModelForm):
    class Meta:
        model = MaintenancePlanCategory
        fields = ('name',)
        labels = {'name': 'Category'}
        widgets = {'name': forms.TextInput(attrs={'class': 'form-control'})}


class MaintenancePlanTemplateForm(forms.ModelForm):
    duration_hours = forms.ChoiceField(
        choices=[(str(value), str(value)) for value in range(0, 13)],
        initial='1',
        label='Default Hours',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    duration_minutes = forms.ChoiceField(
        choices=[('0', '00'), ('15', '15'), ('30', '30'), ('45', '45')],
        initial='0',
        label='Default Minutes',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = MaintenancePlanTemplate
        fields = ('category', 'title', 'notes', 'color')
        widgets = {
            'category': forms.Select(attrs={'class': 'form-select'}),
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Repair / maintenance node'}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional repair or scheduling notes'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].queryset = MaintenancePlanCategory.objects.all()
        self.fields['category'].empty_label = 'Repair Nodes'
        duration = self.instance.default_duration_minutes if self.instance and self.instance.pk else 60
        self.fields['duration_hours'].initial = str(duration // 60)
        self.fields['duration_minutes'].initial = str(duration % 60)
        self.order_fields(['category', 'title', 'notes', 'duration_hours', 'duration_minutes', 'color'])

    def clean(self):
        cleaned_data = super().clean()
        try:
            hours = int(cleaned_data.get('duration_hours') or 0)
            minutes = int(cleaned_data.get('duration_minutes') or 0)
        except (TypeError, ValueError):
            self.add_error('duration_minutes', 'Choose a valid default time length.')
            return cleaned_data
        total_minutes = (hours * 60) + minutes
        if total_minutes < 15:
            self.add_error('duration_minutes', 'Default time length must be at least 15 minutes.')
        cleaned_data['default_duration_minutes'] = total_minutes
        return cleaned_data

    def save(self, commit=True):
        template = super().save(commit=False)
        template.default_duration_minutes = self.cleaned_data['default_duration_minutes']
        template.is_active = True
        if commit:
            template.save()
            self.save_m2m()
        return template


class FlightCodeChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.code


class CurrencyRuleForm(SavedActiveModelForm):
    class Meta:
        model = CurrencyRule
        fields = ('event_code', 'required_code', 'lookback_days', 'notes')
        field_classes = {
            'event_code': FlightCodeChoiceField,
            'required_code': FlightCodeChoiceField,
        }
        labels = {
            'event_code': 'Flight Event',
            'required_code': 'Required Prior Event',
            'lookback_days': 'Lookback Days',
        }
        widgets = {
            'event_code': forms.Select(attrs={'class': 'form-select'}),
            'required_code': forms.Select(attrs={'class': 'form-select'}),
            'lookback_days': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional notes'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        event_codes = ScheduleCode.objects.filter(code_type=ScheduleCode.EVENT, is_active=True).order_by('order', 'code', 'pk')
        for name in ('event_code', 'required_code'):
            self.fields[name].queryset = event_codes


class MonthlyFlightFlowForm(forms.ModelForm):
    duration_hours = forms.ChoiceField(
        choices=[(str(value), str(value)) for value in range(0, 13)],
        initial='2',
        label='Length Hours',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    duration_minutes = forms.ChoiceField(
        choices=[('0', '00'), ('15', '15'), ('30', '30'), ('45', '45')],
        initial='0',
        label='Length Minutes',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = MonthlyFlightFlow
        fields = (
            'flow_date',
            'node_type',
            'title',
            'start_time',
            'duration_hours',
            'duration_minutes',
            'wave_plan',
            'poc_name',
            'poc_phone',
            'poc_email',
            'external_agency',
            'is_recurring',
            'recurrence_start_date',
            'recurrence_end_date',
            'notes',
            'color',
        )
        labels = {
            'flow_date': 'Date',
            'node_type': 'Node Type',
            'title': 'Node Name',
            'start_time': 'Start Time',
            'wave_plan': 'Aircraft Waves / Fuel',
            'poc_name': 'POC',
            'poc_phone': 'Phone',
            'poc_email': 'Email',
            'is_recurring': 'Recurring Exercise',
            'recurrence_start_date': 'Recurring Start Date',
            'recurrence_end_date': 'Recurring End Date',
        }
        widgets = {
            'flow_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'node_type': forms.Select(attrs={'class': 'form-select'}),
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Flow'}),
            'start_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'lang': 'en-GB'}),
            'wave_plan': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '4 pit 4 pit 4'}),
            'poc_name': forms.TextInput(attrs={'class': 'form-control'}),
            'poc_phone': forms.TextInput(attrs={'class': 'form-control', 'type': 'tel'}),
            'poc_email': forms.EmailInput(attrs={'class': 'form-control'}),
            'external_agency': forms.Select(attrs={'class': 'form-select'}),
            'is_recurring': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'recurrence_start_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'recurrence_end_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional notes'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        self.month_start = kwargs.pop('month_start', None)
        self.locked_node_type = kwargs.pop('locked_node_type', None)
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            duration = self.instance.duration_minutes
            self.fields['duration_hours'].initial = str(duration // 60)
            self.fields['duration_minutes'].initial = str(duration % 60)
        self.fields['node_type'].choices = (
            (MonthlyFlightFlow.FLIGHT_WINDOW, 'Flow'),
            (MonthlyFlightFlow.EXTERNAL_AGENCY, 'External Agency'),
            (MonthlyFlightFlow.EVENT, 'Exercise Node'),
            (MonthlyFlightFlow.EXERCISE, 'Exercise Calendar'),
            (MonthlyFlightFlow.FRAG, 'Frag'),
        )
        node_type_value = self.data.get(self.add_prefix('node_type')) if self.is_bound else None
        self.effective_node_type = (
            node_type_value
            or self.locked_node_type
            or self.initial.get('node_type')
            or getattr(self.instance, 'node_type', None)
            or MonthlyFlightFlow.FLIGHT_WINDOW
        )
        if self.effective_node_type == MonthlyFlightFlow.FLIGHT_WINDOW and not self.is_bound and not self.instance.pk:
            self.initial['title'] = ''
        if self.locked_node_type in dict(self.fields['node_type'].choices):
            self.fields['node_type'].initial = self.locked_node_type
            self.fields['node_type'].widget = forms.HiddenInput()
        if self.effective_node_type == MonthlyFlightFlow.FRAG:
            self.fields['title'].label = 'Title'
            self.fields['title'].widget.attrs['placeholder'] = 'Title'
            self.fields['start_time'].label = 'Time'
            if not self.is_bound and not self.instance.pk:
                self.initial['title'] = ''
                if self.month_start:
                    self.initial['flow_date'] = self.month_start
            for field_name in (
                'duration_hours', 'duration_minutes', 'wave_plan', 'external_agency',
                'is_recurring', 'recurrence_start_date', 'recurrence_end_date', 'notes', 'color',
            ):
                self.fields.pop(field_name, None)
            for field_name in ('poc_name', 'poc_phone', 'poc_email'):
                self.fields[field_name].required = True
            return
        for field_name in ('poc_name', 'poc_phone', 'poc_email'):
            self.fields.pop(field_name, None)
        if self.effective_node_type == MonthlyFlightFlow.EXERCISE:
            self.fields['title'].label = 'Exercise Title'
            self.fields['title'].widget.attrs['placeholder'] = 'Exercise Title'
            if not self.is_bound and not self.instance.pk:
                self.initial['title'] = ''
            self.fields['recurrence_start_date'].label = 'Start Day'
            self.fields['recurrence_end_date'].label = 'End Day'
            if not self.is_bound and not self.instance.pk and self.month_start:
                self.initial['recurrence_start_date'] = self.month_start
                self.initial['recurrence_end_date'] = self.month_start
            self.fields.pop('flow_date', None)
            self.fields.pop('start_time', None)
            self.fields.pop('duration_hours', None)
            self.fields.pop('duration_minutes', None)
            self.fields.pop('wave_plan', None)
            self.fields.pop('external_agency', None)
            self.fields.pop('is_recurring', None)
            return
        if self.effective_node_type == MonthlyFlightFlow.EVENT:
            self.fields['title'].label = 'Exercise Node'
            self.fields['title'].widget.attrs['placeholder'] = 'Exercise Node'
            if not self.is_bound and not self.instance.pk and not self.initial.get('title'):
                self.initial['title'] = 'Exercise Node'
            self.fields.pop('start_time', None)
            self.fields.pop('duration_hours', None)
            self.fields.pop('duration_minutes', None)
            self.fields.pop('wave_plan', None)
            self.fields.pop('external_agency', None)

    def clean_flow_date(self):
        flow_date = self.cleaned_data.get('flow_date')
        if self.month_start and flow_date:
            if flow_date.year != self.month_start.year or flow_date.month != self.month_start.month:
                raise forms.ValidationError('Choose a date inside the selected month.')
        if flow_date and self.effective_node_type == MonthlyFlightFlow.FLIGHT_WINDOW:
            existing_flow = MonthlyFlightFlow.objects.filter(
                node_type=MonthlyFlightFlow.FLIGHT_WINDOW,
                flow_date=flow_date,
            ).exclude(pk=self.instance.pk)
            if existing_flow.exists():
                raise forms.ValidationError('This day already has a flow. Delete it before adding another.')
        return flow_date

    def clean(self):
        cleaned_data = super().clean()
        node_type = cleaned_data.get('node_type') or self.effective_node_type
        if node_type == MonthlyFlightFlow.FRAG:
            cleaned_data['duration_total_minutes'] = 60
            return cleaned_data
        if node_type == MonthlyFlightFlow.EXERCISE:
            start_date = cleaned_data.get('recurrence_start_date')
            end_date = cleaned_data.get('recurrence_end_date')
            if not start_date:
                self.add_error('recurrence_start_date', 'Choose the first day for this exercise.')
            if not end_date:
                self.add_error('recurrence_end_date', 'Choose the last day for this exercise.')
            if start_date and end_date and end_date < start_date:
                self.add_error('recurrence_end_date', 'End day must be on or after the start day.')
            cleaned_data['duration_total_minutes'] = 24 * 60
            return cleaned_data
        if node_type == MonthlyFlightFlow.EVENT:
            cleaned_data['start_time'] = getattr(self.instance, 'start_time', None) or time(8, 0)
            cleaned_data['external_agency'] = None
            cleaned_data['wave_plan'] = ''
            total_minutes = getattr(self.instance, 'duration_minutes', None) or 60
        else:
            try:
                hours = int(cleaned_data.get('duration_hours') or 0)
                minutes = int(cleaned_data.get('duration_minutes') or 0)
            except (TypeError, ValueError):
                self.add_error('duration_minutes', 'Choose a valid length.')
                return cleaned_data

            total_minutes = (hours * 60) + minutes
            if total_minutes < 15:
                self.add_error('duration_minutes', 'Flight window length must be at least 15 minutes.')
        if cleaned_data.get('is_recurring'):
            if cleaned_data.get('node_type') != MonthlyFlightFlow.EVENT:
                self.add_error('is_recurring', 'Recurring dates are only used for exercise nodes.')
            start_date = cleaned_data.get('recurrence_start_date')
            end_date = cleaned_data.get('recurrence_end_date')
            if not start_date:
                self.add_error('recurrence_start_date', 'Choose a recurring start date.')
            if not end_date:
                self.add_error('recurrence_end_date', 'Choose a recurring end date.')
            if start_date and end_date and end_date < start_date:
                self.add_error('recurrence_end_date', 'End date must be on or after the start date.')
        else:
            cleaned_data['recurrence_start_date'] = None
            cleaned_data['recurrence_end_date'] = None
        cleaned_data['duration_total_minutes'] = total_minutes
        return cleaned_data

    def save(self, commit=True):
        flow = super().save(commit=False)
        if self.month_start:
            flow.month = self.month_start
        if flow.node_type == MonthlyFlightFlow.FRAG:
            flow.duration_minutes = 60
            flow.wave_plan = ''
            flow.external_agency = None
            flow.is_recurring = False
            flow.recurrence_start_date = None
            flow.recurrence_end_date = None
            if not flow.pk:
                flow.color = '#32b5a4'
        elif flow.node_type == MonthlyFlightFlow.EXERCISE:
            flow.flow_date = self.cleaned_data['recurrence_start_date']
            flow.month = flow.flow_date.replace(day=1)
            flow.start_time = time(0, 0)
            flow.wave_plan = ''
            flow.external_agency = None
            flow.is_recurring = False
            flow.recurrence_group_key = ''
        elif flow.node_type == MonthlyFlightFlow.EVENT:
            flow.start_time = flow.start_time or time(8, 0)
            flow.wave_plan = ''
            flow.external_agency = None
        if flow.is_recurring and flow.node_type == MonthlyFlightFlow.EVENT and flow.recurrence_start_date:
            flow.flow_date = flow.recurrence_start_date
            flow.month = flow.flow_date.replace(day=1)
        if not flow.is_recurring:
            flow.recurrence_group_key = ''
        flow.duration_minutes = self.cleaned_data['duration_total_minutes']
        if commit:
            flow.save()
        return flow


class MonthlyFlowPresetForm(forms.ModelForm):
    duration_hours = forms.ChoiceField(
        choices=[(str(value), str(value)) for value in range(0, 13)],
        initial='2',
        label='Length Hours',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    duration_minutes = forms.ChoiceField(
        choices=[('0', '00'), ('15', '15'), ('30', '30'), ('45', '45')],
        initial='0',
        label='Length Minutes',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = MonthlyFlowPreset
        fields = ('node_type', 'category', 'title', 'start_time', 'duration_hours', 'duration_minutes', 'notes', 'color')
        labels = {
            'node_type': 'Node Type',
            'category': 'Category',
            'title': 'Node Name',
            'start_time': 'Default Start Time',
        }
        widgets = {
            'node_type': forms.Select(attrs={'class': 'form-select'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Flow'}),
            'start_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'lang': 'en-GB'}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional notes'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        locked_node_type = kwargs.pop('locked_node_type', None)
        locked_category = kwargs.pop('locked_category', None)
        super().__init__(*args, **kwargs)
        self.locked_node_type = locked_node_type
        if self.instance and self.instance.pk:
            duration = self.instance.duration_minutes
            self.fields['duration_hours'].initial = str(duration // 60)
            self.fields['duration_minutes'].initial = str(duration % 60)
        self.fields['node_type'].choices = (
            (MonthlyFlowPreset.FLIGHT_WINDOW, 'Flow'),
            (MonthlyFlowPreset.EVENT, 'Exercise Node'),
            (MonthlyFlowPreset.CUSTOM, 'Custom Category'),
        )
        self.fields['category'].queryset = MonthlyNodeCategory.objects.all()
        self.fields['category'].required = False
        if locked_category:
            self.fields['category'].initial = locked_category.pk
            self.fields['category'].widget = forms.HiddenInput()
        elif locked_node_type != MonthlyFlowPreset.CUSTOM:
            self.fields['category'].widget = forms.HiddenInput()
        if locked_node_type in dict(self.fields['node_type'].choices):
            self.fields['node_type'].initial = locked_node_type
            self.fields['node_type'].widget = forms.HiddenInput()
        if (locked_node_type or self.instance.node_type) == MonthlyFlowPreset.FLIGHT_WINDOW and not self.is_bound and not self.instance.pk:
            self.initial['title'] = ''
        if locked_node_type == MonthlyFlowPreset.EVENT:
            self.fields['title'].label = 'Exercise Node'
            self.fields['title'].widget.attrs['placeholder'] = 'Exercise Node'
            if not self.is_bound and not self.instance.pk and not self.initial.get('title'):
                self.initial['title'] = 'Exercise Node'
            self.fields.pop('start_time', None)
            self.fields.pop('duration_hours', None)
            self.fields.pop('duration_minutes', None)
        if locked_node_type == MonthlyFlowPreset.CUSTOM:
            self.fields['title'].label = 'Title'
            self.fields['title'].widget.attrs['placeholder'] = 'Title'
            self.fields['start_time'].required = False
            self.fields['start_time'].widget = forms.HiddenInput()
            if not self.is_bound and not self.initial.get('start_time') and not getattr(self.instance, 'start_time', None):
                self.initial['start_time'] = time(8, 0)

    def clean(self):
        cleaned_data = super().clean()
        node_type = cleaned_data.get('node_type') or self.locked_node_type
        category = cleaned_data.get('category')
        if node_type == MonthlyFlowPreset.EVENT:
            cleaned_data['category'] = None
            cleaned_data['start_time'] = getattr(self.instance, 'start_time', None) or time(8, 0)
            cleaned_data['duration_total_minutes'] = getattr(self.instance, 'duration_minutes', None) or 60
            return cleaned_data
        if node_type == MonthlyFlowPreset.CUSTOM:
            if not category:
                self.add_error('category', 'Choose a monthly category.')
            if not cleaned_data.get('start_time'):
                cleaned_data['start_time'] = time(8, 0)
        else:
            cleaned_data['category'] = None
        try:
            hours = int(cleaned_data.get('duration_hours') or 0)
            minutes = int(cleaned_data.get('duration_minutes') or 0)
        except (TypeError, ValueError):
            self.add_error('duration_minutes', 'Choose a valid length.')
            return cleaned_data

        total_minutes = (hours * 60) + minutes
        if total_minutes < 15:
            self.add_error('duration_minutes', 'Preset node length must be at least 15 minutes.')
        cleaned_data['duration_total_minutes'] = total_minutes
        return cleaned_data

    def save(self, commit=True):
        preset = super().save(commit=False)
        preset.is_active = True
        if preset.node_type != MonthlyFlowPreset.CUSTOM:
            preset.category = None
        if preset.node_type == MonthlyFlowPreset.EVENT:
            preset.start_time = preset.start_time or time(8, 0)
        preset.duration_minutes = self.cleaned_data['duration_total_minutes']
        if commit:
            preset.save()
        return preset


class MonthlyNodeCategoryForm(forms.ModelForm):
    class Meta:
        model = MonthlyNodeCategory
        fields = ('name', 'color')
        labels = {
            'name': 'Category Name',
        }
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Category name'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }


class AirspaceRosterForm(RecurringNodeFormMixin, forms.ModelForm):
    flight_clearance = forms.ModelChoiceField(label='Clearance', required=False,
        queryset=FlightClearance.objects.none(), empty_label='None', widget=forms.Select(attrs={'class': 'form-select'}))
    name = forms.CharField(
        max_length=120,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Airspace name'}),
    )
    sub_names = forms.CharField(
        label='Sub Names',
        required=False,
        widget=forms.Textarea(attrs={
            'class': 'form-control',
            'placeholder': 'N-1\nN-2',
            'rows': 3,
        }),
        help_text='Enter one sub name per line, or separate names with commas.',
    )

    class Meta:
        model = ScheduleCode
        fields = ('name', 'sub_names', 'flight_clearance', 'color')
        widgets = {
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['flight_clearance'].queryset = FlightClearance.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.flight_clearance_id))
        if self.instance and self.instance.pk:
            self.fields['name'].initial = self.instance.label or self.instance.code
            if not self.is_bound:
                self.fields['sub_names'].initial = '\n'.join(
                    self.instance.subselections.filter(is_active=True).order_by('order', 'name').values_list('name', flat=True)
                )

    def clean_sub_names(self):
        raw_names = self.cleaned_data.get('sub_names') or ''
        names = []
        seen = set()
        for value in re.split(r'[\n,]+', raw_names):
            name = ' '.join(value.strip().split())
            if not name:
                continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            names.append(name)
        return names

    @transaction.atomic
    def save(self, commit=True):
        airspace = super().save(commit=False)
        name = self.cleaned_data['name'].strip()
        sub_names = self.cleaned_data.get('sub_names') or []
        airspace.code = name.upper()
        airspace.label = name
        airspace.code_type = ScheduleCode.AIRSPACE
        airspace.is_active = True
        if commit:
            airspace.save()
            self.save_sub_names(airspace, sub_names)
            self.save_recurrence(airspace)
        return airspace

    def save_sub_names(self, airspace, sub_names):
        existing_options = {
            option.name.casefold(): option
            for option in AirspaceSubSelection.objects.filter(airspace=airspace)
        }
        active_option_ids = []
        for index, name in enumerate(sub_names):
            option = existing_options.get(name.casefold())
            if option:
                option.name = name
                option.is_active = True
                option.order = index
                option.save(update_fields=['name', 'is_active', 'order'])
            else:
                option = AirspaceSubSelection.objects.create(
                    airspace=airspace,
                    name=name,
                    color=airspace.color,
                    order=index,
                    is_active=True,
                )
            active_option_ids.append(option.id)

        AirspaceSubSelection.objects.filter(airspace=airspace).exclude(id__in=active_option_ids).update(is_active=False)


class AirspaceSubSelectionForm(SavedActiveModelForm):
    class Meta:
        model = AirspaceSubSelection
        fields = ('airspace', 'name', 'color')
        widgets = {
            'airspace': forms.Select(attrs={'class': 'form-select'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Sub selection name'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['airspace'].queryset = ScheduleCode.objects.filter(code_type=ScheduleCode.AIRSPACE).order_by('order', 'label')


if FlightAirportLocation:
    class FlightAirportLocationForm(SavedActiveModelForm):
        class Meta:
            model = FlightAirportLocation
            fields = ('icao', 'name')
            labels = {
                'icao': 'Airport ICAO',
            }
            widgets = {
                'icao': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'RJOI'}),
                'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'MCAS Iwakuni'}),
            }

        def clean_icao(self):
            return self.cleaned_data.get('icao', '').strip().upper()
else:
    class FlightAirportLocationForm(forms.Form):
        icao = forms.CharField(
            label='Airport ICAO',
            widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'RJOI'}),
        )
        name = forms.CharField(widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'MCAS Iwakuni'}))

        def __init__(self, *args, **kwargs):
            kwargs.pop('instance', None)
            super().__init__(*args, **kwargs)

        def clean_icao(self):
            return self.cleaned_data.get('icao', '').strip().upper()

        def save(self, *args, **kwargs):
            raise RuntimeError('Flight airport locations require the FlightAirportLocation model.')


class ExternalAgencyForm(RecurringNodeFormMixin, SavedActiveModelForm):
    class Meta:
        model = ExternalAgency
        fields = ('name', 'shop')
        labels = {
            'name': 'Agency Name',
            'shop': 'Applies To',
        }
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Agency name'}),
            'shop': forms.Select(attrs={'class': 'form-select'}),
        }


class ExternalAgencyStatusForm(SavedActiveModelForm):
    class Meta:
        model = ExternalAgencyStatus
        fields = ('label', 'color')
        widgets = {
            'label': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Status label'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }


class BattleRhythmMeetingForm(SavedActiveModelForm):
    class Meta:
        model = DefaultMeeting
        fields = (
            'title',
            'recurrence',
            'day_of_week',
            'day_of_month',
            'monthly_pattern',
            'monthly_week',
            'monthly_weekday',
            'start_time',
            'end_time',
            'attendees',
            'poc',
            'color',
        )
        labels = {
            'poc': 'POC',
        }
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Meeting name'}),
            'recurrence': forms.Select(attrs={'class': 'form-select'}),
            'day_of_week': forms.Select(attrs={'class': 'form-select'}),
            'day_of_month': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 31}),
            'monthly_pattern': forms.Select(attrs={'class': 'form-select'}),
            'monthly_week': forms.Select(attrs={'class': 'form-select'}),
            'monthly_weekday': forms.Select(attrs={'class': 'form-select'}),
            'start_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'lang': 'en-GB'}),
            'end_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'lang': 'en-GB'}),
            'attendees': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'All required, S-3, flight leads'}),
            'poc': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'POC name or contact info'}),
            'color': forms.TextInput(attrs={'class': 'form-control form-control-color', 'type': 'color'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        recurrence = cleaned_data.get('recurrence')
        monthly_pattern = cleaned_data.get('monthly_pattern')

        if recurrence == DefaultMeeting.WEEKLY and cleaned_data.get('day_of_week') is None:
            self.add_error('day_of_week', 'Choose the weekly meeting day.')

        if recurrence == DefaultMeeting.MONTHLY:
            if monthly_pattern == DefaultMeeting.MONTHLY_WEEKDAY:
                if cleaned_data.get('monthly_week') is None:
                    self.add_error('monthly_week', 'Choose which week of the month.')
                if cleaned_data.get('monthly_weekday') is None:
                    self.add_error('monthly_weekday', 'Choose the monthly weekday.')
            elif cleaned_data.get('day_of_month') is None:
                self.add_error('day_of_month', 'Choose the monthly date.')

        return cleaned_data


class OneTimeMeetingForm(forms.ModelForm):
    class Meta:
        model = ScheduleAssignment
        fields = ('schedule_date', 'title', 'start_time', 'end_time', 'meeting_attendees', 'meeting_poc', 'notes')
        labels = {
            'meeting_attendees': 'Attendees',
            'meeting_poc': 'POC',
        }
        widgets = {
            'schedule_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Meeting name'}),
            'start_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'lang': 'en-GB'}),
            'end_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time', 'lang': 'en-GB'}),
            'meeting_attendees': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'All required, S-3, flight leads'}),
            'meeting_poc': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'POC name or contact info'}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional notes'}),
        }

    def save(self, commit=True):
        meeting = super().save(commit=False)
        meeting.lane = ScheduleAssignment.MEETING
        if commit:
            meeting.save()
        return meeting
