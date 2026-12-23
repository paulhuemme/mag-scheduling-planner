from datetime import timedelta
import re
import uuid

from django.conf import settings
from django.core.validators import RegexValidator, URLValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from .scoping import UnitScopedModel
from .units import reverse


def flight_code_sort_key(value):
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r'(\d+)', str(value)) if part
    ), str(value)


class Event(UnitScopedModel):
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    location = models.CharField(max_length=160, blank=True)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(blank=True, null=True)
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(blank=True, null=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_events',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-start_time', '-created_at']

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('events:home')

    def is_over(self):
        now = timezone.now()
        event_end = self.end_time or self.start_time
        return event_end <= now


class SCLConfiguration(UnitScopedModel):
    code = models.CharField(max_length=120)
    description = models.TextField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['code', 'pk']
        constraints = [models.UniqueConstraint(fields=['unit', 'code'], condition=models.Q(is_active=True),
                                               name='unique_active_scl_configuration')]

    def __str__(self):
        return self.code


class FlightClearance(UnitScopedModel):
    title = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['title', 'pk']
        constraints = [models.UniqueConstraint(fields=['unit', 'title'], condition=models.Q(is_active=True),
                                               name='unique_active_flight_clearance')]

    def __str__(self):
        return self.title


class SimulatorSpins(UnitScopedModel):
    title = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['title', 'pk']
        constraints = [models.UniqueConstraint(fields=['unit', 'title'], condition=models.Q(is_active=True),
                                               name='unique_active_simulator_spins')]

    def __str__(self):
        return self.title


class WebsiteLink(UnitScopedModel):
    CATEGORY_CHOICES = [
        ('general', 'General'),
        ('s1', 'S-1'),
        ('s2', 'S-2'),
        ('s3', 'S-3'),
        ('s4', 'S-4'),
        ('s5', 'S-5'),
        ('s6', 'S-6'),
        ('flight_operations', 'Flight Operations'),
        ('airspace', 'Airspace'),
        ('maintenance', 'Maintenance'),
    ]

    title = models.CharField(max_length=140)
    category = models.CharField(max_length=24, choices=CATEGORY_CHOICES, default='general')
    url = models.URLField(max_length=2048, validators=[URLValidator(schemes=['http', 'https'])])
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'title', 'pk']

    def __str__(self):
        return self.title


def pilot_qualification_key():
    return uuid.uuid4().hex


class PilotQualification(UnitScopedModel):
    name = models.CharField(max_length=120)
    color = models.CharField(max_length=7, blank=True, default='', validators=[
        RegexValidator(r'^#[0-9a-fA-F]{6}$', 'Choose a valid color.'),
    ])
    key = models.CharField(max_length=40, default=pilot_qualification_key, editable=False)
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'name', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['unit', 'key'], name='unique_unit_pilot_qualification_key'),
            models.UniqueConstraint(Lower('name'), 'unit', name='unique_unit_pilot_qualification_name'),
        ]

    def __str__(self):
        return self.name


class Pilot(UnitScopedModel):
    SECTION_LEAD = 'section_lead'
    DIVISION_LEAD = 'division_lead'
    LTI = 'lti'
    MISSION_COMMANDER = 'mission_commander'
    WTI = 'wti'

    QUALIFICATION_CHOICES = (
        (SECTION_LEAD, 'Section Lead'),
        (DIVISION_LEAD, 'Division Lead'),
        (LTI, 'LTI'),
        (MISSION_COMMANDER, 'Mission Commander'),
        (WTI, 'WTI'),
    )

    name = models.CharField(max_length=120)
    qualification = models.ForeignKey(
        PilotQualification, on_delete=models.PROTECT, blank=True, null=True, related_name='pilots',
    )
    color = models.CharField(max_length=7, default='#e60000')
    currency_valid_until = models.DateField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'name']

    def __str__(self):
        return self.name

    def is_current_for(self, date_value):
        return bool(self.currency_valid_until and self.currency_valid_until >= date_value)

    def get_qualification_display(self):
        return self.qualification.name if self.qualification_id else ''

    @property
    def qualification_key(self):
        return self.qualification.key if self.qualification_id else ''

    @property
    def qualification_rank(self):
        ranks = {
            self.WTI: 5,
            self.MISSION_COMMANDER: 4,
            self.LTI: 3,
            self.DIVISION_LEAD: 2,
            self.SECTION_LEAD: 1,
        }
        return ranks.get(self.qualification_key, 0)


class PersonnelCategory(UnitScopedModel):
    name = models.CharField(max_length=120)
    color = models.CharField(max_length=7, default='#f0c04c')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'name']
        verbose_name_plural = 'Personnel categories'

    def __str__(self):
        return self.name


class PersonnelSubCategory(UnitScopedModel):
    category = models.ForeignKey(PersonnelCategory, on_delete=models.CASCADE, related_name='subcategories')
    name = models.CharField(max_length=120)
    color = models.CharField(max_length=7, default='#f0c04c')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['category__order', 'order', 'name']
        verbose_name_plural = 'Personnel subcategories'

    def __str__(self):
        return f'{self.category.name}: {self.name}'


class PersonnelQualification(UnitScopedModel):
    category = models.ForeignKey(PersonnelCategory, on_delete=models.CASCADE, related_name='qualifications')
    subcategory = models.ForeignKey(
        PersonnelSubCategory,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name='qualifications',
    )
    name = models.CharField(max_length=120)
    color = models.CharField(max_length=7, default='#f0c04c')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['category__order', 'subcategory__order', 'order', 'name']
        verbose_name_plural = 'Personnel qualifications'

    def __str__(self):
        return f'{self.category.name}: {self.name}'


class Personnel(UnitScopedModel):
    name = models.CharField(max_length=120)
    category = models.ForeignKey(PersonnelCategory, on_delete=models.SET_NULL, blank=True, null=True, related_name='personnel')
    subcategory = models.ForeignKey(PersonnelSubCategory, on_delete=models.SET_NULL, blank=True, null=True, related_name='personnel')
    qualification = models.ForeignKey(PersonnelQualification, on_delete=models.SET_NULL, blank=True, null=True, related_name='personnel')
    pilot = models.OneToOneField(Pilot, on_delete=models.SET_NULL, blank=True, null=True, related_name='personnel_record')
    color = models.CharField(max_length=7, default='#f0c04c')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['category__order', 'subcategory__order', 'order', 'name']
        verbose_name_plural = 'Personnel'

    def __str__(self):
        return self.name

    @property
    def display_group(self):
        if self.subcategory:
            return f'{self.category.name if self.category else "Personnel"} / {self.subcategory.name}'
        if self.category:
            return self.category.name
        return 'Personnel'


class RosterEvent(UnitScopedModel):
    title = models.CharField(max_length=140)
    description = models.TextField(blank=True)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    exercise = models.ForeignKey(
        'MonthlyFlightFlow',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='roster_events',
    )
    category = models.ForeignKey(
        PersonnelCategory,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='roster_events',
    )
    subcategory = models.ForeignKey(
        PersonnelSubCategory,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='roster_events',
    )
    color = models.CharField(max_length=7, default='#f0c04c')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_roster_events',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['start_time', 'order', 'title']

    def __str__(self):
        return self.title

    def overlaps(self, start_time, end_time):
        return self.start_time < end_time and self.end_time > start_time

    @property
    def grouping_label(self):
        if self.subcategory:
            return self.subcategory.name
        if self.category:
            return self.category.name
        return ''


class RosterEventMember(UnitScopedModel):
    roster_event = models.ForeignKey(RosterEvent, on_delete=models.CASCADE, related_name='members')
    personnel = models.ForeignKey(Personnel, on_delete=models.CASCADE, blank=True, null=True, related_name='roster_event_memberships')
    pilot = models.ForeignKey(Pilot, on_delete=models.CASCADE, blank=True, null=True, related_name='roster_event_memberships')
    role = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = [
            'roster_event__start_time',
            'personnel__category__order',
            'personnel__subcategory__order',
            'personnel__order',
            'pilot__order',
            'personnel__name',
            'pilot__name',
        ]
        constraints = [
            models.UniqueConstraint(fields=['roster_event', 'pilot'], name='unique_roster_event_member'),
            models.UniqueConstraint(fields=['roster_event', 'personnel'], name='unique_roster_event_personnel_member'),
        ]

    def __str__(self):
        return f'{self.display_name} - {self.roster_event}'

    @property
    def display_name(self):
        if self.personnel:
            return self.personnel.name
        if self.pilot:
            return self.pilot.name
        return 'No Personnel'

    @property
    def display_color(self):
        if self.personnel:
            return self.personnel.color
        if self.pilot:
            return self.pilot.color
        return '#f0c04c'

    @property
    def display_category(self):
        if self.personnel and self.personnel.category:
            return self.personnel.category.name
        if self.pilot:
            return 'Pilot'
        return ''

    @property
    def display_qualification(self):
        if self.personnel and self.personnel.qualification:
            return self.personnel.qualification.name
        if self.pilot and self.pilot.qualification:
            return self.pilot.get_qualification_display()
        return ''

    @property
    def display_detail(self):
        if self.personnel:
            if self.personnel.qualification:
                return self.personnel.qualification.name
            return self.personnel.display_group
        if self.pilot:
            return self.pilot.get_qualification_display() if self.pilot.qualification else 'Pilot'
        return ''


class ScheduleCode(UnitScopedModel):
    EVENT = 'event'
    SIMULATOR = 'simulator'
    AIRSPACE = 'airspace'
    DUTY = 'duty'
    SNIV = 'sniv'
    MX = 'mx'
    S2 = 's2'
    S4 = 's4'
    S5 = 's5'
    S6 = 's6'
    NOTE = 'note'
    RECURRENCE_NONE = 'none'
    RECURRENCE_DAILY = 'daily'
    RECURRENCE_WEEKLY = 'weekly'

    CODE_TYPES = (
        (EVENT, 'Event Code'),
        (SIMULATOR, 'Simulator'),
        (AIRSPACE, 'Airspace'),
        (DUTY, 'Duty Type'),
        (SNIV, 'SNIV Type'),
        (MX, 'MX Node'),
        (S2, 'S-2 Node'),
        (S4, 'S-4 Node'),
        (S5, 'S-5 Node'),
        (S6, 'S-6 Node'),
        (NOTE, 'Note'),
    )
    NOTE_LANES = (
        ('roster', 'S-1'), ('roster_s_2', 'S-2'), ('planned_flow', 'Duties & SNIVs'),
        ('flights', 'Flights / External Agencies'), ('airspace', 'Airspace'),
        ('simulator', 'Simulator'), ('maintenance', 'Maintenance'), ('meeting', 'Meetings'),
        ('roster_s_4', 'S-4'), ('roster_s_5', 'S-5'), ('roster_s_6', 'S-6'),
    )
    RECURRENCE_CHOICES = (
        (RECURRENCE_NONE, 'Not Recurring'),
        (RECURRENCE_DAILY, 'Every Day'),
        (RECURRENCE_WEEKLY, 'Weekly'),
    )
    WEEKDAY_CHOICES = (
        (0, 'Monday'),
        (1, 'Tuesday'),
        (2, 'Wednesday'),
        (3, 'Thursday'),
        (4, 'Friday'),
        (5, 'Saturday'),
        (6, 'Sunday'),
    )

    code = models.CharField(max_length=24)
    flight_clearance = models.ForeignKey(FlightClearance, on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='airspaces')
    label = models.CharField(max_length=120)
    stage = models.CharField(max_length=80, blank=True)
    tmr = models.CharField(max_length=80, blank=True, verbose_name='TMR')
    event = models.CharField(max_length=120, blank=True)
    device = models.CharField(max_length=120, blank=True)
    proficiency = models.CharField(max_length=120, blank=True)
    environment = models.CharField(max_length=120, blank=True)
    ip = models.CharField(max_length=120, blank=True, verbose_name='IP')
    prerequisite = models.TextField(blank=True)
    hours = models.DecimalField(max_digits=5, decimal_places=1, blank=True, null=True)
    brief_hours = models.DecimalField(max_digits=4, decimal_places=1, default=0)
    debrief_hours = models.DecimalField(max_digits=4, decimal_places=1, default=0)
    brief_debrief_transparency = models.PositiveSmallIntegerField(default=55)
    notes = models.TextField(blank=True)
    location = models.CharField(max_length=120, blank=True)
    default_start_time = models.TimeField(blank=True, null=True)
    default_end_time = models.TimeField(blank=True, null=True)
    default_duration_minutes = models.PositiveIntegerField(default=60)
    recurrence = models.CharField(max_length=20, choices=RECURRENCE_CHOICES, default=RECURRENCE_NONE)
    recurrence_day_of_week = models.PositiveSmallIntegerField(choices=WEEKDAY_CHOICES, blank=True, null=True)
    code_type = models.CharField(max_length=20, choices=CODE_TYPES, default=EVENT)
    note_lane = models.CharField(max_length=30, choices=NOTE_LANES, default='roster')
    color = models.CharField(max_length=7, default='#f0c04c')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['code_type', 'order', 'code']

    def __str__(self):
        return f'{self.code} - {self.label}'

    @property
    def detail_summary(self):
        details = [
            ('Stage', self.stage),
            ('TMR', self.tmr),
            ('Event', self.event),
            ('Device', self.device),
            ('Proficiency', self.proficiency),
            ('Environment', self.environment),
            ('IP', self.ip),
            ('Prerequisite', self.prerequisite),
        ]
        parts = [f'{label}: {value}' for label, value in details if value]
        if self.hours is not None:
            parts.append(f'Hours: {str(self.hours).rstrip("0").rstrip(".")}')
        if self.brief_hours:
            parts.append(f'Brief: {str(self.brief_hours).rstrip("0").rstrip(".")} hr')
        if self.debrief_hours:
            parts.append(f'Debrief: {str(self.debrief_hours).rstrip("0").rstrip(".")} hr')
        if self.brief_hours or self.debrief_hours:
            parts.append(f'Transparency: {self.brief_debrief_transparency}%')
        if self.notes:
            parts.append(f'Notes: {self.notes}')
        return ' | '.join(parts)

    def recurs_on(self, date_value):
        if self.recurrence == self.RECURRENCE_DAILY:
            return True
        if self.recurrence == self.RECURRENCE_WEEKLY:
            return self.recurrence_day_of_week == date_value.weekday()
        return False

    @property
    def recurrence_summary(self):
        if self.recurrence == self.RECURRENCE_DAILY:
            return 'Every day'
        if self.recurrence == self.RECURRENCE_WEEKLY and self.recurrence_day_of_week is not None:
            return f'Every {dict(self.WEEKDAY_CHOICES).get(self.recurrence_day_of_week)}'
        return ''


class CurrencyRule(UnitScopedModel):
    event_code = models.ForeignKey(ScheduleCode, on_delete=models.CASCADE, related_name='currency_rules')
    required_code = models.ForeignKey(ScheduleCode, on_delete=models.CASCADE, related_name='currency_requirements')
    lookback_days = models.PositiveIntegerField(default=30)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'event_code__code']

    def __str__(self):
        return f'{self.event_code.code} requires {self.required_code.code} within {self.lookback_days} days'


class PilotCurrencyProfile(UnitScopedModel):
    pilot = models.OneToOneField(Pilot, on_delete=models.CASCADE, related_name='currency_profile')
    flight_hours = models.DecimalField(max_digits=9, decimal_places=1, null=True, blank=True)
    hours_as_of = models.DateField(null=True, blank=True)
    instrument_completed = models.DateField(null=True, blank=True)
    natops_completed = models.DateField(null=True, blank=True)


class CurrencyCodeGroup(UnitScopedModel):
    GROUPS = [('bfm', 'BFM'), ('strafe', 'Strafe'), ('vl', 'VL'), ('ep_exam', 'EP Exam'),
              ('ep_sim', 'EP Sim'), ('natops', 'NATOPS Check'), ('instrument', 'Instrument Check'), ('co_syllabus', 'CO Syllabus')]
    key = models.CharField(max_length=24, choices=GROUPS)
    codes = models.ManyToManyField(ScheduleCode, blank=True, related_name='currency_groups')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['unit', 'key'], name='unique_currency_code_group')]


class PilotTrainingRecord(UnitScopedModel):
    ACTIVITIES = [('flight', 'Flight'), ('simulator', 'Simulator'), ('strafe', 'Strafe Flight'), ('vl', 'VL Flight'),
                  ('ep_exam', 'EP Exam'), ('ep_sim', 'EP Sim'), ('natops', 'NATOPS Check'),
                  ('instrument', 'Instrument Check'), ('co_syllabus', 'CO Syllabus')]
    ENVIRONMENTS = [('', 'Not applicable'), ('day', 'Day'), ('night', 'Night')]
    pilot = models.ForeignKey(Pilot, on_delete=models.CASCADE, related_name='training_records')
    activity = models.CharField(max_length=24, choices=ACTIVITIES)
    completed_at = models.DateTimeField()
    environment = models.CharField(max_length=8, choices=ENVIRONMENTS, blank=True)
    duration_minutes = models.PositiveIntegerField(default=0)
    codes = models.ManyToManyField(ScheduleCode, blank=True, related_name='training_records')
    assignment = models.ForeignKey('ScheduleAssignment', on_delete=models.SET_NULL, blank=True, null=True, related_name='training_records')
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ['-completed_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['unit', 'pilot', 'assignment'], condition=models.Q(assignment__isnull=False),
                                               name='unique_pilot_assignment_training')]


class CurrencyPolicy(UnitScopedModel):
    TARGETS = [('flight', 'All Flights'), ('bfm', 'BFM'), ('strafe', 'Strafe'), ('vl', 'VL')]
    key = models.CharField(max_length=60, blank=True)
    title = models.CharField(max_length=140)
    target = models.CharField(max_length=24, choices=TARGETS, default='flight')
    target_codes = models.ManyToManyField(ScheduleCode, blank=True, related_name='target_currency_policies')
    environment = models.CharField(max_length=8, choices=[('', 'Day and Night'), ('day', 'Day'), ('night', 'Night')], blank=True)
    min_inactive_days = models.PositiveIntegerField(null=True, blank=True)
    max_inactive_days = models.PositiveIntegerField(null=True, blank=True)
    more_than_hours = models.DecimalField(max_digits=9, decimal_places=1, null=True, blank=True)
    at_most_hours = models.DecimalField(max_digits=9, decimal_places=1, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['pk']
        constraints = [models.UniqueConstraint(fields=['unit', 'key'], condition=~models.Q(key=''), name='unique_standard_currency_policy')]


class CurrencyPolicyRequirement(UnitScopedModel):
    policy = models.ForeignKey(CurrencyPolicy, on_delete=models.CASCADE, related_name='requirements')
    activity = models.CharField(max_length=24, choices=PilotTrainingRecord.ACTIVITIES)
    environment = models.CharField(max_length=8, choices=[('', 'Day and Night'), ('day', 'Day'), ('night', 'Night')], blank=True)
    code = models.ForeignKey(ScheduleCode, on_delete=models.PROTECT, null=True, blank=True)
    code_text = models.CharField(max_length=24, blank=True)
    count = models.PositiveIntegerField(default=1)
    lookback_days = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ['pk']


class AirspaceSubSelection(UnitScopedModel):
    airspace = models.ForeignKey(ScheduleCode, on_delete=models.CASCADE, related_name='subselections')
    name = models.CharField(max_length=120)
    color = models.CharField(max_length=7, default='#f0c04c')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['airspace', 'order', 'name']

    def __str__(self):
        return f'{self.airspace.label}: {self.name}'


class FlightAirportLocation(UnitScopedModel):
    icao = models.CharField(max_length=8)
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'icao']

    def __str__(self):
        return f'{self.icao} - {self.name}'


class MonthlyNodeCategory(UnitScopedModel):
    name = models.CharField(max_length=120)
    color = models.CharField(max_length=7, default='#f0c04c')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Monthly node categories'
        constraints = [models.UniqueConstraint(fields=['unit', 'name'], name='unique_unit_monthly_category')]

    def __str__(self):
        return self.name


class MonthlyFlowPreset(UnitScopedModel):
    FLIGHT_WINDOW = 'flight_window'
    EVENT = 'event'
    CUSTOM = 'custom'
    NODE_TYPE_CHOICES = (
        (FLIGHT_WINDOW, 'Flight Window'),
        (EVENT, 'Exercise'),
        (CUSTOM, 'Custom Category'),
    )
    node_type = models.CharField(max_length=30, choices=NODE_TYPE_CHOICES, default=FLIGHT_WINDOW)
    category = models.ForeignKey(
        MonthlyNodeCategory,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='preset_nodes',
    )
    title = models.CharField(max_length=120, default='Flight Window')
    start_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField(default=120)
    wave_plan = models.CharField(max_length=160, blank=True, help_text='Example: 4 pit 4 pit 4')
    notes = models.TextField(blank=True)
    color = models.CharField(max_length=7, default='#d9d9d9')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'start_time', 'title']

    def __str__(self):
        return self.title

    @property
    def display_name(self):
        if self.node_type == self.FLIGHT_WINDOW and self.title.strip() == 'Flight Window':
            return 'Flow'
        return self.title

    @property
    def duration_label(self):
        hours = self.duration_minutes // 60
        minutes = self.duration_minutes % 60
        if hours and minutes:
            return f'{hours}h {minutes}m'
        if hours:
            return f'{hours}h'
        return f'{minutes}m'

    @property
    def end_time(self):
        from datetime import datetime, timedelta

        return (datetime.combine(timezone.localdate(), self.start_time) + timedelta(minutes=self.duration_minutes)).time()


class MonthlyFlightFlow(UnitScopedModel):
    FLIGHT_WINDOW = 'flight_window'
    EXTERNAL_AGENCY = 'external_agency'
    EVENT = 'event'
    EXERCISE = 'exercise'
    FRAG = 'frag'
    CUSTOM = 'custom'
    NODE_TYPE_CHOICES = (
        (FLIGHT_WINDOW, 'Flight Window'),
        (EXTERNAL_AGENCY, 'External Agency'),
        (EVENT, 'Exercise Node'),
        (EXERCISE, 'Exercise Calendar'),
        (FRAG, 'Frag'),
        (CUSTOM, 'Custom Category'),
    )
    month = models.DateField()
    flow_date = models.DateField()
    node_type = models.CharField(max_length=30, choices=NODE_TYPE_CHOICES, default=FLIGHT_WINDOW)
    category = models.ForeignKey(
        MonthlyNodeCategory,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='monthly_nodes',
    )
    title = models.CharField(max_length=120, default='Flight Window')
    start_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField(default=120)
    wave_plan = models.CharField(max_length=160, blank=True, help_text='Example: 4 pit 4 pit 4')
    weekly_generated_slots = models.JSONField(default=dict, blank=True, editable=False)
    poc_name = models.CharField(max_length=120, blank=True)
    poc_phone = models.CharField(max_length=40, blank=True)
    poc_email = models.EmailField(blank=True)
    notes = models.TextField(blank=True)
    color = models.CharField(max_length=7, default='#d9d9d9')
    is_recurring = models.BooleanField(default=False)
    recurrence_start_date = models.DateField(blank=True, null=True)
    recurrence_end_date = models.DateField(blank=True, null=True)
    recurrence_group_key = models.CharField(max_length=36, blank=True, db_index=True)
    external_agency = models.ForeignKey(
        'ExternalAgency',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='monthly_nodes',
    )
    order = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_monthly_flight_flows',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['flow_date', 'start_time', 'order']
        constraints = [
            models.UniqueConstraint(
                fields=['unit', 'flow_date'],
                condition=models.Q(node_type='flight_window'),
                name='unique_monthly_flight_flow_date',
            ),
        ]

    def __str__(self):
        return f'{self.flow_date}: {self.title}'

    @property
    def display_name(self):
        if self.node_type == self.FLIGHT_WINDOW and self.title.strip() == 'Flight Window':
            return 'Flow'
        return self.title

    @property
    def end_time(self):
        from datetime import datetime, timedelta

        return (datetime.combine(self.flow_date, self.start_time) + timedelta(minutes=self.duration_minutes)).time()

    @property
    def duration_label(self):
        hours = self.duration_minutes // 60
        minutes = self.duration_minutes % 60
        if hours and minutes:
            return f'{hours}h {minutes}m'
        if hours:
            return f'{hours}h'
        return f'{minutes}m'


class ExternalAgencyStatus(UnitScopedModel):
    label = models.CharField(max_length=80)
    color = models.CharField(max_length=7, default='#6c757d')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'label']
        verbose_name_plural = 'External agency statuses'

    def __str__(self):
        return self.label


class ExternalAgency(UnitScopedModel):
    SHOP_S3 = 's3'
    SHOP_S4 = 's4'
    SHOP_CHOICES = (
        (SHOP_S3, 'S-3'),
        (SHOP_S4, 'S-4'),
    )

    name = models.CharField(max_length=140)
    shop = models.CharField(max_length=10, choices=SHOP_CHOICES, default=SHOP_S3)
    poc_name = models.CharField(max_length=120, blank=True)
    poc_number = models.CharField(max_length=60, blank=True)
    poc_email = models.EmailField(blank=True)
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'name']
        verbose_name_plural = 'External agencies'

    def __str__(self):
        return self.name


class DefaultMeeting(UnitScopedModel):
    DAILY = 'daily'
    WEEKLY = 'weekly'
    MONTHLY = 'monthly'
    MONTHLY_DATE = 'date'
    MONTHLY_WEEKDAY = 'weekday'

    FIRST = 1
    SECOND = 2
    THIRD = 3
    FOURTH = 4
    LAST = 5

    RECURRENCE_TYPES = (
        (DAILY, 'Daily'),
        (WEEKLY, 'Weekly'),
        (MONTHLY, 'Monthly'),
    )
    MONTHLY_PATTERN_TYPES = (
        (MONTHLY_DATE, 'Specific date'),
        (MONTHLY_WEEKDAY, 'Weekday pattern'),
    )
    WEEK_ORDINAL_CHOICES = (
        (FIRST, 'First'),
        (SECOND, 'Second'),
        (THIRD, 'Third'),
        (FOURTH, 'Fourth'),
        (LAST, 'Last'),
    )
    WEEKDAY_CHOICES = (
        (0, 'Monday'),
        (1, 'Tuesday'),
        (2, 'Wednesday'),
        (3, 'Thursday'),
        (4, 'Friday'),
        (5, 'Saturday'),
        (6, 'Sunday'),
    )

    title = models.CharField(max_length=140)
    recurrence = models.CharField(max_length=20, choices=RECURRENCE_TYPES, default=DAILY)
    day_of_week = models.PositiveSmallIntegerField(choices=WEEKDAY_CHOICES, blank=True, null=True, help_text='Monday is 0, Sunday is 6.')
    day_of_month = models.PositiveSmallIntegerField(blank=True, null=True)
    monthly_pattern = models.CharField(max_length=20, choices=MONTHLY_PATTERN_TYPES, default=MONTHLY_DATE)
    monthly_week = models.PositiveSmallIntegerField(choices=WEEK_ORDINAL_CHOICES, blank=True, null=True)
    monthly_weekday = models.PositiveSmallIntegerField(choices=WEEKDAY_CHOICES, blank=True, null=True)
    start_time = models.TimeField()
    end_time = models.TimeField()
    attendees = models.TextField(blank=True)
    poc = models.CharField(max_length=160, blank=True)
    color = models.CharField(max_length=7, default='#151515')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order', 'start_time', 'title']

    def __str__(self):
        return self.title

    def applies_to(self, date_value):
        if self.recurrence == self.DAILY:
            return True
        if self.recurrence == self.WEEKLY:
            return self.day_of_week == date_value.weekday()
        if self.recurrence == self.MONTHLY:
            if self.monthly_pattern == self.MONTHLY_WEEKDAY:
                return (
                    self.monthly_weekday == date_value.weekday()
                    and self.monthly_week == get_week_ordinal_in_month(date_value)
                )
            return self.day_of_month == date_value.day
        return False

    @property
    def recurrence_summary(self):
        if self.recurrence == self.DAILY:
            return 'Every day'
        if self.recurrence == self.WEEKLY and self.day_of_week is not None:
            return f'Every {self.get_day_of_week_display()}'
        if self.recurrence == self.MONTHLY:
            if self.monthly_pattern == self.MONTHLY_WEEKDAY and self.monthly_week and self.monthly_weekday is not None:
                return f'Every {self.get_monthly_week_display()} {self.get_monthly_weekday_display()}'
            if self.day_of_month:
                return f'Day {self.day_of_month} of every month'
        return self.get_recurrence_display()


def get_week_ordinal_in_month(date_value):
    next_week = date_value + timedelta(days=7)
    if next_week.month != date_value.month:
        return DefaultMeeting.LAST
    return ((date_value.day - 1) // 7) + 1


class ScheduleRecurrence(UnitScopedModel):
    FREQUENCIES = [('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly')]

    frequency = models.CharField(max_length=10, choices=FREQUENCIES)
    interval = models.PositiveSmallIntegerField(default=1)
    start_date = models.DateField()
    until_date = models.DateField(null=True, blank=True)
    start_time = models.TimeField()
    end_time = models.TimeField()
    weekdays = models.JSONField(default=list, blank=True)
    monthly_pattern = models.CharField(max_length=20, choices=DefaultMeeting.MONTHLY_PATTERN_TYPES, default=DefaultMeeting.MONTHLY_DATE)
    day_of_month = models.PositiveSmallIntegerField(null=True, blank=True)
    monthly_week = models.PositiveSmallIntegerField(choices=DefaultMeeting.WEEK_ORDINAL_CHOICES, null=True, blank=True)
    monthly_weekday = models.PositiveSmallIntegerField(choices=DefaultMeeting.WEEKDAY_CHOICES, null=True, blank=True)
    code = models.OneToOneField(ScheduleCode, on_delete=models.CASCADE, null=True, blank=True, related_name='weekly_recurrence')
    agency = models.OneToOneField(ExternalAgency, on_delete=models.CASCADE, null=True, blank=True, related_name='weekly_recurrence')
    roster_event = models.OneToOneField(RosterEvent, on_delete=models.CASCADE, null=True, blank=True, related_name='weekly_recurrence')
    generated_dates = models.JSONField(default=list, blank=True, editable=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)


class ScheduleAssignment(UnitScopedModel):
    PLANNED_FLOW = 'planned_flow'
    AIRSPACE = 'airspace'
    FLIGHTS = 'flights'
    MAINTENANCE = 'maintenance'
    ROSTER = 'roster'
    SIMULATOR = 'simulator'
    EXTERNAL_AGENCY = 'external_agency'
    MEETING = 'meeting'
    STACKED = 'stacked'
    OVERLAY = 'overlay'
    WEATHER_SUN = 'sun'
    WEATHER_PARTLY_SUNNY = 'partly_sunny'
    WEATHER_CLOUDY = 'cloudy'
    WEATHER_RAIN = 'rain'
    WEATHER_THUNDERSTORMS = 'thunderstorms'
    WEATHER_FOG = 'fog'
    AIRSPACE_UNRESERVED = 'unreserved'
    AIRSPACE_RESERVED = 'reserved'
    AIRSPACE_APPROVED = 'approved'

    LANE_CHOICES = (
        (PLANNED_FLOW, 'Duties and Snivs'),
        (AIRSPACE, 'Airspace'),
        (FLIGHTS, 'Flights'),
        (MAINTENANCE, 'Maintenance'),
        (ROSTER, 'Roster'),
        (SIMULATOR, 'Simulator'),
        (EXTERNAL_AGENCY, 'External Agencies'),
        (MEETING, 'Meeting'),
    )
    GROUP_DISPLAY_CHOICES = (
        (STACKED, 'Stacked'),
        (OVERLAY, 'Overlay'),
    )
    WEATHER_CHOICES = (
        ('', 'No icon'),
        (WEATHER_SUN, 'Sunny'),
        (WEATHER_PARTLY_SUNNY, 'Partly Sunny'),
        (WEATHER_CLOUDY, 'Cloudy'),
        (WEATHER_RAIN, 'Rain / Clouds'),
        (WEATHER_THUNDERSTORMS, 'Thunderstorms'),
        (WEATHER_FOG, 'Fog / Low Visibility'),
    )
    AIRSPACE_STATUS_CHOICES = (
        (AIRSPACE_UNRESERVED, 'Unreserved'),
        (AIRSPACE_RESERVED, 'Reserved'),
        (AIRSPACE_APPROVED, 'Approved'),
    )

    schedule_date = models.DateField()
    recurrence = models.ForeignKey(ScheduleRecurrence, on_delete=models.SET_NULL, null=True, blank=True, related_name='occurrences')
    recurrence_date = models.DateField(null=True, blank=True, editable=False)
    recurrence_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    lane = models.CharField(max_length=30, choices=LANE_CHOICES, default=FLIGHTS)
    start_time = models.TimeField()
    end_time = models.TimeField()
    pilot = models.ForeignKey(Pilot, on_delete=models.SET_NULL, blank=True, null=True, related_name='schedule_assignments')
    secondary_pilot = models.ForeignKey(Pilot, on_delete=models.SET_NULL, blank=True, null=True, related_name='secondary_schedule_assignments')
    code = models.ForeignKey(ScheduleCode, on_delete=models.SET_NULL, blank=True, null=True, related_name='schedule_assignments')
    additional_codes = models.ManyToManyField(ScheduleCode, blank=True, related_name='additional_flight_assignments')
    scl_configuration = models.ForeignKey(
        SCLConfiguration, on_delete=models.SET_NULL, blank=True, null=True,
        related_name='flights', limit_choices_to={'is_active': True},
    )
    additional_scl_configurations = models.ManyToManyField(SCLConfiguration, blank=True, related_name='additional_flights')
    simulator_spins = models.ForeignKey(
        SimulatorSpins, on_delete=models.SET_NULL, blank=True, null=True,
        related_name='assignments', limit_choices_to={'is_active': True},
    )
    simulator_console_operator = models.ForeignKey(
        Pilot, on_delete=models.SET_NULL, blank=True, null=True, related_name='simulator_console_assignments',
    )
    airspace_subselection = models.ForeignKey(AirspaceSubSelection, on_delete=models.SET_NULL, blank=True, null=True, related_name='schedule_assignments')
    airspace_subselections = models.ManyToManyField(AirspaceSubSelection, blank=True, related_name='schedule_assignment_options')
    airspace_status = models.CharField(max_length=20, choices=AIRSPACE_STATUS_CHOICES, default=AIRSPACE_UNRESERVED)
    external_agency = models.ForeignKey(ExternalAgency, on_delete=models.SET_NULL, blank=True, null=True, related_name='schedule_assignments')
    external_status = models.ForeignKey(ExternalAgencyStatus, on_delete=models.SET_NULL, blank=True, null=True, related_name='schedule_assignments')
    departure_airport = models.CharField(max_length=8, blank=True)
    arrival_airport = models.CharField(max_length=8, blank=True)
    group_key = models.CharField(max_length=36, blank=True, db_index=True)
    group_label = models.CharField(max_length=120, blank=True)
    group_display = models.CharField(max_length=12, choices=GROUP_DISPLAY_CHOICES, default=STACKED)
    group_order = models.PositiveIntegerField(default=0)
    vertical_row = models.PositiveIntegerField(default=1)
    display_height_rows = models.PositiveSmallIntegerField(default=1)
    brief_hours_override = models.DecimalField(max_digits=4, decimal_places=1, blank=True, null=True)
    debrief_hours_override = models.DecimalField(max_digits=4, decimal_places=1, blank=True, null=True)
    start_weather = models.CharField(max_length=30, choices=WEATHER_CHOICES, blank=True)
    end_weather = models.CharField(max_length=30, choices=WEATHER_CHOICES, blank=True)
    title = models.CharField(max_length=160, blank=True)
    meeting_attendees = models.TextField(blank=True)
    meeting_poc = models.CharField(max_length=160, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_schedule_assignments',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['schedule_date', 'start_time', 'lane']
        constraints = [
            models.UniqueConstraint(fields=['recurrence', 'recurrence_date'], name='unique_weekly_recurrence_date'),
        ]

    def __str__(self):
        return self.display_title

    def get_assigned_codes(self):
        codes = [self.code] if self.code_id else []
        if self.pk and self.lane == self.FLIGHTS:
            codes.extend(code for code in self.additional_codes.all() if code.code_type == ScheduleCode.EVENT)
        unique = {code.pk: code for code in codes}
        return sorted(unique.values(), key=lambda code: flight_code_sort_key(code.code))

    def get_assigned_scls(self):
        configurations = [self.scl_configuration] if self.scl_configuration_id else []
        if self.pk and self.lane == self.FLIGHTS:
            configurations.extend(self.additional_scl_configurations.all())
        unique = {configuration.pk: configuration for configuration in configurations}
        return sorted(unique.values(), key=lambda configuration: (configuration.code.casefold(), configuration.pk))

    @property
    def display_title(self):
        if self.title:
            return self.title
        if self.pilot and self.secondary_pilot:
            return f'{self.secondary_pilot.name} / {self.pilot.name}'
        if self.pilot:
            return self.pilot.name
        if self.code:
            return self.code.code
        return 'Schedule Node'

    @property
    def display_color(self):
        if self.code and self.code.code_type == ScheduleCode.DUTY:
            return self.code.color if self.pilot else '#6c757d'
        if self.external_agency and self.external_status:
            return self.external_status.color
        if self.pilot:
            return self.pilot.color
        if self.code:
            return self.code.color
        return '#f0c04c'


class WorkingFlightScheduleCell(UnitScopedModel):
    PILOTS = 'pilots'
    DUTIES = 'duties'
    AIRSPACE = 'airspace'
    FLIGHTS = 'flights'
    SIMULATORS = 'simulators'
    MEETINGS = 'meetings'
    PERFORMANCE = 'performance'

    SECTION_CHOICES = (
        (PILOTS, 'Scheduled Pilots'),
        (DUTIES, 'Duties and SNIVS'),
        (AIRSPACE, 'Airspace'),
        (FLIGHTS, 'Flights'),
        (SIMULATORS, 'Simulators'),
        (MEETINGS, 'Meetings'),
        (PERFORMANCE, 'Daily Performance and Notes'),
    )

    schedule_date = models.DateField(db_index=True)
    section = models.CharField(max_length=30, choices=SECTION_CHOICES)
    row_key = models.CharField(max_length=120)
    field_name = models.CharField(max_length=80)
    original_value = models.TextField(blank=True)
    value = models.TextField(blank=True)
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='working_schedule_cell_edits',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['schedule_date', 'section', 'row_key', 'field_name']
        constraints = [
            models.UniqueConstraint(
                fields=['unit', 'schedule_date', 'section', 'row_key', 'field_name'],
                name='unique_working_schedule_cell',
            ),
        ]

    def __str__(self):
        return f'{self.schedule_date} {self.section} {self.row_key} {self.field_name}'


class MaintenanceAircraft(UnitScopedModel):
    LOCATION_POOL = 'pool:status-board'
    GOOD = 'good'
    STALE = 'stale'
    DOWN = 'down'
    STANDBY = 'standby'

    STATE_CHOICES = (
        (GOOD, 'PMC'),
        (STALE, 'Needs Review'),
        (DOWN, 'Down'),
        (STANDBY, 'FMC'),
    )

    side_number = models.CharField(max_length=12)
    bf = models.CharField(max_length=24, blank=True, verbose_name='BF number')
    buno = models.CharField(max_length=24, blank=True, verbose_name='BUNO')
    state = models.CharField(max_length=20, choices=STATE_CHOICES, default=GOOD)
    last_flown = models.CharField(max_length=40, blank=True)
    days_label = models.CharField(max_length=40, blank=True)
    preservation = models.CharField(max_length=80, blank=True)
    loadout = models.CharField(max_length=120, blank=True)
    rit = models.CharField(max_length=40, blank=True)
    ru = models.CharField(max_length=40, blank=True)
    sdl = models.CharField(max_length=40, blank=True)
    lrip = models.CharField(max_length=40, blank=True)
    notes = models.TextField(blank=True)
    location_key = models.CharField(max_length=80, default=LOCATION_POOL, db_index=True)
    is_highlighted = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, db_index=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'side_number']
        verbose_name_plural = 'Maintenance aircraft'
        constraints = [models.UniqueConstraint(fields=['unit', 'side_number'], name='unique_unit_aircraft_side')]

    def __str__(self):
        return self.side_number

    @property
    def notes_list(self):
        return [line.strip() for line in self.notes.splitlines() if line.strip()]


class MaintenanceAircraftDailyStatus(UnitScopedModel):
    board_date = models.DateField(db_index=True)
    aircraft = models.ForeignKey(
        MaintenanceAircraft,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='daily_statuses',
    )
    side_number = models.CharField(max_length=12)
    bf = models.CharField(max_length=24, blank=True, verbose_name='BF number')
    buno = models.CharField(max_length=24, blank=True, verbose_name='BUNO')
    state = models.CharField(max_length=20, choices=MaintenanceAircraft.STATE_CHOICES, default=MaintenanceAircraft.GOOD)
    last_flown = models.CharField(max_length=40, blank=True)
    days_label = models.CharField(max_length=40, blank=True)
    preservation = models.CharField(max_length=80, blank=True)
    loadout = models.CharField(max_length=120, blank=True)
    rit = models.CharField(max_length=40, blank=True)
    ru = models.CharField(max_length=40, blank=True)
    sdl = models.CharField(max_length=40, blank=True)
    lrip = models.CharField(max_length=40, blank=True)
    notes = models.TextField(blank=True)
    location_key = models.CharField(max_length=80, default=MaintenanceAircraft.LOCATION_POOL, db_index=True)
    is_highlighted = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)
    copied_from_date = models.DateField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['board_date', 'order', 'side_number']
        verbose_name_plural = 'Maintenance aircraft daily statuses'
        constraints = [
            models.UniqueConstraint(
                fields=['board_date', 'aircraft'],
                name='unique_maintenance_aircraft_daily_status',
            ),
        ]

    def __str__(self):
        return f'{self.board_date}: {self.side_number}'

    @property
    def notes_list(self):
        return [line.strip() for line in self.notes.splitlines() if line.strip()]


class MaintenancePlanCategory(UnitScopedModel):
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [models.UniqueConstraint(fields=['unit', 'name'], name='unique_mx_plan_category')]

    def __str__(self):
        return self.name


class MaintenancePlanTemplate(UnitScopedModel):
    category = models.ForeignKey(
        MaintenancePlanCategory, on_delete=models.SET_NULL, blank=True, null=True,
        related_name='templates',
    )
    title = models.CharField(max_length=140)
    notes = models.TextField(blank=True)
    default_duration_minutes = models.PositiveIntegerField(default=60)
    color = models.CharField(max_length=7, default='#f0c04c')
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'title']

    def __str__(self):
        return self.title


class MaintenancePlanNode(UnitScopedModel):
    is_note = models.BooleanField(default=False)
    plan_date = models.DateField(db_index=True)
    end_date = models.DateField(blank=True, null=True, db_index=True)
    aircraft = models.ForeignKey(
        MaintenanceAircraft,
        on_delete=models.CASCADE,
        related_name='maintenance_plan_nodes',
    )
    code = models.ForeignKey(
        ScheduleCode,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='maintenance_plan_nodes',
    )
    template = models.ForeignKey(
        MaintenancePlanTemplate,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='plan_nodes',
    )
    title = models.CharField(max_length=140, blank=True)
    notes = models.TextField(blank=True)
    start_time = models.TimeField()
    end_time = models.TimeField()
    color = models.CharField(max_length=7, default='#f0c04c')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_maintenance_plan_nodes',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['plan_date', 'aircraft__order', 'start_time', 'title']

    def __str__(self):
        return self.display_title

    @property
    def display_title(self):
        if self.title:
            return self.title
        if self.template:
            return self.template.title
        if self.code:
            return self.code.code or self.code.label
        return 'MX Node'

